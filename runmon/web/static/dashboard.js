"use strict";
(async function () {
  let gid;
  try { gid = await pickGame(); } catch (e) { $("err").textContent = e.message; $("err").classList.remove("hidden"); return; }
  const q = "?game_id=" + encodeURIComponent(gid);
  $("lt").href = "/tap" + q; $("ll").href = "/timeline" + q;

  function ageCell(label, age) {
    const stale = age === null || age === undefined || age > 10;
    return `<tr><th>${label}</th><td class="num">${age == null ? "n/a" : age.toFixed(1) + " s"}</td>` +
      `<td>${stale ? '<span class="stale">STALE</span>' : '<span class="fresh">fresh</span>'}</td></tr>`;
  }

  function render(st) {
    originBanner(st);
    $("title").textContent = st.title;
    document.title = "Dashboard · " + st.home.code + " v " + st.away.code;
    $("scoreline").textContent = `${st.home.code} ${st.score.home} - ${st.score.away} ${st.away.code} · ${periodStr(st.period)} ${clockStr(st.clock_s)}` +
      (st.last_play ? " · last play: " + st.last_play.desc : "");
    const f = st.feed || {};
    $("feeds").innerHTML = `<table class="kv">${ageCell("Play-by-play age", f.pbp_age_s)}${ageCell("Market age", f.market_age_s)}` +
      `<tr><th>Market status</th><td colspan="2">${esc(f.market_status || "unknown")}</td></tr></table>`;
    const blind = !!st.blinded;
    $("blind").classList.toggle("hidden", !blind);
    $("modelblocks").classList.toggle("hidden", blind);
    $("evcard").classList.toggle("hidden", blind);
    $("reasons").innerHTML = "";
    if (blind) { $("headline").textContent = "Blinded session"; $("headline").className = "headline"; return; }
    const d = st.decision;
    if (!d) {
      $("headline").textContent = "No decision yet";
      for (const id of ["forecast", "values", "evidence"]) $(id).innerHTML = '<p class="muted">Nothing yet.</p>';
    } else {
      $("headline").textContent = d.reason_text[0];
      $("headline").className = "headline" + (d.action === "ENTER" ? " enter" : "");
      $("reasons").innerHTML = reasonParagraphs(d);
      $("forecast").innerHTML = forecastBlock(d.forecast);
      $("values").innerHTML = valuesBlock(d.values, d.lot_centi);
      $("evidence").innerHTML = evidenceList(d.evidence);
    }
    $("price").innerHTML = st.quotes ? quoteTable(st.quotes) : '<p class="muted">No quote.</p>';
    const p = st.position;
    $("position").innerHTML = p ? `<p><b>${sidePill(p.side)}</b> ${(p.qty_centi / 100).toFixed(1)} contracts bought at ${cents(p.entry_pips)}; ` +
      `current bid ${cents(p.mark_bid_pips)}. Paper position, exits at the fixed horizon.</p>` : '<p class="muted">No open paper position.</p>';
  }

  async function tick() {
    try {
      render(await api("/api/state", { game_id: gid }));
      $("err").classList.add("hidden");
    } catch (e) {
      $("err").textContent = "Refresh failed: " + e.message;
      $("err").classList.remove("hidden");
    }
  }
  tick();
  setInterval(tick, 2000);
})();
