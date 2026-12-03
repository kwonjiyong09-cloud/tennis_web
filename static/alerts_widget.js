(() => {
  "use strict";

  const SEEN_KEY = "yongin_standalone_seen_alerts_v1";
  const POLL_MS = 120000;
  const FRESH_MS = 15 * 60 * 1000;
  const root = document.getElementById("alertWidgetRoot");
  if (!root) return;

  const widgetState = {
    expanded: false,
    watches: [],
    events: [],
    pollIntervalSeconds: 600,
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

  function getPerm() {
    if (typeof window === "undefined" || !("Notification" in window)) {
      return "unsupported";
    }
    return window.Notification.permission;
  }

  async function requestPerm() {
    if (!("Notification" in window)) return;
    try {
      await window.Notification.requestPermission();
    } catch (_) {}
    render();
  }

  function formatTime(iso) {
    if (!iso) return "";
    const dt = new Date(iso);
    return Number.isNaN(dt.getTime()) ? iso : dt.toTimeString().slice(0, 5);
  }

  function fireNotification(ev) {
    if (getPerm() !== "granted" || !ev.slots || ev.slots.length === 0) return;
    const first = ev.slots[0];
    const count = ev.slots.length;
    const title =
      count === 1
        ? `🎾 빈자리 오픈! ${first.venueName} ${first.courtName}`
        : `🎾 빈자리 ${count}건 오픈! ${first.venueName} 외`;
    const body = `${first.date} ${first.timeRange} · 클릭해서 대시보드에서 예약하기`;
    try {
      const n = new window.Notification(title, {
        body,
        tag: `yongin-standalone-${ev.id}`,
      });
      n.onclick = () => {
        window.focus();
        widgetState.highlightedEvent = ev;
        widgetState.expanded = true;
        render();
        n.close();
      };
    } catch (_) {}
  }

  function applyStatePayload(data, allowNotify) {
    widgetState.watches = data.watches || [];
    widgetState.events = data.events || [];
    widgetState.pollIntervalSeconds = data.pollIntervalSeconds || 600;
    widgetState.quietWindowKst = data.quietWindowKst || "00:10~06:00";
    widgetState.isQuietHours = Boolean(data.isQuietHours);

    const nowMs = Date.now();
    const fresh = [];
    for (const ev of widgetState.events) {
      if (widgetState.seenIds.has(ev.id)) continue;
      widgetState.seenIds.add(ev.id);
      const detMs = Date.parse(ev.detectedAtIso || "");
      const isFresh = Number.isNaN(detMs) || nowMs - detMs <= FRESH_MS;
      if (allowNotify || (!widgetState.initialized && isFresh)) {
        fresh.push(ev);
      }
    }
    widgetState.initialized = true;
    saveSeen();

    if (fresh.length > 0) {
      widgetState.highlightedEvent = fresh[0];
      for (const ev of fresh) fireNotification(ev);
    }
    render();
  }

  async function fetchAlerts(allowNotify) {
    try {
      const resp = await fetch("/api/alerts");
      if (!resp.ok) return;
      applyStatePayload(await resp.json(), allowNotify);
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
    if (getPerm() === "default") await requestPerm();
    widgetState.busy = true;
    widgetState.err = "";
    widgetState.msg = "";
    render();
    try {
      const resp = await fetch("/api/alerts/watches", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sel),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "알림 등록 실패");
      const mins = Math.max(
        1,
        Math.round((data.pollIntervalSeconds || 600) / 60)
      );
      const quiet = data.quietWindowKst || widgetState.quietWindowKst;
      widgetState.msg = `알림 등록 완료! ${mins}분마다 확인해 새 빈자리가 생기면 알려드립니다. (${quiet} 중단)`;
      widgetState.expanded = true;
      applyStatePayload(data, false);
    } catch (e) {
      widgetState.err = e.message || "알림 등록 실패";
    } finally {
      widgetState.busy = false;
      render();
    }
  }

  async function deleteWatch(id) {
    try {
      const resp = await fetch(`/api/alerts/watches/${encodeURIComponent(id)}`, {
        method: "DELETE",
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
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "확인 실패");
      const cr = data.checkResult || {};
      if (cr.skipped && cr.reason === "quiet_hours") {
        widgetState.msg = `야간 중단 시간(${cr.quietWindowKst || widgetState.quietWindowKst} KST)에는 알림 확인이 비활성화됩니다.`;
      } else {
        widgetState.msg =
          cr.newEventCount > 0
            ? `새 빈자리 알림 ${cr.newEventCount}건이 감지되었습니다!`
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

  async function testNotification() {
    if (getPerm() === "default") await requestPerm();
    if (getPerm() !== "granted") {
      widgetState.err = "브라우저 알림 권한을 허용해야 팝업이 표시됩니다.";
      render();
      return;
    }
    const n = new window.Notification("🎾 용인 테니스장 빈자리 알림 테스트", {
      body: "새 빈자리가 생기면 이렇게 알려드립니다. 클릭하면 대시보드로 이동합니다.",
      tag: "yongin-standalone-test",
    });
    n.onclick = () => {
      window.focus();
      n.close();
    };
    widgetState.msg = "테스트 브라우저 알림을 보냈습니다.";
    widgetState.err = "";
    render();
  }

  function render() {
    const mins = Math.max(
      1,
      Math.round(widgetState.pollIntervalSeconds / 60)
    );
    const perm = getPerm();
    const watchCount = widgetState.watches.length;
    const hl = widgetState.highlightedEvent;

    const bannerHtml = hl
      ? `<div class="aw-live-banner">
          <div class="aw-banner-head">
            <span>🔔 새 빈자리가 열렸습니다! (${escapeHtml(formatTime(hl.detectedAtIso))})</span>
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

    const permText =
      perm === "granted"
        ? "브라우저 알림 허용됨 (알림 클릭 시 이 화면으로 이동)"
        : perm === "denied"
          ? "브라우저 알림 차단됨 (화면 내 배너로 표시)"
          : perm === "unsupported"
            ? "시스템 알림 미지원 (화면 내 배너로 표시)"
            : "알림을 받으려면 브라우저 알림 권한을 허용해 주세요";

    const permAction =
      perm === "default"
        ? '<button type="button" class="aw-subtle-btn" data-aw="perm">권한 허용</button>'
        : perm === "granted"
          ? '<button type="button" class="aw-subtle-btn" data-aw="test">테스트 알림</button>'
          : "";

    const watchesHtml =
      watchCount === 0
        ? '<p class="aw-watch-meta" style="margin:0">등록된 알림이 없습니다.</p>'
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
        ? `<div class="aw-section-head"><span>최근 감지된 빈자리 (${widgetState.events.length})</span></div>
           ${widgetState.events
             .slice(0, 8)
             .map(
               (ev) => `<div class="aw-event-item">
                 <div><strong>${escapeHtml(ev.watchLabel)}</strong> · ${escapeHtml(formatTime(ev.detectedAtIso))}</div>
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
          <div class="aw-perm-row"><span>${escapeHtml(permText)}</span>${permAction}</div>
          <div class="aw-create-row">
            <span class="aw-watch-meta">현재 선택한 날짜·코트·시간에 새 빈자리가 생기면 알려드립니다</span>
            <button type="button" class="aw-primary-btn" data-aw="create" ${widgetState.busy ? "disabled" : ""}>${widgetState.busy ? "등록 중…" : `빈자리 알림 시작 (${mins}분 주기)`}</button>
          </div>
          ${widgetState.msg ? `<p class="aw-msg ok">${escapeHtml(widgetState.msg)}</p>` : ""}
          ${widgetState.err ? `<p class="aw-msg err">${escapeHtml(widgetState.err)}</p>` : ""}
          <div class="aw-section-head">
            <span>감시 중인 알림 (${watchCount})</span>
            ${watchCount > 0 ? `<button type="button" class="aw-subtle-btn" data-aw="check" ${widgetState.checking ? "disabled" : ""}>${widgetState.checking ? "확인 중…" : "지금 확인"}</button>` : ""}
          </div>
          ${watchesHtml}
          ${eventsHtml}
        </div>`
      : "";

    const quiet = widgetState.quietWindowKst || "00:10~06:00";
    const subText = widgetState.isQuietHours
      ? `야간 중단 중 (${quiet} KST) · 06:00부터 ${mins}분마다 자동 확인`
      : watchCount > 0
        ? `${mins}분마다 자동 확인 (${quiet} 중단) · 새 빈자리 발생 시 알림`
        : `선택한 코트·시간에 새 빈자리가 생기면 ${mins}분 주기로 알려드려요 (${quiet} 중단)`;

    root.innerHTML = `<section class="aw-widget">
      ${bannerHtml}
      <div class="aw-bar">
        <button type="button" class="aw-bar-main" data-aw="toggle">
          <span class="aw-bell ${watchCount > 0 ? "active" : ""}">🔔</span>
          <span class="aw-bar-text">
            <span class="aw-bar-title">빈자리 브라우저 알림 ${watchCount > 0 ? `<span class="aw-pill-count">감시 ${watchCount}건</span>` : ""}</span>
            <span class="aw-bar-sub">${escapeHtml(subText)}</span>
          </span>
          <span>${widgetState.expanded ? "▴" : "▾"}</span>
        </button>
        ${!widgetState.expanded ? `<button type="button" class="aw-quick-btn" data-aw="create" ${widgetState.busy ? "disabled" : ""}>현재 조건 알림</button>` : ""}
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
    const actionEl = e.target.closest("[data-aw]");
    if (!actionEl) return;
    const act = actionEl.dataset.aw;
    if (act === "toggle") {
      widgetState.expanded = !widgetState.expanded;
      render();
      if (widgetState.expanded) fetchAlerts(true);
    } else if (act === "create") {
      registerWatch();
    } else if (act === "perm") {
      requestPerm();
    } else if (act === "test") {
      testNotification();
    } else if (act === "check") {
      checkNow();
    } else if (act === "dismiss") {
      widgetState.highlightedEvent = null;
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
