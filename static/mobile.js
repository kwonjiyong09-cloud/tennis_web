(() => {
  "use strict";

  const STORAGE_COURTS_KEY = "yongin_tennis_selected_courts_v2";
  const STORAGE_PRESETS_KEY = "yongin_tennis_court_presets_v1";
  const MAX_COURT_PRESETS = 5;
  const WEEKDAYS_KO = ["일", "월", "화", "수", "목", "금", "토"];

  const state = {
    todayKst: "",
    courts: [],
    venues: [],
    districts: [],
    selectedDates: new Set(),
    activeWeekdays: new Set(),
    selectedCourtIds: new Set(),
    courtPresets: [],
    selectedHours: new Set(), // empty = all valid hours
    activeDistrict: "전체",
    searchQuery: "",
    weekOffset: 0,
    activeSheet: null, // "date" | "court" | "hour" | null
    onlyAvailable: true,
    loading: false,
    lastResponse: null,
    requestSeq: 0,
  };

  const el = {
    openCount: document.getElementById("mOpenCount"),
    syncStamp: document.getElementById("mSyncStamp"),
    copyBtn: document.getElementById("mCopyBtn"),
    onlyOpenBtn: document.getElementById("mOnlyOpenBtn"),
    refreshBtn: document.getElementById("mRefreshBtn"),
    chipDate: document.getElementById("mChipDate"),
    chipCourt: document.getElementById("mChipCourt"),
    chipHour: document.getElementById("mChipHour"),
    quickPresets: document.getElementById("mQuickPresets"),
    openPresetFormBtn: document.getElementById("mOpenPresetFormBtn"),
    presetForm: document.getElementById("mPresetForm"),
    presetNameInput: document.getElementById("mPresetNameInput"),
    cancelPresetBtn: document.getElementById("mCancelPresetBtn"),
    presetMsg: document.getElementById("mPresetMsg"),
    presetList: document.getElementById("mPresetList"),
    dateLabel: document.getElementById("mDateLabel"),
    courtLabel: document.getElementById("mCourtLabel"),
    hourLabel: document.getElementById("mHourLabel"),
    sheetDate: document.getElementById("mSheetDate"),
    sheetCourt: document.getElementById("mSheetCourt"),
    sheetHour: document.getElementById("mSheetHour"),
    btnWeekends: document.getElementById("mBtnWeekends"),
    prevWeek: document.getElementById("mPrevWeek"),
    nextWeek: document.getElementById("mNextWeek"),
    calTitle: document.getElementById("mCalTitle"),
    calGrid: document.getElementById("mCalGrid"),
    districtRow: document.getElementById("mDistrictRow"),
    courtSearch: document.getElementById("mCourtSearch"),
    selectVisible: document.getElementById("mSelectVisible"),
    clearCourts: document.getElementById("mClearCourts"),
    venueList: document.getElementById("mVenueList"),
    courtDoneBtn: document.getElementById("mCourtDoneBtn"),
    hourGrid: document.getElementById("mHourGrid"),
    loading: document.getElementById("mLoading"),
    error: document.getElementById("mError"),
    feed: document.getElementById("mFeed"),
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function parseIso(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d));
  }

  function formatIso(dt) {
    const y = dt.getUTCFullYear();
    const m = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const d = String(dt.getUTCDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function addDays(iso, delta) {
    const dt = parseIso(iso);
    dt.setUTCDate(dt.getUTCDate() + delta);
    return formatIso(dt);
  }

  function getWeekday(iso) {
    return parseIso(iso).getUTCDay();
  }

  function getTodayFallback() {
    const now = new Date(Date.now() + 9 * 3600 * 1000);
    return now.toISOString().slice(0, 10);
  }

  function buildTomorrowToSunday(todayIso) {
    const dates = [];
    for (let i = 1; i <= 7; i++) {
      const iso = addDays(todayIso, i);
      dates.push(iso);
      if (getWeekday(iso) === 0) break;
    }
    return dates;
  }

  function getDisplayedYearMonth() {
    const today = state.todayKst || getTodayFallback();
    const dt = parseIso(today);
    const totalMonths =
      dt.getUTCFullYear() * 12 + dt.getUTCMonth() + state.weekOffset;
    return {
      year: Math.floor(totalMonths / 12),
      monthIndex: totalMonths % 12,
    };
  }

  function getCalendarDays() {
    const today = state.todayKst || getTodayFallback();
    const { year, monthIndex } = getDisplayedYearMonth();
    const daysInMonth = new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
    const days = [];
    for (let day = 1; day <= daysInMonth; day++) {
      const iso = formatIso(new Date(Date.UTC(year, monthIndex, day)));
      days.push({
        iso,
        dayNum: day,
        wd: getWeekday(iso),
        isToday: iso === today,
        isPast: iso < today,
      });
    }
    return days;
  }

  function getAvailableStartHours() {
    const valid = new Set();
    for (const c of state.courts) {
      if (state.selectedCourtIds.size === 0 || state.selectedCourtIds.has(c.resveId)) {
        for (const h of c.validStartHours || [6, 8, 10, 12, 14, 16, 18, 20]) {
          valid.add(h);
        }
      }
    }
    if (valid.size === 0) return [6, 8, 10, 12, 14, 16, 18, 20];
    return Array.from(valid).sort((a, b) => a - b);
  }

  function saveSelectedCourts() {
    try {
      localStorage.setItem(
        STORAGE_COURTS_KEY,
        JSON.stringify(Array.from(state.selectedCourtIds))
      );
    } catch (_) {}
  }

  function loadSavedCourts() {
    try {
      const raw = localStorage.getItem(STORAGE_COURTS_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) && parsed.length > 0 ? parsed : null;
    } catch (_) {
      return null;
    }
  }

  function loadCourtPresets() {
    try {
      const raw = localStorage.getItem(STORAGE_PRESETS_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed
        .filter(
          (p) =>
            p &&
            typeof p.name === "string" &&
            p.name.trim() &&
            Array.isArray(p.courtIds)
        )
        .slice(0, MAX_COURT_PRESETS)
        .map((p, idx) => ({
          id: String(p.id || `preset_${idx}_${Date.now()}`),
          name: p.name.trim().slice(0, 20),
          courtIds: Array.from(new Set(p.courtIds.map(String))),
        }));
    } catch (_) {
      return [];
    }
  }

  function saveCourtPresets() {
    try {
      localStorage.setItem(
        STORAGE_PRESETS_KEY,
        JSON.stringify(state.courtPresets)
      );
    } catch (_) {}
  }

  function getValidPresetCourtIds(preset) {
    const validIds = new Set(state.courts.map((c) => c.resveId));
    return (preset.courtIds || []).filter((id) => validIds.has(id));
  }

  function isPresetActive(preset) {
    const ids = getValidPresetCourtIds(preset);
    if (!ids.length || ids.length !== state.selectedCourtIds.size) return false;
    return ids.every((id) => state.selectedCourtIds.has(id));
  }

  function setPresetMsg(msg) {
    if (!el.presetMsg) return;
    if (msg) {
      el.presetMsg.textContent = msg;
      el.presetMsg.classList.remove("hidden");
    } else {
      el.presetMsg.textContent = "";
      el.presetMsg.classList.add("hidden");
    }
  }

  function closePresetForm() {
    if (el.presetForm) el.presetForm.classList.add("hidden");
    if (el.presetNameInput) el.presetNameInput.value = "";
    setPresetMsg("");
  }

  function renderPresets() {
    const hasSelection = state.selectedCourtIds.size > 0;
    if (el.openPresetFormBtn) {
      el.openPresetFormBtn.disabled = !hasSelection;
    }
    if (!hasSelection && el.presetForm && !el.presetForm.classList.contains("hidden")) {
      closePresetForm();
    }

    if (el.quickPresets) {
      if (!state.courtPresets.length) {
        el.quickPresets.classList.add("hidden");
        el.quickPresets.innerHTML = "";
      } else {
        el.quickPresets.classList.remove("hidden");
        el.quickPresets.innerHTML = state.courtPresets
          .map((preset) => {
            const count = getValidPresetCourtIds(preset).length;
            const active = isPresetActive(preset);
            return `<button type="button" class="m-quick-preset-pill ${
              active ? "active" : ""
            }" data-quick-preset-id="${escapeHtml(preset.id)}" aria-pressed="${active}">⭐ ${escapeHtml(
              preset.name
            )} (${count})</button>`;
          })
          .join("");
      }
    }

    if (!el.presetList) return;
    if (!state.courtPresets.length) {
      el.presetList.innerHTML =
        '<p class="m-preset-hint">자주 보는 코트를 선택 후 저장하면 1탭으로 전환할 수 있어요. (최대 5개)</p>';
      return;
    }

    el.presetList.innerHTML = state.courtPresets
      .map((preset) => {
        const count = getValidPresetCourtIds(preset).length;
        const active = isPresetActive(preset);
        return `
          <span class="m-preset-chip-group ${active ? "active" : ""}">
            <button
              type="button"
              class="m-preset-chip-btn"
              data-preset-id="${escapeHtml(preset.id)}"
              aria-pressed="${active}"
            >
              <span>${escapeHtml(preset.name)}</span>
              <span class="m-preset-chip-count">${count}</span>
            </button>
            <button
              type="button"
              class="m-preset-chip-del"
              data-delete-preset-id="${escapeHtml(preset.id)}"
              aria-label="${escapeHtml(preset.name)} 프리셋 삭제"
            >×</button>
          </span>
        `;
      })
      .join("");
  }

  function applyCourtPreset(presetId) {
    const preset = state.courtPresets.find((p) => p.id === presetId);
    if (!preset) return;
    const ids = getValidPresetCourtIds(preset);
    if (!ids.length) return;
    state.selectedCourtIds = new Set(ids);
    saveSelectedCourts();
    renderVenues();
    renderHours();
    fetchAvailability(false);
  }

  function deleteCourtPreset(presetId) {
    state.courtPresets = state.courtPresets.filter((p) => p.id !== presetId);
    saveCourtPresets();
    renderPresets();
  }

  function saveCurrentAsPreset(rawName) {
    const name = String(rawName || "").trim().slice(0, 20);
    if (!name) {
      setPresetMsg("그룹 이름을 입력해 주세요.");
      if (el.presetNameInput) el.presetNameInput.focus();
      return;
    }
    const courtIds = Array.from(state.selectedCourtIds);
    if (!courtIds.length) {
      setPresetMsg("먼저 코트를 1개 이상 선택해 주세요.");
      return;
    }
    const existingIdx = state.courtPresets.findIndex((p) => p.name === name);
    if (existingIdx >= 0) {
      state.courtPresets[existingIdx] = {
        ...state.courtPresets[existingIdx],
        courtIds,
      };
    } else {
      if (state.courtPresets.length >= MAX_COURT_PRESETS) {
        setPresetMsg(
          `최대 ${MAX_COURT_PRESETS}개까지 저장할 수 있습니다. 기존 그룹을 삭제하거나 같은 이름으로 덮어쓰세요.`
        );
        return;
      }
      state.courtPresets.push({
        id: `p_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        name,
        courtIds,
      });
    }
    saveCourtPresets();
    closePresetForm();
    renderPresets();
  }

  function setSheet(name) {
    state.activeSheet = state.activeSheet === name ? null : name;
    renderSheets();
  }

  function renderSheets() {
    const map = [
      ["date", el.chipDate, el.sheetDate],
      ["court", el.chipCourt, el.sheetCourt],
      ["hour", el.chipHour, el.sheetHour],
    ];
    for (const [key, chip, sheet] of map) {
      const isOpen = state.activeSheet === key;
      chip.classList.toggle("open", isOpen);
      chip.setAttribute("aria-expanded", String(isOpen));
      sheet.classList.toggle("hidden", !isOpen);
    }
  }

  function renderChipLabels() {
    const dates = Array.from(state.selectedDates).sort();
    if (dates.length === 0) {
      el.dateLabel.textContent = "날짜 선택";
    } else if (dates.length === 1) {
      const d = parseIso(dates[0]);
      el.dateLabel.textContent = `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
    } else {
      const f = parseIso(dates[0]);
      const l = parseIso(dates[dates.length - 1]);
      el.dateLabel.textContent = `${f.getUTCMonth() + 1}/${f.getUTCDate()}~${l.getUTCMonth() + 1}/${l.getUTCDate()} (${dates.length}일)`;
    }

    const courtCount = state.selectedCourtIds.size;
    if (courtCount === 0) {
      el.courtLabel.textContent = "코트 선택";
    } else {
      const venuesMatched = state.venues.filter((v) =>
        v.courts.some((c) => state.selectedCourtIds.has(c.resveId))
      );
      if (venuesMatched.length === 1) {
        const shortName = venuesMatched[0].venueName.replace(/\s*테니스장$/, "");
        el.courtLabel.textContent = `${shortName} ${courtCount}면`;
      } else {
        el.courtLabel.textContent = `${venuesMatched.length}곳 · ${courtCount}면`;
      }
    }
    el.courtDoneBtn.textContent = `${courtCount}면 선택 완료`;

    const availHours = getAvailableStartHours();
    const activeHours =
      state.selectedHours.size === 0
        ? availHours
        : availHours.filter((h) => state.selectedHours.has(h));
    if (activeHours.length === availHours.length) {
      el.hourLabel.textContent = "전 시간";
    } else {
      el.hourLabel.textContent = `${activeHours.length}타임`;
    }
  }

  function renderCalendar() {
    const days = getCalendarDays();
    const { year, monthIndex } = getDisplayedYearMonth();
    el.calTitle.textContent = `${year}년 ${monthIndex + 1}월`;
    el.prevWeek.disabled = state.weekOffset === 0;
    el.nextWeek.disabled = state.weekOffset >= 2;

    const isWeekends =
      state.activeWeekdays.size === 2 &&
      state.activeWeekdays.has(6) &&
      state.activeWeekdays.has(0);
    el.btnWeekends.classList.toggle("active", isWeekends);

    document.querySelectorAll(".m-wd-pill").forEach((btn) => {
      const wd = Number(btn.dataset.wd);
      btn.classList.toggle("active", state.activeWeekdays.has(wd));
    });

    // Align 1st of month under Sunday-first header (일=0 .. 토=6)
    const leadingBlanks = days[0].wd;
    const blankHtml = '<span class="m-cal-blank" aria-hidden="true"></span>'.repeat(
      leadingBlanks
    );

    el.calGrid.innerHTML =
      blankHtml +
      days
        .map((d) => {
          const cls = [
            "m-cal-cell",
            d.wd === 6 ? "sat" : "",
            d.wd === 0 ? "sun" : "",
            d.isToday ? "today" : "",
            d.isPast ? "past" : "",
            state.selectedDates.has(d.iso) ? "selected" : "",
          ]
          .filter(Boolean)
          .join(" ");
        return `<button type="button" class="${cls}" data-iso="${d.iso}" ${
          d.isPast ? "disabled" : ""
        }><span>${d.dayNum}</span>${
          d.isToday ? '<span class="m-today-tag">오늘</span>' : ""
        }</button>`;
      })
      .join("");
  }

  function getFilteredVenues() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.venues.filter((v) => {
      if (state.activeDistrict !== "전체" && v.district !== state.activeDistrict) {
        return false;
      }
      if (!q) return true;
      return (
        v.venueName.toLowerCase().includes(q) ||
        v.district.toLowerCase().includes(q) ||
        v.surfaceLabel.toLowerCase().includes(q) ||
        v.courts.some((c) => c.courtName.toLowerCase().includes(q))
      );
    });
  }

  function renderVenues() {
    renderPresets();
    const districts = ["전체", ...state.districts];
    el.districtRow.innerHTML = districts
      .map(
        (d) =>
          `<button type="button" class="m-mini-pill ${
            state.activeDistrict === d ? "active" : ""
          }" data-district="${escapeHtml(d)}">${escapeHtml(d)}</button>`
      )
      .join("");

    const visible = getFilteredVenues();
    el.venueList.innerHTML = visible
      .map((v) => {
        const chips = v.courts
          .map((c) => {
            const selected = state.selectedCourtIds.has(c.resveId);
            return `<button type="button" class="m-court-chip ${
              selected ? "selected" : ""
            }" data-court-id="${escapeHtml(c.resveId)}">${escapeHtml(
              c.courtName
            )}</button>`;
          })
          .join("");
        return `
          <div class="m-venue-item">
            <button type="button" class="m-venue-btn" data-venue-key="${escapeHtml(
              v.venueKey
            )}">
              <span class="m-district-tag">${escapeHtml(v.district)}</span>
              <span class="m-venue-name">${escapeHtml(v.venueName)}</span>
              <span class="m-surface">${escapeHtml(v.surfaceLabel)}</span>
            </button>
            <div class="m-court-chips">${chips}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderHours() {
    const hours = getAvailableStartHours();
    el.hourGrid.innerHTML = hours
      .map((h) => {
        const selected =
          state.selectedHours.size === 0 || state.selectedHours.has(h);
        const label = `${String(h).padStart(2, "0")}~${String(
          Math.min(24, h + 2)
        ).padStart(2, "0")}시`;
        return `<button type="button" class="m-hour-chip ${
          selected ? "selected" : ""
        }" data-hour="${h}">${label}</button>`;
      })
      .join("");
  }

  function buildKakaoAvailableText(res) {
    const openSlots = (res?.slots || []).filter((s) => s.status === "AVAILABLE");
    if (!openSlots.length) return "";

    const byDate = new Map();
    for (const s of openSlots) {
      if (!byDate.has(s.date)) byDate.set(s.date, new Map());
      const cm = byDate.get(s.date);
      const key = `${s.venueName}|${s.courtName}|${s.resveId}`;
      if (!cm.has(key)) {
        cm.set(key, {
          label: s.displayName || `${s.venueName} ${s.courtName}`,
          times: [],
          bookingUrl: s.bookingUrl || "",
        });
      }
      cm.get(key).times.push((s.timeRange || "").replace(/\s*~\s*/, "~"));
    }

    const lines = [`🎾 용인 테니스장 빈자리 (총 ${openSlots.length}건)`];
    for (const [dateIso, cm] of byDate.entries()) {
      const dt = parseIso(dateIso);
      const m = dt.getUTCMonth() + 1;
      const d = dt.getUTCDate();
      const wd = WEEKDAYS_KO[dt.getUTCDay()];
      lines.push("", `📅 ${m}/${d}(${wd})`);
      for (const info of cm.values()) {
        lines.push(`• ${info.label}: ${info.times.join(", ")}`);
        if (info.bookingUrl) {
          lines.push(`  ${info.bookingUrl}`);
        }
      }
    }
    lines.push("", `👉 전체 조회: ${window.location.origin}/m`);
    return lines.join("\n");
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // Fall through to execCommand fallback
      }
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    document.body.removeChild(ta);
    return ok;
  }

  let copyResetTimer = null;

  async function handleCopyAvailable() {
    const text = buildKakaoAvailableText(state.lastResponse);
    if (!text) return;
    const ok = await copyTextToClipboard(text);
    if (!el.copyBtn) return;
    if (copyResetTimer) clearTimeout(copyResetTimer);
    el.copyBtn.classList.toggle("copied", ok);
    el.copyBtn.textContent = ok ? "복사됨 ✓" : "실패";
    copyResetTimer = setTimeout(() => {
      el.copyBtn.classList.remove("copied");
      el.copyBtn.textContent = "복사";
      copyResetTimer = null;
    }, 2000);
  }

  function renderFeed() {
    const res = state.lastResponse;
    if (!res) {
      el.openCount.textContent = "-";
      if (el.copyBtn) el.copyBtn.disabled = true;
      el.feed.innerHTML =
        state.selectedDates.size === 0 || state.selectedCourtIds.size === 0
          ? '<p class="m-empty-day">날짜와 코트를 1개 이상 선택해 주세요.</p>'
          : "";
      return;
    }

    const slots = res.slots || [];
    const availTotal = slots.filter((s) => s.status === "AVAILABLE").length;
    el.openCount.textContent = String(availTotal);
    if (el.copyBtn) el.copyBtn.disabled = availTotal === 0;
    if (res.fetchedAtIso) {
      const dt = new Date(res.fetchedAtIso);
      if (!Number.isNaN(dt.getTime())) {
        el.syncStamp.textContent = dt.toTimeString().slice(0, 5);
      }
    }

    const courtMap = new Map(state.courts.map((c) => [c.resveId, c]));
    const byDateCourt = new Map();
    for (const s of slots) {
      if (!byDateCourt.has(s.date)) byDateCourt.set(s.date, new Map());
      const cm = byDateCourt.get(s.date);
      if (!cm.has(s.resveId)) cm.set(s.resveId, []);
      cm.get(s.resveId).push(s);
    }

    const dates = res.queriedDates || Array.from(state.selectedDates).sort();
    const courtOrder = Array.from(state.selectedCourtIds);

    el.feed.innerHTML = dates
      .map((dateIso) => {
        const dt = parseIso(dateIso);
        const wd = dt.getUTCDay();
        const title = `${dt.getUTCMonth() + 1}월 ${dt.getUTCDate()}일 (${
          WEEKDAYS_KO[wd]
        })`;
        const titleCls = wd === 6 ? "sat" : wd === 0 ? "sun" : "";
        const cm = byDateCourt.get(dateIso) || new Map();

        let dayOpen = 0;
        const cardsHtml = [];
        for (const cid of courtOrder) {
          const cSlots = (cm.get(cid) || [])
            .slice()
            .sort((a, b) => a.startHour - b.startHour);
          if (cSlots.length === 0) continue;
          const openSlots = cSlots.filter((s) => s.status === "AVAILABLE");
          dayOpen += openSlots.length;
          const shown = state.onlyAvailable ? openSlots : cSlots;
          if (shown.length === 0) continue;

          const meta = courtMap.get(cid) || cSlots[0];
          const pills = shown
            .map((slot) => {
              const range = (slot.timeRange || "").replace(/\s*~\s*/, "~");
              if (slot.status === "AVAILABLE") {
                return `<a class="m-slot-pill available" href="${escapeHtml(
                  slot.bookingUrl
                )}" target="_blank" rel="noopener noreferrer">${escapeHtml(
                  range
                )} ↗</a>`;
              }
              return `<span class="m-slot-pill booked">${escapeHtml(
                range
              )} 마감</span>`;
            })
            .join("");

          cardsHtml.push(`
            <article class="m-court-card">
              <div class="m-card-meta">
                <span class="m-district-tag">${escapeHtml(meta.district)}</span>
                <strong class="m-card-venue">${escapeHtml(
                  meta.venueName
                )}</strong>
                <span class="m-card-court">${escapeHtml(meta.courtName)}</span>
                <span class="m-card-surface">${escapeHtml(
                  meta.surfaceLabel
                )}</span>
              </div>
              <div class="m-slot-pills">${pills}</div>
            </article>
          `);
        }

        const badgeCls = dayOpen > 0 ? "open" : "";
        const badgeText = dayOpen > 0 ? `빈자리 ${dayOpen}건` : "마감";
        const bodyHtml =
          cardsHtml.length > 0
            ? cardsHtml.join("")
            : `<p class="m-empty-day">${
                state.onlyAvailable
                  ? "예약 가능한 시간이 없습니다"
                  : "조회된 시간표가 없습니다"
              }</p>`;

        return `
          <section class="m-date-section">
            <header class="m-date-head">
              <h2 class="m-date-title ${titleCls}">${escapeHtml(title)}</h2>
              <span class="m-date-badge ${badgeCls}">${badgeText}</span>
            </header>
            ${bodyHtml}
          </section>
        `;
      })
      .join("");
  }

  async function fetchAvailability(forceRefresh = false) {
    const dates = Array.from(state.selectedDates).sort();
    const resveIds = Array.from(state.selectedCourtIds);
    renderChipLabels();

    if (dates.length === 0 || resveIds.length === 0) {
      state.lastResponse = null;
      el.error.classList.add("hidden");
      renderFeed();
      return;
    }

    const seq = ++state.requestSeq;
    state.loading = true;
    el.loading.classList.remove("hidden");
    el.error.classList.add("hidden");

    const availHours = getAvailableStartHours();
    const startHours =
      state.selectedHours.size === 0
        ? availHours
        : availHours.filter((h) => state.selectedHours.has(h));

    try {
      const resp = await fetch("/api/availability", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates,
          resveIds,
          startHours,
          onlyAvailable: false,
          forceRefresh,
        }),
      });
      const data = await resp.json();
      if (seq !== state.requestSeq) return;
      if (!resp.ok) {
        throw new Error(data.error || "조회 실패");
      }
      state.lastResponse = data;
      renderFeed();
    } catch (err) {
      if (seq !== state.requestSeq) return;
      el.error.textContent = err.message || "조회 중 오류가 발생했습니다.";
      el.error.classList.remove("hidden");
    } finally {
      if (seq === state.requestSeq) {
        state.loading = false;
        el.loading.classList.add("hidden");
      }
    }
  }

  function applyWeekdayFilter() {
    const days = getCalendarDays();
    const picked = days
      .filter((d) => !d.isPast && !d.isToday && state.activeWeekdays.has(d.wd))
      .map((d) => d.iso);
    state.selectedDates = new Set(picked);
    renderCalendar();
    fetchAvailability(false);
  }

  function bindEvents() {
    if (el.copyBtn) {
      el.copyBtn.addEventListener("click", handleCopyAvailable);
    }
    el.onlyOpenBtn.addEventListener("click", () => {
      state.onlyAvailable = !state.onlyAvailable;
      el.onlyOpenBtn.classList.toggle("active", state.onlyAvailable);
      el.onlyOpenBtn.setAttribute("aria-pressed", String(state.onlyAvailable));
      renderFeed();
    });

    el.refreshBtn.addEventListener("click", () => fetchAvailability(true));
    el.chipDate.addEventListener("click", () => setSheet("date"));
    el.chipCourt.addEventListener("click", () => setSheet("court"));
    el.chipHour.addEventListener("click", () => setSheet("hour"));

    document.querySelectorAll("[data-close-sheet]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeSheet = null;
        renderSheets();
      });
    });

    // Date presets
    document.querySelectorAll("[data-date-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = btn.dataset.datePreset;
        const today = state.todayKst || getTodayFallback();
        if (preset === "default") {
          state.weekOffset = 0;
          state.activeWeekdays.clear();
          state.selectedDates = new Set(buildTomorrowToSunday(today));
          renderCalendar();
          fetchAvailability(false);
        } else if (preset === "weekends") {
          const isAlready =
            state.activeWeekdays.size === 2 &&
            state.activeWeekdays.has(6) &&
            state.activeWeekdays.has(0);
          if (isAlready) {
            state.activeWeekdays.clear();
            renderCalendar();
          } else {
            state.activeWeekdays = new Set([6, 0]);
            applyWeekdayFilter();
          }
        } else if (preset === "next7") {
          state.weekOffset = 0;
          state.activeWeekdays.clear();
          const next7 = [];
          for (let i = 1; i <= 7; i++) next7.push(addDays(today, i));
          state.selectedDates = new Set(next7);
          renderCalendar();
          fetchAvailability(false);
        }
      });
    });

    document.querySelectorAll(".m-wd-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wd = Number(btn.dataset.wd);
        if (state.activeWeekdays.has(wd)) {
          state.activeWeekdays.delete(wd);
        } else {
          state.activeWeekdays.add(wd);
        }
        if (state.activeWeekdays.size === 0) {
          state.selectedDates = new Set(
            buildTomorrowToSunday(state.todayKst || getTodayFallback())
          );
          renderCalendar();
          fetchAvailability(false);
        } else {
          applyWeekdayFilter();
        }
      });
    });

    el.prevWeek.addEventListener("click", () => {
      state.weekOffset = Math.max(0, state.weekOffset - 1);
      if (state.activeWeekdays.size > 0) applyWeekdayFilter();
      else renderCalendar();
    });

    el.nextWeek.addEventListener("click", () => {
      state.weekOffset = Math.min(2, state.weekOffset + 1);
      if (state.activeWeekdays.size > 0) applyWeekdayFilter();
      else renderCalendar();
    });

    el.calGrid.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-iso]");
      if (!btn || btn.disabled) return;
      const iso = btn.dataset.iso;
      state.activeWeekdays.clear();
      if (state.selectedDates.has(iso)) state.selectedDates.delete(iso);
      else state.selectedDates.add(iso);
      renderCalendar();
      fetchAvailability(false);
    });

    // Saved court presets (quick bar & sheet manager)
    if (el.quickPresets) {
      el.quickPresets.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-quick-preset-id]");
        if (!btn) return;
        applyCourtPreset(btn.dataset.quickPresetId);
      });
    }

    if (el.openPresetFormBtn && el.presetForm && el.presetNameInput) {
      el.openPresetFormBtn.addEventListener("click", () => {
        if (!state.selectedCourtIds.size) return;
        const isHidden = el.presetForm.classList.contains("hidden");
        if (isHidden) {
          el.presetForm.classList.remove("hidden");
          setPresetMsg("");
          el.presetNameInput.focus();
        } else {
          closePresetForm();
        }
      });

      el.presetForm.addEventListener("submit", (e) => {
        e.preventDefault();
        saveCurrentAsPreset(el.presetNameInput.value);
      });
    }

    if (el.cancelPresetBtn) {
      el.cancelPresetBtn.addEventListener("click", closePresetForm);
    }

    if (el.presetList) {
      el.presetList.addEventListener("click", (e) => {
        const delBtn = e.target.closest("[data-delete-preset-id]");
        if (delBtn) {
          deleteCourtPreset(delBtn.dataset.deletePresetId);
          return;
        }
        const applyBtn = e.target.closest("[data-preset-id]");
        if (applyBtn) {
          applyCourtPreset(applyBtn.dataset.presetId);
        }
      });
    }

    // Court controls
    el.districtRow.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-district]");
      if (!btn) return;
      state.activeDistrict = btn.dataset.district;
      renderVenues();
    });

    el.courtSearch.addEventListener("input", () => {
      state.searchQuery = el.courtSearch.value;
      renderVenues();
    });

    el.venueList.addEventListener("click", (e) => {
      const courtBtn = e.target.closest("button[data-court-id]");
      if (courtBtn) {
        const cid = courtBtn.dataset.courtId;
        if (state.selectedCourtIds.has(cid)) state.selectedCourtIds.delete(cid);
        else state.selectedCourtIds.add(cid);
        saveSelectedCourts();
        renderVenues();
        renderHours();
        fetchAvailability(false);
        return;
      }
      const venueBtn = e.target.closest("button[data-venue-key]");
      if (venueBtn) {
        const vKey = venueBtn.dataset.venueKey;
        const venue = state.venues.find((v) => v.venueKey === vKey);
        if (!venue) return;
        const allSelected = venue.courts.every((c) =>
          state.selectedCourtIds.has(c.resveId)
        );
        for (const c of venue.courts) {
          if (allSelected) state.selectedCourtIds.delete(c.resveId);
          else state.selectedCourtIds.add(c.resveId);
        }
        saveSelectedCourts();
        renderVenues();
        renderHours();
        fetchAvailability(false);
      }
    });

    el.selectVisible.addEventListener("click", () => {
      for (const v of getFilteredVenues()) {
        for (const c of v.courts) state.selectedCourtIds.add(c.resveId);
      }
      saveSelectedCourts();
      renderVenues();
      renderHours();
      fetchAvailability(false);
    });

    el.clearCourts.addEventListener("click", () => {
      state.selectedCourtIds.clear();
      saveSelectedCourts();
      renderVenues();
      renderHours();
      fetchAvailability(false);
    });

    // Hour controls
    document.querySelectorAll("[data-hour-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = btn.dataset.hourPreset;
        const avail = getAvailableStartHours();
        if (preset === "all") {
          state.selectedHours.clear();
        } else if (preset === "morning") {
          state.selectedHours = new Set(avail.filter((h) => h <= 9));
        } else if (preset === "day") {
          state.selectedHours = new Set(avail.filter((h) => h >= 10 && h <= 17));
        } else if (preset === "evening") {
          state.selectedHours = new Set(avail.filter((h) => h >= 18));
        }
        renderHours();
        fetchAvailability(false);
      });
    });

    el.hourGrid.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-hour]");
      if (!btn) return;
      const h = Number(btn.dataset.hour);
      const avail = getAvailableStartHours();
      if (state.selectedHours.size === 0) {
        state.selectedHours = new Set(avail.filter((x) => x !== h));
      } else if (state.selectedHours.has(h)) {
        state.selectedHours.delete(h);
      } else {
        state.selectedHours.add(h);
      }
      if (state.selectedHours.size === avail.length) {
        state.selectedHours.clear();
      }
      renderHours();
      fetchAvailability(false);
    });
  }

  async function init() {
    bindEvents();
    try {
      const resp = await fetch("/api/courts");
      const data = await resp.json();
      state.courts = data.courts || [];
      state.venues = data.venues || [];
      state.districts = data.districts || [];
      state.todayKst = data.todayKst || getTodayFallback();

      state.selectedDates = new Set(buildTomorrowToSunday(state.todayKst));
      const validIds = new Set(state.courts.map((c) => c.resveId));
      const saved = (loadSavedCourts() || []).filter((id) => validIds.has(id));
      state.selectedCourtIds = new Set(saved);
      state.courtPresets = loadCourtPresets();

      renderCalendar();
      renderVenues();
      renderHours();
      await fetchAvailability(false);
    } catch (err) {
      el.error.textContent = "테니스장 목록을 불러오지 못했습니다.";
      el.error.classList.remove("hidden");
    }
  }

  init();

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }
})();
