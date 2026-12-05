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
    rebuildMenu();
  }

  function initialLanguage() {
    try {
      const saved = localStorage.getItem(STORE);
      if (saved === "pl" || saved === "en") return saved;
    } catch (_) { /* ignore */ }
    // Polish visitors get Polish; everyone else gets English.
    return (navigator.language || "en").toLowerCase().startsWith("pl") ? "pl" : "en";
  }

  function rebuildMenu() {
    const menu = document.getElementById("menu");
    if (!menu) return;
    menu.innerHTML = "";
    document.querySelectorAll("nav .links a.navlink").forEach((link) => {
      const clone = document.createElement("a");
      clone.href = link.getAttribute("href");
      clone.textContent = link.textContent;
      menu.appendChild(clone);
    });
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

  // ── copy a command ─────────────────────────────────────────────────────
  // The command book is only useful if the command leaves the page intact.
  // navigator.clipboard needs a secure context, so a file:// copy falls back
  // to selecting the text and telling the reader to press the key.
  function wireCopy() {
    const cards = document.querySelectorAll("[data-copy]");
    if (!cards.length) return;
    cards.forEach((card) => {
      card.addEventListener("click", async () => {
        const text = card.dataset.copy;
        const badge = card.querySelector(".copied");
        let ok = false;
        try {
          await navigator.clipboard.writeText(text);
          ok = true;
        } catch (_) {
          const range = document.createRange();
          range.selectNodeContents(card.querySelector(".t"));
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
        }
        if (badge) {
          badge.textContent = ok ? "COPIED" : "PRESS CTRL+C";
          badge.classList.add("on");
          window.clearTimeout(badge._t);
          badge._t = window.setTimeout(() => badge.classList.remove("on"), 1600);
        }
      });
    });
  }

  // ── progress rail ──────────────────────────────────────────────────────
  // A hairline showing how far through the page you are. Cheap: one
  // transform write per frame, no layout read beyond scrollY and height.
  function wireRail() {
    const bar = document.querySelector(".rail i");
    if (!bar) return;
    let queued = false;
    const paint = () => {
      queued = false;
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const pct = max > 0 ? Math.min(100, (window.scrollY / max) * 100) : 0;
      bar.style.height = pct.toFixed(2) + "%";
    };
    window.addEventListener("scroll", () => {
      if (!queued) { queued = true; requestAnimationFrame(paint); }
    }, { passive: true });
    window.addEventListener("resize", paint, { passive: true });
    paint();
  }

  // ── which section am I in ──────────────────────────────────────────────
  // The nav underline follows the section actually on screen, so the reader
  // knows where they are without counting headings.
  function wireSectionState() {
    const links = Array.from(document.querySelectorAll("nav a.navlink"));
    if (!links.length || !("IntersectionObserver" in window)) return;
    const byId = new Map();
    for (const link of links) {
      const id = (link.getAttribute("href") || "").replace("#", "");
      if (id) byId.set(id, link);
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const link = byId.get(entry.target.id);
          if (!link) continue;
          links.forEach((l) => l.classList.toggle("here", l === link));
        }
      },
      { rootMargin: "-45% 0px -45% 0px" }
    );
    for (const id of byId.keys()) {
      const el = document.getElementById(id);
      if (el) io.observe(el);
    }
  }

  // ── mobile menu ────────────────────────────────────────────────────────
  // The sheet is built by rebuildMenu() from the desktop links, so there is
  // one list of links to maintain and a language switch refreshes it too.
  function wireMenu() {
    const burger = document.querySelector(".burger");
    const menu = document.getElementById("menu");
    if (!burger || !menu) return;
    const close = () => {
      burger.setAttribute("aria-expanded", "false");
      menu.classList.remove("open");
    };
    burger.addEventListener("click", () => {
      const open = burger.getAttribute("aria-expanded") === "true";
      burger.setAttribute("aria-expanded", String(!open));
      menu.classList.toggle("open", !open);
    });
    // Delegated: the links are rebuilt on every language switch, so a direct
    // listener per link would be thrown away with them.
    menu.addEventListener("click", (event) => {
      const target = event.target;
      if (target && target.closest && target.closest("a")) close();
    });
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape") close();
    });
  }

  // Wiring must be idempotent. A script included twice — by a bundler, by the
  // PWA cache, by a page that re-runs its head — would otherwise attach two
  // handlers to the same button, and every toggle would cancel itself out.
  let wired = false;

  document.addEventListener("DOMContentLoaded", () => {
    if (wired) return;
    wired = true;
    document.querySelectorAll(".lang button").forEach((button) => {
      button.addEventListener("click", () => applyLanguage(button.dataset.lang));
    });
    applyLanguage(initialLanguage());
    wireTabs();
    wireReveal();
    wireNav();
    wireCopy();
    wireRail();
    wireSectionState();
    wireMenu();
    const year = document.getElementById("year");
    if (year) year.textContent = new Date().getFullYear();
  });
})();
