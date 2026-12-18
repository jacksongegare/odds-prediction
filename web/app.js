(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const state = { sport: "ALL", minEv: 0.05, stat: "", sort: "ev", onePer: true, data: null };
  const pct = (x, d = 0) => `${(x * 100).toFixed(d)}%`;
  const signed = (x) => `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(1)}%`;
  const fmtLine = (x) => (Number.isInteger(x) ? x.toFixed(0) : String(x));
  const when = (iso) => new Date(iso).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });

  function ago(iso) {
    if (!iso) return null;
    const m = Math.round((Date.now() - new Date(iso)) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.round(m / 60);
    return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
  }

  function showUpdated() {
    const el = $("#updated");
    const d = state.data;
    if (!d) return;
    const t = d.linesPulled || d.generated;
    const mins = (Date.now() - new Date(t)) / 60000;
    el.textContent = `Updated ${ago(t)}`;
    el.classList.toggle("stale", mins > 12 * 60);
    if (mins > 12 * 60) el.textContent += " · refresh may be paused";
  }

  function visible() {
    const now = Date.now();
    let rows = state.data.picks.filter((p) => new Date(p.start) > now);
    if (state.sport !== "ALL") rows = rows.filter((p) => p.sport === state.sport);
    if (state.stat) rows = rows.filter((p) => p.stat === state.stat);
    if (state.minEv > -1) rows = rows.filter((p) => p.ev > state.minEv);
    rows.sort((a, b) => (state.sort === "ev" ? b.ev - a.ev : new Date(a.start) - new Date(b.start) || b.ev - a.ev));
    if (state.onePer) {
      const seen = new Set();
      const best = [...rows].sort((a, b) => b.ev - a.ev).filter((p) => {
        const k = p.sport + p.player;
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      });
      const keep = new Set(best);
      rows = rows.filter((p) => keep.has(p));
    }
    return rows;
  }

  function row(p) {
    const li = $("#row").content.firstElementChild.cloneNode(true);
    const neg = p.ev <= 0;
    li.classList.toggle("is-neg", neg);
    $(".player", li).textContent = p.player;
    $(".meta", li).textContent = `${p.sport} · ${p.team} vs ${p.opp} · ${when(p.start)}`;
    const ev = $(".ev", li);
    ev.className = `ev ${neg ? "neg" : "pos"}`;
    ev.innerHTML = `${signed(p.ev)}<small>edge</small>`;
    $(".bet", li).innerHTML = `<b>${p.side} ${fmtLine(p.line)}</b> ${p.stat}<span class="price">${p.price}${p.priceEst ? " est." : ""}</span>`;
    const lo = Math.min(p.p, p.breakeven), hi = Math.max(p.p, p.breakeven);
    $(".fill", li).style.width = pct(lo, 2);
    Object.assign($(".edge", li).style, { left: pct(lo, 2), width: pct(hi - lo, 2) });
    $(".tick", li).style.left = pct(p.breakeven, 2);
    $(".model", li).textContent = `Model ${pct(p.p)}`;
    $(".needs", li).textContent = `Needs ${pct(p.breakeven, 1)}`;
    const tags = $(".tags", li);
    const tag = (t, warn) => { const s = document.createElement("span"); s.className = `tag${warn ? " warn" : ""}`; s.textContent = t; tags.append(s); };
    if (p.priceEst) tag("Est. price: check DK");
    if (p.q) tag("Questionable", true);
    if (p.check) tag("Check news", true);
    const more = $(".more", li);
    const add = (k, v) => { const dt = document.createElement("dt"); dt.textContent = k; const dd = document.createElement("dd"); dd.textContent = v; more.append(dt, dd); };
    if (p.proj != null) add("Projection", `${p.proj} ${p.stat}`);
    if (p.news) add("Check news", p.news);
    add("Price", p.priceEst ? `${p.price} (assumed; ESPN has no NFL prices)` : `${p.price} at DraftKings`);
    add("Win chance", `${pct(p.p, 1)} vs ${pct(p.breakeven, 1)} to break even`);
    add("Stake", neg ? "No bet" : `${pct(p.stake, 1)} of bankroll (quarter-Kelly), or 1 unit flat`);
    add("Starts", new Date(p.start).toLocaleString([], { weekday: "long", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }));
    const btn = $(".pick-main", li);
    btn.addEventListener("click", () => {
      const open = more.hidden;
      more.hidden = !open;
      btn.setAttribute("aria-expanded", String(open));
    });
    return li;
  }

  function render() {
    const list = $("#list");
    list.setAttribute("aria-busy", "false");
    const rows = visible();
    const sport = state.sport === "ALL" ? "" : `${state.sport} `;
    const pos = rows.filter((p) => p.ev > 0).length;
    $("#summary").innerHTML = rows.length
      ? `<strong>${rows.length}</strong> ${sport}prop${rows.length === 1 ? "" : "s"}${state.minEv > -1 ? "" : `, ${pos} with an edge`}`
      : "";
    list.replaceChildren();
    if (!rows.length) {
      const anyAtAll = state.data.picks.some((p) => new Date(p.start) > Date.now() && (state.sport === "ALL" || p.sport === state.sport));
      const li = document.createElement("li");
      li.className = "empty";
      li.innerHTML = anyAtAll
        ? `<h2>No ${sport}picks clear this edge</h2>Lower the minimum edge, or wait for the next line move. Lines are checked every 15 minutes.<br><button type="button">Show every prop</button>`
        : `<h2>No upcoming ${sport}games with lines yet</h2>DraftKings usually posts props a day or two before a game. They show up here within 15 minutes.`;
      const b = $("button", li);
      if (b) b.addEventListener("click", () => { $("#min-ev").value = "-1"; state.minEv = -1; render(); });
      list.append(li);
      return;
    }
    list.append(...rows.map(row));
  }

  function renderRecord() {
    const box = $("#record");
    box.replaceChildren();
    for (const [sport, r] of Object.entries(state.data.backtest)) {
      const pos = !r.roi.startsWith("-");
      const div = document.createElement("div");
      div.className = "rec";
      div.innerHTML = `<h4>${sport} · ${r.season} test season</h4><span class="roi ${pos ? "pos" : "neg"}">${r.roi.replace("-", "−")}</span>
        <p>Hit about ${r.hit.replace("about ", "")} on ${r.bets} bets. ${r.note}</p>`;
      box.append(div);
    }
  }

  function fillStats() {
    const sel = $("#stat");
    const keep = sel.value;
    const stats = [...new Set(state.data.picks.filter((p) => state.sport === "ALL" || p.sport === state.sport).map((p) => p.stat))].sort();
    sel.replaceChildren(new Option("All props", ""), ...stats.map((s) => new Option(s, s)));
    sel.value = stats.includes(keep) ? keep : "";
    state.stat = sel.value;
  }

  function wire() {
    document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".seg button").forEach((x) => { x.classList.toggle("is-on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
      state.sport = b.dataset.sport;
      fillStats();
      render();
    }));
    document.querySelectorAll(".view").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".view").forEach((x) => { x.classList.toggle("is-on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
      $("#picks-view").hidden = b.dataset.view !== "picks";
      $("#record-view").hidden = b.dataset.view !== "record";
    }));
    $("#min-ev").addEventListener("change", (e) => { state.minEv = Number(e.target.value); render(); });
    $("#stat").addEventListener("change", (e) => { state.stat = e.target.value; render(); });
    $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; render(); });
    $("#one-per").addEventListener("change", (e) => { state.onePer = e.target.checked; render(); });
  }

  async function load() {
    try {
      const r = await fetch(`data.json?t=${Date.now()}`, { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      state.data = await r.json();
      fillStats();
      render();
      renderRecord();
      showUpdated();
    } catch (e) {
      $("#list").innerHTML = `<li class="empty"><h2>Couldn't load picks</h2>Check your connection and pull to refresh. If it keeps happening, the last cloud refresh may have failed.</li>`;
      $("#updated").textContent = "Not loaded";
    }
  }

  wire();
  load();
  setInterval(showUpdated, 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  setInterval(() => { if (!document.hidden) load(); }, 5 * 60000);
})();
