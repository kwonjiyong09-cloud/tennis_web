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
    discovery: {
      isDiscovering: false,
      lastDiscoveryIso: "",
      lastDiscoveryError: "",
      pagesScanned: 0,
      checkSearchMonthNow: "false",
      totalCourts: 0,
    },
    checkSearchMonthNow: "false",

    // Filter state
    selectedDates: new Set(),
    activeWeekdays: new Set(),
    calendarMonthOffset: 0,
    selectedCourtIds: new Set(),
    courtPresets: [],
    selectedHours: new Set(), // empty means "all valid hours"
    activeDistrict: "전체",
    searchQuery: "",
    onlyAvailable: false,

    // View state
    viewMode: "matrix", // "matrix" | "list"
    listSort: "time", // "time" | "venue"
    loading: false,
    lastResponse: null,
    selectedSlotDetail: null,
    pollTimer: null,
  };

  // DOM refs
  const el = {
    discoveryPill: document.getElementById("discoveryPill"),
    discoveryText: document.getElementById("discoveryText"),
    btnRediscover: document.getElementById("btnRediscover"),

    selectedDateCount: document.getElementById("selectedDateCount"),
    btnPrevMonth: document.getElementById("btnPrevMonth"),
    calendarMonthTitle: document.getElementById("calendarMonthTitle"),
    btnNextMonth: document.getElementById("btnNextMonth"),
    calendarGrid: document.getElementById("calendarGrid"),
    extraDatePills: document.getElementById("extraDatePills"),

    selectedCourtCount: document.getElementById("selectedCourtCount"),
    btnOpenPresetForm: document.getElementById("btnOpenPresetForm"),
    presetSaveForm: document.getElementById("presetSaveForm"),
    presetNameInput: document.getElementById("presetNameInput"),
    btnCancelPresetForm: document.getElementById("btnCancelPresetForm"),
    presetFormMsg: document.getElementById("presetFormMsg"),
    presetChips: document.getElementById("presetChips"),
    districtTabs: document.getElementById("districtTabs"),
    courtSearchInput: document.getElementById("courtSearchInput"),
    btnSelectVisibleCourts: document.getElementById("btnSelectVisibleCourts"),
    btnClearCourts: document.getElementById("btnClearCourts"),
    venueList: document.getElementById("venueList"),

    selectedHourCount: document.getElementById("selectedHourCount"),
    hourHintText: document.getElementById("hourHintText"),
    hourGrid: document.getElementById("hourGrid"),

    chkOnlyAvailable: document.getElementById("chkOnlyAvailable"),
    pairEstimateText: document.getElementById("pairEstimateText"),
    btnSearch: document.getElementById("btnSearch"),
    btnForceRefresh: document.getElementById("btnForceRefresh"),

    kpiAvailable: document.getElementById("kpiAvailable"),
    kpiScope: document.getElementById("kpiScope"),
    kpiFetchedAt: document.getElementById("kpiFetchedAt"),
    btnViewMatrix: document.getElementById("btnViewMatrix"),
    btnViewList: document.getElementById("btnViewList"),
    listSortControls: document.getElementById("listSortControls"),
    btnSortTime: document.getElementById("btnSortTime"),
    btnSortVenue: document.getElementById("btnSortVenue"),
    btnCopyAvailable: document.getElementById("btnCopyAvailable"),
    btnCopyAvailableText: document.getElementById("btnCopyAvailableText"),

    discoveryErrorBanner: document.getElementById("discoveryErrorBanner"),
    queryErrorBanner: document.getElementById("queryErrorBanner"),
    loadingBar: document.getElementById("loadingBar"),
    loadingText: document.getElementById("loadingText"),
    slotDetailBar: document.getElementById("slotDetailBar"),
    resultsRoot: document.getElementById("resultsRoot"),
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function parseIsoDate(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d));
  }

  function formatIsoDate(dateObj) {
    const y = dateObj.getUTCFullYear();
    const m = String(dateObj.getUTCMonth() + 1).padStart(2, "0");
    const d = String(dateObj.getUTCDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function addDays(iso, delta) {
    const dt = parseIsoDate(iso);
    dt.setUTCDate(dt.getUTCDate() + delta);
    return formatIsoDate(dt);
  }

  function getWeekdayIndex(iso) {
    return parseIsoDate(iso).getUTCDay();
  }

  function formatKoreanDate(iso) {
    const dt = parseIsoDate(iso);
    const y = dt.getUTCFullYear();
    const m = dt.getUTCMonth() + 1;
    const d = dt.getUTCDate();
    const wd = WEEKDAYS_KO[dt.getUTCDay()];
    return `${y}년 ${m}월 ${d}일 (${wd})`;
  }

  function formatShortDate(iso) {
    const dt = parseIsoDate(iso);
    const m = dt.getUTCMonth() + 1;
    const d = dt.getUTCDate();
    const wd = WEEKDAYS_KO[dt.getUTCDay()];
    return `${m}/${d}(${wd})`;
  }

  function formatHourRange(h) {
    const s = String(h).padStart(2, "0");
    const e = String(Math.min(24, h + 2)).padStart(2, "0");
    return `${s}:00~${e}:00`;
  }

  function getTodayFallback() {
    const now = new Date(Date.now() + 9 * 3600 * 1000);
    return now.toISOString().slice(0, 10);
  }

  function saveSelectedCourts() {
    try {
      localStorage.setItem(
        STORAGE_COURTS_KEY,
        JSON.stringify(Array.from(state.selectedCourtIds))
      );
    } catch (_) {
      // Ignore storage errors.
    }
  }

  function loadSavedCourtIds() {
    try {
      const raw = localStorage.getItem(STORAGE_COURTS_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.map(String) : null;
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
    } catch (_) {
      // Ignore storage errors.
    }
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

  function setPresetFormMsg(msg) {
    if (!el.presetFormMsg) return;
    if (msg) {
      el.presetFormMsg.textContent = msg;
      el.presetFormMsg.classList.remove("hidden");
    } else {
      el.presetFormMsg.textContent = "";
      el.presetFormMsg.classList.add("hidden");
    }
  }

  function closePresetForm() {
    if (el.presetSaveForm) el.presetSaveForm.classList.add("hidden");
    if (el.presetNameInput) el.presetNameInput.value = "";
    setPresetFormMsg("");
  }

  function renderCourtPresets() {
    if (!el.presetChips) return;
    const hasSelection = state.selectedCourtIds.size > 0;
    if (el.btnOpenPresetForm) {
      el.btnOpenPresetForm.disabled = !hasSelection;
      el.btnOpenPresetForm.title = hasSelection
        ? "현재 선택한 코트 조합을 그룹으로 저장"
        : "먼저 코트를 1개 이상 선택하세요";
    }
    if (!hasSelection && el.presetSaveForm && !el.presetSaveForm.classList.contains("hidden")) {
      closePresetForm();
    }

    if (!state.courtPresets.length) {
      el.presetChips.innerHTML =
        '<p class="preset-empty-hint">자주 보는 코트를 선택 후 저장해 1클릭으로 전환하세요. (최대 5개)</p>';
      return;
    }

    el.presetChips.innerHTML = state.courtPresets
      .map((preset) => {
        const count = getValidPresetCourtIds(preset).length;
        const active = isPresetActive(preset);
        return `
          <span class="preset-chip-group ${active ? "active" : ""}">
            <button
              type="button"
              class="preset-chip-btn"
              data-preset-id="${escapeHtml(preset.id)}"
              aria-pressed="${active}"
            >
              <span>${escapeHtml(preset.name)}</span>
              <span class="preset-chip-count">${count}</span>
            </button>
            <button
              type="button"
              class="preset-chip-del"
              data-delete-preset-id="${escapeHtml(preset.id)}"
              title="프리셋 삭제"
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
    renderVenueList();
    const pairCount = state.selectedDates.size * state.selectedCourtIds.size;
    if (pairCount > 0 && pairCount <= 180) {
      runAvailabilityQuery(false);
    }
  }

  function deleteCourtPreset(presetId) {
    state.courtPresets = state.courtPresets.filter((p) => p.id !== presetId);
    saveCourtPresets();
    renderCourtPresets();
  }

  function saveCurrentAsPreset(rawName) {
    const name = String(rawName || "").trim().slice(0, 20);
    if (!name) {
      setPresetFormMsg("그룹 이름을 입력해 주세요.");
      if (el.presetNameInput) el.presetNameInput.focus();
      return;
    }
    const courtIds = Array.from(state.selectedCourtIds);
    if (!courtIds.length) {
      setPresetFormMsg("먼저 코트를 1개 이상 선택해 주세요.");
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
        setPresetFormMsg(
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
    renderCourtPresets();
  }

  function getCourtById(id) {
    return state.courts.find((c) => c.resveId === id) || null;
  }

  function getVisibleVenues() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.venues
      .filter(
        (v) =>
          state.activeDistrict === "전체" || v.district === state.activeDistrict
      )
      .map((v) => {
        if (!q) return v;
        const venueMatches =
          v.venueName.toLowerCase().includes(q) ||
          v.district.toLowerCase().includes(q);
        if (venueMatches) return v;
        const matchingCourts = v.courts.filter(
          (c) =>
            (c.displayName || "").toLowerCase().includes(q) ||
            c.courtName.toLowerCase().includes(q) ||
            c.resveId.includes(q)
        );
        if (!matchingCourts.length) return null;
        return { ...v, courts: matchingCourts };
      })
      .filter(Boolean);
  }

  function getValidHoursForSelectedCourts() {
    const selected = state.courts.filter((c) =>
      state.selectedCourtIds.has(c.resveId)
    );
    const pool = selected.length ? selected : state.courts;
    const hours = new Set();
    for (const court of pool) {
      for (const h of court.validStartHours || []) {
        hours.add(Number(h));
      }
    }
    const sorted = Array.from(hours).sort((a, b) => a - b);
    return sorted.length ? sorted : [6, 8, 10, 12, 14, 16, 18, 20];
  }

  // Rendering: Discovery status
  function renderDiscoveryStatus() {
    const d = state.discovery || {};
    el.discoveryPill.classList.remove("is-loading", "is-error");
    if (d.isDiscovering) {
      el.discoveryPill.classList.add("is-loading");
      el.discoveryText.textContent = "용인시 전체 코트 수집 중…";
    } else if (d.lastDiscoveryError) {
      el.discoveryPill.classList.add("is-error");
      el.discoveryText.textContent = `기본 코트 ${d.totalCourts || state.courts.length}개 (수집 오류)`;
    } else if (d.pagesScanned > 0) {
      el.discoveryText.textContent = `코트 ${d.totalCourts || state.courts.length}개 (${d.pagesScanned}페이지 수집)`;
    } else {
      el.discoveryText.textContent = `코트 ${state.courts.length}개 로드됨`;
    }

    if (d.lastDiscoveryError && !d.isDiscovering) {
      el.discoveryErrorBanner.classList.remove("hidden");
      el.discoveryErrorBanner.innerHTML = `
        <div class="alert-head">
          <span>용인시 코트 목록 자동 수집 중 오류가 발생했습니다 (기본 코트는 그대로 조회 가능)</span>
        </div>
        <div style="margin-top:4px;font-size:0.78rem;">${escapeHtml(d.lastDiscoveryError)}</div>
      `;
    } else {
      el.discoveryErrorBanner.classList.add("hidden");
    }
  }

  // Rendering: Full Month Calendar (shows whole current month e.g. Dec 1..31)
  function getDisplayedYearMonth() {
    const today = state.todayKst || getTodayFallback();
    const dt = parseIsoDate(today);
    const totalMonths =
      dt.getUTCFullYear() * 12 + dt.getUTCMonth() + state.calendarMonthOffset;
    return {
      year: Math.floor(totalMonths / 12),
      monthIndex: totalMonths % 12, // 0..11
    };
  }

  function getCalendarDates() {
    const { year, monthIndex } = getDisplayedYearMonth();
    const daysInMonth = new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
    const dates = [];
    for (let day = 1; day <= daysInMonth; day += 1) {
      dates.push(formatIsoDate(new Date(Date.UTC(year, monthIndex, day))));
    }
    return dates;
  }

  function renderCalendar() {
    const today = state.todayKst || getTodayFallback();
    const { year, monthIndex } = getDisplayedYearMonth();
    const dates = getCalendarDates();
    const dateSet = new Set(dates);
    const firstWd = getWeekdayIndex(dates[0]);

    if (el.calendarMonthTitle) {
      el.calendarMonthTitle.textContent = `${year}년 ${monthIndex + 1}월`;
    }
    if (el.btnPrevMonth) {
      el.btnPrevMonth.disabled = state.calendarMonthOffset <= 0;
    }
    if (el.btnNextMonth) {
      el.btnNextMonth.disabled = state.calendarMonthOffset >= 2;
    }

    const parts = [];
    for (let i = 0; i < firstWd; i += 1) {
      parts.push(`<div class="cal-day is-blank" aria-hidden="true"></div>`);
    }

    for (const iso of dates) {
      const dt = parseIsoDate(iso);
      const dayNum = dt.getUTCDate();
      const wd = dt.getUTCDay();
      const isPast = iso < today;
      const isSelected = state.selectedDates.has(iso);
      const isToday = iso === today;
      const cls = [
        "cal-day",
        wd === 0 ? "is-sun" : "",
        wd === 6 ? "is-sat" : "",
        isPast ? "is-past" : "",
        isToday ? "is-today" : "",
        isSelected ? "is-selected" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const subLabel = isToday ? "오늘" : "";
      parts.push(`
        <button type="button" class="${cls}" data-date="${iso}" aria-pressed="${isSelected}" ${isPast ? "disabled" : ""}>
          <span class="day-num">${dayNum}</span>
          ${subLabel ? `<span class="day-month">${subLabel}</span>` : ""}
        </button>
      `);
    }
    el.calendarGrid.innerHTML = parts.join("");

    // Render any selected dates outside the currently displayed month
    const extraDates = Array.from(state.selectedDates)
      .filter((d) => !dateSet.has(d))
      .sort();
    el.extraDatePills.innerHTML = extraDates
      .map(
        (d) => `
        <span class="date-pill">
          <span>${escapeHtml(formatShortDate(d))} (${escapeHtml(d)})</span>
          <button type="button" data-remove-date="${escapeHtml(d)}" aria-label="${escapeHtml(d)} 제거">
            <span class="material-symbols-outlined">close</span>
          </button>
        </span>
      `
      )
      .join("");

    el.selectedDateCount.textContent = `${state.selectedDates.size}일`;
    renderPairEstimate();
  }

  // Rendering: Districts & Venues
  function renderDistrictTabs() {
    const counts = new Map();
    for (const c of state.courts) {
      counts.set(c.district, (counts.get(c.district) || 0) + 1);
    }
    const tabs = ["전체", ...state.districts];
    el.districtTabs.innerHTML = tabs
      .map((dist) => {
        const cnt = dist === "전체" ? state.courts.length : counts.get(dist) || 0;
        return `
        <button
          type="button"
          class="district-tab ${state.activeDistrict === dist ? "active" : ""}"
          data-district="${escapeHtml(dist)}"
          role="tab"
          aria-selected="${state.activeDistrict === dist}"
        >${escapeHtml(dist)} (${cnt})</button>
      `;
      })
      .join("");
  }

  function renderVenueList() {
    const visible = getVisibleVenues();
    el.selectedCourtCount.textContent = `${state.selectedCourtIds.size}개`;

    if (!visible.length) {
      el.venueList.innerHTML = `
        <div class="helper-text" style="text-align:center;padding:16px 6px;">
          검색 조건에 맞는 테니스장이 없습니다.
        </div>
      `;
      renderHours();
      renderPairEstimate();
      return;
    }

    el.venueList.innerHTML = visible
      .map((venue) => {
        const total = venue.courts.length;
        const selectedCount = venue.courts.filter((c) =>
          state.selectedCourtIds.has(c.resveId)
        ).length;
        const allSelected = selectedCount === total && total > 0;
        const someSelected = selectedCount > 0 && selectedCount < total;

        const chipsHtml = venue.courts
          .map((c) => {
            const isSel = state.selectedCourtIds.has(c.resveId);
            return `
              <button
                type="button"
                class="court-chip ${isSel ? "selected" : ""}"
                data-court-id="${escapeHtml(c.resveId)}"
                aria-pressed="${isSel}"
                title="${escapeHtml(c.displayName || c.courtName)} · resveId=${escapeHtml(c.resveId)} · ${escapeHtml(c.scheduleLabel)}"
              >
                <span>${escapeHtml(c.courtName)}</span>
              </button>
            `;
          })
          .join("");

        return `
          <div class="venue-group ${selectedCount > 0 ? "has-selected" : ""}">
            <div class="venue-head">
              <label class="venue-check-label">
                <input
                  type="checkbox"
                  data-venue-key="${escapeHtml(venue.venueKey)}"
                  ${allSelected ? "checked" : ""}
                  data-indeterminate="${someSelected ? "true" : "false"}"
                />
                <span>
                  <span class="venue-name">${escapeHtml(venue.venueName)}</span>
                  <span class="venue-meta">
                    <span>${escapeHtml(venue.district)}</span>
                    <span>·</span>
                    <span>${escapeHtml(venue.surfaceLabel)}</span>
                    <span>·</span>
                    <span>${escapeHtml(venue.scheduleLabel)}</span>
                  </span>
                </span>
              </label>
              <span class="venue-count">${selectedCount}/${total}</span>
            </div>
            <div class="court-chips">${chipsHtml}</div>
          </div>
        `;
      })
      .join("");

    // Apply indeterminate property cleanly
    el.venueList
      .querySelectorAll('input[data-indeterminate="true"]')
      .forEach((chk) => {
        chk.indeterminate = true;
      });

    renderCourtPresets();
    renderHours();
    renderPairEstimate();
  }

  // Rendering: Valid Start Hours
  function renderHours() {
    const validHours = getValidHoursForSelectedCourts();
    // Prune any selected hours no longer valid
    for (const h of Array.from(state.selectedHours)) {
      if (!validHours.includes(h)) {
        state.selectedHours.delete(h);
      }
    }

    const allEven = validHours.every((h) => h % 2 === 0);
    const allOdd = validHours.every((h) => h % 2 === 1);
    if (allEven) {
      el.hourHintText.textContent =
        "선택한 코트는 짝수시(2시간 단위)만 운영하여 홀수 시간은 자동 제외했습니다.";
    } else if (allOdd) {
      el.hourHintText.textContent =
        "선택한 코트는 홀수시(2시간 단위)만 운영하여 짝수 시간은 자동 제외했습니다.";
    } else {
      el.hourHintText.textContent =
        "짝수시·홀수시 코트가 함께 선택되었습니다. 원하는 시작 시간을 고르세요.";
    }

    el.selectedHourCount.textContent =
      state.selectedHours.size === 0
        ? "전체"
        : `${state.selectedHours.size}개 선택`;

    el.hourGrid.innerHTML = validHours
      .map((h) => {
        const isSel = state.selectedHours.has(h);
        return `
          <button
            type="button"
            class="hour-btn ${isSel ? "selected" : ""}"
            data-hour="${h}"
            aria-pressed="${isSel}"
          >${formatHourRange(h)}</button>
        `;
      })
      .join("");
  }

  function renderPairEstimate() {
    const dCount = state.selectedDates.size;
    const cCount = state.selectedCourtIds.size;
    const pairs = dCount * cCount;
    el.pairEstimateText.textContent = `조회 조합: ${dCount}일 × ${cCount}코트 = 총 ${pairs}건 (최대 180건)`;
    el.btnSearch.disabled = state.loading || pairs === 0 || pairs > 180;
    el.btnForceRefresh.disabled = state.loading || pairs === 0 || pairs > 180;
  }

  // Rendering: Results
  function renderSlotDetailBar() {
    const detail = state.selectedSlotDetail;
    if (!detail) {
      el.slotDetailBar.classList.add("hidden");
      el.slotDetailBar.innerHTML = "";
      return;
    }

    el.slotDetailBar.classList.remove("hidden");
    const items = detail.slots || [];
    if (items.length === 1) {
      const s = items[0];
      el.slotDetailBar.innerHTML = `
        <div class="slot-detail-info">
          <div class="slot-detail-title">
            ${escapeHtml(formatKoreanDate(s.date))} · ${escapeHtml(s.timeRange)} · ${escapeHtml(s.displayName || `${s.venueName} ${s.courtName}`)}
          </div>
          <div class="slot-detail-sub">
            ${escapeHtml(s.district)} · ${escapeHtml(s.surfaceLabel)} · resveId=${escapeHtml(s.resveId)}${s.note ? " · " + escapeHtml(s.note) : ""}
          </div>
        </div>
        <div class="slot-detail-actions">
          <a class="btn btn-primary compact" href="${escapeHtml(s.bookingUrl)}" target="_blank" rel="noopener noreferrer">
            <span class="material-symbols-outlined">open_in_new</span>
            <span>용인시 예약 페이지 열기</span>
          </a>
          <a class="btn btn-outline compact" href="${escapeHtml(s.naverMapUrl)}" target="_blank" rel="noopener noreferrer">
            <span class="material-symbols-outlined">location_on</span>
            <span>네이버 지도</span>
          </a>
          <button type="button" id="btnCloseDetail" class="btn btn-outline compact">닫기</button>
        </div>
      `;
    } else {
      const first = items[0];
      const buttons = items
        .map(
          (s) => `
          <a class="btn btn-primary compact" href="${escapeHtml(s.bookingUrl)}" target="_blank" rel="noopener noreferrer">
            <span class="material-symbols-outlined">open_in_new</span>
            <span>${escapeHtml(s.courtName)} 예약</span>
          </a>
        `
        )
        .join("");
      el.slotDetailBar.innerHTML = `
        <div class="slot-detail-info">
          <div class="slot-detail-title">
            ${escapeHtml(formatKoreanDate(first.date))} · ${escapeHtml(first.timeRange)} · ${escapeHtml(first.venueName)} (${items.length}개 코트 가능)
          </div>
          <div class="slot-detail-sub">${escapeHtml(first.district)} · 아래에서 원하는 코트 예약 페이지로 바로 이동하세요.</div>
        </div>
        <div class="slot-detail-actions">
          ${buttons}
          <button type="button" id="btnCloseDetail" class="btn btn-outline compact">닫기</button>
        </div>
      `;
    }

    const closeBtn = document.getElementById("btnCloseDetail");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        state.selectedSlotDetail = null;
        renderSlotDetailBar();
      });
    }
  }

  function buildKakaoAvailableText(res) {
    const openSlots = (res?.slots || []).filter((s) => s.status === "AVAILABLE");
    if (!openSlots.length) return "";

    const byDate = new Map();
    for (const s of openSlots) {
      if (!byDate.has(s.date)) byDate.set(s.date, new Map());
      const courtMap = byDate.get(s.date);
      const key = `${s.venueName}|${s.courtName}|${s.resveId}`;
      if (!courtMap.has(key)) {
        courtMap.set(key, {
          label: s.displayName || `${s.venueName} ${s.courtName}`,
          times: [],
          bookingUrl: s.bookingUrl || "",
        });
      }
      const range = (s.timeRange || "").replace(/\s*~\s*/, "~");
      courtMap.get(key).times.push(range);
    }

    const lines = [`🎾 용인 테니스장 빈자리 (총 ${openSlots.length}건)`];
    for (const [dateIso, courtMap] of byDate.entries()) {
      const dt = parseIsoDate(dateIso);
      const m = dt.getUTCMonth() + 1;
      const d = dt.getUTCDate();
      const wd = WEEKDAYS_KO[dt.getUTCDay()];
      lines.push("", `📅 ${m}/${d}(${wd})`);
      for (const info of courtMap.values()) {
        lines.push(`• ${info.label}: ${info.times.join(", ")}`);
        if (info.bookingUrl) {
          lines.push(`  ${info.bookingUrl}`);
        }
      }
    }
    lines.push("", `👉 전체 조회: ${window.location.origin}/`);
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

  async function handleCopyAvailableSlots() {
    const text = buildKakaoAvailableText(state.lastResponse);
    if (!text) return;
    const ok = await copyTextToClipboard(text);
    if (!el.btnCopyAvailable || !el.btnCopyAvailableText) return;
    if (copyResetTimer) clearTimeout(copyResetTimer);
    el.btnCopyAvailable.classList.toggle("copied", ok);
    el.btnCopyAvailableText.textContent = ok ? "복사됨 ✓" : "복사 실패";
    copyResetTimer = setTimeout(() => {
      el.btnCopyAvailable.classList.remove("copied");
      el.btnCopyAvailableText.textContent = "빈자리 복사";
      copyResetTimer = null;
    }, 2000);
  }

  function renderResults() {
    const res = state.lastResponse;
    renderSlotDetailBar();

    // Update view toggle classes
    el.btnViewMatrix.classList.toggle("active", state.viewMode === "matrix");
    el.btnViewMatrix.setAttribute("aria-selected", String(state.viewMode === "matrix"));
    el.btnViewList.classList.toggle("active", state.viewMode === "list");
    el.btnViewList.setAttribute("aria-selected", String(state.viewMode === "list"));
    el.listSortControls.classList.toggle("hidden", state.viewMode !== "list");
    el.btnSortTime.classList.toggle("active", state.listSort === "time");
    el.btnSortVenue.classList.toggle("active", state.listSort === "venue");

    if (!res) {
      el.kpiAvailable.textContent = "-";
      el.kpiScope.textContent = `${state.selectedDates.size}일 · ${state.selectedCourtIds.size}코트`;
      el.kpiFetchedAt.textContent = "-";
      if (el.btnCopyAvailable) el.btnCopyAvailable.disabled = true;
      el.queryErrorBanner.classList.add("hidden");
      el.resultsRoot.innerHTML = `
        <div class="empty-state">
          <span class="material-symbols-outlined">sports_tennis</span>
          <h3>왼쪽에서 날짜와 테니스장을 선택한 뒤 조회하세요</h3>
          <p>여러 날짜·테니스장·시간대를 한 번에 실시간으로 비교할 수 있습니다.</p>
        </div>
      `;
      return;
    }

    el.kpiAvailable.textContent = `${res.availableSlotCount}개`;
    if (el.btnCopyAvailable) {
      el.btnCopyAvailable.disabled = !(res.availableSlotCount > 0);
    }
    el.kpiScope.textContent = `${(res.queriedDates || []).length}일 · ${state.selectedCourtIds.size}코트`;
    const fetchedTime = res.fetchedAtIso ? res.fetchedAtIso.slice(11, 19) : "-";
    el.kpiFetchedAt.textContent = fetchedTime;

    // Render per-court fetch errors if any
    const errs = res.errors || [];
    if (errs.length > 0) {
      el.queryErrorBanner.classList.remove("hidden");
      const preview = errs.slice(0, 5);
      el.queryErrorBanner.innerHTML = `
        <div class="alert-head">
          <span>일부 코트 조회 실패 (${errs.length}건)</span>
          <button type="button" id="btnRetryErrors" class="btn btn-outline compact">다시 시도</button>
        </div>
        <ul class="alert-list">
          ${preview
            .map(
              (e) =>
                `<li>${escapeHtml(e.date)} · ${escapeHtml(e.courtLabel)} (ID ${escapeHtml(e.resveId)}): ${escapeHtml(e.error)}</li>`
            )
            .join("")}
          ${errs.length > 5 ? `<li>외 ${errs.length - 5}건…</li>` : ""}
        </ul>
      `;
      const retryBtn = document.getElementById("btnRetryErrors");
      if (retryBtn) {
        retryBtn.addEventListener("click", () => runAvailabilityQuery(true));
      }
    } else {
      el.queryErrorBanner.classList.add("hidden");
    }

    if (state.viewMode === "matrix") {
      renderMatrixView(res);
    } else {
      renderListView(res);
    }
  }

  function renderMatrixView(res) {
    const slots = res.slots || [];
    const dates = res.queriedDates || [];
    if (!dates.length) {
      el.resultsRoot.innerHTML = `
        <div class="empty-state">
          <span class="material-symbols-outlined">calendar_month</span>
          <h3>선택된 날짜가 없습니다</h3>
          <p>왼쪽 달력에서 날짜를 1개 이상 선택해 주세요.</p>
        </div>
      `;
      return;
    }

    const hours = (res.queriedHours && res.queriedHours.length)
      ? res.queriedHours
      : getValidHoursForSelectedCourts();

    const selectedCourts = state.courts.filter((c) =>
      state.selectedCourtIds.has(c.resveId)
    );

    // Index slots by date -> resveId -> startHour
    const slotMap = new Map();
    const openByDate = new Map();
    for (const d of dates) {
      openByDate.set(d, 0);
    }
    for (const s of slots) {
      if (!slotMap.has(s.date)) slotMap.set(s.date, new Map());
      const byCourt = slotMap.get(s.date);
      if (!byCourt.has(s.resveId)) byCourt.set(s.resveId, new Map());
      byCourt.get(s.resveId).set(s.startHour, s);
      if (s.status === "AVAILABLE") {
        openByDate.set(s.date, (openByDate.get(s.date) || 0) + 1);
      }
    }

    const cardsHtml = dates
      .map((dateIso) => {
        const wd = getWeekdayIndex(dateIso);
        const wdClass = wd === 0 ? "is-sun" : wd === 6 ? "is-sat" : "";
        const openCount = openByDate.get(dateIso) || 0;
        const byCourt = slotMap.get(dateIso) || new Map();

        let bodyRowsHtml = "";
        const rows = selectedCourts.filter((c) => {
          if (!state.onlyAvailable) return true;
          const cMap = byCourt.get(c.resveId);
          if (!cMap) return false;
          for (const s of cMap.values()) {
            if (s.status === "AVAILABLE") return true;
          }
          return false;
        });

        if (!rows.length) {
          bodyRowsHtml = `
            <tr>
              <td colspan="${hours.length + 1}" style="padding:22px;color:var(--text-muted);">
                이 날짜에 조건에 맞는 빈자리가 없습니다.
              </td>
            </tr>
          `;
        } else {
          bodyRowsHtml = rows
            .map((court) => {
              const cMap = byCourt.get(court.resveId) || new Map();
              const cells = hours
                .map((h) => {
                  const slot = cMap.get(h);
                  if (!slot) {
                    return `<td><span class="cell-na" title="운영하지 않거나 조회되지 않은 시간">—</span></td>`;
                  }
                  if (slot.status === "AVAILABLE") {
                    return `
                      <td>
                        <a
                          class="cell-btn available"
                          href="${escapeHtml(slot.bookingUrl)}"
                          target="_blank"
                          rel="noopener noreferrer"
                          title="${escapeHtml(slot.displayName || `${slot.venueName} ${slot.courtName}`)} ${escapeHtml(slot.timeRange)} 예약 가능 · 클릭 시 예약사이트로 이동"
                        >가능</a>
                      </td>
                    `;
                  }
                  return `<td><span class="cell-btn booked">마감</span></td>`;
                })
                .join("");

              return `
                <tr>
                  <td class="sticky-col">
                    <div class="row-title">
                      <span>${escapeHtml(court.displayName || `${court.venueName} · ${court.courtName}`)}</span>
                      <a class="row-link" href="${escapeHtml(court.bookingUrl)}" target="_blank" rel="noopener noreferrer" title="용인시 예약 페이지 열기">
                        <span class="material-symbols-outlined">open_in_new</span>
                      </a>
                    </div>
                    <div class="row-sub">
                      <span>${escapeHtml(court.district)}</span>
                      <span>·</span>
                      <span>${escapeHtml(court.scheduleLabel)}</span>
                    </div>
                  </td>
                  ${cells}
                </tr>
              `;
            })
            .join("");
        }

        const headerCols = hours
          .map((h) => `<th>${formatHourRange(h)}</th>`)
          .join("");

        return `
          <article class="date-card">
            <div class="date-card-header">
              <div class="date-card-title ${wdClass}">
                <span class="material-symbols-outlined">calendar_month</span>
                <span>${escapeHtml(formatKoreanDate(dateIso))}</span>
              </div>
              <span class="${openCount > 0 ? "badge-open" : "badge-zero"}">
                ${openCount > 0 ? `빈자리 ${openCount}개` : "빈자리 없음"}
              </span>
            </div>
            <div class="matrix-scroll">
              <table class="matrix-table">
                <thead>
                  <tr>
                    <th class="sticky-col">테니스장 · 코트</th>
                    ${headerCols}
                  </tr>
                </thead>
                <tbody>${bodyRowsHtml}</tbody>
              </table>
            </div>
          </article>
        `;
      })
      .join("");

    el.resultsRoot.innerHTML = cardsHtml;

    // Bind cell click handlers
    el.resultsRoot.querySelectorAll("[data-slot-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [d, rid, hStr] = btn.getAttribute("data-slot-key").split("|");
        const h = Number(hStr);
        const found = slots.find(
          (s) => s.date === d && s.resveId === rid && s.startHour === h
        );
        if (found) {
          state.selectedSlotDetail = { slots: [found] };
          renderSlotDetailBar();
          el.slotDetailBar.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    });
  }

  function renderListView(res) {
    const openSlots = (res.slots || []).filter((s) => s.status === "AVAILABLE");
    if (!openSlots.length) {
      el.resultsRoot.innerHTML = `
        <div class="empty-state">
          <span class="material-symbols-outlined">info</span>
          <h3>현재 조건에 예약 가능한 빈자리가 없습니다</h3>
          <p>다른 날짜·테니스장을 추가로 선택하거나 시간대 필터를 넓혀 보세요.</p>
        </div>
      `;
      return;
    }

    const sorted = [...openSlots].sort((a, b) => {
      if (state.listSort === "venue") {
        return (
          a.venueName.localeCompare(b.venueName, "ko") ||
          a.courtName.localeCompare(b.courtName, "ko") ||
          a.date.localeCompare(b.date) ||
          a.startHour - b.startHour
        );
      }
      return (
        a.date.localeCompare(b.date) ||
        a.startHour - b.startHour ||
        a.venueName.localeCompare(b.venueName, "ko") ||
        a.courtName.localeCompare(b.courtName, "ko")
      );
    });

    el.resultsRoot.innerHTML = `
      <div class="slot-list">
        ${sorted
          .map(
            (s) => `
          <article class="slot-card">
            <div class="slot-card-top">
              <span class="slot-date-tag">${escapeHtml(formatKoreanDate(s.date))}</span>
              <span class="slot-time-tag">${escapeHtml(s.timeRange)}</span>
            </div>
            <div class="slot-venue">${escapeHtml(s.displayName || `${s.venueName} · ${s.courtName}`)}</div>
            <div class="slot-meta">
              <span class="meta-pill">${escapeHtml(s.district)}</span>
              <span class="meta-pill">${escapeHtml(s.surfaceLabel)}</span>
              <span class="meta-pill mono">ID ${escapeHtml(s.resveId)}</span>
              ${s.note ? `<span class="meta-pill night">${escapeHtml(s.note)}</span>` : ""}
            </div>
            <div class="slot-card-actions">
              <a class="btn btn-primary compact" href="${escapeHtml(s.bookingUrl)}" target="_blank" rel="noopener noreferrer">
                <span class="material-symbols-outlined">open_in_new</span>
                <span>예약하기</span>
              </a>
              <a class="btn btn-outline compact" href="${escapeHtml(s.naverMapUrl)}" target="_blank" rel="noopener noreferrer">
                <span class="material-symbols-outlined">location_on</span>
                <span>지도</span>
              </a>
            </div>
          </article>
        `
          )
          .join("")}
      </div>
    `;
  }

  function getTomorrowToSundayDates(todayIso) {
    const out = [];
    for (let offset = 1; offset <= 7; offset += 1) {
      const iso = addDays(todayIso, offset);
      out.push(iso);
      if (getWeekdayIndex(iso) === 0) {
        break;
      }
    }
    return out;
  }

  // API Calls
  function applyCourtsPayload(data, { initializeDefaults = false } = {}) {
    state.courts = data.courts || [];
    state.venues = data.venues || [];
    state.districts = data.districts || [];
    state.discovery = data.discovery || state.discovery;
    if (data.todayKst) {
      state.todayKst = data.todayKst;
    }
    if (state.discovery.checkSearchMonthNow) {
      state.checkSearchMonthNow = state.discovery.checkSearchMonthNow;
    }

    if (initializeDefaults) {
      const today = state.todayKst || getTodayFallback();
      // Default: tomorrow through upcoming Sunday (excluding today by default,
      // while today remains clickable in the calendar).
      state.selectedDates = new Set(getTomorrowToSundayDates(today));

      const saved = loadSavedCourtIds();
      const validIds = new Set(state.courts.map((c) => c.resveId));
      const restored = (saved || []).filter((id) => validIds.has(id));
      state.selectedCourtIds = new Set(restored);
      state.courtPresets = loadCourtPresets();
    } else {
      // Drop any deleted IDs
      const validIds = new Set(state.courts.map((c) => c.resveId));
      for (const id of Array.from(state.selectedCourtIds)) {
        if (!validIds.has(id)) {
          state.selectedCourtIds.delete(id);
        }
      }
    }

    renderDiscoveryStatus();
    renderCalendar();
    renderDistrictTabs();
    renderVenueList();

    // Poll while background startup discovery is still running
    if (state.discovery.isDiscovering) {
      if (!state.pollTimer) {
        state.pollTimer = setTimeout(async () => {
          state.pollTimer = null;
          await loadCourts(false);
        }, 1200);
      }
    }
  }

  async function loadCourts(initializeDefaults = false) {
    try {
      const resp = await fetch("/api/courts");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      applyCourtsPayload(data, { initializeDefaults });
      if (initializeDefaults && state.selectedDates.size && state.selectedCourtIds.size) {
        await runAvailabilityQuery(false);
      } else if (initializeDefaults) {
        renderResults();
      }
    } catch (err) {
      el.discoveryErrorBanner.classList.remove("hidden");
      el.discoveryErrorBanner.textContent = `코트 목록을 불러오지 못했습니다: ${err.message}`;
    }
  }

  async function triggerRediscovery(checkMonthNow) {
    state.checkSearchMonthNow = checkMonthNow;
    state.discovery.isDiscovering = true;
    renderDiscoveryStatus();
    el.btnRediscover.disabled = true;
    try {
      const resp = await fetch("/api/courts/discover", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          maxPages: 16,
          checkSearchMonthNow: checkMonthNow,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      applyCourtsPayload(data, { initializeDefaults: false });
    } catch (err) {
      state.discovery.isDiscovering = false;
      state.discovery.lastDiscoveryError = err.message;
      renderDiscoveryStatus();
    } finally {
      el.btnRediscover.disabled = false;
    }
  }

  async function runAvailabilityQuery(forceRefresh = false) {
    const dates = Array.from(state.selectedDates).sort();
    const resveIds = Array.from(state.selectedCourtIds);
    if (!dates.length || !resveIds.length) {
      renderResults();
      return;
    }

    state.loading = true;
    state.selectedSlotDetail = null;
    renderPairEstimate();
    renderSlotDetailBar();
    el.loadingBar.classList.remove("hidden");
    el.loadingText.textContent = `용인시 공공체육시설 서버에서 ${dates.length}일 × ${resveIds.length}코트 (${dates.length * resveIds.length}건) 실시간 잔여 시간을 조회하고 있습니다…`;

    try {
      const resp = await fetch("/api/availability", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates,
          resveIds,
          startHours: Array.from(state.selectedHours),
          onlyAvailable: false,
          forceRefresh,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      state.lastResponse = data;
      // Update any newly learned court schedules from live API
      if (Array.isArray(data.courts) && data.courts.length) {
        const byId = new Map(data.courts.map((c) => [c.resveId, c]));
        state.courts = state.courts.map((c) => byId.get(c.resveId) || c);
        renderHours();
      }
      renderResults();
    } catch (err) {
      el.queryErrorBanner.classList.remove("hidden");
      el.queryErrorBanner.textContent = `조회 오류: ${err.message}`;
    } finally {
      state.loading = false;
      el.loadingBar.classList.add("hidden");
      renderPairEstimate();
    }
  }

  function renderWeekdayPills() {
    document.querySelectorAll("[data-weekday]").forEach((btn) => {
      const wd = Number(btn.getAttribute("data-weekday"));
      const isActive = state.activeWeekdays.has(wd);
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
    });
  }

  function applyWeekdaySelection() {
    const today = state.todayKst || getTodayFallback();
    if (state.activeWeekdays.size === 0) {
      state.selectedDates.clear();
    } else {
      const dates = getCalendarDates().filter(
        (d) => d > today && state.activeWeekdays.has(getWeekdayIndex(d))
      );
      state.selectedDates = new Set(dates);
    }
    renderWeekdayPills();
    renderCalendar();
  }

  // Event Bindings
  function applyDatePreset(preset) {
    const today = state.todayKst || getTodayFallback();
    state.activeWeekdays.clear();
    if (preset === "clear") {
      state.selectedDates.clear();
    } else if (preset === "tomorrowToSunday") {
      state.selectedDates = new Set(getTomorrowToSundayDates(today));
    } else if (preset === "weekendsOnly") {
      state.activeWeekdays = new Set([6, 0]);
      applyWeekdaySelection();
      return;
    } else if (preset === "todayTomorrow") {
      state.selectedDates = new Set([today, addDays(today, 1)]);
    } else if (preset === "weekend") {
      // Select this week's Sat & Sun up to this Sunday, excluding today.
      const todayWd = getWeekdayIndex(today);
      const thisWeekend =
        todayWd === 0
          ? []
          : todayWd === 6
            ? [addDays(today, 1)]
            : [addDays(today, 6 - todayWd), addDays(today, 7 - todayWd)];
      state.selectedDates = new Set(thisWeekend);
    } else if (preset === "weekdays5") {
      const wds = [];
      for (let i = 1; i <= 14; i += 1) {
        const d = addDays(today, i);
        const wd = getWeekdayIndex(d);
        if (wd >= 1 && wd <= 5) {
          wds.push(d);
          if (wds.length >= 5) break;
        }
      }
      state.selectedDates = new Set(wds);
    } else if (preset === "next7") {
      const next7 = [];
      for (let i = 1; i <= 7; i += 1) {
        next7.push(addDays(today, i));
      }
      state.selectedDates = new Set(next7);
    }
    renderWeekdayPills();
    renderCalendar();
  }

  function applyHourPreset(preset) {
    const valid = getValidHoursForSelectedCourts();
    if (preset === "all") {
      state.selectedHours.clear();
    } else if (preset === "morning") {
      state.selectedHours = new Set(valid.filter((h) => h >= 6 && h <= 9));
    } else if (preset === "day") {
      state.selectedHours = new Set(valid.filter((h) => h >= 10 && h <= 15));
    } else if (preset === "evening") {
      state.selectedHours = new Set(valid.filter((h) => h >= 16 && h <= 21));
    }
    renderHours();
  }

  function bindEvents() {
    el.btnRediscover.addEventListener("click", () =>
      triggerRediscovery(state.checkSearchMonthNow)
    );

    // Date presets, weekday-only pills & calendar clicks
    document.querySelectorAll("[data-date-preset]").forEach((btn) => {
      btn.addEventListener("click", () =>
        applyDatePreset(btn.getAttribute("data-date-preset"))
      );
    });

    document.querySelectorAll("[data-weekday]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wd = Number(btn.getAttribute("data-weekday"));
        if (state.activeWeekdays.has(wd)) {
          state.activeWeekdays.delete(wd);
        } else {
          state.activeWeekdays.add(wd);
        }
        applyWeekdaySelection();
      });
    });

    if (el.btnPrevMonth) {
      el.btnPrevMonth.addEventListener("click", () => {
        state.calendarMonthOffset = Math.max(0, state.calendarMonthOffset - 1);
        if (state.activeWeekdays.size > 0) applyWeekdaySelection();
        else renderCalendar();
      });
    }

    if (el.btnNextMonth) {
      el.btnNextMonth.addEventListener("click", () => {
        state.calendarMonthOffset = Math.min(2, state.calendarMonthOffset + 1);
        if (state.activeWeekdays.size > 0) applyWeekdaySelection();
        else renderCalendar();
      });
    }

    el.calendarGrid.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-date]");
      if (!btn || btn.disabled) return;
      state.activeWeekdays.clear();
      renderWeekdayPills();
      const d = btn.getAttribute("data-date");
      if (state.selectedDates.has(d)) {
        state.selectedDates.delete(d);
      } else {
        state.selectedDates.add(d);
      }
      renderCalendar();
    });

    el.extraDatePills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-remove-date]");
      if (!btn) return;
      state.selectedDates.delete(btn.getAttribute("data-remove-date"));
      renderCalendar();
    });

    // Saved court presets
    if (el.btnOpenPresetForm && el.presetSaveForm && el.presetNameInput) {
      el.btnOpenPresetForm.addEventListener("click", () => {
        if (!state.selectedCourtIds.size) return;
        const isHidden = el.presetSaveForm.classList.contains("hidden");
        if (isHidden) {
          el.presetSaveForm.classList.remove("hidden");
          setPresetFormMsg("");
          el.presetNameInput.focus();
        } else {
          closePresetForm();
        }
      });

      el.presetSaveForm.addEventListener("submit", (e) => {
        e.preventDefault();
        saveCurrentAsPreset(el.presetNameInput.value);
      });
    }

    if (el.btnCancelPresetForm) {
      el.btnCancelPresetForm.addEventListener("click", closePresetForm);
    }

    if (el.presetChips) {
      el.presetChips.addEventListener("click", (e) => {
        const delBtn = e.target.closest("[data-delete-preset-id]");
        if (delBtn) {
          deleteCourtPreset(delBtn.getAttribute("data-delete-preset-id"));
          return;
        }
        const applyBtn = e.target.closest("[data-preset-id]");
        if (applyBtn) {
          applyCourtPreset(applyBtn.getAttribute("data-preset-id"));
        }
      });
    }

    // District tabs & search
    el.districtTabs.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-district]");
      if (!btn) return;
      state.activeDistrict = btn.getAttribute("data-district");
      renderDistrictTabs();
      renderVenueList();
    });

    el.courtSearchInput.addEventListener("input", () => {
      state.searchQuery = el.courtSearchInput.value;
      renderVenueList();
    });

    el.btnSelectVisibleCourts.addEventListener("click", () => {
      for (const v of getVisibleVenues()) {
        for (const c of v.courts) {
          state.selectedCourtIds.add(c.resveId);
        }
      }
      saveSelectedCourts();
      renderVenueList();
    });

    el.btnClearCourts.addEventListener("click", () => {
      state.selectedCourtIds.clear();
      saveSelectedCourts();
      renderVenueList();
    });

    // Venue checkboxes & court chips
    el.venueList.addEventListener("change", (e) => {
      const chk = e.target.closest("[data-venue-key]");
      if (!chk) return;
      const key = chk.getAttribute("data-venue-key");
      const venue = getVisibleVenues().find((v) => v.venueKey === key);
      if (!venue) return;
      for (const c of venue.courts) {
        if (chk.checked) {
          state.selectedCourtIds.add(c.resveId);
        } else {
          state.selectedCourtIds.delete(c.resveId);
        }
      }
      saveSelectedCourts();
      renderVenueList();
    });

    el.venueList.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-court-id]");
      if (!chip) return;
      const rid = chip.getAttribute("data-court-id");
      if (state.selectedCourtIds.has(rid)) {
        state.selectedCourtIds.delete(rid);
      } else {
        state.selectedCourtIds.add(rid);
      }
      saveSelectedCourts();
      renderVenueList();
    });

    // Hour presets & grid
    document.querySelectorAll("[data-hour-preset]").forEach((btn) => {
      btn.addEventListener("click", () =>
        applyHourPreset(btn.getAttribute("data-hour-preset"))
      );
    });

    el.hourGrid.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-hour]");
      if (!btn) return;
      const h = Number(btn.getAttribute("data-hour"));
      if (state.selectedHours.has(h)) {
        state.selectedHours.delete(h);
      } else {
        state.selectedHours.add(h);
      }
      renderHours();
    });

    // Options & Query triggers
    el.chkOnlyAvailable.addEventListener("change", () => {
      state.onlyAvailable = el.chkOnlyAvailable.checked;
      if (state.lastResponse) {
        renderResults();
      }
    });

    el.btnSearch.addEventListener("click", () => runAvailabilityQuery(false));
    el.btnForceRefresh.addEventListener("click", () => runAvailabilityQuery(true));

    // View controls
    el.btnViewMatrix.addEventListener("click", () => {
      state.viewMode = "matrix";
      renderResults();
    });
    el.btnViewList.addEventListener("click", () => {
      state.viewMode = "list";
      renderResults();
    });
    el.btnSortTime.addEventListener("click", () => {
      state.listSort = "time";
      renderResults();
    });
    el.btnSortVenue.addEventListener("click", () => {
      state.listSort = "venue";
      renderResults();
    });
    if (el.btnCopyAvailable) {
      el.btnCopyAvailable.addEventListener("click", handleCopyAvailableSlots);
    }
  }

  bindEvents();
  loadCourts(true);

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }
})();
