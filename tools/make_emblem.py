"""Procedural emblem generator — the site hero *is* the logo.

Why code and not a generated image: the emblem has to be one single structure,
so that the mark in the corner of the page and the big hero graphic are the
same object at different scales. A hand-drawn logo plus a separate hero image
always drift apart.

The structure is a "solar core": a dense luminous nucleus of curved filaments,
a warm golden aura, faint hexagonal lattice memory, thin orbital rings, and
thousands of gold particles with a few bright sparks. Warm palette on a very
dark, slightly warm background.

Everything is deterministic (fixed seed) so a rebuild is byte-stable, and the
output sizes are derived from one render:

    site/assets/ultron-emblem.png     2048²  full structure (hero)
    site/assets/ultron-logo.png       1024²  centre crop of the same render
    site/assets/ultron-logo-512.png    512²  same crop (PWA / og:image)
    src/ultron/gui/assets/ultron.png   256²  same crop (window icon)

Run:  python tools/make_emblem.py
"""

from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site" / "assets"
GUI = ROOT / "src" / "ultron" / "gui" / "assets"

S = 2048                 # working resolution
C = S / 2.0              # centre
SEED = 20251204

# ── palette: warm gold, not "tech blue" ────────────────────────────────────
BG = (7, 6, 5)           # near-black, faintly warm
CORE_HOT = (255, 252, 240)
GOLD = (255, 197, 96)
AMBER = (226, 156, 46)
DEEP = (150, 96, 22)


def _canvas(size: int) -> Image.Image:
    return Image.new("L", (size, size), 0)


def _screen_add(base: np.ndarray, layer: np.ndarray, colour, gain: float = 1.0) -> None:
    """Additive composite of an L-mask tinted by `colour`."""
    tint = np.array(colour, dtype=np.float32) / 255.0
    base += (layer[..., None] * tint[None, None, :]) * gain


def _blur(img: Image.Image, radius: float) -> np.ndarray:
    if radius <= 0:
        return np.asarray(img, dtype=np.float32) / 255.0
    return np.asarray(img.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.0


# ── 1. filaments ───────────────────────────────────────────────────────────
def draw_filaments(rng: random.Random) -> tuple[np.ndarray, np.ndarray]:
    """Long curling light-streaks (outer) + short chaotic ones (inner)."""
    outer = _canvas(S)
    inner = _canvas(S)
    d_out = ImageDraw.Draw(outer)
    d_in = ImageDraw.Draw(inner)

    R = C * 0.94

    # Outer: magnetic-field-like arcs bending away from the centre.
    for _ in range(150):
        theta = rng.uniform(0, math.tau)
        r0 = rng.uniform(0.02, 0.30) * R
        span = rng.uniform(0.18, 0.55) * R
        curl = rng.gauss(0.0, 0.30)
        steps = rng.randint(26, 60)
        width = 1 if rng.random() < 0.72 else 2
        value = int(rng.uniform(18, 64))
        pts = []
        for i in range(steps):
            t = i / (steps - 1)
            r = r0 + span * t
            a = theta + curl * (t ** 1.6) + 0.06 * math.sin(t * 5.0 + theta)
            pts.append((C + r * math.cos(a), C + r * math.sin(a)))
        d_out.line(pts, fill=value, width=width, joint="curve")

    # Inner: dense, bright, tangled — the nucleus.
    for _ in range(150):
        theta = rng.uniform(0, math.tau)
        r0 = rng.uniform(0.0, 0.10) * R
        span = rng.uniform(0.03, 0.26) * R
        curl = rng.gauss(0.0, 1.9)
        steps = rng.randint(10, 26)
        width = 1 if rng.random() < 0.55 else 2
        value = int(rng.uniform(40, 130))
        pts = []
        for i in range(steps):
            t = i / (steps - 1)
            r = r0 + span * t
            a = theta + curl * t
            pts.append((C + r * math.cos(a), C + r * math.sin(a)))
        d_in.line(pts, fill=value, width=width, joint="curve")

    return _blur(outer, 1.1), _blur(inner, 0.8)


# ── 2. core bloom ──────────────────────────────────────────────────────────
def draw_glow() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Three falloffs: pinpoint, hot core, wide aureole."""
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    r = np.sqrt((xx - C) ** 2 + (yy - C) ** 2) / C

    point = np.exp(-(r / 0.010) ** 2)
    hot = np.exp(-(r / 0.055) ** 2) * 0.70
    aura = np.exp(-(r / 0.26) ** 2) * 0.34 + np.exp(-(r / 0.62) ** 2) * 0.075
    return point, hot, aura


# ── 3. particles ───────────────────────────────────────────────────────────
def draw_particles(rng: random.Random) -> tuple[np.ndarray, np.ndarray]:
    """Fine dust everywhere + a few bright four-point sparks."""
    dust = _canvas(S)
    spark = _canvas(S)
    d_dust = ImageDraw.Draw(dust)
    d_spark = ImageDraw.Draw(spark)

    R = C * 0.98
    for _ in range(4200):
        # density falls off with radius, but the halo reaches the edges
        u = rng.random() ** 1.7
        r = u * R
        a = rng.uniform(0, math.tau)
        x = C + r * math.cos(a)
        y = C + r * math.sin(a)
        jitter = rng.uniform(1.4, 3.4)
        value = int(max(14, min(255, 250 * (1.0 - u) ** 1.4 + rng.uniform(0, 45))))
        d_dust.ellipse([x - jitter, y - jitter, x + jitter, y + jitter], fill=value)

    for _ in range(120):
        u = rng.random() ** 2.1
        r = u * R * 0.92
        a = rng.uniform(0, math.tau)
        x = C + r * math.cos(a)
        y = C + r * math.sin(a)
        size = rng.uniform(1.6, 3.4)
        bright = int(rng.uniform(170, 255))
        # four-point star: a dot plus two tapered spikes
        d_spark.ellipse([x - size, y - size, x + size, y + size], fill=bright)
        spike = size * rng.uniform(5.0, 13.0)
        d_spark.line([(x - spike, y), (x + spike, y)], fill=int(bright * 0.42), width=1)
        d_spark.line([(x, y - spike), (x, y + spike)], fill=int(bright * 0.42), width=1)

    return _blur(dust, 1.5), _blur(spark, 2.6)


# ── 3b. geodesic mesh: the "intelligence" reads as structure ──────────────
def draw_mesh() -> np.ndarray:
    """A tilted Fibonacci sphere, wireframe-only.

    This is the piece that stops the emblem from being a generic glow: the
    nodes are evenly distributed by the golden angle, which looks engineered
    rather than random, and the connecting arcs run along the surface so the
    eye reads a solid object made of light.
    """
    mesh = _canvas(S)
    d = ImageDraw.Draw(mesh)

    n = 700
    ga = math.pi * (3.0 - math.sqrt(5.0))
    tilt = math.radians(-18.0)
    yaw = math.radians(24.0)
    radius = C * 0.585

    pts3 = []
    for i in range(n):
        y = 1 - (i / (n - 1)) * 2
        r = math.sqrt(max(0.0, 1 - y * y))
        th = ga * i
        x, z = math.cos(th) * r, math.sin(th) * r
        # tilt around X, then yaw around Y
        y2 = y * math.cos(tilt) - z * math.sin(tilt)
        z2 = y * math.sin(tilt) + z * math.cos(tilt)
        x2 = x * math.cos(yaw) + z2 * math.sin(yaw)
        z3 = -x * math.sin(yaw) + z2 * math.cos(yaw)
        pts3.append((x2, y2, z3))

    projected = []
    for x, y, z in pts3:
        depth = 0.72 + 0.28 * (z + 1) / 2      # front brighter, back dimmer
        projected.append((C + x * radius, C + y * radius, depth))

    # Neighbours are found on the *sphere* (angular distance), so arcs follow
    # the surface instead of cutting through the volume — like a real geodesic
    # dome. Lines are drawn brighter than the nodes: the lattice has to read as
    # a connected structure, not a cloud of dots.
    for i, (x, y, z) in enumerate(pts3):
        best = []
        for j, (x2, y2, z2) in enumerate(pts3):
            if j == i:
                continue
            dd = (x - x2) ** 2 + (y - y2) ** 2 + (z - z2) ** 2
            best.append((dd, j))
        best.sort()
        for dd, j in best[:3]:
            if math.sqrt(dd) > 0.185:
                continue
            if z < -0.10 and pts3[j][2] < -0.10:
                continue                        # back hemisphere stays dark
            x1, y1, depth_a = projected[i]
            x2, y2, depth_b = projected[j]
            depth = (depth_a + depth_b) / 2
            value = int(232 * (0.34 + 0.66 * depth))
            d.line([(x1, y1), (x2, y2)], fill=max(30, min(255, value)), width=1)

    # Nodes: smaller than the line brightness, so they punctuate rather than blur.
    for x, y, depth in projected:
        if depth < 0.48:
            continue
        r = 1.1 + 1.5 * depth
        d.ellipse([x - r, y - r, x + r, y + r], fill=int(175 * depth))

    return _blur(mesh, 1.1)


def draw_rim() -> np.ndarray:
    """Bright limb where a sphere seen edge-on would catch the light."""
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    x = (xx - C) / C
    y = (yy - C) / C
    r = np.sqrt(x * x + y * y)
    limb = np.exp(-(((r - 0.585) / 0.020) ** 2))
    # only the upper-left arc is lit, like a key light
    ang = np.arctan2(y, x)
    key = np.clip(0.35 + 0.65 * np.cos(ang + 2.4), 0, 1) ** 1.4
    return np.clip(limb * key, 0, 1)


# ── 4. orbital rings ───────────────────────────────────────────────────────
def draw_rings(rng: random.Random) -> np.ndarray:
    """Thin tilted ellipses, alpha varying along the arc."""
    total = np.zeros((S, S), dtype=np.float32)
    for _ in range(4):
        ring = _canvas(S)
        d = ImageDraw.Draw(ring)
        rad = rng.uniform(0.50, 0.95) * C
        squash = rng.uniform(0.34, 0.72)
        tilt = rng.uniform(0, math.pi)
        d.ellipse([C - rad, C - rad * squash, C + rad, C + rad * squash], outline=255, width=1)

        ring_np = np.asarray(ring, dtype=np.float32) / 255.0
        yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
        ang = np.arctan2(yy - C, xx - C) - tilt
        # brightest where the ring is "edge-on" to the light
        shading = 0.25 + 0.75 * np.clip(np.cos(ang * 1.0 + rng.uniform(0, 3)), 0, 1) ** 2
        total += ring_np * shading * rng.uniform(0.55, 1.0)
    return np.clip(total, 0, 1)


# ── 5. hexagonal memory lattice ────────────────────────────────────────────
def draw_lattice() -> np.ndarray:
    """A barely-visible hex grid: the structure the filaments organise around."""
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    x = (xx - C) / C
    y = (yy - C) / C
    r = np.sqrt(x * x + y * y)

    # pointy-top hex grid
    size = 0.058
    qx = x / (size * 1.5)
    qy = (y - (qx % 2) * 0.5 * math.sqrt(3) * size * 100 / 100) / (size * math.sqrt(3))
    fx = np.abs(qx - np.round(qx))
    fy = np.abs(qy - np.round(qy))

    # distance to the nearest hex edge, approximated in grid space
    edge = np.minimum(0.5 - fx, 0.5 - fy)
    lines = np.exp(-((edge / 0.012) ** 2))
    band = np.exp(-((r - 0.46) / 0.30) ** 2) * np.exp(-(r / 0.78) ** 2)
    return np.clip(lines * band * 0.55, 0, 1)


# ── 6. diffraction rings + vignette + grain ────────────────────────────────
def draw_diffraction() -> np.ndarray:
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    r = np.sqrt((xx - C) ** 2 + (yy - C) ** 2) / C
    rings = np.zeros_like(r)
    for centre, width, gain in ((0.20, 0.012, 0.5), (0.31, 0.010, 0.34), (0.44, 0.014, 0.2)):
        rings += gain * np.exp(-(((r - centre) / width) ** 2))
    return np.clip(rings, 0, 1)


def vignette(rgb: np.ndarray) -> np.ndarray:
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    r = np.sqrt((xx - C) ** 2 + (yy - C) ** 2) / C
    fall = np.clip(1.0 - 0.42 * np.clip((r - 0.35) / 0.75, 0, 1) ** 1.5, 0, 1)
    return rgb * fall[..., None]


def bloom(rgb: np.ndarray) -> np.ndarray:
    """Cheap two-scale bloom: blur bright areas and add them back."""
    bright = np.clip(rgb - 0.45, 0, None)
    small = np.asarray(
        Image.fromarray((np.clip(bright, 0, 1) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(6)),
        dtype=np.float32,
    ) / 255.0
    large = np.asarray(
        Image.fromarray((np.clip(bright, 0, 1) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(26)),
        dtype=np.float32,
    ) / 255.0
    return rgb + small * 0.75 + large * 1.05


def tone(rgb: np.ndarray) -> np.ndarray:
    """Soft shoulder, then a gentle contrast S-curve. No clipping halos."""
    out = rgb / (1.0 + rgb * 0.55)
    out = np.clip(out, 0, 1)
    return out ** 0.82


def build() -> Image.Image:
    rng = random.Random(SEED)
    rgb = np.zeros((S, S, 3), dtype=np.float32)
    rgb += np.array(BG, dtype=np.float32) / 255.0

    fil_out, fil_in = draw_filaments(rng)
    mesh = draw_mesh()
    rim = draw_rim()
    dust, spark = draw_particles(rng)
    rings = draw_rings(rng)
    lattice = draw_lattice()
    diffr = draw_diffraction()
    point, hot, aura = draw_glow()

    # Warm envelope: everything is tinted along a gold→amber ramp.
    _screen_add(rgb, aura, DEEP, 0.62)
    _screen_add(rgb, diffr, AMBER, 0.30)
    _screen_add(rgb, lattice, AMBER, 0.22)
    _screen_add(rgb, rings, GOLD, 0.62)
    _screen_add(rgb, mesh, GOLD, 1.15)
    _screen_add(rgb, rim, CORE_HOT, 0.95)
    _screen_add(rgb, fil_out, GOLD, 0.40)
    _screen_add(rgb, fil_in, CORE_HOT, 0.55)
    _screen_add(rgb, dust, GOLD, 0.62)
    _screen_add(rgb, hot, GOLD, 0.85)
    _screen_add(rgb, point, CORE_HOT, 1.0)
    _screen_add(rgb, spark, CORE_HOT, 1.0)

    rgb = bloom(rgb)
    rgb = vignette(rgb)
    rgb = tone(rgb)

    # Fine grain kills banding in the wide gradient and reads as "film".
    noise = np.random.default_rng(SEED).normal(0, 0.0075, (S, S, 1)).astype(np.float32)
    rgb = np.clip(rgb + noise, 0, 1)

    return Image.fromarray((rgb * 255).astype(np.uint8), "RGB")


def crop_centre(image: Image.Image, fraction: float, size: int) -> Image.Image:
    """The logo is literally the middle of the hero — never a separate drawing."""
    side = int(image.width * fraction)
    left = (image.width - side) // 2
    top = (image.height - side) // 2
    return image.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)


def main() -> None:
    SITE.mkdir(parents=True, exist_ok=True)
    GUI.mkdir(parents=True, exist_ok=True)

    emblem = build()

    # The hero is photographic in nature (wide gradients, bloom), so JPEG is
    # the honest format: an optimised PNG of the same frame is ~4.9 MB.
    emblem.resize((1600, 1600), Image.LANCZOS).save(
        SITE / "ultron-emblem.jpg", "JPEG", quality=88, optimize=True, progressive=True
    )

    # The mark itself is the same render, centre-cropped. Two sizes: one for
    # the page, one small enough for a 28 px nav slot.
    logo = crop_centre(emblem, 0.60, 512)
    logo.save(SITE / "ultron-logo.png", optimize=True)
    logo.resize((256, 256), Image.LANCZOS).save(SITE / "ultron-logo-256.png", optimize=True)
    crop_centre(emblem, 0.60, 96).save(SITE / "ultron-logo-96.png", optimize=True)

    # App icon: the exact same crop, so the window icon and the web mark are
    # never two different pictures.
    icon = crop_centre(emblem, 0.60, 256)
    icon.save(GUI / "ultron.png", optimize=True)

    web = ROOT / "src" / "ultron" / "web"
    if web.is_dir():
        crop_centre(emblem, 0.60, 192).save(web / "icon-192.png", optimize=True)
        crop_centre(emblem, 0.60, 512).save(web / "icon-512.png", optimize=True)

    for path in sorted(ROOT.glob("site/assets/ultron-*")) + [GUI / "ultron.png"]:
        print(f"{path.relative_to(ROOT)}  {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
