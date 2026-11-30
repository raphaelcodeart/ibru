// IBRU visual effects, shared by the admin and the client area.
// - reveal: cards slide in when they enter the screen (staggered)
// - count-up: money and IBRU numbers roll up to their value
// - 3D tilt with light glare that follows the pointer (mouse/trackpad only)
// - charts and the network start animating only when visible
// Everything is skipped with "reduce motion"; nothing here is needed to use the app.
(() => {
  const root = document.documentElement;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const fine = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  if (reduce || !("IntersectionObserver" in window)) return;
  root.classList.add("fx");

  // --- count-up -------------------------------------------------------------
  const NUM = /^(\D*?)(−|-)?(\d{1,3}(?:\.\d{3})*|\d+)(,\d+)?(\s*€|\s*IBRU)?(\s*)$/;
  function textNode(el) {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) if (/\d/.test(n.nodeValue)) return n;
    return null;
  }
  function fmt(v, dec) {
    const [i, d] = Math.abs(v).toFixed(dec).split(".");
    return i.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (dec ? "," + d : "");
  }
  function countUp(el) {
    const node = textNode(el);
    if (!node) return;
    const raw = node.nodeValue.trim();
    if (/[%/:]/.test(raw)) return;               // percentages, dates, times: leave as they are
    const m = raw.match(NUM);
    if (!m) return;
    const [, pre, neg, int, frac, suf = "", tail = ""] = m;
    const dec = frac ? frac.length - 1 : 0;
    const target = Number(int.replace(/\./g, "") + (frac ? "." + frac.slice(1) : "")) * (neg ? -1 : 1);
    if (!target) return;
    const t0 = performance.now(), dur = Math.min(1400, 600 + Math.log10(Math.abs(target) + 1) * 160);
    const step = (now) => {
      const p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      node.nodeValue = pre + (target < 0 ? "−" : "") + fmt(target * e, dec) + suf + tail;
      if (p < 1) requestAnimationFrame(step);
      else node.nodeValue = raw;              // end exactly on the server's text
    };
    requestAnimationFrame(step);
  }

  // --- reveal + count-up + charts when visible ---------------------------------
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (!e.isIntersecting) return;
      const el = e.target;
      el.classList.add("in");
      if (el.hasAttribute("data-fx-count")) countUp(el);
      io.unobserve(el);
    });
  }, { threshold: 0.12, rootMargin: "0px 0px -30px 0px" });

  const REVEAL = ".card, .area-hero, .client-row, .pay-step, .month, .compare, .sim-banner, .formula .term, .txl-day, .quicknav, .type-chips, .steps li";
  let i = 0;
  document.querySelectorAll(REVEAL).forEach((el) => {
    if (el.closest(".login-card, .auth-card, dialog")) return;
    el.classList.add("fx-r");
    el.style.setProperty("--d", `${(i++ % 8) * 55}ms`);
    io.observe(el);
  });
  document.querySelectorAll(".txl-row").forEach((el, k) => {
    if (k > 40) return;                        // long lists: only the first rows animate
    el.classList.add("fx-r", "fx-row");
    el.style.setProperty("--d", `${(k % 12) * 30}ms`);
    io.observe(el);
  });
  const COUNT = ".ticket-amount b, .ticket-foot b, .chip-stat b, .stat-list b, .ring-txt b, .mtl-amt b, .kpi .value, .ah-balance, .wallet-balance, .ah-coin b, .ah-stat b, .mc b, .ctr b, .wallet-grid b, .mini-facts b, .estimate .value, .formula .term b, .wallet-units b";
  document.querySelectorAll(COUNT).forEach((el) => { el.setAttribute("data-fx-count", ""); io.observe(el); });
  document.querySelectorAll(".mtl li").forEach((el, k) => { el.classList.add("fx-r"); el.style.setProperty("--d", `${(k % 12) * 45}ms`); io.observe(el); });
  document.querySelectorAll(".chart, .network, .spark, .strip, .histo, .bars, .ring").forEach((el) => { el.classList.add("fx-chart"); io.observe(el); });

  // --- 3D tilt with glare --------------------------------------------------------
  if (fine) {
    const TILT = ".kpi, .tools a, .tool-tiles a, .area-hero, .wallet-head, .pay-step, .month, .op-type, .ah-coin, .client-row .mc, .b-ticket, .chip-stat, .mtl li, .profile-hero";
    document.querySelectorAll(TILT).forEach((el) => {
      const max = el.matches(".area-hero, .wallet-head") ? 2.5 : el.matches(".mc") ? 10 : 6;
      el.classList.add("fx-tilt");
      let raf = 0;
      el.addEventListener("pointermove", (ev) => {
        const r = el.getBoundingClientRect();
        const x = (ev.clientX - r.left) / r.width, y = (ev.clientY - r.top) / r.height;
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(() => {
          el.style.setProperty("--rx", `${((0.5 - y) * max).toFixed(2)}deg`);
          el.style.setProperty("--ry", `${((x - 0.5) * max).toFixed(2)}deg`);
          el.style.setProperty("--mx", `${(x * 100).toFixed(1)}%`);
          el.style.setProperty("--my", `${(y * 100).toFixed(1)}%`);
          el.classList.add("tilting");
        });
      });
      el.addEventListener("pointerleave", () => {
        cancelAnimationFrame(raf);
        el.classList.remove("tilting");
        el.style.setProperty("--rx", "0deg");
        el.style.setProperty("--ry", "0deg");
      });
    });

    // Client hero: the coin and the aurora follow the pointer (parallax depth).
    const hero = document.querySelector(".area-hero");
    if (hero) {
      hero.addEventListener("pointermove", (ev) => {
        const r = hero.getBoundingClientRect();
        hero.style.setProperty("--px", ((ev.clientX - r.left) / r.width - 0.5).toFixed(3));
        hero.style.setProperty("--py", ((ev.clientY - r.top) / r.height - 0.5).toFixed(3));
      });
      hero.addEventListener("pointerleave", () => { hero.style.setProperty("--px", 0); hero.style.setProperty("--py", 0); });
    }
  }
})();
