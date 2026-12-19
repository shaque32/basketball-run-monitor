/* Shared helpers. Plain JS, no dependencies, no network except same-origin /api. */
"use strict";
const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function qs(params) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") p.set(k, v);
  return p.toString();
}
async function api(path, params, body) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const url = params ? path + "?" + qs(params) : path;
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* non-JSON */ }
  if (!r.ok) throw new Error((data && data.error) || ("HTTP " + r.status));
  return data;
}
async function pickGame() {
  const fromUrl = new URLSearchParams(location.search).get("game_id");
  if (fromUrl) return fromUrl;
  const games = await api("/api/games");
  if (!games.length) throw new Error("no games available");
  return games[0].game_id;
}
const cents = (p) => (p === null || p === undefined ? "n/a" : (p / 100).toFixed(1).replace(/\.0$/, "") + "¢");
const money = (m) => (m === null || m === undefined ? "n/a" : (m < 0 ? "-$" : "+$") + Math.abs(m / 1e6).toFixed(2));
const pct = (x) => (x === null || x === undefined ? "n/a" : (x * 100).toFixed(0) + "%");
const signed = (x, d = 1) => (x === null || x === undefined ? "n/a" : (x >= 0 ? "+" : "") + x.toFixed(d));
function clockStr(clock_s) {
  if (clock_s === null || clock_s === undefined) return "?";
  return Math.floor(clock_s / 60) + ":" + String(Math.floor(clock_s % 60)).padStart(2, "0");
}
function periodStr(p) { return !p ? "?" : p <= 4 ? "Q" + p : "OT" + (p - 4); }
function sinceStr(ns, ref) { return ((ref - ns) / 1e9).toFixed(1) + "s"; }

function originBanner(st) {
  const el = $("banner");
  if (!el) return;
  const synth = st.origin === "synthetic" || st.origin === "fixture";
  el.className = "banner" + (synth ? " synthetic" : "");
  el.textContent = synth ? "SYNTHETIC — software test only" : "Origin: " + st.origin + " · tier: " + st.tier;
  if (synth) el.title = "origin: " + st.origin + ", tier: " + st.tier;
}

function sidePill(side) { return side ? `<span class="pill ${esc(side)}">${esc(side.toUpperCase())}</span>` : ""; }

/* Quotes -> table rows (prices are pips; 100 pips = 1 cent; sizes are centi-contracts). */
function quoteTable(quotes) {
  const row = (name, q) => q ? `<tr><th>${name}</th><td class="num">${cents(q.bid)}</td><td class="num">${cents(q.ask)}</td>` +
    `<td class="num">${q.ask_size == null ? "n/a" : (q.ask_size / 100).toFixed(1)}</td><td>${q.valid ? '<span class="fresh">valid</span>' : '<span class="stale">' + esc(q.reason || "invalid") + "</span>"}</td></tr>` : "";
  return `<table class="kv"><tr><th></th><th class="num">Bid</th><th class="num">Offer</th><th class="num">Offer size</th><th>Quote</th></tr>` +
    row("Home", quotes.home) + row("Away", quotes.away) + "</table>";
}
function forecastBlock(fc) {
  if (!fc || fc.status !== "ok") return `<p class="muted">No forecast: ${esc((fc && fc.why) || "insufficient data")}.</p>`;
  return `<table class="kv">
    <tr><th>Projected Home margin, next 8 possessions</th><td class="num">${signed(fc.mean)}</td></tr>
    <tr><th>80% range</th><td class="num">${signed(fc.lo)} to ${signed(fc.hi)}</td></tr>
    <tr><th>Chance Home gains 6+ (baseline)</th><td class="num">${pct(fc.p_home6)} (${pct(fc.base_p_home6)})</td></tr>
    <tr><th>Chance Away gains 6+ (baseline)</th><td class="num">${pct(fc.p_away6)} (${pct(fc.base_p_away6)})</td></tr></table>`;
}
function valuesBlock(values, lot_centi) {
  const row = (name, v) => !v ? "" : v.status !== "ok" ? `<tr><th>${name}</th><td colspan="3" class="muted">${esc(v.why || v.status)}</td></tr>` :
    `<tr><th>${name}</th><td class="num">${money(v.net_micro)}</td><td class="num">${cents(v.breakeven_entry_pips)}</td><td class="num">${"$" + (v.fees_micro / 1e6).toFixed(2)}</td></tr>`;
  return `<table class="kv"><tr><th></th><th class="num">Expected net / lot</th><th class="num">Break-even entry</th><th class="num">Fees</th></tr>` +
    row("Home", values.home) + row("Away", values.away) + `</table>` +
    `<p class="small muted">Lot: ${lot_centi == null ? "?" : lot_centi / 100} contracts. Paper trading only.</p>`;
}
function evidenceList(ev) {
  if (!ev || !ev.length) return '<p class="muted">None.</p>';
  return '<ul class="plain">' + ev.map((e) => {
    if (e.source === "human tag") {
      return `<li><span class="pill human">human tag</span> viewer called <b>${esc((e.direction || "").toUpperCase())}</b> ${esc(e.age_s)}s before the decision (${esc(e.kind)})</li>`;
    }
    return `<li><span class="pill">play_by_play</span> ${e.team ? sidePill(e.team) : ""} ${esc(periodStr(e.period))} · ${esc(e.end_reason || e.end_play_id || "")} ` +
      `<span class="muted small">(${esc(e.pts_home)}-${esc(e.pts_away)} pts)</span></li>`;
  }).join("") + "</ul>";
}
function reasonParagraphs(d) {
  return (d.reason_text || []).slice(1).map((t) => `<p>${esc(t)}</p>`).join("");
}

/* Visible warning when the recording loop has ended but this page is still being served (see /api/health). */
(function watchRecorder() {
  let bar = null;
  async function check() {
    try {
      const h = await api("/api/health");
      if (h && h.loop_ended) {
        if (!bar) {
          bar = document.createElement("div");
          bar.id = "recorder-stopped";
          bar.className = "banner synthetic";
          document.body.insertBefore(bar, document.body.firstChild);
        }
        bar.textContent = "RECORDER STOPPED: nothing is being recorded now" + (h.end_reason ? " (" + h.end_reason + ")" : "") + ". Taps will not be saved.";
      } else if (bar) { bar.remove(); bar = null; }
    } catch (e) { /* server unreachable or no health endpoint: leave the page as it is */ }
  }
  document.addEventListener("DOMContentLoaded", () => { check(); setInterval(check, 5000); });
})();
