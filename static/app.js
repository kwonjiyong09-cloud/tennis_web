(() => {
  "use strict";

  const STORAGE_COURTS_KEY = "yongin_tennis_selected_courts_v1";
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
    selectedCourtIds: new Set(),
    selectedHours: new Set(), // empty means "all valid hours"
    activeDistrict: "전체",
    searchQuery: "",
    onlyAvailable: false,

    // View state
    viewMode: "matrix", // "matrix" | "list"
    matrixMode: "court", // "court" | "venue"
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
    btnMonthDefault: document.getElementById("btnMonthDefault"),
    btnMonthCurrent: document.getElementById("btnMonthCurrent"),
    btnRediscover: document.getElementById("btnRediscover"),

    selectedDateCount: document.getElementById("selectedDateCount"),
    calendarGrid: document.getElementById("calendarGrid"),
    customDateInput: document.getElementById("customDateInput"),
    btnAddCustomDate: document.getElementById("btnAddCustomDate"),
    extraDatePills: document.getElementById("extraDatePills"),

    selectedCourtCount: document.getElementById("selectedCourtCount"),
    districtTabs: document.getElementById("districtTabs"),
    courtSearchInput: document.getElementById("courtSearchInput"),
    btnSelectVisibleCourts: document.getElementById("btnSelectVisibleCourts"),
    btnClearCourts: document.getElementById("btnClearCourts"),
    venueList: document.getElementById("venueList"),
    customCourtForm: document.getElementById("customCourtForm"),
    customUrlInput: document.getElementById("customUrlInput"),
    customVenueInput: document.getElementById("customVenueInput"),
    customCourtInput: document.getElementById("customCourtInput"),
    customDistrictInput: document.getElementById("customDistrictInput"),
    customCourtMsg: document.getElementById("customCourtMsg"),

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
    matrixGranularity: document.getElementById("matrixGranularity"),
    btnModeCourt: document.getElementById("btnModeCourt"),
    btnModeVenue: document.getElementById("btnModeVenue"),
    listSortControls: document.getElementById("listSortControls"),
    btnSortTime: document.getElementById("btnSortTime"),
    btnSortVenue: document.getElementById("btnSortVenue"),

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

    el.btnMonthDefault.classList.toggle(
      "active",
      state.checkSearchMonthNow === "false"
    );
    el.btnMonthCurrent.classList.toggle(
      "active",
      state.checkSearchMonthNow === "true"
    );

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

  // Rendering: 3-week Calendar
  function getCalendarDates() {
    const today = state.todayKst || getTodayFallback();
    const dates = [];
    for (let i = 0; i < 21; i += 1) {
      dates.push(addDays(today, i));
    }
    return dates;
  }

  function renderCalendar() {
    const today = state.todayKst || getTodayFallback();
    const dates = getCalendarDates();
    const dateSet = new Set(dates);
    const firstWd = getWeekdayIndex(dates[0]);

    const parts = [];
    for (let i = 0; i < firstWd; i += 1) {
      parts.push(`<div class="cal-day is-blank" aria-hidden="true"></div>`);
    }

    for (const iso of dates) {
      const dt = parseIsoDate(iso);
      const dayNum = dt.getUTCDate();
      const monthNum = dt.getUTCMonth() + 1;
      const wd = dt.getUTCDay();
      const isSelected = state.selectedDates.has(iso);
      const isToday = iso === today;
      const cls = [
        "cal-day",
        wd === 0 ? "is-sun" : "",
        wd === 6 ? "is-sat" : "",
        isToday ? "is-today" : "",
        isSelected ? "is-selected" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const subLabel = isToday ? "오늘" : dayNum === 1 ? `${monthNum}월` : "";
      parts.push(`
        <button type="button" class="${cls}" data-date="${iso}" aria-pressed="${isSelected}">
          <span class="day-num">${dayNum}</span>
          ${subLabel ? `<span class="day-month">${subLabel}</span>` : ""}
        </button>
      `);
    }
    el.calendarGrid.innerHTML = parts.join("");

    // Render any selected dates outside the 3-week grid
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
            const delBtn =
              c.source === "custom"
                ? `<span class="court-del-btn" data-delete-court="${escapeHtml(c.resveId)}" title="사용자 추가 코트 삭제"><span class="material-symbols-outlined">close</span></span>`
                : "";
            return `
              <button
                type="button"
                class="court-chip ${isSel ? "selected" : ""}"
                data-court-id="${escapeHtml(c.resveId)}"
                aria-pressed="${isSel}"
                title="${escapeHtml(c.displayName || c.courtName)} · resveId=${escapeHtml(c.resveId)} · ${escapeHtml(c.scheduleLabel)}"
              >
                <span>${escapeHtml(c.courtName)}</span>
                ${delBtn}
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

  function renderResults() {
    const res = state.lastResponse;
    renderSlotDetailBar();

    // Update view toggle classes
    el.btnViewMatrix.classList.toggle("active", state.viewMode === "matrix");
    el.btnViewMatrix.setAttribute("aria-selected", String(state.viewMode === "matrix"));
    el.btnViewList.classList.toggle("active", state.viewMode === "list");
    el.btnViewList.setAttribute("aria-selected", String(state.viewMode === "list"));
    el.matrixGranularity.classList.toggle("hidden", state.viewMode !== "matrix");
    el.listSortControls.classList.toggle("hidden", state.viewMode !== "list");
    el.btnModeCourt.classList.toggle("active", state.matrixMode === "court");
    el.btnModeVenue.classList.toggle("active", state.matrixMode === "venue");
    el.btnSortTime.classList.toggle("active", state.listSort === "time");
    el.btnSortVenue.classList.toggle("active", state.listSort === "venue");

    if (!res) {
      el.kpiAvailable.textContent = "-";
      el.kpiScope.textContent = `${state.selectedDates.size}일 · ${state.selectedCourtIds.size}코트`;
      el.kpiFetchedAt.textContent = "-";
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
        if (state.matrixMode === "court") {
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
        } else {
          // Venue summary mode
          const venueBuckets = new Map();
          for (const court of selectedCourts) {
            const key = `${court.district}::${court.venueName}`;
            if (!venueBuckets.has(key)) {
              venueBuckets.set(key, {
                venueKey: key,
                venueName: court.venueName,
                district: court.district,
                courts: [],
              });
            }
            venueBuckets.get(key).courts.push(court);
          }

          const venueRows = Array.from(venueBuckets.values()).filter((vb) => {
            if (!state.onlyAvailable) return true;
            return vb.courts.some((c) => {
              const cMap = byCourt.get(c.resveId);
              if (!cMap) return false;
              for (const s of cMap.values()) {
                if (s.status === "AVAILABLE") return true;
              }
              return false;
            });
          });

          if (!venueRows.length) {
            bodyRowsHtml = `
              <tr>
                <td colspan="${hours.length + 1}" style="padding:22px;color:var(--text-muted);">
                  이 날짜에 조건에 맞는 빈자리가 없습니다.
                </td>
              </tr>
            `;
          } else {
            bodyRowsHtml = venueRows
              .map((vb) => {
                const cells = hours
                  .map((h) => {
                    let openNum = 0;
                    let totalNum = 0;
                    for (const c of vb.courts) {
                      const s = (byCourt.get(c.resveId) || new Map()).get(h);
                      if (!s) continue;
                      totalNum += 1;
                      if (s.status === "AVAILABLE") openNum += 1;
                    }
                    if (totalNum === 0) {
                      return `<td><span class="cell-na">—</span></td>`;
                    }
                    if (openNum > 0) {
                      return `
                        <td>
                          <button
                            type="button"
                            class="cell-btn available"
                            data-venue-cell="${escapeHtml(dateIso)}|${escapeHtml(vb.venueKey)}|${h}"
                          >${openNum}/${totalNum} 가능</button>
                        </td>
                      `;
                    }
                    return `<td><span class="cell-btn booked">마감</span></td>`;
                  })
                  .join("");

                return `
                  <tr>
                    <td class="sticky-col">
                      <div class="row-title">${escapeHtml(vb.venueName)}</div>
                      <div class="row-sub">
                        <span>${escapeHtml(vb.district)}</span>
                        <span>·</span>
                        <span>선택 코트 ${vb.courts.length}면</span>
                      </div>
                    </td>
                    ${cells}
                  </tr>
                `;
              })
              .join("");
          }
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
                    <th class="sticky-col">${state.matrixMode === "court" ? "테니스장 · 코트" : "테니스장 (요약)"}</th>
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

    el.resultsRoot.querySelectorAll("[data-venue-cell]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [d, vKey, hStr] = btn.getAttribute("data-venue-cell").split("|");
        const h = Number(hStr);
        const [dist, vName] = vKey.split("::");
        const matching = slots.filter(
          (s) =>
            s.date === d &&
            s.startHour === h &&
            s.district === dist &&
            s.venueName === vName &&
            s.status === "AVAILABLE"
        );
        if (matching.length) {
          state.selectedSlotDetail = { slots: matching };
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
      el.customDateInput.value = addDays(today, 1);

      const saved = loadSavedCourtIds();
      const validIds = new Set(state.courts.map((c) => c.resveId));
      const restored = (saved || []).filter((id) => validIds.has(id));
      if (restored.length) {
        state.selectedCourtIds = new Set(restored);
      } else {
        // Default to Seongbok 5, 6, 7 if available, else first 3 courts.
        const preferred = ["15156", "15157", "15158"].filter((id) =>
          validIds.has(id)
        );
        const fallback = state.courts.slice(0, 3).map((c) => c.resveId);
        state.selectedCourtIds = new Set(
          preferred.length ? preferred : fallback
        );
      }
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
          maxPages: 12,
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
    if (state.activeWeekdays.size === 0) {
      state.selectedDates.clear();
    } else {
      const dates = getCalendarDates().filter((d) =>
        state.activeWeekdays.has(getWeekdayIndex(d))
      );
      state.selectedDates = new Set(dates);
    }
    renderWeekdayPills();
    renderCalendar();
  }

  // Event Bindings
  function applyDatePreset(preset) {
    const today = state.todayKst || getTodayFallback();
    const dates = getCalendarDates();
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
      const upcomingWeekend = [];
      for (const d of dates.slice(1, 11)) {
        const wd = getWeekdayIndex(d);
        if (wd === 0 || wd === 6) {
          upcomingWeekend.push(d);
          if (upcomingWeekend.length >= 2) break;
        }
      }
      state.selectedDates = new Set(upcomingWeekend);
    } else if (preset === "weekdays5") {
      const wds = [];
      for (const d of dates.slice(1)) {
        const wd = getWeekdayIndex(d);
        if (wd >= 1 && wd <= 5) {
          wds.push(d);
          if (wds.length >= 5) break;
        }
      }
      state.selectedDates = new Set(wds);
    } else if (preset === "next7") {
      state.selectedDates = new Set(dates.slice(1, 8));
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
    } else if (preset === "even") {
      state.selectedHours = new Set(valid.filter((h) => h % 2 === 0));
    } else if (preset === "odd") {
      state.selectedHours = new Set(valid.filter((h) => h % 2 === 1));
    }
    renderHours();
  }

  function bindEvents() {
    el.btnRediscover.addEventListener("click", () =>
      triggerRediscovery(state.checkSearchMonthNow)
    );
    el.btnMonthDefault.addEventListener("click", () => {
      if (state.checkSearchMonthNow !== "false") triggerRediscovery("false");
    });
    el.btnMonthCurrent.addEventListener("click", () => {
      if (state.checkSearchMonthNow !== "true") triggerRediscovery("true");
    });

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

    el.calendarGrid.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-date]");
      if (!btn) return;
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

    el.btnAddCustomDate.addEventListener("click", () => {
      const val = el.customDateInput.value;
      if (!val) return;
      state.selectedDates.add(val);
      renderCalendar();
    });

    el.extraDatePills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-remove-date]");
      if (!btn) return;
      state.selectedDates.delete(btn.getAttribute("data-remove-date"));
      renderCalendar();
    });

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

    el.venueList.addEventListener("click", async (e) => {
      const del = e.target.closest("[data-delete-court]");
      if (del) {
        e.stopPropagation();
        const rid = del.getAttribute("data-delete-court");
        try {
          const resp = await fetch(`/api/courts/custom/${encodeURIComponent(rid)}`, {
            method: "DELETE",
          });
          if (resp.ok) {
            const data = await resp.json();
            state.selectedCourtIds.delete(rid);
            saveSelectedCourts();
            applyCourtsPayload(data, { initializeDefaults: false });
          }
        } catch (_) {
          // Ignore delete errors
        }
        return;
      }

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

    // Custom court form
    el.customCourtForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      el.customCourtMsg.classList.remove("is-error");
      el.customCourtMsg.textContent = "추가하는 중…";
      try {
        const resp = await fetch("/api/courts/custom", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            urlOrId: el.customUrlInput.value,
            venueName: el.customVenueInput.value,
            courtName: el.customCourtInput.value,
            district: el.customDistrictInput.value,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
        if (data.addedCourt && data.addedCourt.resveId) {
          state.selectedCourtIds.add(data.addedCourt.resveId);
          saveSelectedCourts();
        }
        el.customUrlInput.value = "";
        el.customVenueInput.value = "";
        el.customCourtInput.value = "";
        el.customCourtMsg.textContent = `추가되었습니다 (resveId=${data.addedCourt.resveId}).`;
        applyCourtsPayload(data, { initializeDefaults: false });
      } catch (err) {
        el.customCourtMsg.classList.add("is-error");
        el.customCourtMsg.textContent = err.message;
      }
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
    el.btnModeCourt.addEventListener("click", () => {
      state.matrixMode = "court";
      renderResults();
    });
    el.btnModeVenue.addEventListener("click", () => {
      state.matrixMode = "venue";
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
  }

  window.yonginGetSelection = () => ({
    dates: Array.from(state.selectedDates).sort(),
    resveIds: Array.from(state.selectedCourtIds),
    startHours: Array.from(state.selectedHours).sort((a, b) => a - b),
  });

  bindEvents();
  loadCourts(true);
})();
