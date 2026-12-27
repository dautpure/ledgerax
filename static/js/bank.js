/* Ticking several suggestions on the reconciliation screen.
   Opening a line redraws the list, so the ticks are remembered here. */
(function () {
  "use strict";
  const picked = new Set();
  const boxes = () => [...document.querySelectorAll('#reconcile input[name="pick"]')];

  /** Show the ticks, the number on the button and the state of the "all" box. */
  function show() {
    const all = boxes();
    all.forEach((box) => { box.checked = picked.has(box.value); });
    const count = all.filter((box) => box.checked).length;
    const button = document.querySelector("[data-pick-submit]");
    if (button) {
      button.disabled = !count;
      button.textContent = count ? `Confirm selected (${count})` : "Confirm selected";
    }
    const every = document.querySelector("[data-pick-all]");
    if (every) {
      every.disabled = !all.length;
      every.checked = count > 0 && count === all.length;
      every.indeterminate = count > 0 && count < all.length;
    }
  }

  document.addEventListener("change", (event) => {
    const box = event.target;
    if (box.matches("[data-pick-all]")) {
      boxes().forEach((b) => (box.checked ? picked.add(b.value) : picked.delete(b.value)));
    } else if (box.matches('#reconcile input[name="pick"]')) {
      if (box.checked) picked.add(box.value);
      else picked.delete(box.value);
    } else {
      return;
    }
    show();
  });
  document.addEventListener("htmx:afterSettle", show);
  boxes().forEach((box) => { if (box.checked) picked.add(box.value); });
  show();
})();
