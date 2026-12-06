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
    // Attributes need their own pass. A search field's placeholder is not
    // text content, so the loop above cannot reach it — and a translated
    // label above an English placeholder is a half-translated control.
    for (const node of document.querySelectorAll("[data-en-ph], [data-en-label]")) {
      const placeholder = node.dataset[lang + "Ph"];
      if (placeholder !== undefined) node.setAttribute("placeholder", placeholder);
      const label = node.dataset[lang + "Label"];
      if (label !== undefined) node.setAttribute("aria-label", label);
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

  // ── the hero scene ─────────────────────────────────────────────────────
  // Four states stepped by how far the reader has scrolled through the hero,
  // not by a timer. Motion the reader did not ask for is the thing
  // prefers-reduced-motion exists to stop; with it set, this stays on the
  // first state and the text is still complete.

  // ── filtering the command book ──────────────────────────────────────────
  // Eighteen commands is more than anyone reads top to bottom. A filter is
  // the difference between a list and a reference, and it costs no server:
  // the cards are already in the page.
  function wireCommandFilter() {
    const input = document.getElementById("cmd-search");
    const list = document.getElementById("cmd-list");
    if (!input || !list) return;
    const cards = Array.from(list.querySelectorAll(".cmd-card"));
    const empty = document.getElementById("cmd-empty");
    const count = document.getElementById("cmd-count");
    const total = cards.length;

    function update() {
      const needle = input.value.trim().toLowerCase();
      let shown = 0;
      for (const card of cards) {
        // Match the command and its description: people search for the thing
        // they want to do ("desk") as often as for the command name.
        const haystack = card.textContent.toLowerCase();
        const hit = !needle || haystack.includes(needle);
        card.classList.toggle("hidden", !hit);
        if (hit) shown += 1;
      }
      if (empty) empty.classList.toggle("show", shown === 0);
      if (count) {
        count.textContent = shown === total ? "" : shown + " / " + total;
        count.classList.toggle("filtering", shown !== total);
      }
    }

    input.addEventListener("input", update);
    // "/" is what every reference site uses, and it costs one listener.
    document.addEventListener("keydown", (event) => {
      if (event.key !== "/" || event.target.matches("input, textarea")) return;
      event.preventDefault();
      input.focus();
      input.scrollIntoView({ block: "center", behavior: "smooth" });
    });
    update();
  }

  // ── the demo: the real routing rules, in the browser ────────────────────
  // This is a port of ultron/router.py, not a lookup table of canned answers.
  // That distinction is the whole point of the section: a visitor can type
  // their own sentence and the page decides with the same logic the program
  // uses. tools/stamp_demo.py holds the examples and the recorded decisions;
  // this function is what answers a sentence that is not in that list.
  //
  // Kept in sync by tests/test_site.py, which runs both implementations over a
  // shared corpus and fails when they disagree.
  const ROUTER = (() => {
    // Fold: lowercase and strip Polish diacritics, exactly as the Python does.
    const FOLD = { ą: "a", ć: "c", ę: "e", ł: "l", ń: "n", ó: "o", ś: "s", ź: "z", ż: "z" };
    const fold = (text) => text.toLowerCase().replace(/[ąćęłńóśźż]/g, (c) => FOLD[c]);

    // Matched against the original, with diacritics in the class, so the city
    // keeps its letters: "Wrocławiu" must not be cut to "wroc" by folding.
    const LETTER = "a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ";
    const placeAfter = new RegExp(
      "(?:pogoda|pogodę|pogode|weather|forecast)\\s+(?:w|we|in|na|dla|for)\\s+" +
      "([" + LETTER + "][" + LETTER + "\\-]{1,30}(?:\\s+[" + LETTER + "][" + LETTER + "\\-]{1,30})?)",
      "i");
    const notAPlace = new Set(["jutro", "dzis", "dzisiaj", "dzien", "dni", "tydzien", "weekend", "rano",
      "wieczor", "poludnie", "teraz", "today", "tomorrow", "tonight", "week", "morning", "evening",
      "here", "tutaj", "mnie", "niego", "pogode", "pogoda", "weather", "forecast", "prognoze",
      "prognoza", "jaka", "jaki", "jak", "jest", "bedzie", "the", "my", "miejscu", "okolicy"]);

    const rules = [
      { skill: "weather", rule: "weather question", pattern:
        /(?:jaka (?:jest |bedzie )?pogoda|co z pogoda|(?:^|[.!?]\s*)pogoda(?:\s|$)|czy (?:bedzie |ma )?(?:padac|pada|deszcz)|bedzie padac|prognoza|what(?:'s| is) the weather|weather (?:today|tomorrow|in)|will it rain|forecast)/,
        args: (text) => {
          const match = placeAfter.exec(text);
          const candidate = match ? match[1].trim() : "";
          // "pogoda na jutro" names a time, not a city — same list as the Python.
          const first = candidate.split(" ")[0];
          return { place: notAPlace.has(first) ? "" : candidate,
                   days: /prognoz|forecast|(?:na|on) (?:kilka )?(?:dni|next days)|3 dni|trzy dni/.test(text) ? 3 : 1 };
        } },
      { skill: "calendar", rule: "calendar question", pattern:
        /(?:co mam .{0,12}(?:plan|planach|kalendarz|najblizsz)|co jest w kalendarzu|pokaz (?:mi )?(?:kalendarz|plan)|plan na (?:dzis|dzisiaj|jutro|tydzien)|what(?:'s| is) on my calendar|my (?:calendar|schedule|agenda))/,
        args: (text) => ({ action: "list", days: /dzis|today/.test(fold(text)) ? 1 : 7 }) },
      { skill: "calendar", rule: "add a calendar event", pattern:
        /^(?:zaplanuj|dodaj do kalendarza|zapisz w kalendarzu|umow(?: mnie)?|add (?:an? )?event|schedule)\s+.{2,120}(?:\s+(?:jutro|dzis|dzisiaj|tomorrow|today)\b|[0-9]{1,2}[:.][0-9]{2})/,
        args: (text) => splitEvent(text) },
      { skill: "app_launch", rule: "open an application or site", pattern:
        /^(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?!notatk|plik|folder)/,
        args: (text, folded) => ({ target: after(folded, /(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?:mi\s+)?(.{1,80})/) }) },
      { skill: "web_search", rule: "answer a factual question", pattern:
        /^(?:co to jest\s+|kto to jest\s+|kto to byl\s+|co to za\s+|kiedy (?:sie )?(?:urodzil|urodzila|zmarl|zmarla|powstal|powstala)(?:a|y|o)?(?: sie)?\s+|what is\s+|who (?:is|was)\s+)/,
        args: (text, folded) => ({ query: searchQuery(text, folded) }) },
      { skill: "web_search", rule: "look something up", pattern:
        /^(?:(?:wyszukaj|poszukaj|znajdz)\b(?!\s+plik)(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))?|sprawdz\b(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii))|(?:search|look up)\b(?:\s+(?:the web|online|the internet|wikipedia))?(?:\s+for)?)/,
        args: (text, folded) => ({ query: searchQuery(text, folded) }) },
      { skill: "app_launch", rule: "open an application or site", pattern:
        /^(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?!notatk|plik|folder)/,
        args: (text, folded) => ({ target: after(folded, /(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?:mi\s+)?(.{1,80})/) }) },
      { skill: "file_search", rule: "find a file", pattern:
        /^(?:znajdz|wyszukaj|poszukaj|find|search for|look for)(?!\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))(?!\s+(?:the )?(?:web|internet)\b)\s+(?!na ekranie)/,
        args: (text, folded) => ({ query: after(folded, /(?:znajdz|wyszukaj|poszukaj|find|search for|look for)\s+(?:mi\s+)?(.{1,120})/) }) },
    ];

    // One verb list for the rule and the strip, diacritic-tolerant ("umów").
    const CALENDAR_ADD = /^(?:zaplanuj|dodaj do kalendarza|zapisz w kalendarzu|um[oó]w(?: mnie)?(?: na)?|add (?:an? )?event|schedule)\s+/i;
    const TIME_TAIL = /(?:jutro|dzis|dzisiaj|tomorrow|today|w (?:piatek|poniedzialek|wtorek|srode|czwartek|sobote|niedziele)|o (?:[0-9]{1,2}[:.][0-9]{2})|[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[:.][0-9]{2})/;

    function splitEvent(original) {
      let body = original.replace(CALENDAR_ADD, "").trim();
      body = body.replace(/^na\s+/, "");
      // Match the time on the folded form and cut the *original*: the two have
      // the same length as long as the fold is per-character, which it is.
      const match = TIME_TAIL.exec(fold(body));
      if (!match) return { action: "add", title: body, when: "" };
      const title = body.slice(0, match.index).replace(/[\s,.:-]+$/, "");
      const when = body.slice(match.index).replace(/^[\s,.:-]+/, "");
      return { action: "add", title: title, when: when };
    }

    const QUESTION_HEAD = /^(?:co to (?:jest|bylo|sa)\s+|kto to (?:jest|byl|byla|sa)\s+|co to za\s+|kiedy (?:sie )?(?:urodzil|urodzila|zmarl|zmarla|powstal|powstala)(?:a|y|o)?(?: sie)?\s+|what (?:is|was) (?:a |an |the )?|who (?:is|was) (?:a |an |the )?)/;
    const SEARCH_HEAD = /^(?:(?:wyszukaj|poszukaj|sprawdz|znajdz)\b(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))?|(?:search|look up|check)\b(?:\s+(?:the web|online|the internet|wikipedia))?(?:\s+for)?)\s*/;

    function searchQuery(text, folded) {
      for (const head of [QUESTION_HEAD, SEARCH_HEAD]) {
        const stripped = text.replace(head, "").replace(/[\s.!?]+$/, "");
        if (stripped !== text.replace(/[\s.!?]+$/, "")) return stripped;
      }
      // "kto to był X": the head is written folded (byl), the sentence keeps the
      // diacritic. Find it on the folded copy, then cut the same span from the
      // original; a per-character fold keeps the indices aligned.
      for (const head of [QUESTION_HEAD, SEARCH_HEAD]) {
        const match = head.exec(folded);
        if (match) return folded.slice(match[0].length).replace(/[\s.!?]+$/, "");
      }
      return text.trim();
    }

    function after(text, pattern) {
      const match = pattern.exec(text);
      return match && match[1] ? match[1].replace(/[\s.!?]+$/, "") : "";
    }

    // Returns {skill, rule, args} or null. Null is a real answer: it means
    // "this is a conversation", which the section shows rather than hides.
    function decide(sentence) {
      const folded = fold(sentence);
      // Match on the folded text (case and diacritics removed), but build the
      // arguments from what the user actually typed — the Python router does
      // exactly this, and "kawę" must not be stored as "kawe".
      const original = sentence.toLowerCase();
      for (const rule of rules) {
        if (!rule.pattern.test(folded)) continue;
        const args = rule.args(original, folded);
        if (args.query === "" || args.target === "") continue;
        return { skill: rule.skill, rule: rule.rule, args: args };
      }
      return null;
    }

    return { decide, fold };
  })();

  function wireDemo() {
    const input = document.getElementById("demo-ask");
    const output = document.getElementById("demo-out");
    if (!input || !output) return;

    function show(sentence, decision, noteEn, notePl) {
      const lang = document.documentElement.lang || "en";
      const note = lang === "pl" ? notePl : noteEn;
      output.innerHTML = "";
      const said = document.createElement("p");
      said.className = "demo-said";
      said.textContent = "“" + sentence + "”";
      const verdict = document.createElement("p");
      verdict.className = "demo-verdict" + (decision ? "" : " demo-none");
      verdict.textContent = decision ? decision.skill : (lang === "pl" ? "(model)" : "(the model)");
      const explanation = document.createElement("p");
      explanation.className = "demo-note";
      explanation.textContent = note || "";
      output.appendChild(said);
      output.appendChild(verdict);
      output.appendChild(explanation);
      if (decision) {
        const args = document.createElement("code");
        args.className = "demo-args";
        args.textContent = JSON.stringify(decision.args, Object.keys(decision.args).sort());
        output.appendChild(args);
      }
      output.classList.add("on");
    }

    function run(text) {
      const sentence = (text || "").trim();
      if (!sentence) {
        output.classList.remove("on");
        return;
      }
      const decision = ROUTER.decide(sentence);
      const lang = document.documentElement.lang || "en";
      const noteEn = decision
        ? "Decided by the rule “" + decision.rule + "” — the same rule the app runs, before a model is involved."
        : "No rule matched, so this is a conversation — it goes to the model, which is what you pay for the open-ended part.";
      const notePl = decision
        ? "Zdecydowała reguła „" + decision.rule + "” — ta sama, którą uruchamia program, zanim w grę wchodzi model."
        : "Żadna reguła nie pasuje, więc to rozmowa — trafia do modelu, i za to właśnie płacisz w części otwartej.";
      show(sentence, decision, noteEn, notePl);
    }

    const go = document.getElementById("demo-go");
    if (go) go.addEventListener("click", () => run(input.value));
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") run(input.value);
    });
    for (const button of document.querySelectorAll(".demo-run")) {
      button.addEventListener("click", () => {
        input.value = button.dataset.text || button.textContent.trim();
        run(input.value);
      });
    }
  }

  function wireScene() {
    const scene = document.getElementById("scene");
    if (!scene) return;
    const states = scene.querySelectorAll(".scene-state");
    const dots = scene.querySelectorAll(".scene-track i");
    if (!states.length) return;

    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let current = 0;

    const show = (index) => {
      if (index === current) return;
      current = index;
      states.forEach((el, i) => el.classList.toggle("on", i === index));
      dots.forEach((el, i) => el.classList.toggle("on", i === index));
    };
    states[0].classList.add("on");

    if (reduced) return;

    let queued = false;
    const paint = () => {
      queued = false;
      const rect = scene.getBoundingClientRect();
      const span = window.innerHeight * 1.15;
      // 0 at the moment the scene enters from below, 1 when it leaves upward.
      const progress = Math.min(1, Math.max(0, (window.innerHeight - rect.top) / span));
      show(Math.min(states.length - 1, Math.floor(progress * states.length)));
    };
    window.addEventListener("scroll", () => {
      if (!queued) { queued = true; requestAnimationFrame(paint); }
    }, { passive: true });
    window.addEventListener("resize", paint, { passive: true });
    paint();
  }

  // ── quickstart commands ────────────────────────────────────────────────
  // The step blocks are <pre> with data-copy, not the .cmd-card shape: they
  // are multi-line and already look like a terminal, so clicking the block
  // itself is the obvious gesture.
  function wireQuickStart() {
    document.querySelectorAll(".quick-step pre[data-copy]").forEach((block) => {
      block.addEventListener("click", async () => {
        const text = block.dataset.copy.replace(/&quot;/g, '"').replace(/&amp;/g, "&");
        const hint = block.parentElement.querySelector(".hint");
        try {
          await navigator.clipboard.writeText(text);
          if (hint) {
            hint.textContent = "COPIED";
            hint.style.color = "var(--ok)";
            window.clearTimeout(hint._t);
            hint._t = window.setTimeout(() => {
              hint.textContent = document.documentElement.lang === "pl" ? "kliknij, aby skopiować" : "click to copy";
              hint.style.color = "";
            }, 1400);
          }
        } catch (_) {
          const range = document.createRange();
          range.selectNodeContents(block);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
        }
      });
    });
  }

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
    wireCommandFilter();
    wireDemo();
    wireScene();
    wireQuickStart();
    const year = document.getElementById("year");
    if (year) year.textContent = new Date().getFullYear();
  });
})();
