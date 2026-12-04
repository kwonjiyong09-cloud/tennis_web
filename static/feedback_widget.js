(() => {
  "use strict";

  const CATEGORIES = [
    { id: "bug", label: "버그 제보" },
    { id: "court", label: "코트 추가/수정" },
    { id: "feature", label: "기능 제안" },
    { id: "other", label: "기타" },
  ];
  const MAX_LEN = 1000;

  let backdropEl = null;
  let selectedCategory = "bug";
  let isSubmitting = false;

  function ensureModal() {
    if (backdropEl) return backdropEl;

    const el = document.createElement("div");
    el.id = "feedbackModalBackdrop";
    el.className = "fb-backdrop hidden";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.setAttribute("aria-labelledby", "fbModalTitle");

    const catButtons = CATEGORIES.map(
      (c) =>
        `<button type="button" class="fb-cat-btn ${
          c.id === selectedCategory ? "active" : ""
        }" data-fb-cat="${c.id}" aria-pressed="${
          c.id === selectedCategory ? "true" : "false"
        }">${c.label}</button>`
    ).join("");

    el.innerHTML = `
      <div class="fb-modal">
        <div class="fb-head">
          <div class="fb-title-wrap">
            <h3 id="fbModalTitle">의견 보내기</h3>
            <p>불편한 점, 누락된 코트, 개선 아이디어를 남겨주세요.</p>
          </div>
          <button type="button" class="fb-close-btn" data-fb-close aria-label="닫기">×</button>
        </div>
        <form id="fbForm" class="fb-body" novalidate>
          <div>
            <div class="fb-field-label"><span>유형</span></div>
            <div class="fb-cat-row" role="group" aria-label="의견 유형">${catButtons}</div>
          </div>

          <div>
            <label class="fb-field-label" for="fbMessage">
              <span>내용 *</span>
              <span id="fbCharCount" class="fb-char-count">0 / ${MAX_LEN}</span>
            </label>
            <textarea
              id="fbMessage"
              class="fb-textarea"
              maxlength="${MAX_LEN}"
              placeholder="예: ○○ 테니스장 코트 이름이 다르게 보여요 / 이런 기능이 있으면 좋겠어요"
              required
            ></textarea>
          </div>

          <div>
            <label class="fb-field-label" for="fbContact">
              <span>연락처 (선택)</span>
            </label>
            <input
              id="fbContact"
              type="text"
              class="fb-input"
              maxlength="120"
              placeholder="답변이 필요하면 이메일이나 닉네임을 남겨주세요"
            />
          </div>

          <input
            id="fbWebsite"
            type="text"
            class="fb-hp"
            tabindex="-1"
            autocomplete="off"
            aria-hidden="true"
          />

          <p id="fbStatus" class="fb-status hidden" role="status" aria-live="polite"></p>

          <div class="fb-actions">
            <button type="button" class="fb-btn fb-btn-cancel" data-fb-close>닫기</button>
            <button type="submit" id="fbSubmitBtn" class="fb-btn fb-btn-submit">의견 보내기</button>
          </div>
        </form>
      </div>
    `;

    document.body.appendChild(el);
    backdropEl = el;

    const form = el.querySelector("#fbForm");
    const msgInput = el.querySelector("#fbMessage");
    const contactInput = el.querySelector("#fbContact");
    const hpInput = el.querySelector("#fbWebsite");
    const charCount = el.querySelector("#fbCharCount");
    const statusEl = el.querySelector("#fbStatus");
    const submitBtn = el.querySelector("#fbSubmitBtn");

    function setStatus(kind, text) {
      if (!text) {
        statusEl.textContent = "";
        statusEl.className = "fb-status hidden";
        return;
      }
      statusEl.textContent = text;
      statusEl.className = `fb-status ${kind}`;
    }

    el.addEventListener("click", (e) => {
      if (e.target === el || e.target.closest("[data-fb-close]")) {
        closeModal();
        return;
      }
      const catBtn = e.target.closest("[data-fb-cat]");
      if (catBtn) {
        selectedCategory = catBtn.dataset.fbCat;
        el.querySelectorAll("[data-fb-cat]").forEach((b) => {
          const active = b.dataset.fbCat === selectedCategory;
          b.classList.toggle("active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
      }
    });

    msgInput.addEventListener("input", () => {
      charCount.textContent = `${msgInput.value.length} / ${MAX_LEN}`;
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (isSubmitting) return;

      const message = msgInput.value.trim();
      if (message.length < 3) {
        setStatus("err", "의견 내용을 3자 이상 입력해 주세요.");
        msgInput.focus();
        return;
      }

      isSubmitting = true;
      submitBtn.disabled = true;
      submitBtn.textContent = "전송 중…";
      setStatus("", "");

      try {
        const resp = await fetch("/api/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            category: selectedCategory,
            message,
            contact: contactInput.value.trim(),
            page: window.location.pathname || "/",
            website: hpInput.value,
          }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data.error || "의견 전송에 실패했습니다.");
        }
        msgInput.value = "";
        contactInput.value = "";
        charCount.textContent = `0 / ${MAX_LEN}`;
        setStatus("ok", "소중한 의견 감사합니다! 확인 후 반영하겠습니다.");
      } catch (err) {
        setStatus("err", err.message || "전송 중 오류가 발생했습니다.");
      } finally {
        isSubmitting = false;
        submitBtn.disabled = false;
        submitBtn.textContent = "의견 보내기";
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && backdropEl && !backdropEl.classList.contains("hidden")) {
        closeModal();
      }
    });

    return el;
  }

  function openModal() {
    const el = ensureModal();
    const statusEl = el.querySelector("#fbStatus");
    statusEl.textContent = "";
    statusEl.className = "fb-status hidden";
    el.classList.remove("hidden");
    const msgInput = el.querySelector("#fbMessage");
    if (msgInput) msgInput.focus();
  }

  function closeModal() {
    if (!backdropEl) return;
    backdropEl.classList.add("hidden");
  }

  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-open-feedback]")) {
      openModal();
    }
  });
})();
