// Animated sky from the infiniterra.live landing page (its static/app.js).
(() => {
  "use strict";
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  const canvas = document.getElementById("sky");
  const ctx = canvas.getContext("2d", { alpha: true });
  let W = 0, H = 0, DPR = 1, stars = [], flow = [], meteors = [], raf = 0, last = 0;

  const KNOWN = [[143, 227, 255], [63, 180, 240], [70, 196, 106]];
  const BEYOND = [[255, 111, 125], [255, 200, 97], [201, 140, 255]];

  const rand = (a, b) => a + Math.random() * (b - a);
  const pick = (arr) => arr[(Math.random() * arr.length) | 0];

  function resize() {
    DPR = Math.min(window.devicePixelRatio || 1, 2);
    W = window.innerWidth;
    H = window.innerHeight;
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    const starCount = Math.min(320, Math.round((W * H) / 5200));
    stars = Array.from({ length: starCount }, () => ({
      x: Math.random() * W,
      y: Math.random() * H * 0.86,
      r: Math.random() < 0.08 ? rand(1.2, 1.9) : rand(0.3, 1.1),
      p: Math.random() * Math.PI * 2,
      s: rand(0.4, 1.6),
      c: Math.random() < 0.5 ? "205,241,255" : Math.random() < 0.5 ? "255,240,194" : "255,255,255",
    }));
    const flowCount = W < 640 ? 140 : 260;
    flow = Array.from({ length: flowCount }, () => ({
      t: Math.random() * Math.PI * 2,
      v: rand(0.06, 0.16),
      off: rand(-1, 1),
      r: rand(0.6, 2.2),
      a: rand(0.25, 0.9),
    }));
  }

  function lemniscate(t, a) {
    const s = Math.sin(t), c = Math.cos(t), d = 1 + s * s;
    return [(a * c) / d, (a * s * c) / d];
  }

  function colorFor(x, a) {
    const k = Math.max(0, Math.min(1, (x / a + 1) / 2));
    const from = k < 0.5 ? KNOWN : BEYOND;
    const j = k < 0.5 ? k * 2 : (k - 0.5) * 2;
    const c0 = from[0], c1 = from[from.length - 1];
    return [
      Math.round(c0[0] + (c1[0] - c0[0]) * j),
      Math.round(c0[1] + (c1[1] - c0[1]) * j),
      Math.round(c0[2] + (c1[2] - c0[2]) * j),
    ];
  }

  function draw(now) {
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 0;
    last = now;
    const time = now / 1000;
    ctx.clearRect(0, 0, W, H);

    for (const st of stars) {
      const tw = 0.55 + 0.45 * Math.sin(st.p + time * st.s);
      ctx.fillStyle = `rgba(${st.c},${(0.25 + 0.75 * tw).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(st.x, st.y, st.r, 0, Math.PI * 2);
      ctx.fill();
    }

    const a = Math.min(W * 0.46, 620);
    const cx = W / 2;
    const cy = Math.min(H * 0.3, 300);
    const band = a * 0.06;

    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 0; i <= 240; i++) {
      const [x, y] = lemniscate((i / 240) * Math.PI * 2, a);
      if (i === 0) ctx.moveTo(cx + x, cy + y);
      else ctx.lineTo(cx + x, cy + y);
    }
    const g = ctx.createLinearGradient(cx - a, 0, cx + a, 0);
    g.addColorStop(0, "rgba(70,196,106,0.10)");
    g.addColorStop(0.35, "rgba(63,180,240,0.14)");
    g.addColorStop(0.5, "rgba(205,241,255,0.20)");
    g.addColorStop(0.65, "rgba(255,111,125,0.14)");
    g.addColorStop(1, "rgba(255,200,97,0.10)");
    ctx.strokeStyle = g;
    ctx.stroke();

    for (const p of flow) {
      p.t += p.v * dt;
      const [x, y] = lemniscate(p.t, a);
      const [x2, y2] = lemniscate(p.t + 0.001, a);
      let nx = -(y2 - y), ny = x2 - x;
      const len = Math.hypot(nx, ny) || 1;
      nx /= len; ny /= len;
      const wob = p.off * band + Math.sin(time * 0.7 + p.t * 3) * band * 0.3;
      const px = cx + x + nx * wob, py = cy + y + ny * wob;
      const [r, gg, b] = colorFor(x, a);
      ctx.fillStyle = `rgba(${r},${gg},${b},${p.a})`;
      ctx.beginPath();
      ctx.arc(px, py, p.r, 0, Math.PI * 2);
      ctx.fill();
    }

    if (!reduceMotion.matches && Math.random() < dt * 0.12 && meteors.length < 2) {
      meteors.push({ x: rand(W * 0.1, W * 0.9), y: rand(0, H * 0.35), vx: rand(-520, -300), vy: rand(160, 260), life: 1 });
    }
    for (let i = meteors.length - 1; i >= 0; i--) {
      const m = meteors[i];
      m.x += m.vx * dt; m.y += m.vy * dt; m.life -= dt * 0.9;
      if (m.life <= 0) { meteors.splice(i, 1); continue; }
      const tail = ctx.createLinearGradient(m.x, m.y, m.x - m.vx * 0.18, m.y - m.vy * 0.18);
      tail.addColorStop(0, `rgba(255,255,255,${m.life})`);
      tail.addColorStop(1, "rgba(255,255,255,0)");
      ctx.strokeStyle = tail;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(m.x, m.y);
      ctx.lineTo(m.x - m.vx * 0.18, m.y - m.vy * 0.18);
      ctx.stroke();
    }
    ctx.restore();

    if (!reduceMotion.matches && !document.hidden) raf = requestAnimationFrame(draw);
    else raf = 0;
  }

  function start() {
    cancelAnimationFrame(raf);
    last = 0;
    raf = requestAnimationFrame(draw);
  }

  let resizeTimer = 0;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { resize(); start(); }, 120);
  }, { passive: true });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) start(); });
  reduceMotion.addEventListener?.("change", start);
  resize();
  start();
})();
