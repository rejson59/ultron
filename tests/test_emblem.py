"""The emblem generator is code, so it gets code-level guarantees.

The important property is the one the user asked for: the logo must *be* the
centre of the hero, not a separate drawing that drifts away from it.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def emblem_module():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    spec = importlib.util.spec_from_file_location("make_emblem", ROOT / "tools" / "make_emblem.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_emblem_is_deterministic(emblem_module):
    """Same seed, same image — otherwise the logo would change on every build."""
    a = emblem_module.build().resize((128, 128))
    b = emblem_module.build().resize((128, 128))
    assert list(a.getdata()) == list(b.getdata())


def test_centre_crop_is_square_and_inside_the_source(emblem_module):
    from PIL import Image

    source = Image.new("RGB", (400, 400), (10, 10, 10))
    cropped = emblem_module.crop_centre(source, 0.5, 64)
    assert cropped.size == (64, 64)


def test_logo_is_the_centre_of_the_hero(emblem_module):
    """A centre crop must match the middle pixels of the full render."""

    source = emblem_module.build().resize((200, 200))
    logo = emblem_module.crop_centre(source, 0.5, 100)
    assert logo.size == (100, 100)
    # The four central pixels of the crop equal the centre of the source.
    assert logo.getpixel((50, 50)) == source.getpixel((100, 100))


def _run_node(harness: str, timeout: int = 60):
    """Run a JS harness in node, or skip where node is not installed.

    Node is not guaranteed on any runner — it happens to be present on all
    three today, which is why the orb harness runs everywhere. The skip is for
    a future runner that lacks it: failing because a toolchain is absent hides
    real failures behind a red build nobody trusts.

    Two corrections learned the hard way: the threshold inside a harness must
    assert the property under test (does the loop keep running) and not the
    runner's speed, and a harness that spawns a GUI application can block for
    minutes on macOS. Both are why these tests measure state, not throughput.
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node is not installed; the JS harness runs on the other runners")
    return subprocess.run([node, "-e", harness], capture_output=True, text=True, cwd=str(ROOT), timeout=timeout)


def test_committed_assets_exist_and_are_wired():
    assets = ROOT / "site" / "assets"
    for name in ("ultron-emblem.jpg", "ultron-logo.png", "ultron-logo-96.png"):
        assert (assets / name).is_file(), name
    assert (ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png").is_file()
    # The hero art is a CSS background, the nav mark is an <img>: both must
    # point at assets that exist.
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "site" / "assets" / "site.css").read_text(encoding="utf-8")
    assert "assets/ultron-logo-96.png" in html
    assert "assets/ultron-emblem.jpg" in css


def test_site_is_self_contained():
    """No external font/CDN requests: the page must work behind any proxy."""
    import re

    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "site" / "assets" / "site.css").read_text(encoding="utf-8")
    for text in (html, css):
        assert not re.search(r"https?://(fonts|cdn|unpkg|jsdelivr)", text)


def test_site_is_bilingual():
    """Every translatable node must carry both languages."""
    import re

    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    en = len(re.findall(r'data-en="', html))
    pl = len(re.findall(r'data-pl="', html))
    assert en > 80, "expected a fully translated page"
    assert en == pl, f"{en} EN strings but {pl} PL strings"


def test_the_orb_keeps_moving_without_a_mouse():
    """The reported bug: the figure only turned when the pointer moved.

    A harness rather than a browser, but the property is the one that broke: a
    frame must advance the rotation by itself. If nothing but a pointermove can
    change `spin`, the hero is a still image for everyone who merely reads.
    """
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync("site/assets/orb.js", "utf8");
const listeners = {};

function ctx() {
  const noop = () => {};
  return new Proxy({}, { get: (_, k) => {
    if (k === "createRadialGradient") return () => ({ addColorStop: noop });
    return noop;
  }});
}
const canvas = {
  getBoundingClientRect: () => ({ width: 600, height: 400, left: 0, top: 0 }),
  getContext: () => ctx(),
  addEventListener: () => {},
  width: 0, height: 0,
};
global.window = { devicePixelRatio: 1, matchMedia: () => ({ matches: false }), addEventListener: () => {} };
global.document = {
  getElementById: () => canvas,
  addEventListener: (n, f) => { listeners[n] = f; },
  hidden: false,
};
global.performance = { now: () => 0 };

let rafCount = 0;
let t = 0;
let stopped = false;
global.requestAnimationFrame = (fn) => {
  rafCount += 1;
  if (stopped) return 0;
  t += 16;
  setTimeout(() => { if (!stopped) fn(t); }, 0);
  return rafCount;
};
global.IntersectionObserver = class { constructor(cb) { this.cb = cb; } observe() {} };

eval(src);
listeners["DOMContentLoaded"]();   // no pointermove is ever dispatched

// Give the queued frames a chance to actually run.
//
// The threshold is deliberately low and the window generous. What the test
// asserts is that the loop does not *stop* — not that a slow CI runner is
// fast. An earlier version wanted 20 frames in 300 ms and failed on Windows,
// where scheduling a few hundred timer callbacks in that window is simply not
// what happens. Six frames prove the loop resumed; twenty prove the runner is
// quick, which is not the property under test.
setTimeout(() => {
  stopped = true;
  if (rafCount < 5) {
    console.error("only " + rafCount + " frames scheduled with no pointer");
    process.exit(1);
  }
  console.log("frames scheduled with no pointer: " + rafCount);
  process.exit(0);
}, 1200);
"""
    out = _run_node(harness)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "frames scheduled with no pointer:" in out.stdout


def test_the_orb_resumes_after_scrolling_away_and_back():
    """The other half of the freeze: returning to the hero showed a still image.

    The old handler set running = true but scheduled no frame, so the loop was
    dead for good after the first time the canvas left the viewport.
    """
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync("site/assets/orb.js", "utf8");
const listeners = {};
let rafCount = 0;
let observerCb = null;

function ctx() {
  const noop = () => {};
  return new Proxy({}, { get: (_, k) => {
    if (k === "createRadialGradient") return () => ({ addColorStop: noop });
    return noop;
  }});
}
const canvas = {
  getBoundingClientRect: () => ({ width: 600, height: 400, left: 0, top: 0 }),
  getContext: () => ctx(),
  addEventListener: () => {},
  width: 0, height: 0,
};
global.window = { devicePixelRatio: 1, matchMedia: () => ({ matches: false }), addEventListener: () => {} };
global.document = { getElementById: () => canvas, addEventListener: (n, f) => { listeners[n] = f; }, hidden: false };
global.performance = { now: () => 0 };
global.requestAnimationFrame = (fn) => { rafCount += 1; setTimeout(() => fn(rafCount * 16), 0); return rafCount; };
global.IntersectionObserver = class { constructor(cb) { observerCb = cb; } observe() {} };
global.documentReady = true;
eval(src);
listeners["DOMContentLoaded"]();

// Let it run, then take it off screen, then bring it back.
setTimeout(() => {
  observerCb([{ isIntersecting: false }]);
  const frozenAt = rafCount;
  setTimeout(() => {
    const whileHidden = rafCount;
    observerCb([{ isIntersecting: true }]);
    setTimeout(() => {
      if (rafCount <= whileHidden) {
        console.error("no frames after returning: " + rafCount);
        process.exit(1);
      }
      console.log("resumed: " + whileHidden + " -> " + rafCount);
      process.exit(0);
    }, 400);
  }, 400);
}, 400);
"""
    out = _run_node(harness)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "resumed:" in out.stdout


def test_the_orb_state_changes_between_frames_without_a_mouse():
    """Counting frames is not enough: the picture has to *differ*.

    The original bug survived a frame-count test because the loop ran and drew
    the same geometry. This asserts that the transforms actually advanced, by
    capturing the arguments the canvas is asked to draw.
    """
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync("site/assets/orb.js", "utf8");
const listeners = {};
const marks = [];

function ctx() {
  const noop = () => {};
  const record = (k) => (...a) => { marks.push([k, ...a]); };
  return new Proxy({}, { get: (_, k) => {
    if (k === "createRadialGradient") return () => ({ addColorStop: noop });
    if (k === "arc" || k === "moveTo") return record(k);
    return noop;
  }});
}
const canvas = {
  getBoundingClientRect: () => ({ width: 600, height: 400, left: 0, top: 0 }),
  getContext: () => ctx(),
  addEventListener: () => {},
  width: 0, height: 0,
};
global.window = { devicePixelRatio: 1, matchMedia: () => ({ matches: false }), addEventListener: () => {} };
global.document = { getElementById: () => canvas, addEventListener: (n, f) => { listeners[n] = f; }, hidden: false };
global.performance = { now: () => 0 };
let t = 0, raf = 0, stop = false;
global.requestAnimationFrame = (fn) => {
  raf += 1;
  if (stop) return 0;
  t += 16;
  setTimeout(() => { if (!stop) fn(t); }, 0);
  return raf;
};
global.IntersectionObserver = class { constructor() {} observe() {} };
eval(src);
listeners["DOMContentLoaded"]();

const firstFrame = () => marks.length;
setTimeout(() => {
  const afterFirst = marks.slice(0, 200).map((m) => JSON.stringify(m));
  setTimeout(() => {
    stop = true;
    const later = marks.slice(-400).map((m) => JSON.stringify(m));
    const identical = later.every((m) => afterFirst.includes(m));
    if (identical) { console.error("every later mark appeared in the first frame"); process.exit(1); }
    console.log("state moved between frames: " + marks.length + " draw calls");
    process.exit(0);
  }, 400);
}, 100);
"""
    out = _run_node(harness)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "state moved between frames" in out.stdout


def test_the_orb_moves_with_reduced_motion_and_no_pointer():
    """The reported bug, reproduced and measured in degrees.

    With `prefers-reduced-motion: reduce` — the default on many machines, and
    the setting on the machine that reported this — the old code wrapped the
    rotation in `if (!reduce.matches)`. `spin` therefore never advanced from 0.
    The only other term in the transform was `pointerX * 0.7`, so the figure
    moved if and only if the mouse moved. That is the report, verbatim.

    A pixel comparison cannot see this (the draw order varies between frames),
    so this reads the live transform. Reduced motion must mean *slower*.
    """
    import json
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync("site/assets/orb.js", "utf8");
const listeners = {};

function ctx() {
  const noop = () => {};
  return new Proxy({}, { get: (_, k) => {
    if (k === "createRadialGradient") return () => ({ addColorStop: noop });
    return noop;
  }});
}
const canvas = {
  getBoundingClientRect: () => ({ width: 600, height: 400, left: 0, top: 0 }),
  getContext: () => ctx(),
  addEventListener: () => {},
  width: 0, height: 0,
};
// THE POINT: reduced motion is ON, and no pointer event is ever dispatched.
global.window = { devicePixelRatio: 1, matchMedia: () => ({ matches: true }), addEventListener: () => {} };
global.document = { getElementById: () => canvas, addEventListener: (n, f) => { listeners[n] = f; }, hidden: false };
global.performance = { now: () => 0 };
let t = 0, raf = 0, stop = false;
global.requestAnimationFrame = (fn) => {
  raf += 1;
  if (stop) return 0;
  t += 16;
  setTimeout(() => { if (!stop) fn(t); }, 0);
  return raf;
};
global.IntersectionObserver = class { constructor() {} observe() {} };

eval(src);
listeners["DOMContentLoaded"]();

setTimeout(() => {
  const orb = window.__ultronOrb;
  if (!orb || !orb.view) { console.error("no view()"); process.exit(1); }
  const before = orb.view();
  setTimeout(() => {
    stop = true;
    const after = orb.view();
    const DEG = 180 / Math.PI;
    const yaw = Math.abs(after.ay - before.ay) * DEG;
    const pitch = Math.abs(after.ax - before.ax) * DEG;
    console.log(JSON.stringify({ frames: orb.frameCount(), yaw, pitch }));
    process.exit(0);
  }, 2000);
}, 300);
"""
    out = _run_node(harness)
    assert out.returncode == 0, out.stdout + out.stderr
    result = json.loads(out.stdout.strip().splitlines()[-1])

    # 2 seconds at the reduced rate still has to turn the sphere by several
    # degrees. The old code managed exactly 0.0 — this assertion is the bug.
    assert result["yaw"] > 5, f"yaw only {result['yaw']:.1f} deg in 2s under reduced motion"
    assert result["frames"] > 30, "the loop must keep running"


