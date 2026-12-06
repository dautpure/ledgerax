// Dashboard obligations timeline: one shared popover for every month marker,
// and scroll the current month into view. Works after HTMX swaps the card.
(() => {
  const tip = document.getElementById("tl-tip");
  if (!tip) return;
  let pinned = null;
  let hideTimer = null;

  const show = (button) => {
    clearTimeout(hideTimer);
    const pop = button.parentElement.querySelector("[data-tl-pop]");
    if (!pop) return;
    tip.innerHTML = pop.innerHTML;
    tip.classList.remove("hidden");
    const r = button.getBoundingClientRect();
    const w = tip.offsetWidth;
    const h = tip.offsetHeight;
    let left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
    let top = r.bottom + 8;
    if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 8);
    tip.style.left = `${left}px`;
    tip.style.top = `${top}px`;
  };
  const hide = () => {
    hideTimer = setTimeout(() => {
      if (!pinned) tip.classList.add("hidden");
    }, 120);
  };

  document.addEventListener("pointerover", (e) => {
    const b = e.target.closest("[data-tl-month]");
    if (b && !pinned) show(b);
  });
  document.addEventListener("pointerout", (e) => {
    if (e.target.closest("[data-tl-month]")) hide();
  });
  tip.addEventListener("pointerover", () => clearTimeout(hideTimer));
  tip.addEventListener("pointerout", hide);
  document.addEventListener("focusin", (e) => {
    const b = e.target.closest("[data-tl-month]");
    if (b) show(b);
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tl-month]");
    if (b) {
      pinned = pinned === b ? null : b;
      if (pinned) show(b); else tip.classList.add("hidden");
    } else if (!tip.contains(e.target)) {
      pinned = null;
      tip.classList.add("hidden");
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { pinned = null; tip.classList.add("hidden"); }
  });

  const centre = () => {
    const box = document.querySelector("[data-tl-scroll]");
    const now = box && box.querySelector("[data-tl-current]");
    if (!box || !now) return;
    const b = box.getBoundingClientRect();
    const n = now.getBoundingClientRect();
    box.scrollLeft += n.left - b.left - b.width / 2 + n.width / 2;
  };
  document.addEventListener("DOMContentLoaded", centre);
  document.body.addEventListener("htmx:afterSwap", () => {
    pinned = null;
    tip.classList.add("hidden");
    centre();
  });
})();
