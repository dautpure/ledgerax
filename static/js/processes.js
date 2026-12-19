// Processes: the sidebar's "Processes in this section" panels, the tabs and
// search on the Processes page, the process detail panel and the timeline.
(() => {
  // --- Sidebar ⓘ panels (content loaded by HTMX into #section-pop) ---------
  const pop = document.getElementById("section-pop");
  let anchor = null;

  const place = () => {
    if (!pop || !anchor) return;
    const r = anchor.getBoundingClientRect();
    const h = pop.offsetHeight;
    const side = anchor.closest("aside");
    const left = side ? side.getBoundingClientRect().right + 8 : r.right + 12;
    pop.style.left = `${left}px`;
    pop.style.top = `${Math.max(8, Math.min(r.top - 12, window.innerHeight - h - 8))}px`;
  };
  const closePop = () => {
    if (!pop) return;
    pop.classList.add("hidden");
    anchor = null;
  };

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-section-info]");
    if (b) {
      if (anchor === b && !pop.classList.contains("hidden")) {
        e.preventDefault();
        e.stopImmediatePropagation();
        closePop();
      } else {
        anchor = b;
      }
      return;
    }
    if (pop && !pop.contains(e.target)) closePop();
  }, true);

  // --- Processes page: tabs and search --------------------------------------
  const root = document.querySelector("[data-processes]");
  const apply = () => {
    if (!root) return;
    const tab = root.dataset.show || "all";
    const box = root.querySelector("[data-proc-search]");
    const q = box ? box.value.trim().toLowerCase() : "";
    root.querySelectorAll("[data-proc-tab]").forEach((t) => {
      t.toggleAttribute("data-active", t.dataset.procTab === tab);
      if (t.tagName === "BUTTON") t.setAttribute("aria-pressed", t.dataset.procTab === tab);
    });
    let shown = 0;
    root.querySelectorAll("[data-proc-section]").forEach((section) => {
      let inSection = 0;
      section.querySelectorAll("[data-proc-card]").forEach((card) => {
        const ok = card.dataset.filters.split(" ").includes(tab) && (!q || card.dataset.search.includes(q));
        card.hidden = !ok;
        if (ok) inSection += 1;
      });
      section.hidden = inSection === 0;
      shown += inSection;
    });
    const empty = root.querySelector("[data-proc-empty]");
    if (empty) empty.hidden = shown > 0;
  };
  if (root) {
    root.addEventListener("click", (e) => {
      const t = e.target.closest("[data-proc-tab]");
      if (!t) return;
      root.dataset.show = t.dataset.procTab;
      const url = new URL(window.location.href);
      url.searchParams.set("show", t.dataset.procTab);
      history.replaceState(null, "", url);
      apply();
    });
    root.addEventListener("input", (e) => {
      if (e.target.matches("[data-proc-search]")) apply();
    });
    apply();
  }

  const panel = document.getElementById("process-panel");

  // --- Process folders flyout (opened from "Processes" in the sidebar) -------
  const flyout = document.getElementById("process-flyout");
  const toggle = document.querySelector("[data-process-flyout-toggle]");
  const closeFlyout = () => {
    if (!flyout || flyout.classList.contains("hidden")) return false;
    flyout.classList.add("hidden");
    flyout.innerHTML = "";
    if (toggle) toggle.setAttribute("aria-expanded", "false");
    return true;
  };
  const initExplorer = (explorer) => {
    const box = explorer.querySelector("[data-explorer-search]");
    const folders = [...explorer.querySelectorAll("details")];
    const wasOpen = new Map(folders.map((d) => [d, d.open]));
    box.addEventListener("input", () => {
      const q = box.value.trim().toLowerCase();
      let shown = 0;
      explorer.querySelectorAll("[data-explorer-item]").forEach((li) => {
        const ok = !q || li.dataset.search.includes(q);
        li.hidden = !ok;
        if (ok) shown += 1;
      });
      // Deepest folders first, so a parent sees whether a child still shows.
      [...explorer.querySelectorAll("[data-explorer-folder]")].reverse().forEach((f) => {
        const any = [...f.querySelectorAll("[data-explorer-item]")].some((li) => !li.hidden);
        f.hidden = Boolean(q) && !any;
        const d = f.querySelector("details");
        if (d) d.open = q ? any : wasOpen.get(d);
      });
      explorer.querySelector("[data-explorer-empty]").hidden = !q || shown > 0;
    });
    // Remember folders the user opens or closes by hand while not searching.
    folders.forEach((d) => d.addEventListener("toggle", () => { if (!box.value) wasOpen.set(d, d.open); }));
    box.focus();
  };
  if (toggle && flyout) {
    // A second click on "Processes" closes the flyout instead of reloading it.
    toggle.addEventListener("htmx:beforeRequest", (e) => {
      if (!flyout.classList.contains("hidden")) {
        e.preventDefault();
        closeFlyout();
      }
    });
    document.addEventListener("click", (e) => {
      if (flyout.classList.contains("hidden")) return;
      if (e.target.closest("[data-flyout-close]")) { closeFlyout(); return; }
      const open = e.target.closest("[data-open-process]");
      if (open && flyout.contains(open) && panel && window.htmx) {
        // On the Processes page: show the process in its panel instead of reloading.
        e.preventDefault();
        closeFlyout();
        window.htmx.ajax("GET", open.dataset.openProcess, { target: panel, swap: "innerHTML" });
        return;
      }
      if (!flyout.contains(e.target) && !toggle.contains(e.target)) closeFlyout();
    });
    // Focus moving out of the flyout (Tab) closes it too.
    flyout.addEventListener("focusout", (e) => {
      if (e.relatedTarget && !flyout.contains(e.relatedTarget) && !toggle.contains(e.relatedTarget)) closeFlyout();
    });
  }

  // --- Detail panel ----------------------------------------------------------
  const closePanel = () => {
    if (!panel || !panel.firstElementChild) return false;
    panel.innerHTML = "";
    if (/^\/processes\/[\w-]+\/$/.test(window.location.pathname)) {
      history.replaceState(null, "", "/processes/" + window.location.search);
    }
    return true;
  };
  document.addEventListener("click", (e) => {
    if (panel && e.target.closest("[data-panel-close]") && panel.contains(e.target)) {
      e.preventDefault();
      closePanel();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (pop && !pop.classList.contains("hidden")) closePop();
    else if (!closeFlyout()) closePanel();
  });

  // --- Timeline: keep the chosen month in view ------------------------------
  const centre = () => {
    const box = document.querySelector("[data-ptl-scroll]");
    const sel = box && box.querySelector("[data-ptl-selected]");
    if (!box || !sel) return;
    const b = box.getBoundingClientRect();
    const n = sel.getBoundingClientRect();
    box.scrollLeft += n.left - b.left - b.width / 2 + n.width / 2;
  };
  document.addEventListener("DOMContentLoaded", centre);

  document.body.addEventListener("htmx:afterSwap", (e) => {
    const target = e.detail.target;
    if (flyout && target === flyout) {
      flyout.classList.remove("hidden");
      if (toggle) toggle.setAttribute("aria-expanded", "true");
      const explorer = flyout.querySelector("[data-proc-explorer]");
      if (explorer) initExplorer(explorer);
    } else if (pop && target === pop) {
      pop.classList.remove("hidden");
      place();
    } else if (target && target.id === "timeline") {
      centre();
    } else if (panel && target === panel) {
      const dialog = panel.querySelector("[role=dialog]");
      if (dialog) {
        dialog.focus();
        const first = dialog.querySelector("input[type=checkbox]:not([disabled]), input[name=new_folder]");
        if (first && dialog.tagName === "FORM") first.focus();
      }
    }
  });
  // An outerHTML swap replaces the target; centre after any settle too.
  document.body.addEventListener("htmx:afterSettle", (e) => {
    if (e.detail.target && e.detail.target.closest && e.detail.target.closest("[data-ptl]")) centre();
  });
  if (document.readyState !== "loading") { apply(); centre(); }
})();
