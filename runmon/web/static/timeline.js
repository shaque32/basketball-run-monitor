"use strict";
(async function () {
  let gid;
  try { gid = await pickGame(); } catch (e) { $("err").textContent = e.message; $("err").classList.remove("hidden"); return; }
  const q = "?game_id=" + encodeURIComponent(gid);
  $("lt").href = "/tap" + q; $("ld").href = "/dashboard" + q;
  const canvas = $("chart"), slider = $("slider");
  const COL = { home: "#1556c0", away: "#b84a00", ask: "#7a2fb8", grid: "#e3e7ee", ink: "#14181f", ok: "#17703a", warn: "#a15c00" };
  let cursor = 0, tl = null, state = null, markers = [], selected = null, token = 0, dpr = 1;

  function resize() {
    dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    draw();
  }

  async function load() {
    const my = ++token;
    try {
      const [t, s] = await Promise.all([
        api("/api/timeline", { game_id: gid, upto_n: cursor }), api("/api/state", { game_id: gid, upto_n: cursor })]);
      if (my !== token) return;      // a newer cursor position superseded this one
      tl = t; state = s;
      originBanner(s); $("title").textContent = s.title;
      $("err").classList.add("hidden");
      $("cursorinfo").textContent = `Cursor: record ${cursor} of ${t.n_records - 1} · ${s.home.code} ${s.score.home}-${s.score.away} ${s.away.code} · ${periodStr(s.period)} ${clockStr(s.clock_s)}` +
        (s.last_play ? " · " + s.last_play.desc : "");
      renderPick(); draw();
    } catch (e) { $("err").textContent = "Load failed: " + e.message; $("err").classList.remove("hidden"); }
  }

  function renderPick() {
    const items = [
      ...tl.decisions.map((d) => ({ kind: "decision", n: d.n, id: d.decision_id, label: `#${d.n} ${d.headline}` })),
      ...tl.taps.map((t) => ({ kind: "tap", n: t.n, id: t.tap_id, label: `#${t.n} TAP ${t.direction.toUpperCase()} (${t.kind})` }))];
    items.sort((a, b) => b.n - a.n);
    $("picklist").innerHTML = items.length ? items.map((it, i) =>
      `<button data-i="${i}" class="${selected && selected.id === it.id ? "sel" : ""}">${esc(it.label)}</button>`).join("") : '<p class="muted">Nothing at or before the cursor.</p>';
    $("picklist").onclick = (e) => { const b = e.target.closest("button"); if (b) select(items[+b.dataset.i]); };
  }

  function draw() {
    const ctx = canvas.getContext("2d");
    const W = canvas.clientWidth, H = canvas.clientHeight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H); ctx.font = "12px system-ui, sans-serif";
    markers = [];
    if (!tl || !state) return;
    const L = 40, R = 10, T = 28, B = 46, pw = W - L - R, ph = H - T - B;
    const times = [...tl.plays.map((p) => p.recv_ns), ...tl.quotes.map((x) => x.recv_ns)];
    const t0 = times.length ? Math.min(...times) : state.cursor_ns - 1e9;
    const t1 = Math.max(state.cursor_ns, t0 + 30e9);
    const X = (t) => L + ((t - t0) / (t1 - t0)) * pw;
    const qv = tl.quotes.filter((x) => x.bid != null && x.ask != null);
    let lo = 0, hi = 100;
    if (qv.length) { lo = Math.min(...qv.map((x) => x.bid)) / 100 - 3; hi = Math.max(...qv.map((x) => x.ask)) / 100 + 3; }
    lo = Math.max(0, Math.floor(lo / 5) * 5); hi = Math.min(100, Math.ceil(hi / 5) * 5); if (hi - lo < 10) hi = lo + 10;
    const Y = (c) => T + (1 - (c - lo) / (hi - lo)) * ph;
    ctx.strokeStyle = COL.grid; ctx.fillStyle = "#4a5565"; ctx.lineWidth = 1;
    for (let c = lo; c <= hi; c += (hi - lo > 40 ? 10 : 5)) { ctx.beginPath(); ctx.moveTo(L, Y(c)); ctx.lineTo(W - R, Y(c)); ctx.stroke(); ctx.fillText(c + "¢", 4, Y(c) + 4); }
    ctx.strokeStyle = "#7b8594"; ctx.strokeRect(L, T, pw, ph);
    // time axis labels (minutes since first record)
    for (let i = 0; i <= 4; i++) { const t = t0 + ((t1 - t0) * i) / 4; ctx.fillStyle = "#4a5565"; const lab = ((t - t0) / 60e9).toFixed(1) + " min"; ctx.fillText(lab, Math.min(X(t) - 16, W - R - ctx.measureText(lab).width), H - 4); }
    // plays
    let prevH = 0, prevA = 0;
    for (const p of tl.plays) {
      const scored = p.home_pts !== prevH || p.away_pts !== prevA; prevH = p.home_pts; prevA = p.away_pts;
      const x = X(p.recv_ns);
      ctx.strokeStyle = scored ? (p.team === "away" ? COL.away : COL.home) : "#aab2bf"; ctx.lineWidth = scored ? 3 : 1;
      ctx.beginPath(); ctx.moveTo(x, T + ph); ctx.lineTo(x, T + ph - (scored ? 26 : 9)); ctx.stroke();
    }
    ctx.lineWidth = 1;
    // quotes as step lines
    const line = (key, color) => {
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath(); let started = false, py = 0;
      for (const x of qv) { const px = X(x.recv_ns), y = Y(x[key] / 100);
        if (!started) { ctx.moveTo(px, y); started = true; } else { ctx.lineTo(px, py); ctx.lineTo(px, y); } py = y; }
      if (started) { ctx.lineTo(X(state.cursor_ns), py); } ctx.stroke(); ctx.lineWidth = 1;
    };
    line("bid", COL.home); line("ask", COL.ask);
    // arrivals
    ctx.textAlign = "center";
    for (const a of tl.arrivals) { const x = X(a.t_ns); ctx.strokeStyle = COL.ok; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = COL.ok; ctx.font = "bold 12px system-ui"; ctx.fillText(a.kind === "entry" ? "E" : "X", x, T + 24); }
    // decisions (top band)
    for (const d of tl.decisions) { const x = X(d.recv_ns), y = T - 12;
      const sel = selected && selected.id === d.decision_id; ctx.lineWidth = sel ? 3 : 1.5;
      ctx.beginPath();
      if (d.action === "ENTER") { ctx.fillStyle = COL.ok; ctx.moveTo(x, y - 8); ctx.lineTo(x + 8, y + 7); ctx.lineTo(x - 8, y + 7); ctx.closePath(); ctx.fill(); ctx.strokeStyle = "#000"; ctx.stroke(); }
      else if (d.action === "ABSTAIN") { ctx.fillStyle = "#e0a800"; ctx.moveTo(x, y - 8); ctx.lineTo(x + 7, y); ctx.lineTo(x, y + 8); ctx.lineTo(x - 7, y); ctx.closePath(); ctx.fill(); ctx.strokeStyle = "#000"; ctx.stroke(); }
      else { ctx.strokeStyle = sel ? "#000" : "#4a5565"; ctx.arc(x, y, 6, 0, 7); ctx.stroke(); }
      markers.push({ x, y, kind: "decision", id: d.decision_id, n: d.n }); }
    // taps (middle band)
    ctx.font = "bold 11px system-ui"; ctx.textBaseline = "middle";
    for (const t of tl.taps) { const x = X(t.recv_ns), y = T + ph * 0.45;
      const col = t.direction === "home" ? COL.home : t.direction === "away" ? COL.away : "#555";
      ctx.fillStyle = col; ctx.fillRect(x - 8, y - 8, 16, 16);
      if (selected && selected.id === t.tap_id) { ctx.strokeStyle = "#000"; ctx.lineWidth = 3; ctx.strokeRect(x - 8, y - 8, 16, 16); }
      ctx.fillStyle = "#fff"; ctx.fillText(t.direction === "home" ? "H" : t.direction === "away" ? "A" : t.direction === "skipped" ? "s" : "-", x, y + 1);
      markers.push({ x, y, kind: "tap", id: t.tap_id, n: t.n }); }
    ctx.textBaseline = "alphabetic"; ctx.textAlign = "start"; ctx.font = "12px system-ui";
    // cursor line
    ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(X(state.cursor_ns), T); ctx.lineTo(X(state.cursor_ns), T + ph); ctx.stroke(); ctx.lineWidth = 1;
  }

  canvas.addEventListener("click", (e) => {
    const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    let best = null, bd = 18;
    for (const m of markers) { const d = Math.hypot(m.x - x, m.y - y); if (d < bd) { bd = d; best = m; } }
    if (best) select(best);
  });

  async function select(item) {
    selected = { kind: item.kind, id: item.id, n: item.n }; draw(); renderPick();
    const box = $("detail");
    if (item.kind === "tap") {
      const t = state.taps.find((x) => x.tap_id === item.id);
      box.innerHTML = `<h2>Viewer tap</h2>` + (t ? `<p><b>${esc(t.direction.toUpperCase())}</b> (${esc(t.kind)}) at record ${t.n}, ${esc(t.displayed.clock || "")} ${esc(periodStr(t.displayed.period))}. Locked at server receipt; tags are separate records.</p>` +
        `<pre class="json">${esc(JSON.stringify(t, null, 1))}</pre>` : "<p>Not in view.</p>");
      return;
    }
    try {
      const res = await api("/api/decision", { game_id: gid, decision_id: item.id, upto_n: item.n });
      const outc = cursor > item.n ? await api("/api/decision", { game_id: gid, decision_id: item.id, upto_n: cursor }) : res;
      renderDecision(item, res.decision, outc);
    } catch (e) { box.innerHTML = `<div class="error">${esc(e.message)}</div>`; }
  }

  function renderDecision(item, d, outc) {
    const box = $("detail");
    box.innerHTML = `<h2>What the system knew at record ${item.n}</h2>
      <div class="headline ${d.action === "ENTER" ? "enter" : ""}">${esc(d.reason_text[0])}</div>${reasonParagraphs(d)}
      <h2>Forecast</h2>${forecastBlock(d.forecast)}
      <h2>Value estimates (both sides)</h2>${valuesBlock(d.values, d.lot_centi)}
      <h2>Quotes at decision</h2>${quoteTable(d.quotes)}
      <h2>Supporting plays</h2>${evidenceList(d.evidence)}
      <h2>Data quality</h2><pre class="json">${esc(JSON.stringify(d.quality, null, 1))}</pre>
      <h2>Watermarks</h2><pre class="json">${esc(JSON.stringify(d.watermarks, null, 1))}</pre>
      <h2>Versions</h2><pre class="json">${esc(JSON.stringify(d.versions, null, 1))}</pre>
      <div id="outbox"></div>`;
    showOutcome(item, outc);
  }

  function outcomeHtml(o, label) {
    const fills = (f) => f.length ? f.map((x) => `${(x[1] / 100).toFixed(1)} @ ${cents(x[0])}`).join(", ") : "none";
    return `<div class="outcome"><h3>${label}</h3><table class="kv">
      <tr><th>Eight-possession result (Home margin change)</th><td class="num">${signed(o.eight_possession_margin_change, 0)}</td></tr>
      <tr><th>Attempt</th><td class="num">${o.attempt ? esc(o.attempt.state) + " (" + esc(o.attempt.side) + ")" : "no order"}</td></tr>
      <tr><th>Entry fills</th><td class="num">${fills(o.entry_fills)}</td></tr>
      <tr><th>Exit fills</th><td class="num">${fills(o.exit_fills)}</td></tr>
      <tr><th>Fees</th><td class="num">$${(o.fees_micro / 1e6).toFixed(2)}</td></tr>
      <tr><th>Net</th><td class="num"><b>${money(o.net_micro)}</b></td></tr></table></div>`;
  }
  function showOutcome(item, res) {
    const ob = $("outbox");
    if (res.outcome) { ob.innerHTML = outcomeHtml(res.outcome, "Outcome (horizon closed at or before the cursor)"); return; }
    ob.innerHTML = `<div class="outcome"><h3>Outcome hidden</h3><p>The horizon is still open at this cursor.</p><button id="reveal">Reveal outcome</button></div>`;
    $("reveal").onclick = async () => {
      try {
        const r = await api("/api/decision", { game_id: gid, decision_id: item.id, upto_n: item.n, reveal: "true" });
        ob.innerHTML = outcomeHtml(r.outcome, "Outcome (revealed)");
      } catch (e) { ob.innerHTML = `<div class="error">${esc(e.message)}</div>`; }
    };
  }

  // slider / keys
  let deb = null;
  function setCursor(n, immediate) {
    cursor = Math.max(0, Math.min(+slider.max, n)); slider.value = cursor;
    clearTimeout(deb); deb = setTimeout(load, immediate ? 0 : 60);
  }
  slider.addEventListener("input", () => setCursor(+slider.value));
  $("prev").addEventListener("click", () => setCursor(cursor - 1, true));
  $("nextbtn").addEventListener("click", () => setCursor(cursor + 1, true));
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT" && e.target.type === "text") return;
    if (e.key === "ArrowLeft") { e.preventDefault(); setCursor(cursor - (e.shiftKey ? 10 : 1)); }
    if (e.key === "ArrowRight") { e.preventDefault(); setCursor(cursor + (e.shiftKey ? 10 : 1)); }
  });
  window.addEventListener("resize", resize);

  try {
    const s0 = await api("/api/state", { game_id: gid });     // learn n_records and the live cursor
    slider.max = s0.n_records - 1; cursor = s0.cursor_n; slider.value = cursor;
    resize(); await load();
  } catch (e) { $("err").textContent = e.message; $("err").classList.remove("hidden"); }
})();
