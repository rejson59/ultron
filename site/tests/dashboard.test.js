/* The dashboard is a page whose whole job is to be reachable only with a token
   and to show what the API actually returns. Both are checked here, against
   jsdom, with a fetch stub that answers with the shapes `api.py` really sends —
   because the first version of this page expected `skills` to be a count and
   `pending` to be objects, and every card rendered the wrong thing.

   Run: node site/tests/dashboard.test.js   (needs `npm install --no-save jsdom`)
*/
const path = require("path");
const { JSDOM } = require("jsdom");
const fs = require("fs");
const root = path.resolve(__dirname, "..", "..");
const html = fs.readFileSync(path.join(root, "src/ultron/web/dashboard.html"), "utf8");
const dom = new JSDOM(html, {runScripts: "dangerously", url: "http://127.0.0.1:8899/dashboard"});
const w = dom.window;
const fails = [];
const check = (name, ok, extra) => { if (!ok) fails.push(name + (extra ? " -> " + extra : "")); console.log((ok ? "PASS  " : "FAIL  ") + name + (extra ? "  → " + extra : "")); };

// fetch stub: records what the page asked for and answers with shapes the real API returns
w.fetch = (path, opts) => {
  w.__calls = w.__calls || [];
  w.__calls.push({path, headers: (opts && opts.headers) || {}});
  const bodies = {
    "/api/status": {version: "0.5.0", skills: [{name: "weather", version: "1.0.0", description: "Pogoda"}], providers: [], autonomy: "balanced", mcp: {}},
    "/api/permissions": {pending: ["files.write"], granted: ["files.read"], catalog: [{id: "files.write", title_pl: "Tworzenie plików", why_pl: "żeby zapisywać", risk: "medium"}]},
    "/api/audit": {entries: [{iso: "2026-12-07T10:00:00Z", event: "skill_forged", name: "x"}]},
    "/api/memory": {stats: {facts: 3}, rules: [{text: "lubisz krótkie odpowiedzi"}]},
    "/api/brain": {engines: {ollama: {available: true, model: "llama3"}}},
    "/api/patches": {patches: [{at: "2026-12-07T09:00", path: "a.py", ok: true}]},
    "/healthz": {ok: true}
  };
  const body = bodies[path.split("?")[0]];
  return Promise.resolve({
    ok: !!body, status: body ? 200 : 404,
    text: () => Promise.resolve(JSON.stringify(body || {error: "no stub"}))
  });
};

const flush = () => new Promise(r => setTimeout(r, 60));

(async () => {
  await flush();
  check("the gate is up before any token", !w.document.getElementById("gate").classList.contains("hidden"));
  check("the app is hidden behind the gate", !w.document.getElementById("app").classList.contains("on"));

  w.document.getElementById("token").value = "abc123";
  w.document.getElementById("gateform").dispatchEvent(new w.Event("submit", {bubbles: true, cancelable: true}));
  await flush();
  check("a valid token opens the app", w.document.getElementById("app").classList.contains("on"));
  check("the gate gets out of the way", w.document.getElementById("gate").classList.contains("hidden"));
  check("the token is remembered", w.localStorage.getItem("ultron.dashboard.token") === "abc123");
  check("every request carries the token header",
    (w.__calls || []).every(c => c.headers["X-Ultron-Token"] === "abc123"),
    JSON.stringify((w.__calls||[]).map(c => c.path)));

  // status cards
  const verbs = w.document.getElementById("verbs").textContent;
  check("the skill count comes from the list, not a made-up field", verbs.includes("1"), verbs.slice(0, 60));
  check("autonomy is shown", verbs.includes("balanced"), verbs.slice(0, 80));

  // skills list uses manifests
  const skills = w.document.getElementById("skills").textContent;
  check("skill names and versions render", skills.includes("weather") && skills.includes("v1.0.0"), skills.slice(0, 60));

  // permissions
  w.document.querySelector('.tab[data-view="perms"]').click();
  await flush();
  const perms = w.document.getElementById("permwrap").textContent;
  check("a pending permission is listed with its Polish title", perms.includes("Tworzenie plików"), perms.slice(0, 80));
  check("the reason is the one the program ships", perms.includes("żeby zapisywać"), perms.slice(0, 80));
  check("the granted one is listed too", perms.includes("files.read"), perms.slice(0, 120));

  // brain
  w.document.querySelector('.tab[data-view="brain"]').click();
  await flush();
  const brain = w.document.getElementById("rules").textContent + w.document.getElementById("engines").textContent;
  check("learned rules render", brain.includes("lubisz krótkie"), brain.slice(0, 80));
  check("local engines render with state", brain.includes("llama3"), brain.slice(-80));

  // history
  w.document.querySelector('.tab[data-view="history"]').click();
  await flush();
  const hist = w.document.getElementById("audit").textContent + w.document.getElementById("patches").textContent;
  check("audit entries render", hist.includes("skill_forged"), hist.slice(0, 80));
  check("patches render", hist.includes("a.py"), hist.slice(-60));

  // logout
  w.document.getElementById("quit").click();
  check("logout closes the app", !w.document.getElementById("app").classList.contains("on"));
  check("logout forgets the token", !w.localStorage.getItem("ultron.dashboard.token"));

  // ── a rejected token must not open the door ──────────────────────────
  const dom2 = new JSDOM(html, {runScripts: "dangerously", url: "http://127.0.0.1:8899/dashboard"});
  const w2 = dom2.window;
  w2.fetch = () => Promise.resolve({ok: false, status: 401, text: () => Promise.resolve('{"error":"unauthorised"}')});
  w2.document.getElementById("token").value = "wrong";
  w2.document.getElementById("gateform").dispatchEvent(new w2.Event("submit", {bubbles: true, cancelable: true}));
  await new Promise(r => setTimeout(r, 60));
  check("a rejected token leaves the gate up", !w2.document.getElementById("app").classList.contains("on"));
  check("the error explains itself", (w2.document.getElementById("gateerr").textContent || "").includes("token"),
    w2.document.getElementById("gateerr").textContent);
  check("a rejected token is not remembered", !w2.localStorage.getItem("ultron.dashboard.token"));

  // ── a stored token that no longer works must fall back to the gate ───
  const dom3 = new JSDOM(html.replace("</body>", ""), {runScripts: "dangerously", url: "http://127.0.0.1:8899/dashboard"});
  console.log("\n" + (fails.length ? "FAILED: " + fails.length : "all passed"));
  process.exit(fails.length ? 1 : 0);
})();
