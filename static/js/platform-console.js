/*
 * Platform admin console behaviour (see ledgerax/core/console.py).
 *
 * - The top-bar box filters the section tree; "/" focuses it, Enter opens
 *   the first match, Esc clears it.
 * - Selects marked data-autosubmit send their form when changed.
 * - Forms marked data-confirm ask before they are sent.
 * - [data-since] shows how long ago the overview figures were taken.
 */
(function () {
  "use strict";

  function filterTree(input) {
    var tree = document.getElementById("lx-tree");
    if (!tree) return;
    var q = input.value.trim().toLowerCase();
    var any = false;
    tree.querySelectorAll("[data-console-section]").forEach(function (sec) {
      var shown = 0;
      sec.querySelectorAll("[data-console-item]").forEach(function (li) {
        var hit = !q || li.getAttribute("data-console-item").indexOf(q) !== -1;
        li.hidden = !hit;
        if (hit) shown += 1;
      });
      sec.hidden = shown === 0;
      if (shown) any = true;
    });
    var empty = tree.querySelector(".lx-tree-empty");
    if (empty) empty.hidden = any;
  }

  function firstMatch() {
    var tree = document.getElementById("lx-tree");
    if (!tree) return null;
    var items = tree.querySelectorAll("[data-console-item]:not([hidden]) a");
    return items.length ? items[0] : null;
  }

  document.addEventListener("DOMContentLoaded", function () {
    var finder = document.querySelector("[data-console-finder]");
    if (finder) {
      finder.addEventListener("input", function () { filterTree(finder); });
      finder.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          var link = firstMatch();
          if (link) { e.preventDefault(); window.location.href = link.href; }
        } else if (e.key === "Escape") {
          finder.value = "";
          filterTree(finder);
          finder.blur();
        }
      });
      document.addEventListener("keydown", function (e) {
        var t = e.target;
        var typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
        if (e.key === "/" && !typing) { e.preventDefault(); finder.focus(); }
      });
    }

    document.querySelectorAll("select[data-autosubmit]").forEach(function (sel) {
      sel.addEventListener("change", function () { sel.form.submit(); });
    });

    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        if (!window.confirm(form.getAttribute("data-confirm"))) e.preventDefault();
      });
    });

    // Close an open filter dropdown when clicking elsewhere.
    document.addEventListener("click", function (e) {
      document.querySelectorAll("details.lx-filter[open]").forEach(function (d) {
        if (!d.contains(e.target)) d.removeAttribute("open");
      });
    });

    // Keep the open item in view inside the tree, without scrolling the page.
    var tree = document.getElementById("lx-tree");
    var active = tree && tree.querySelector("a[aria-current='page']");
    if (active) {
      var top = active.offsetTop - tree.offsetTop;
      if (top + active.offsetHeight > tree.clientHeight) tree.scrollTop = top - tree.clientHeight / 2;
    }
  });
  function showSince() {
    document.querySelectorAll("[data-since]").forEach(function (el) {
      var taken = Date.parse(el.getAttribute("data-since"));
      if (isNaN(taken)) return;
      var min = Math.floor((Date.now() - taken) / 60000);
      el.textContent = min < 1 ? "(just now)" : min < 60 ? "(" + min + "m ago)" : "(" + Math.floor(min / 60) + "h ago)";
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    showSince();
    window.setInterval(showSince, 30000);
  });
})();
