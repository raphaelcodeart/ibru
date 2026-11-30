// IBRU: small progressive enhancements (the app works without JS).
document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-toggle]");
  if (t) document.getElementById(t.dataset.toggle)?.classList.toggle("open");
  const p = e.target.closest("[data-print]");
  if (p) window.print();
});

// "Seleziona tutti" checkbox + live total of the selected payouts.
document.addEventListener("change", (e) => {
  if (e.target.matches("[data-check-all]")) {
    document.querySelectorAll(`input[name="${e.target.dataset.checkAll}"]`).forEach((c) => {
      if (!c.disabled) c.checked = e.target.checked;
    });
  }
  updateSelected();
});

function updateSelected() {
  const out = document.querySelector("[data-selected-total]");
  if (!out) return;
  let cents = 0, n = 0;
  document.querySelectorAll('input[name="client"]:checked').forEach((c) => { cents += Number(c.dataset.cents || 0); n++; });
  out.textContent = `${n} selezionati · ${(cents / 100).toLocaleString("it-IT", { style: "currency", currency: "EUR" })}`;
}
document.addEventListener("DOMContentLoaded", updateSelected);

// Important actions: a clear "Attenzione, stai per…" dialog with a summary of
// what is going to happen and two explicit buttons. Falls back to confirm().
(() => {
  const dlg = document.getElementById("confirm-dlg");
  const eur = (c) => (c / 100).toLocaleString("it-IT", { style: "currency", currency: "EUR" });
  const visible = (el) => !el.closest("[hidden]");
  function summary(form) {
    const rows = [], seen = new Set();
    form.querySelectorAll("[data-sum]").forEach((el) => {
      if (!visible(el)) return;
      const label = el.dataset.sum;
      let v = "";
      if (el.type === "radio") {
        if (seen.has(el.name) || !(el = form.querySelector(`input[name="${el.name}"]:checked`))) return;
        seen.add(el.name);
        v = el.closest("label")?.querySelector("b")?.textContent || el.value;
      } else if (el.tagName === "SELECT") v = el.options[el.selectedIndex]?.text || "";
      else if (el.type === "date" && el.value) v = el.value.split("-").reverse().join("/");
      else v = el.value;
      if (label.includes("€") && v) v = v.replace(/[^\d,.-]/g, "") + " €";
      if (v) rows.push([label.replace(" €", ""), v]);
    });
    const sel = form.dataset.confirmSelected;
    if (sel) {
      const boxes = [...form.querySelectorAll(`input[name="${sel}"]:checked`)];
      rows.push(["Clienti selezionati", String(boxes.length)]);
      rows.push(["Totale", eur(boxes.reduce((a, b) => a + Number(b.dataset.cents || 0), 0))]);
      if (!boxes.length) return null;
    }
    return rows;
  }
  document.addEventListener("submit", (e) => {
    const form = e.target, title = form.dataset.confirm;
    if (!title || form.dataset.confirmed === "1") return;
    e.preventDefault();
    const rows = summary(form);
    if (rows === null) { alert("Seleziona almeno un cliente."); return; }
    if (!dlg || !dlg.showModal) {
      if (window.confirm(title)) { form.dataset.confirmed = "1"; form.requestSubmit(e.submitter); }
      return;
    }
    dlg.querySelector("#confirm-title").textContent = title;
    dlg.querySelector("[data-text]").textContent = form.dataset.confirmText || "";
    const dl = dlg.querySelector("[data-sum]");
    dl.replaceChildren(...rows.flatMap(([k, v]) => { const dt = document.createElement("dt"), dd = document.createElement("dd"); dt.textContent = k; dd.textContent = v; return [dt, dd]; }));
    dl.hidden = !rows.length;
    const yes = dlg.querySelector("[data-yes]"), no = dlg.querySelector("[data-no]");
    yes.textContent = form.dataset.confirmOk || "Sì, procedi";
    const danger = /annull|elimin|sospend|storn/i.test(title + yes.textContent);
    yes.classList.toggle("danger-solid", danger);
    dlg.classList.toggle("is-danger", danger);
    const close = () => { yes.onclick = no.onclick = null; dlg.close(); };
    no.onclick = close;
    yes.onclick = () => { close(); form.dataset.confirmed = "1"; form.requestSubmit(e.submitter || undefined); };
    dlg.showModal();
    no.focus();
  });
})();

// --- keyboard shortcuts (admin) -------------------------------------------
(() => {
  const go = { p: "/", c: "/clienti", a: "/clienti?stato=da_assegnare", s: "/simulatore", d: "/distribuzioni",
               b: "/pagamenti", m: "/movimenti", t: "/statistiche" };
  const dlg = document.getElementById("shortcuts");
  let gPressed = 0;
  const typing = (el) => el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
  document.addEventListener("click", (e) => { if (e.target.closest("[data-shortcuts]") && dlg) dlg.showModal(); });
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || typing(document.activeElement) || !document.querySelector(".shell.admin")) return;
    const k = e.key.toLowerCase();
    if (k === "/") { const s = document.querySelector("[data-search]"); if (s) { e.preventDefault(); s.focus(); } return; }
    if (e.key === "?") { if (dlg) dlg.showModal(); return; }
    if (gPressed && Date.now() - gPressed < 1200 && go[k]) { gPressed = 0; location.href = go[k]; return; }
    if (k === "g") { gPressed = Date.now(); return; }
    if (k === "n") location.href = "/distribuzioni/nuova";
    if (k === "c") location.href = "/clienti/nuovo";
  });
})();

// --- simulator: instant recompute while typing ------------------------------
// Same rule as the server: each client gets floor(distributable x units / total) cents.
(() => {
  const form = document.querySelector("[data-sim]");
  if (!form) return;
  const amount = form.querySelector("[name=importo]");
  const carryBox = form.querySelector("[name=resto]");
  const total = Number(form.dataset.units || 0), carry = Number(form.dataset.carry || 0);
  const eur = (c) => (c / 100).toLocaleString("it-IT", { style: "currency", currency: "EUR" });
  const uv = (v) => v.toLocaleString("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 4 }) + " €";
  const parse = (s) => {
    s = String(s || "").replace(/[€\s]/g, "");
    if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
    const n = Number(s);
    return Number.isFinite(n) && n >= 0 ? Math.round(n * 100) : null;
  };
  function update() {
    const cents = parse(amount.value);
    const live = document.querySelector("[data-live]");
    if (cents === null || !total) { if (live) live.hidden = true; return; }
    const dist = cents + (carryBox && carryBox.checked ? carry : 0);
    let given = 0;
    document.querySelectorAll("[data-row-units]").forEach((tr) => {
      const u = Number(tr.dataset.rowUnits), now = Number(tr.dataset.balance || 0);
      const a = Math.floor(dist * u / total); given += a;
      tr.querySelector("[data-amount]").textContent = eur(a);
      tr.querySelector("[data-after]").textContent = eur(now + a);
    });
    if (live) {
      live.hidden = false;
      live.querySelector("[data-uv]").textContent = uv(dist / total / 100);
      live.querySelector("[data-dist]").textContent = eur(dist);
    }
    if (form.dataset.paged !== "1") {   // with pages, totals need every client: they update on "Calcola"
      document.querySelectorAll("[data-given]").forEach((g) => { g.textContent = eur(given); });
      const r = document.querySelector("[data-rest]"); if (r) r.textContent = eur(dist - given);
    }
  }
  amount.addEventListener("input", update);
  if (carryBox) carryBox.addEventListener("change", update);
  document.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
    amount.value = b.dataset.preset; update(); form.requestSubmit();
  }));
})();

// --- table tools: live filter, "only new", click-to-sort ---------------------
(() => {
  const apply = (table) => {
    const box = document.querySelector(`[data-filter="#${table.id}"]`);
    const onlyNew = document.querySelector(`[data-only-new="#${table.id}"]`);
    const q = (box?.value || "").trim().toLowerCase();
    table.querySelectorAll("tbody tr, .due-row").forEach((tr) => {
      const okText = !q || tr.textContent.toLowerCase().includes(q);
      const okNew = !onlyNew?.checked || tr.dataset.new === "1";
      tr.hidden = !(okText && okNew);
    });
  };
  document.querySelectorAll("[data-filter]").forEach((el) => el.addEventListener("input", () => {
    const t = document.querySelector(el.dataset.filter); if (t) apply(t);
  }));
  document.querySelectorAll("[data-only-new]").forEach((el) => el.addEventListener("change", () => {
    const t = document.querySelector(el.dataset.onlyNew); if (t) apply(t);
  }));
  document.querySelectorAll("table[data-sortable] th[data-sort]").forEach((th) => {
    th.tabIndex = 0;
    const sort = () => {
      const table = th.closest("table"), body = table.tBodies[0];
      const idx = [...th.parentNode.children].indexOf(th), numeric = th.dataset.sort === "num";
      const dir = th.dataset.dir === "asc" ? "desc" : "asc";
      table.querySelectorAll("th[data-sort]").forEach((h) => { delete h.dataset.dir; h.removeAttribute("aria-sort"); });
      th.dataset.dir = dir; th.setAttribute("aria-sort", dir === "asc" ? "ascending" : "descending");
      const val = (tr) => { const c = tr.children[idx]; const v = c?.dataset.v ?? c?.textContent ?? ""; return numeric ? Number(v) : String(v).toLowerCase(); };
      const rows = [...body.rows].filter((r) => r.children.length > 1);
      rows.sort((a, b) => { const x = val(a), y = val(b); return (x > y ? 1 : x < y ? -1 : 0) * (dir === "asc" ? 1 : -1); });
      rows.forEach((r) => body.appendChild(r));
    };
    th.addEventListener("click", sort);
    th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sort(); } });
  });
  document.querySelectorAll("a[data-print]").forEach((a) => a.addEventListener("click", (e) => e.preventDefault()));
})();

// --- manual wallet operation: show only the fields of the chosen operation ----
document.querySelectorAll("[data-op-form]").forEach((form) => {
  const sync = () => {
    const op = form.querySelector("input[name=op]:checked")?.value;
    form.querySelectorAll("[data-only]").forEach((el) => { el.hidden = el.dataset.only !== op; });
    const reason = form.querySelector("input[name=motivo]");
    if (reason) reason.required = op !== "bonifico";
  };
  form.addEventListener("change", sync); sync();
});

// --- client calculator: "if 1 IBRU were worth X" ----------------------------
document.querySelectorAll("[data-calc]").forEach((box) => {
  const units = Number(box.dataset.units || 0);
  const input = box.querySelector("input"), out = box.querySelector("[data-calc-out]");
  const eur = (v) => {
    const [i, d] = Math.abs(v).toFixed(2).split(".");
    return (v < 0 ? "−" : "") + i.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + "," + d + " €";
  };
  const range = box.querySelector("input[type=range]");
  const parse = (t) => Number(String(t).replace(/\./g, "").replace(",", "."));
  const run = () => {
    const v = parse(input.value);
    out.textContent = Number.isFinite(v) && v >= 0 ? eur(Math.floor(v * units * 100) / 100) : "—";
    if (range) range.style.setProperty("--fill", `${Math.min(100, (v / Number(range.max || 1)) * 100)}%`);
  };
  input.addEventListener("input", () => { if (range && Number.isFinite(parse(input.value))) range.value = parse(input.value); run(); });
  if (range) range.addEventListener("input", () => { input.value = Number(range.value).toFixed(2).replace(".", ","); run(); });
  run();
});

// --- collapsible sidebar (tablet/desktop), remembered in this browser ---------
document.querySelectorAll("[data-side-collapse]").forEach((btn) => {
  const root = document.documentElement;
  const sync = () => {
    const mini = root.classList.contains("side-mini");
    btn.setAttribute("aria-label", mini ? "Espandi il menu" : "Riduci il menu");
    btn.setAttribute("aria-expanded", mini ? "false" : "true");
  };
  sync();
  btn.addEventListener("click", () => {
    root.classList.add("side-anim");
    root.classList.toggle("side-mini");
    try { localStorage.setItem("ibru-side", root.classList.contains("side-mini") ? "1" : "0"); } catch (e) { /* ignore */ }
    sync();
  });
});
