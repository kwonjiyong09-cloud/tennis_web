(() => {
  "use strict";

  const CLIENT_ID_KEY = "yongin_alert_client_id_v1";
  const SEEN_KEY = "yongin_standalone_seen_alerts_v1";
  const POLL_MS = 60000;
  const FRESH_MS = 10 * 60 * 1000;
  const root = document.getElementById("alertWidgetRoot");
  if (!root) return;

  const baseTitle = document.title;

  function getOrCreateClientId() {
    try {
      const existing = localStorage.getItem(CLIENT_ID_KEY);
      if (existing && /^[A-Za-z0-9_-]{8,64}$/.test(existing)) {
        return existing;
      }
    } catch (_) {}

    let generated = "";
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      generated = crypto.randomUUID().replace(/-/g, "");
    } else {
      generated =
        "c" +
        Math.random().toString(36).slice(2) +
        Date.now().toString(36) +
        Math.random().toString(36).slice(2);
      generated = generated.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32);
    }
    try {
      localStorage.setItem(CLIENT_ID_KEY, generated);
    } catch (_) {}
    return generated;
  }

  const clientId = getOrCreateClientId();

  function alertHeaders(extra) {
    return Object.assign({ "X-Client-Id": clientId }, extra || {});
  }

  const widgetState = {
    expanded: false,
    watches: [],
    events: [],
    pollIntervalSeconds: 300,
    quietWindowKst: "00:10~06:00",
    isQuietHours: false,
    highlightedEvent: null,
    msg: "",
    err: "",
    busy: false,
    checking: false,
    initialized: false,
    seenIds: new Set(),
  };

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function loadSeen() {
    try {
      const raw = localStorage.getItem(SEEN_KEY);
      if (raw) {
        for (const id of JSON.parse(raw).slice(-100)) {
          widgetState.seenIds.add(String(id));
        }
      }
    } catch (_) {}
  }

  function saveSeen() {
    try {
      localStorage.setItem(
        SEEN_KEY,
        JSON.stringify(Array.from(widgetState.seenIds).slice(-100))
      );
    } catch (_) {}
  }

  function formatTime(iso) {
    if (!iso) return "";
    const dt = new Date(iso);
    return Number.isNaN(dt.getTime()) ? iso : dt.toTimeString().slice(0, 5);
  }

  function renewPageForNewSlots(ev) {
    const count = (ev && ev.slots ? ev.slots.length : 0) || 1;
    document.title = `🎾 새 빈자리 ${count}건! · ${baseTitle}`;
    if (typeof window.yonginRefreshAvailability === "function") {
      try {
        window.yonginRefreshAvailability(true);
      } catch (_) {}
    }
  }

  function applyStatePayload(data, allowRenew) {
    widgetState.watches = data.watches || [];
    widgetState.events = data.events || [];
    widgetState.pollIntervalSeconds = data.pollIntervalSeconds || 300;
    widgetState.quietWindowKst = data.quietWindowKst || "00:10~06:00";
    widgetState.isQuietHours = Boolean(data.isQuietHours);

    if (
      widgetState.highlightedEvent &&
      !widgetState.events.some((ev) => ev.id === widgetState.highlightedEvent.id)
    ) {
      widgetState.highlightedEvent = null;
      document.title = baseTitle;
    }

    const nowMs = Date.now();
    const fresh = [];
    for (const ev of widgetState.events) {
      if (widgetState.seenIds.has(ev.id)) continue;
      widgetState.seenIds.add(ev.id);
      const detMs = Date.parse(ev.detectedAtIso || "");
      const isFresh = Number.isNaN(detMs) || nowMs - detMs <= FRESH_MS;
      if (allowRenew || (!widgetState.initialized && isFresh)) {
        fresh.push(ev);
      }
    }
    widgetState.initialized = true;
    saveSeen();

    if (fresh.length > 0) {
      widgetState.highlightedEvent = fresh[0];
      renewPageForNewSlots(fresh[0]);
    }
    render();
  }

  async function fetchAlerts(allowRenew) {
    try {
      const resp = await fetch("/api/alerts", { headers: alertHeaders() });
      if (!resp.ok) return;
      applyStatePayload(await resp.json(), allowRenew);
    } catch (_) {}
  }

  async function registerWatch() {
    const sel =
      typeof window.yonginGetSelection === "function"
        ? window.yonginGetSelection()
        : null;
    if (!sel || !sel.dates.length || !sel.resveIds.length) {
      widgetState.err = "날짜와 코트를 1개 이상 선택한 뒤 등록해 주세요.";
      widgetState.msg = "";
      widgetState.expanded = true;
      render();
      return;
    }
    widgetState.busy = true;
    widgetState.err = "";
    widgetState.msg = "";
    render();
    try {
      const resp = await fetch("/api/alerts/watches", {
        method: "POST",
        headers: alertHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(sel),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "감시 등록 실패");
      const mins = Math.max(
        1,
        Math.round((data.pollIntervalSeconds || 300) / 60)
      );
      const quiet = data.quietWindowKst || widgetState.quietWindowKst;
      widgetState.msg = `감시 등록 완료! ${mins}분마다 확인해 새 빈자리가 생기면 화면을 자동 갱신합니다. (${quiet} 중단)`;
      widgetState.expanded = true;
      applyStatePayload(data, false);
    } catch (e) {
      widgetState.err = e.message || "감시 등록 실패";
    } finally {
      widgetState.busy = false;
      render();
    }
  }

  async function deleteWatch(id) {
    try {
      const resp = await fetch(`/api/alerts/watches/${encodeURIComponent(id)}`, {
        method: "DELETE",
        headers: alertHeaders(),
      });
      if (resp.ok) applyStatePayload(await resp.json(), false);
    } catch (_) {}
  }

  async function deleteEvent(id) {
    try {
      const resp = await fetch(`/api/alerts/events/${encodeURIComponent(id)}`, {
        method: "DELETE",
        headers: alertHeaders(),
      });
      if (resp.ok) applyStatePayload(await resp.json(), false);
    } catch (_) {}
  }

  async function clearAllEvents() {
    try {
      const resp = await fetch("/api/alerts/events", {
        method: "DELETE",
        headers: alertHeaders(),
      });
      if (resp.ok) applyStatePayload(await resp.json(), false);
    } catch (_) {}
  }

  async function checkNow() {
    widgetState.checking = true;
    widgetState.err = "";
    widgetState.msg = "";
    render();
    try {
      const resp = await fetch("/api/alerts/check", {
        method: "POST",
        headers: alertHeaders({ "Content-Type": "application/json" }),
        body: "{}",
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "확인 실패");
      const cr = data.checkResult || {};
      if (cr.skipped && cr.reason === "quiet_hours") {
        widgetState.msg = `야간 중단 시간(${cr.quietWindowKst || widgetState.quietWindowKst} KST)에는 자동 확인이 비활성화됩니다.`;
      } else {
        widgetState.msg =
          cr.newEventCount > 0
            ? `새 빈자리 ${cr.newEventCount}건이 감지되어 화면을 갱신했습니다!`
            : `지금 확인 완료 (${cr.checkedWatchCount || 0}개 감시 중 · 새 빈자리 없음)`;
      }
      applyStatePayload(data, true);
    } catch (e) {
      widgetState.err = e.message || "확인 중 오류";
    } finally {
      widgetState.checking = false;
      render();
    }
  }

  function render() {
    const mins = Math.max(
      1,
      Math.round(widgetState.pollIntervalSeconds / 60)
    );
    const watchCount = widgetState.watches.length;
    const hl = widgetState.highlightedEvent;

    const bannerHtml = hl
      ? `<div class="aw-live-banner">
          <div class="aw-banner-head">
            <span>🎾 새 빈자리가 열려 화면을 자동 갱신했습니다! (${escapeHtml(formatTime(hl.detectedAtIso))})</span>
            <button type="button" class="aw-subtle-btn" data-aw="dismiss">닫기</button>
          </div>
          ${(hl.slots || [])
            .map(
              (s) => `<div class="aw-banner-slot">
                <div><strong>${escapeHtml(s.date)} ${escapeHtml(s.timeRange)}</strong> · [${escapeHtml(s.district)}] ${escapeHtml(s.venueName)} ${escapeHtml(s.courtName)}</div>
                <a class="aw-book-btn" href="${escapeHtml(s.bookingUrl)}" target="_blank" rel="noopener noreferrer">지금 예약 ↗</a>
              </div>`
            )
            .join("")}
        </div>`
      : "";

    const watchesHtml =
      watchCount === 0
        ? '<p class="aw-watch-meta" style="margin:0">등록된 감시 조건이 없습니다.</p>'
        : widgetState.watches
            .map(
              (w) => `<div class="aw-watch-item">
                <div>
                  <div><strong>${escapeHtml(w.label)}</strong></div>
                  <div class="aw-watch-meta">${(w.startHours || []).length}타임 감시 · 마지막 확인 ${escapeHtml(formatTime(w.lastCheckedAtIso)) || "대기"}</div>
                </div>
                <button type="button" class="aw-del-btn" data-aw-del="${escapeHtml(w.id)}">삭제</button>
              </div>`
            )
            .join("");

    const eventsHtml =
      widgetState.events.length > 0
        ? `<div class="aw-section-head">
             <span>최근 감지된 빈자리 (${widgetState.events.length})</span>
             <button type="button" class="aw-subtle-btn" data-aw="clear-events">전체 삭제</button>
           </div>
           ${widgetState.events
             .slice(0, 8)
             .map(
               (ev) => `<div class="aw-event-item">
                 <div class="aw-event-head">
                   <div><strong>${escapeHtml(ev.watchLabel)}</strong> · ${escapeHtml(formatTime(ev.detectedAtIso))}</div>
                   <button type="button" class="aw-del-btn" data-aw-del-ev="${escapeHtml(ev.id)}">삭제</button>
                 </div>
                 <div style="display:flex;flex-wrap:wrap;gap:6px">
                   ${(ev.slots || [])
                     .map(
                       (s) => `<a class="aw-event-link" href="${escapeHtml(s.bookingUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.date)} ${escapeHtml(s.timeRange)} · ${escapeHtml(s.venueName)} ${escapeHtml(s.courtName)} ↗</a>`
                     )
                     .join("")}
                 </div>
               </div>`
             )
             .join("")}`
        : "";

    const drawerHtml = widgetState.expanded
      ? `<div class="aw-drawer">
          <div class="aw-perm-row"><span>이 브라우저 전용 감시 목록입니다. 새 빈자리가 열리면 화면의 빈자리 목록이 자동으로 갱신됩니다.</span></div>
          <div class="aw-create-row">
            <span class="aw-watch-meta">현재 선택한 날짜·코트·시간에 새 빈자리가 생기면 화면을 자동 갱신합니다</span>
            <button type="button" class="aw-primary-btn" data-aw="create" ${widgetState.busy ? "disabled" : ""}>${widgetState.busy ? "등록 중…" : `빈자리 감시 시작 (${mins}분 주기)`}</button>
          </div>
          ${widgetState.msg ? `<p class="aw-msg ok">${escapeHtml(widgetState.msg)}</p>` : ""}
          ${widgetState.err ? `<p class="aw-msg err">${escapeHtml(widgetState.err)}</p>` : ""}
          <div class="aw-section-head">
            <span>감시 중인 조건 (${watchCount})</span>
            ${watchCount > 0 ? `<button type="button" class="aw-subtle-btn" data-aw="check" ${widgetState.checking ? "disabled" : ""}>${widgetState.checking ? "확인 중…" : "지금 확인"}</button>` : ""}
          </div>
          ${watchesHtml}
          ${eventsHtml}
        </div>`
      : "";

    const quiet = widgetState.quietWindowKst || "00:10~06:00";
    const subText = widgetState.isQuietHours
      ? `야간 중단 중 (${quiet} KST) · 06:00부터 ${mins}분마다 확인`
      : watchCount > 0
        ? `${mins}분마다 확인 (${quiet} 중단) · 새 빈자리 발생 시 화면 자동 갱신`
        : `선택한 코트·시간에 새 빈자리가 생기면 화면을 자동 갱신해 알려드려요 (${quiet} 중단)`;

    root.innerHTML = `<section class="aw-widget">
      ${bannerHtml}
      <div class="aw-bar">
        <button type="button" class="aw-bar-main" data-aw="toggle">
          <span class="aw-bell ${watchCount > 0 ? "active" : ""}">🔄</span>
          <span class="aw-bar-text">
            <span class="aw-bar-title">빈자리 자동 갱신 ${watchCount > 0 ? `<span class="aw-pill-count">감시 ${watchCount}건</span>` : ""}</span>
            <span class="aw-bar-sub">${escapeHtml(subText)}</span>
          </span>
          <span>${widgetState.expanded ? "▴" : "▾"}</span>
        </button>
        ${!widgetState.expanded ? `<button type="button" class="aw-quick-btn" data-aw="create" ${widgetState.busy ? "disabled" : ""}>현재 조건 감시</button>` : ""}
      </div>
      ${drawerHtml}
    </section>`;
  }

  root.addEventListener("click", (e) => {
    const delBtn = e.target.closest("[data-aw-del]");
    if (delBtn) {
      deleteWatch(delBtn.dataset.awDel);
      return;
    }
    const delEvBtn = e.target.closest("[data-aw-del-ev]");
    if (delEvBtn) {
      deleteEvent(delEvBtn.dataset.awDelEv);
      return;
    }
    const actionEl = e.target.closest("[data-aw]");
    if (!actionEl) return;
    const act = actionEl.dataset.aw;
    if (act === "toggle") {
      widgetState.expanded = !widgetState.expanded;
      render();
      if (widgetState.expanded) fetchAlerts(true);
    } else if (act === "create") {
      registerWatch();
    } else if (act === "check") {
      checkNow();
    } else if (act === "clear-events") {
      clearAllEvents();
    } else if (act === "dismiss") {
      widgetState.highlightedEvent = null;
      document.title = baseTitle;
      render();
    }
  });

  loadSeen();
  render();
  fetchAlerts(false);
  setInterval(() => {
    if (widgetState.watches.length > 0) fetchAlerts(true);
  }, POLL_MS);
})();
