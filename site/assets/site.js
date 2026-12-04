/* Ultron site behaviour: language switch, scroll reveal, install tabs, nav state.
   Plain JS, no dependencies, no network calls. */

(() => {
  "use strict";

  const STORE = "ultron.lang";

  // ── language ───────────────────────────────────────────────────────────
  // Every translatable node carries data-en / data-pl. Switching rewrites the
  // text in place, so there is exactly one copy of the markup.
  function applyLanguage(lang) {
    document.documentElement.lang = lang;
    for (const node of document.querySelectorAll("[data-en]")) {
      const value = node.dataset[lang];
      if (value === undefined) continue;
      if (node.dataset.html === "1") node.innerHTML = value;
      else node.textContent = value;
    }
    for (const button of document.querySelectorAll(".lang button")) {
      button.setAttribute("aria-pressed", String(button.dataset.lang === lang));
    }
    const title = document.querySelector("title");
    if (title && title.dataset[lang]) document.title = title.dataset[lang];
    try { localStorage.setItem(STORE, lang); } catch (_) { /* private mode */ }
  }

  function initialLanguage() {
    try {
      const saved = localStorage.getItem(STORE);
      if (saved === "pl" || saved === "en") return saved;
    } catch (_) { /* ignore */ }
    // Polish visitors get Polish; everyone else gets English.
    return (navigator.language || "en").toLowerCase().startsWith("pl") ? "pl" : "en";
  }

  // ── install tabs ───────────────────────────────────────────────────────
  function wireTabs() {
    const tabs = document.querySelectorAll(".tab");
    if (!tabs.length) return;
    tabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        tabs.forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
        document.querySelectorAll(".pane").forEach((pane) => {
          pane.dataset.active = String(pane.dataset.pane === tab.dataset.tab);
        });
      });
    });
  }

  // ── reveal on scroll ───────────────────────────────────────────────────
  function wireReveal() {
    const items = document.querySelectorAll(".reveal");
    if (!("IntersectionObserver" in window)) {
      items.forEach((i) => i.classList.add("in"));
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("in");
            io.unobserve(entry.target);
          }
        }
      },
      { rootMargin: "-40px 0px -80px 0px", threshold: 0.05 }
    );
    items.forEach((item, index) => {
      item.style.transitionDelay = `${Math.min(index % 3, 3) * 60}ms`;
      io.observe(item);
    });
  }

  // ── nav shadow ─────────────────────────────────────────────────────────
  function wireNav() {
    const nav = document.querySelector("nav");
    if (!nav) return;
    const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 24);
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".lang button").forEach((button) => {
      button.addEventListener("click", () => applyLanguage(button.dataset.lang));
    });
    applyLanguage(initialLanguage());
    wireTabs();
    wireReveal();
    wireNav();
    const year = document.getElementById("year");
    if (year) year.textContent = new Date().getFullYear();
  });
})();
