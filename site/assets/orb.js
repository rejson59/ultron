/* A live geodesic sphere, drawn in 3D on a canvas.
 *
 * This is the same structure the logo was built from — points on a sphere,
 * joined to their nearest neighbours by great-circle arcs, lit from one side,
 * dust around it — but it is not a picture of that structure. It is the
 * structure: rotated every frame, projected with real perspective, with the
 * far side dimmed by depth and the near limb catching the key light.
 *
 * Design constraints:
 *   - no dependencies, no network, no WebGL (works on locked-down machines);
 *   - ~700 nodes, so an 8-year-old laptop holds 60 fps;
 *   - respects prefers-reduced-motion by slowing down, not by freezing;
 *   - stops when the tab is hidden or the hero scrolls out of view.
 *
 * Palette matches the mark: core (255,252,240), gold (255,197,96),
 * amber (226,156,46).
 * */

(() => {
  "use strict";

  const TAU = Math.PI * 2;
  const GOLDEN = Math.PI * (3 - Math.sqrt(5));

  // ── deterministic noise, so every visitor sees the same sphere ─────────
  function rng(seed) {
    let s = seed >>> 0;
    return () => {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  function buildSphere(count) {
    const nodes = [];
    for (let i = 0; i < count; i++) {
      // Fibonacci lattice: even coverage without clumping at the poles.
      const y = 1 - (i / (count - 1)) * 2;
      const radius = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = GOLDEN * i;
      nodes.push({
        x: Math.cos(theta) * radius,
        y,
        z: Math.sin(theta) * radius,
        fire: 0,
        phase: Math.random() * TAU,
      });
    }
    // Join each node to its three nearest neighbours.
    const edges = [];
    const seen = new Set();
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      const near = [];
      for (let j = 0; j < nodes.length; j++) {
        if (i === j) continue;
        const b = nodes[j];
        const dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z;
        const d2 = dx * dx + dy * dy + dz * dz;
        if (d2 < 0.062) near.push([d2, j]);
      }
      near.sort((p, q) => p[0] - q[0]);
      for (let k = 0; k < Math.min(4, near.length); k++) {
        const j = near[k][1];
        const key = i < j ? `${i}:${j}` : `${j}:${i}`;
        if (seen.has(key)) continue;
        seen.add(key);
        edges.push([i, j, near[k][0]]);
      }
    }
    return { nodes, edges };
  }

  function createOrb(canvas) {
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return null;

    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sphere = buildSphere(660);

    // Dust sitting outside the sphere, so it never looks like a halo painted on.
    const rand = rng(20251204);
    const dust = [];
    for (let i = 0; i < 260; i++) {
      const theta = rand() * TAU;
      const phi = Math.acos(2 * rand() - 1);
      const r = 1.12 + rand() * 0.55;
      dust.push({
        x: Math.sin(phi) * Math.cos(theta) * r,
        y: Math.cos(phi) * r,
        z: Math.sin(phi) * Math.sin(theta) * r,
        size: 0.4 + rand() * 1.5,
        twinkle: rand() * TAU,
      });
    }

    // Orbit rings: what actually reads as "alive" from across a room, far more
    // than a slow rotation does. Each has its own tilt and period.
    const rings = [
      { tilt: 0.42, yaw: 0.9, speed: 0.30, squash: 0.30, alpha: 0.30, r: 1.30 },
      { tilt: -1.05, yaw: 2.1, speed: -0.19, squash: 0.42, alpha: 0.22, r: 1.46 },
      { tilt: 1.48, yaw: -0.6, speed: 0.13, squash: 0.22, alpha: 0.16, r: 1.62 },
    ];
    const motes = [];
    for (let i = 0; i < 5; i++) {
      motes.push({ ring: i % rings.length, phase: (i / 5) * TAU, size: 1.3 + (i % 3) * 0.5 });
    }

    let width = 0, height = 0, dpr = 1;
    let pointerX = 0, pointerY = 0, targetX = 0, targetY = 0;
    let spin = 0;
    let running = false;
    let last = 0;
    let frames = 0;
    let breath = 0;
    let pulse = 0;
    let idle = 0;

    function resize() {
      const rect = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, Math.round(rect.width));
      height = Math.max(1, Math.round(rect.height));
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function project(p, radius, cx, cy) {
      // Simple perspective: the further back, the smaller and the dimmer.
      const scale = 3.2 / (3.2 + p.z * 0.85);
      return {
        x: cx + p.x * radius * scale,
        y: cy + p.y * radius * scale,
        depth: (p.z + 1) / 2,      // 0 far, 1 near
        scale,
      };
    }

    function rotate(p, ax, ay) {
      // Yaw around Y, then a shallow pitch around X.
      const cosY = Math.cos(ay), sinY = Math.sin(ay);
      const x1 = p.x * cosY - p.z * sinY;
      const z1 = p.x * sinY + p.z * cosY;
      const cosX = Math.cos(ax), sinX = Math.sin(ax);
      const y2 = p.y * cosX - z1 * sinX;
      const z2 = p.y * sinX + z1 * cosX;
      return { x: x1, y: y2, z: z2 };
    }

    function frame(now) {
      // The loop must not be able to die. Earlier this returned early when
      // `running` was false, and because only a pointermove could start it
      // again, the sphere froze for anyone who never moved the mouse inside the
      // hero — and stayed frozen after one scroll past it.
      if (!running) return;
      frames += 1;

      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
      last = now;

      // Always alive, with or without `prefers-reduced-motion`.

      // This was the real bug behind "it only moves when I move the mouse".
      // The old code wrapped the rotation in `if (!reduce.matches)`, so on any
      // machine with animation effects switched off — a common Windows
      // accessibility default, not an exotic setting — `spin` never advanced.
      // The one remaining thing that changed the picture was `pointerX * 0.7`
      // in the tilt, so the sphere appeared to respond to the mouse and to
      // nothing else. Reduced motion now means *slower*, never *frozen*.
      const calm = reduce.matches ? 0.25 : 1;
      spin += dt * 0.22 * calm;   // ~29 s per turn: visibly moving, not drifting
      // Breathing, so the motion is never a constant, machine-like rotation.
      breath = (Math.sin(now / 2600) * 0.08 + Math.sin(now / 6100) * 0.05) * calm;
      // A slow idle drift replaces the pointer when nobody is pointing.
      idle += dt;
      if (idle > 1.2) {
        targetX = Math.sin(now / 5200) * 0.45 + Math.sin(now / 1900) * 0.1;
        targetY = Math.cos(now / 7300) * 0.28;
      }

      // Ease toward the pointer (or the idle drift) instead of snapping.
      pointerX += (targetX - pointerX) * 0.045;
      pointerY += (targetY - pointerY) * 0.045;

      const cx = width / 2;
      const cy = height / 2;
      const radius = Math.min(width, height) * 0.34 * (1 + breath * 0.35);
      const ax = pointerY * 0.5 + Math.sin(now / 9000) * 0.06;
      const ay = spin + pointerX * 0.7;

      ctx.clearRect(0, 0, width, height);

      // Core: a soft warm point at the centre, the thing the mesh protects.
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius * 0.5);
      core.addColorStop(0, "rgba(255,252,240,0.95)");
      core.addColorStop(0.18, "rgba(255,214,140,0.55)");
      core.addColorStop(0.55, "rgba(226,156,46,0.14)");
      core.addColorStop(1, "rgba(226,156,46,0)");
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 0.5, 0, TAU);
      ctx.fill();

      // A wave leaving the core every few seconds: the clearest "this is alive"
      // signal on the page, and the one that still works on a frozen tab
      // thumbnail. `pulse` runs 0..1 and restarts.
      {
        pulse = (pulse + dt / 4.6) % 1;
        const wave = pulse * radius * 2.3;
        const fade = (1 - pulse) * (1 - pulse) * 0.5 * calm;
        ctx.strokeStyle = `rgba(255,214,140,${fade.toFixed(3)})`;
        ctx.lineWidth = 1.5 + (1 - pulse) * 2;
        ctx.beginPath();
        ctx.arc(cx, cy, wave, 0, TAU);
        ctx.stroke();
      }

      // Orbit rings, drawn behind the mesh so the sphere sits inside them.
      for (let i = 0; i < rings.length; i++) {
        const ring = rings[i];
        const phase = now / 1000 * ring.speed;
        ctx.strokeStyle = `rgba(255,197,96,${ring.alpha})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        const steps = 96;
        for (let k = 0; k <= steps; k++) {
          const a = (k / steps) * TAU;
          const rr = radius * ring.r;
          // A circle squashed to an ellipse and then turned on two axes.
          const ex = Math.cos(a) * rr;
          const ey = Math.sin(a) * rr * ring.squash;
          const cy2 = Math.cos(phase + ring.yaw), sy2 = Math.sin(phase + ring.yaw);
          const x1 = ex * cy2 - ey * sy2;
          const y1 = ex * sy2 + ey * cy2;
          const ct = Math.cos(ring.tilt), st = Math.sin(ring.tilt);
          const y2 = y1 * ct - 0 * st;
          const z2 = y1 * st;
          const p = project({ x: x1, y: y2, z: z2 }, radius, cx, cy);
          if (k === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y);
        }
        ctx.stroke();
      }

      // Motes riding the rings: bright, moving, impossible to miss.
      for (let i = 0; i < motes.length; i++) {
        const m = motes[i];
        const ring = rings[m.ring];
        const a = m.phase + now / 1000 * ring.speed * 2.2;
        const rr = radius * ring.r;
        const ex = Math.cos(a) * rr;
        const ey = Math.sin(a) * rr * ring.squash;
        const cy2 = Math.cos(ring.yaw), sy2 = Math.sin(ring.yaw);
        const x1 = ex * cy2 - ey * sy2;
        const y1 = ex * sy2 + ey * cy2;
        const ct = Math.cos(ring.tilt), st = Math.sin(ring.tilt);
        const p = project({ x: x1, y: y1 * ct, z: y1 * st }, radius, cx, cy);
        ctx.fillStyle = `rgba(255,252,240,${(0.45 + p.depth * 0.5).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, m.size, 0, TAU);
        ctx.fill();
      }

      const projected = new Array(sphere.nodes.length);
      for (let i = 0; i < sphere.nodes.length; i++) {
        const p = sphere.nodes[i];
        const r = rotate(p, ax, ay);
        projected[i] = project(r, radius, cx, cy);
        // Occasional spark travelling along the surface.
        if (Math.random() < 0.0009 * calm) p.fire = 1;
        p.fire = Math.max(0, p.fire - dt * 0.9);
      }

      // Edges first, back to front, so the near limb lies on top.
      const edges = sphere.edges;
      for (let i = 0; i < edges.length; i++) {
        const a = projected[edges[i][0]];
        const b = projected[edges[i][1]];
        const depth = (a.depth + b.depth) / 2;
        if (depth < 0.18) continue;                        // cull the far cap
        const alpha = 0.05 + depth * depth * 0.5;
        ctx.strokeStyle = `rgba(255,197,96,${alpha.toFixed(3)})`;
        ctx.lineWidth = depth * depth * 1.25;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
      }

      // Nodes: mostly small, a few burning.
      for (let i = 0; i < projected.length; i++) {
        const p = projected[i];
        if (p.depth < 0.2) continue;
        const node = sphere.nodes[i];
        const glow = node.fire;
        const size = 0.5 + p.depth * 1.1 + glow * 2.4;
        ctx.fillStyle = glow > 0.05
          ? `rgba(255,252,240,${(0.35 + glow * 0.65).toFixed(3)})`
          : `rgba(255,197,96,${(0.08 + p.depth * 0.45).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, size, 0, TAU);
        ctx.fill();
      }

      // Dust outside the sphere.
      for (let i = 0; i < dust.length; i++) {
        const d = dust[i];
        const r = rotate(d, ax * 0.6, ay * 0.5);
        const p = project(r, radius, cx, cy);
        if (p.depth < 0.15) continue;
        const twinkle = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(now / 1400 + d.twinkle));
        ctx.fillStyle = `rgba(255,224,168,${(0.10 + p.depth * 0.42 * twinkle).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, d.size * (0.6 + p.depth * 0.7), 0, TAU);
        ctx.fill();
      }

      // The limb: the near silhouette catches the light, which is what makes
      // a wireframe read as a solid object rather than a drawing.
      const rim = ctx.createRadialGradient(cx, cy, radius * 0.86, cx, cy, radius * 1.12);
      rim.addColorStop(0, "rgba(255,240,210,0)");
      rim.addColorStop(0.62, "rgba(255,236,200,0.20)");
      rim.addColorStop(1, "rgba(255,236,200,0)");
      ctx.fillStyle = rim;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 1.12, 0, TAU);
      ctx.fill();

      requestAnimationFrame(frame);
    }

    function onPointer(event) {
      const rect = canvas.getBoundingClientRect();
      targetX = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
      targetY = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
      // A hand on the mouse takes over from the idle drift immediately.
      idle = 0;
    }

    function start() {
      if (running) return;              // already looping; a second rAF would double the speed
      running = true;
      last = 0;
      requestAnimationFrame(frame);
    }

    function pause() {
      running = false;
    }

    resize();
    window.addEventListener("resize", resize, { passive: true });
    window.addEventListener("pointermove", onPointer, { passive: true });
    canvas.addEventListener("pointerleave", () => { idle = 2; }, { passive: true });

    // Pause only while genuinely off-screen, and — this is the part that was
    // wrong — resume when it comes back. `threshold: 0` fires on the first
    // pixel either way, and the old handler set running=true without ever
    // scheduling another frame, so returning to the hero showed a still image.
    if (typeof IntersectionObserver === "function") {
      new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) start();
          else pause();
        }
      }, { threshold: 0 }).observe(canvas);
    }

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) pause();
      else start();
    });

    start();
    // Exposed so a test can measure the transform directly. Comparing drawn
    // pixels is unreliable — the draw order changes between frames — but the
    // yaw and pitch are the motion a visitor actually perceives.
    return {
      resize,
      sphere,
      frameCount: () => frames,
      view: () => ({
        spin, breath, pulse, pointerX, pointerY,
        ax: pointerY * 0.5 + Math.sin(last / 9000) * 0.06,
        ay: spin + pointerX * 0.7,
      }),
    };
  }

  // Also exposed on the global so a test can inspect the running instance.
  document.addEventListener("DOMContentLoaded", () => {
    const canvas = document.getElementById("orb");
    if (!canvas) return;
    const orb = createOrb(canvas);
    if (typeof window !== "undefined") window.__ultronOrb = orb;
  });

  // Exposed for the test harness, which asserts the geometry is sane.
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { buildSphere };
  }
})();
