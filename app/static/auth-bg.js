// IBRU login/registration background: a slow, living market chart in IBRU red.
// Candles drift left, a glowing revenue line climbs over them, sparks rise.
// Pauses when the tab is hidden; a single still frame with reduced motion.
(() => {
  const canvas = document.getElementById("auth-bg");
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext("2d");
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const RED = "228,0,43", RED2 = "255,45,77";
  let w = 0, h = 0, dpr = 1, step = 26, candles = [], lines = [], sparks = [], offset = 0, raf = 0, last = 0;

  // Gentle random walk with an upward drift, so the chart always "earns".
  const walk = (prev, drift, vol) => prev + drift + (Math.random() - 0.5) * vol;

  function build() {
    dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    w = canvas.clientWidth; h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    step = w < 700 ? 20 : 26;
    const n = Math.ceil(w / step) + 4;
    candles = []; let v = h * 0.7;
    for (let i = 0; i < n; i++) candles.push(nextCandle(v)), v = candles[i].c;
    lines = [makeLine(0.62, 1.0, 2.2), makeLine(0.78, 0.55, 1.4)];
    sparks = Array.from({ length: Math.round(w / 28) }, () => makeSpark(true));
  }

  function nextCandle(open) {
    const c = Math.max(h * 0.25, Math.min(h * 0.92, walk(open, -h * 0.004, h * 0.05)));
    const hi = Math.min(open, c) - Math.random() * h * 0.025, lo = Math.max(open, c) + Math.random() * h * 0.025;
    return { o: open, c, hi, lo };
  }

  function makeLine(base, alpha, width) {
    const pts = []; let y = h * base;
    const n = Math.ceil(w / step) + 4;
    for (let i = 0; i < n; i++) { y = walk(y, -h * 0.0035, h * 0.03); y = Math.max(h * 0.18, Math.min(h * 0.95, y)); pts.push(y); }
    return { pts, base, alpha, width };
  }

  function makeSpark(anywhere) {
    return { x: Math.random() * w, y: anywhere ? Math.random() * h : h + 10, r: 0.6 + Math.random() * 1.6,
             v: 0.15 + Math.random() * 0.45, a: 0.15 + Math.random() * 0.5, t: Math.random() * 6.28 };
  }

  function advance() {
    candles.shift(); candles.push(nextCandle(candles[candles.length - 1].c));
    for (const l of lines) {
      let y = walk(l.pts[l.pts.length - 1], -h * 0.0035, h * 0.03);
      if (y < h * 0.2) y += h * 0.25;            // wrap softly instead of leaving the screen
      l.pts.shift(); l.pts.push(Math.max(h * 0.18, Math.min(h * 0.95, y)));
    }
  }

  function draw() {
    ctx.clearRect(0, 0, w, h);
    // grid
    ctx.strokeStyle = "rgba(255,255,255,.035)"; ctx.lineWidth = 1;
    const g = 64;
    for (let x = (-offset % g); x < w; x += g) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
    for (let y = 0; y < h; y += g) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }

    // candles
    candles.forEach((k, i) => {
      const x = i * step - offset, up = k.c < k.o;
      const a = 0.10 + 0.22 * (i / candles.length);
      ctx.strokeStyle = up ? `rgba(${RED2},${a})` : `rgba(255,255,255,${a * 0.55})`;
      ctx.fillStyle = up ? `rgba(${RED},${a})` : `rgba(255,255,255,${a * 0.25})`;
      ctx.beginPath(); ctx.moveTo(x, k.hi); ctx.lineTo(x, k.lo); ctx.stroke();
      const top = Math.min(k.o, k.c), bh = Math.max(2, Math.abs(k.c - k.o));
      ctx.fillRect(x - step * 0.28, top, step * 0.56, bh);
    });

    // revenue lines with glow and area fill
    lines.forEach((l) => {
      ctx.beginPath();
      l.pts.forEach((y, i) => {
        const x = i * step - offset;
        if (i === 0) ctx.moveTo(x, y);
        else { const px = (i - 1) * step - offset, py = l.pts[i - 1]; ctx.quadraticCurveTo(px, py, (px + x) / 2, (py + y) / 2); }
      });
      ctx.save();
      ctx.shadowColor = `rgba(${RED2},${0.8 * l.alpha})`; ctx.shadowBlur = 18;
      ctx.strokeStyle = `rgba(${RED2},${0.85 * l.alpha})`; ctx.lineWidth = l.width; ctx.stroke();
      ctx.restore();
      ctx.lineTo(w + step, h); ctx.lineTo(-step, h); ctx.closePath();
      const fill = ctx.createLinearGradient(0, h * 0.3, 0, h);
      fill.addColorStop(0, `rgba(${RED},${0.16 * l.alpha})`); fill.addColorStop(1, `rgba(${RED},0)`);
      ctx.fillStyle = fill; ctx.fill();
    });

    // pulsing head of the main line
    const main = lines[0], hi = Math.floor((w * 0.72 + offset) / step);
    if (main.pts[hi] !== undefined) {
      const x = hi * step - offset, y = main.pts[hi], pulse = (Math.sin(performance.now() / 380) + 1) / 2;
      ctx.beginPath(); ctx.arc(x, y, 10 + pulse * 10, 0, 6.283); ctx.fillStyle = `rgba(${RED2},${0.12 + 0.1 * (1 - pulse)})`; ctx.fill();
      ctx.beginPath(); ctx.arc(x, y, 3.5, 0, 6.283); ctx.fillStyle = "#fff"; ctx.fill();
    }

    // rising sparks
    sparks.forEach((s) => {
      ctx.beginPath(); ctx.arc(s.x + Math.sin(s.t) * 6, s.y, s.r, 0, 6.283);
      ctx.fillStyle = `rgba(${RED2},${s.a})`; ctx.fill();
    });
  }

  function frame(now) {
    const dt = Math.min(50, now - (last || now)); last = now;
    offset += dt * 0.018;                       // ~18 px/s: calm, never distracting
    while (offset >= step) { offset -= step; advance(); }
    sparks.forEach((s, i) => { s.y -= s.v * dt * 0.06; s.t += dt * 0.0015; if (s.y < -10) sparks[i] = makeSpark(false); });
    draw();
    raf = requestAnimationFrame(frame);
  }

  function start() { cancelAnimationFrame(raf); last = 0; if (still) draw(); else raf = requestAnimationFrame(frame); }
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { build(); start(); }, 150); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) cancelAnimationFrame(raf); else start(); });
  build(); start();
})();
