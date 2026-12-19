"use strict";
(async function () {
  try {
    const games = await api("/api/games");
    $("games").innerHTML = games.length ? '<ul class="plain">' + games.map((g) => {
      const q = "?game_id=" + encodeURIComponent(g.game_id);
      const synth = g.origin === "synthetic" || g.origin === "fixture";
      return `<li><b>${esc(g.title)}</b> ${synth ? '<span class="stale">SYNTHETIC</span>' : ""}<br>
        <span class="muted small">${esc(g.origin)} · ${esc(g.tier)} · ${esc(g.status)} · ${esc(g.n_records)} records</span><br>
        <a href="/tap${q}">Tap</a> · <a href="/dashboard${q}">Dashboard</a> · <a href="/timeline${q}">Timeline</a></li>`;
    }).join("") + "</ul>" : "<p>No games.</p>";
  } catch (e) {
    $("games").textContent = "";
    $("err").textContent = "Could not load games: " + e.message;
    $("err").classList.remove("hidden");
  }
})();
