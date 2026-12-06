// Run the landing page's router port in node and print its decisions.
//
//   node site/tests/router_port.js site/assets/site.js '["jaka pogoda w Krakowie"]'
//
// The demo section lets a visitor type a sentence and see which skill it would
// call. That decision is made by a JS port of ultron/router.py; this script is
// how the Python test suite asks the port for its answers, so the two
// implementations can be compared on one corpus.
//
// Lives in a file rather than in a Python string on purpose. The port is nested
// IIFEs, and threading its termination through three layers of escaping
// produced four separate failures that all looked like "require is not
// defined". Here the code is code.

const fs = require("fs");
const vm = require("vm");

const [, , sourcePath, corpusJson] = process.argv;
const source = fs.readFileSync(sourcePath, "utf8");

const noop = () => {};
const sandbox = {
  document: {
    addEventListener: noop,
    documentElement: { lang: "en" },
    querySelectorAll: () => [],
    querySelector: () => null,
    getElementById: () => null,
    createElement: () => ({
      dataset: {},
      classList: { add: noop, remove: noop, toggle: noop },
      appendChild: noop,
      setAttribute: noop,
    }),
  },
  navigator: { language: "en" },
  localStorage: { getItem: () => null, setItem: noop },
  window: { addEventListener: noop, setTimeout: noop, clearTimeout: noop, innerWidth: 1200 },
  IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
  console,
};

// The port is `const ROUTER = (() => { ... })();` inside the page's closure.
// Find where it ends by its last statement, then publish it — the injection
// lands after the IIFE, still inside the closure where ROUTER is in scope.
const head = "return { decide, fold };";
const at = source.indexOf(head);
if (at === -1) throw new Error("the router port no longer ends with " + JSON.stringify(head));
const close = source.indexOf("})();", at);
if (close === -1) throw new Error("the router port's IIFE is not closed after its return");
const injected = source.slice(0, close + 5) + "\n  publishRouter(ROUTER);" + source.slice(close + 5);

let published = null;
sandbox.publishRouter = (value) => { published = value; };
vm.createContext(sandbox);
vm.runInContext(injected, sandbox);
if (!published || typeof published.decide !== "function") {
  throw new Error("publishRouter did not receive a router with decide()");
}

const corpus = JSON.parse(corpusJson);
const out = {};
for (const sentence of corpus) {
  const decision = published.decide(sentence);
  // Only skill and args are compared: the rule name is prose, and prose is
  // allowed to differ between the two implementations.
  out[sentence] = decision === null ? null : { skill: decision.skill, args: decision.args };
}
process.stdout.write(JSON.stringify(out));
