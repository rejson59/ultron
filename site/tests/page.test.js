// The page's behaviour, executed for real: the same site.js the browser gets,
// run against the same index.html, in a DOM that supports what it needs.
//
//   node site/tests/page.test.js
//
// jsdom is not a runtime dependency of the app; the CI job for the site
// installs it. Everything asserted here is a thing a reader would notice:
// a number that disappears when they switch to Polish, a command that does
// not copy, a phone menu that does not open.

const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const dir = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");
const site = fs.readFileSync(path.join(dir, "assets", "site.js"), "utf8");

const results = [];
function check(name, condition, note) {
  results.push({ name, ok: !!condition, note: note === undefined ? "" : String(note) });
}

function boot() {
  const dom = new JSDOM(html, {
    runScripts: "outside-only",
    url: "https://example.test/",
    pretendToBeVisual: true,
  });
  const { window } = dom;

  // jsdom has no layout, so intersection never fires on its own. Every
  // observation reports as visible, which is what a reader at the top of the
  // page would see.
  window.IntersectionObserver = class {
    constructor(cb) { this.cb = cb; }
    observe(el) { this.cb([{ isIntersecting: true, target: el }], this); }
    unobserve() {}
    disconnect() {}
  };
  window.requestAnimationFrame = (fn) => fn();
  // jsdom has no fetch. A stub that never resolves keeps the two blocks that
  // use it quiet, so the rest of the page can be tested exactly as before.
  window.fetch = () => new Promise(() => {});
  window.navigator.clipboard = {
    writeText: async (text) => { window.__copied = text; },
  };

  window.eval(site);
  // Dispatching by hand, twice, on purpose: a page whose script is included
  // twice must still work, so the wiring has to be idempotent.
  window.document.dispatchEvent(new window.Event("DOMContentLoaded"));
  window.document.dispatchEvent(new window.Event("DOMContentLoaded"));

  return window;
}

const window = boot();
const d = window.document;
const click = (el) => el.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));

// ── language ─────────────────────────────────────────────────────────────
const numsBefore = [...d.querySelectorAll(".num")].map((n) => n.textContent);
click(d.querySelector('.lang button[data-lang="pl"]'));
check("the section numbers survive a language switch",
  JSON.stringify(numsBefore) === JSON.stringify([...d.querySelectorAll(".num")].map((n) => n.textContent)),
  [...d.querySelectorAll(".num")].map((n) => n.textContent).join(","));

check("Polish actually reaches the page",
  d.querySelector("#capabilities .eyebrow span").textContent === "Możliwości",
  d.querySelector("#capabilities .eyebrow span").textContent);

const untranslated = [...d.querySelectorAll("[data-en]")].filter((n) => !(n.dataset.pl || "").trim());
check("no node is left untranslated", untranslated.length === 0, untranslated.length + " missing");

click(d.querySelector('.lang button[data-lang="en"]'));
check("English comes back",
  d.querySelector("#capabilities .eyebrow span").textContent === "Capabilities");

// ── the command book ─────────────────────────────────────────────────────
// Two shapes carry data-copy now: the command book (.cmd-card, with a badge)
// and the quickstart steps (<pre>, with a hint line). Both must copy.
const card = d.querySelector(".cmd-card [data-copy]");
const wanted = card.dataset.copy;
click(card);
check("the command cards hold eighteen real commands", d.querySelectorAll(".cmd-card").length === 18,
  d.querySelectorAll(".cmd-card").length);
check("the quickstart has six steps", d.querySelectorAll(".quick-step").length === 6,
  d.querySelectorAll(".quick-step").length);

setTimeout(() => {
  check("clicking a command copies it", window.__copied === wanted, window.__copied);
  check("the copy badge confirms", card.querySelector(".copied").classList.contains("on"));

  // ── the rest of the frame ──────────────────────────────────────────────
  check("the progress rail exists", !!d.querySelector(".rail i"));
  check("a nav link is marked as the current section",
    d.querySelectorAll("nav a.navlink.here").length >= 1);
  // Counted, not remembered: the heading already states the number in prose and
  // a test that hard-codes it turns every added tool into a failing build with
  // nothing to say about the tool.
  // The heading spells the number out ("Twenty-seven"), so the check is on the
  // spelled form both languages use. Counting keeps it honest when a tool is
  // added: the heading is what the reader trusts, and a test that hard-codes a
  // digit would not notice.
  const toolRows = d.querySelectorAll("#tools .tool").length;
  const toolsHeading = d.querySelector("#tools h2").textContent;
  const spelled = { 20: "Twenty", 21: "Twenty-one", 22: "Twenty-two", 23: "Twenty-three",
    24: "Twenty-four", 25: "Twenty-five", 26: "Twenty-six", 27: "Twenty-seven",
    28: "Twenty-eight", 29: "Twenty-nine", 30: "Thirty", 31: "Thirty-one",
    32: "Thirty-two", 33: "Thirty-three", 34: "Thirty-four", 35: "Thirty-five",
    36: "Thirty-six", 37: "Thirty-seven", 38: "Thirty-eight",
    39: "Thirty-nine", 40: "Forty", 41: "Forty-one", 42: "Forty-two", 43: "Forty-three" };
  check("the tool list matches the number in its heading",
    toolsHeading.startsWith(spelled[toolRows] || "\u0000"),
    `${toolRows} rows, heading: ${toolsHeading}`);

  const nums = [...d.querySelectorAll(".num")].map((n) => Number(n.textContent));
  check("sections are numbered from one without gaps",
    nums.every((v, i) => v === i + 1), nums.join(","));

  // ── the quickstart copies what it shows ────────────────────────────────
  const step = d.querySelector(".quick-step pre[data-copy]");
  click(step);
  const expected = step.dataset.copy.replace(/&quot;/g, '"').replace(/&amp;/g, "&");
  check("a quickstart step copies its command", window.__copied === expected, window.__copied);
  check("the copied text is usable, not HTML-escaped", !window.__copied.includes("&amp;"),
    window.__copied);

  // ── the phone menu ─────────────────────────────────────────────────────
  const menu = d.getElementById("menu");
  const burger = d.querySelector(".burger");
  // The count is whatever the desktop nav has: hard-coding it means every new
  // section breaks a test that has nothing to say about sections.
  const desktopLinks = d.querySelectorAll("nav .links a.navlink").length;
  check("the phone menu is built from the desktop links",
    menu.querySelectorAll("a").length === desktopLinks,
    `${menu.querySelectorAll("a").length} vs ${desktopLinks}`);

  click(burger);
  check("the burger opens the sheet",
    burger.getAttribute("aria-expanded") === "true" && menu.classList.contains("open"));

  click(menu.querySelector("a"));
  check("tapping a link closes it",
    burger.getAttribute("aria-expanded") === "false" && !menu.classList.contains("open"));

  click(d.querySelector('.lang button[data-lang="pl"]'));
  const plLabels = [...menu.querySelectorAll("a")].map((a) => a.textContent);
  check("the phone menu follows the language", plLabels.some((t) => t.includes("Pobierz")),
    plLabels.join(" | "));
  check("switching language keeps every link", menu.querySelectorAll("a").length === desktopLinks,
    menu.querySelectorAll("a").length);

  // ── the demo ───────────────────────────────────────────────────────────
  // The section claims a visitor can type their own sentence and see the real
  // decision. That claim is only true if the widget answers a sentence that is
  // not in the examples, so that is what is checked.
  const demoInput = d.getElementById("demo-ask");
  const demoOut = d.getElementById("demo-out");
  check("the demo has an input and an output", !!demoInput && !!demoOut);

  if (demoInput && demoOut) {
    check("the demo is empty before anything is asked", !demoOut.classList.contains("on"));

    demoInput.value = "jaka pogoda we Wrocławiu";
    click(d.getElementById("demo-go"));
    check("a typed sentence names the skill that would run",
      demoOut.querySelector(".demo-verdict").textContent === "weather",
      demoOut.textContent.slice(0, 80));
    check("the output shows the arguments the skill would receive",
      (demoOut.querySelector(".demo-args") || {}).textContent?.includes("wrocławiu"),
      (demoOut.querySelector(".demo-args") || {}).textContent);

    demoInput.value = "opowiedz mi bajkę";
    demoInput.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    check("a sentence no rule matches says it goes to the model",
      demoOut.querySelector(".demo-verdict").textContent === "(model)" ||
        demoOut.textContent.includes("model"),
      demoOut.textContent.slice(0, 90));

    const chip = d.querySelector(".demo-run");
    click(chip);
    check("an example chip fills the input and runs it",
      demoInput.value === chip.dataset.text && demoOut.classList.contains("on"),
      demoInput.value);
  }

  // ── report ─────────────────────────────────────────────────────────────
  for (const r of results) {
    console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.note ? "  → " + r.note : ""}`);
  }
  const failed = results.filter((r) => !r.ok).length;
  
// ── the build card reports what it found, not what it hopes ──────────────
{
  const card = d.getElementById("build-card");
  check("the build card exists and starts in a checking state",
    !!card && ["checking", "error"].includes(card.getAttribute("data-state")));
  check("the fallback offers the source when there is no build",
    !!d.getElementById("build-fallback"));
  check("the build card does not claim a download before the API answers",
    !d.getElementById("build-tag").textContent.match(/v?\d+\.\d+\.\d+/));
}

// A page whose only download link is dead is the thing this section avoids.
{
  const html = require("fs").readFileSync(require("path").join(__dirname, "..", "index.html"), "utf8");
  check("no hard-coded installer link that could 404",
    !/href="[^"]+\.exe"/.test(html));
}

// ── the feedback form ────────────────────────────────────────────────────
{
  const form = d.getElementById("feedback-form");
  const status = d.getElementById("fb-status");
  check("the feedback form exists", !!form);
  check("the form says where the text goes", /machine you sent it to|maszynie/i.test(
    (form.textContent || "") + " " + (form.parentElement.textContent || "")));

  // Submitting with an empty box must complain, not silently send nothing.
  const message = d.getElementById("fb-message");
  message.value = "";
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  check("an empty feedback form is refused with a sentence", status.textContent.length > 5);

  // A real submission on a static page has no endpoint; it must say so rather
  // than claim success. The stub rejects, which is the static-page case.
  message.value = "Okno jest za duze na 1366x768";
  window.fetch = () => Promise.reject(new Error("static"));
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  setTimeout(() => {
    check("a form that cannot send says it cannot send",
      /static|GitHub|Ultron|nie ma/i.test(status.textContent));
  }, 0);
}


// ── the hero film: no video file, and it respects the reader ─────────────
{
  const film = d.getElementById("hero-film");
  check("the hero has a moving part", !!film);
  check("the moving part is not a video file",
    !d.querySelector("video, iframe[src*='youtube']"));
  check("the first frame is readable without any animation",
    (d.getElementById("film-line").textContent || "").length > 0 ||
      film.getAttribute("data-ready") !== "1");

  const html = require("fs").readFileSync(require("path").join(__dirname, "..", "index.html"), "utf8");
  check("no .mp4 or .webm is shipped in the page", !/\.(mp4|webm)/i.test(html));

  const css = require("fs").readFileSync(require("path").join(__dirname, "..", "assets", "site.css"), "utf8");
  check("the film stops under prefers-reduced-motion",
    /prefers-reduced-motion[^{]*\{[^}]*\.hero-film|prefers-reduced-motion[\s\S]{0,400}\.film-ring/.test(css));
  check("the film is hidden on a narrow phone screen, not squeezed",
    /max-width: 720px[\s\S]{0,200}\.hero-film\s*\{\s*display:\s*none/.test(css));
}

console.log(`\n${results.length - failed}/${results.length} passed`);
  process.exit(failed ? 1 : 0);
}, 10);

// ── the command filter ──────────────────────────────────────────────────────
// A filter that shows nothing when it should show everything is worse than no
// filter: the reader concludes the command does not exist. The first version of
// this block ran site.js with `new Function`, outside jsdom's window, so the
// DOMContentLoaded listener never fired and every assertion failed while the
// page was fine. It boots the same way the rest of the file does.
(() => {
  const dom = new JSDOM(html, {
    runScripts: "outside-only",
    url: "https://example.test/",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  const d = window.document;
  window.IntersectionObserver = class {
    constructor(cb) { this.cb = cb; }
    observe(el) { this.cb([{ isIntersecting: true, target: el }], this); }
    unobserve() {}
    disconnect() {}
  };
  window.requestAnimationFrame = (fn) => fn();
  window.eval(site);
  d.dispatchEvent(new window.Event("DOMContentLoaded"));

  const input = d.getElementById("cmd-search");
  const list = d.getElementById("cmd-list");
  const count = d.getElementById("cmd-count");
  check("the command book has a filter", !!input && !!list);
  if (input && list) {
    const cards = Array.from(list.querySelectorAll(".cmd-card"));
    const total = cards.length;
    check("the filter has cards to filter", total > 10, total);

    input.value = "desk";
    input.dispatchEvent(new window.Event("input"));
    const shown = cards.filter((c) => !c.classList.contains("hidden")).length;
    check("typing narrows the list", shown > 0 && shown < total, `${shown}/${total}`);
    check("the count says how many are shown",
      count.textContent.includes(String(shown)), count.textContent);

    input.value = "zzzz-nothing";
    input.dispatchEvent(new window.Event("input"));
    check("nonsense shows the empty state",
      d.getElementById("cmd-empty").classList.contains("show"));
    check("nonsense hides every card", cards.every((c) => c.classList.contains("hidden")));

    input.value = "";
    input.dispatchEvent(new window.Event("input"));
    check("clearing brings everything back",
      cards.every((c) => !c.classList.contains("hidden")));
    check("the empty state goes away",
      !d.getElementById("cmd-empty").classList.contains("show"));
  }
})();
