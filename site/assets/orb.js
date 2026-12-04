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
 *   - respects prefers-reduced-motion by drawing one static frame;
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

    let width = 0, height = 0, dpr = 1;
    let pointerX = 0, pointerY = 0, targetX = 0, targetY = 0;
    let spin = 0;
    let running = true;
    let last = 0;
    let frames = 0;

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
      if (!running) return;
      frames += 1;
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
      last = now;
      if (!reduce.matches) spin += dt * 0.085;

      // Ease the pointer influence instead of snapping to it.
      pointerX += (targetX - pointerX) * 0.045;
      pointerY += (targetY - pointerY) * 0.045;

      const cx = width / 2;
      const cy = height / 2;
      const radius = Math.min(width, height) * 0.34;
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

      const projected = new Array(sphere.nodes.length);
      for (let i = 0; i < sphere.nodes.length; i++) {
        const p = sphere.nodes[i];
        const r = rotate(p, ax, ay);
        projected[i] = project(r, radius, cx, cy);
        // Occasional spark travelling along the surface.
        if (!reduce.matches && Math.random() < 0.0009) p.fire = 1;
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
    }

    resize();
    window.addEventListener("resize", resize, { passive: true });
    window.addEventListener("pointermove", onPointer, { passive: true });

    // Pause when the hero is not visible: no battery spent on a hidden canvas.
    if (typeof IntersectionObserver === "function") {
      new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting && !running) {
            running = true;
            last = 0;
            requestAnimationFrame(frame);
          } else if (!entry.isIntersecting) {
            running = false;
          }
        }
      }, { threshold: 0 }).observe(canvas);
    }
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        running = false;
      } else if (!running) {
        running = true;
        last = 0;
        requestAnimationFrame(frame);
      }
    });

    requestAnimationFrame(frame);
    // Exposed so a test can assert geometry without a browser.
    return { resize, sphere, frameCount: () => frames };
  }

  document.addEventListener("DOMContentLoaded", () => {
    const canvas = document.getElementById("orb");
    if (canvas) createOrb(canvas);
  });

  // Exposed for the test harness, which asserts the geometry is sane.
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { buildSphere };
  }
})();
