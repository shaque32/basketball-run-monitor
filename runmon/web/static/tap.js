"use strict";
(async function () {
  // Reason tags offered after the lock (experiment 003 tests the first three separately).
  const REASONS = ["weak-side corner open", "no creator on floor", "better looks than the score", "other"];
  const PROMPT_TIMEOUT_S = 20;
  const STORE = "runmon.tap.session";
  let gid = null, session = null, st = null, lastTap = null, tags = { confidence: null, reasons: new Set(), dirty: false };
  let promptShown = null, promptTimer = null, handled = new Set();

  const showErr = (m) => { $("err").textContent = m; $("err").classList.toggle("hidden", !m); };
  const practice = () => !!(session && session.mode === "practice");

  /* ------- state polling. Team codes always; score, clock and last play ONLY in a practice session. In a test
     session (the default) those elements do not exist in the page at all. Forecasts and prices are never read. ------- */
  function scorebar(on) {
    const slot = $("scoreslot");
    if (!on) { slot.innerHTML = ""; return; }
    if ($("sh")) return;
    slot.innerHTML = '<div class="scorebar"><div class="score"><span class="h" id="sh"></span><span id="sclock"></span>' +
      '<span class="a" id="sa"></span></div><div class="lp" id="lastplay">&nbsp;</div></div>';
  }
  function renderState() {
    if (!st) return;
    originBanner(st);
    $("code-home").textContent = st.home.code; $("code-away").textContent = st.away.code;
    for (const el of document.querySelectorAll(".pc")) el.textContent = el.parentElement.id === "p-home" ? st.home.code : st.away.code;
    scorebar(practice() && st.score);
    if (!practice() || !st.score) return;
    $("sh").textContent = `${st.home.code} ${st.score.home}`;
    $("sa").textContent = `${st.score.away} ${st.away.code}`;
    $("sclock").textContent = `${periodStr(st.period)} ${clockStr(st.clock_s)}`;
    $("lastplay").textContent = st.last_play ? st.last_play.desc : "";
  }
  async function pollState() {
    try { st = await api("/api/state", { game_id: gid }); renderState(); showErr(""); }
    catch (e) { showErr("Cannot reach the server: " + e.message); }
  }
  function displayed() {
    // What this screen showed at the tap. The server also records the session mode and the list of shown fields.
    if (!practice() || !st || !st.score) return { mode: session ? session.mode : null, shown: [], client_ts_ms: Date.now() };
    return { mode: "practice", shown: ["score", "clock", "last_play"], score_home: st.score.home, score_away: st.score.away,
      period: st.period, clock_s: st.clock_s, clock: clockStr(st.clock_s), last_play: st.last_play ? st.last_play.desc : null,
      cursor_n: st.cursor_n, client_ts_ms: Date.now() };
  }

  /* ------- session ------- */
  function showSession(on) {
    $("startform").classList.toggle("hidden", on);
    $("session").style.display = on ? "flex" : "none";
  }
  async function startSession(ev) {
    ev.preventDefault();
    try {
      gid = $("gamesel").value;
      const mode = $("mode-practice").checked ? "practice" : "test";
      const r = await api("/api/session", null, { action: "start", game_id: gid, viewer: $("viewer").value.trim(),
        blinded: $("blinded").checked, market_visible_elsewhere: $("mkt").checked, mode });
      session = { session_id: r.session_id, game_id: gid, blinded: $("blinded").checked, mode: r.mode || mode };
      localStorage.setItem(STORE, JSON.stringify(session));
      showErr(""); enterSession();
    } catch (e) { showErr("Could not start: " + e.message); }
  }
  function enterSession() {
    showSession(true); arm();
    $("modeline").textContent = practice() ? "PRACTICE session: never counted" : "TEST session: score and clock hidden";
    pollState();
  }
  async function sync() {
    if (!session) return;
    const b = $("sync"); b.disabled = true;
    try {
      await api("/api/session", null, { action: "sync", session_id: session.session_id });
      $("syncmsg").textContent = "Sync logged."; showErr("");
    } catch (e) { showErr("Sync NOT recorded: " + e.message); }
    setTimeout(() => { b.disabled = false; $("syncmsg").textContent = ""; }, 3000);
  }
  async function endSession() {
    try { await api("/api/session", null, { action: "end", session_id: session.session_id }); } catch (e) { /* already gone */ }
    localStorage.removeItem(STORE); session = null; hideOverlay(); showSession(false); scorebar(false);
  }

  /* ------- tapping ------- */
  function setBtns(disabled) { for (const id of ["b-home", "b-away", "b-none"]) $(id).disabled = disabled; }
  function arm() {
    setBtns(false); lastTap = null; tags = { confidence: null, reasons: new Set(), dirty: false };
    $("armed").classList.remove("hidden"); $("locked").classList.add("hidden"); $("follow").classList.add("hidden");
    $("note").value = ""; $("savemsg").textContent = "";
    renderFollow();
  }
  async function postTap(direction, kind, prompt_id) {
    const body = { game_id: gid, session_id: session.session_id, direction, kind, displayed: displayed() };
    if (prompt_id) body.prompt_id = prompt_id;
    return { body, res: await api("/api/tap", null, body) };
  }
  async function spontaneous(direction) {
    setBtns(true);                                   // lock immediately; first tap wins
    if (navigator.vibrate) navigator.vibrate(60);
    const btn = $("b-" + direction); btn.classList.add("flash"); setTimeout(() => btn.classList.remove("flash"), 400);
    try {
      const { res } = await postTap(direction, "spontaneous");
      lastTap = { tap_id: res.tap_id, direction };
      const label = direction === "none" ? "NO READ" : direction.toUpperCase();
      $("locked").textContent = `Locked: ${label} at ${new Date().toLocaleTimeString()}`;
      $("locked").classList.remove("hidden"); $("follow").classList.remove("hidden");
      $("follow").scrollIntoView({ block: "nearest" });
      showErr("");
    } catch (e) { setBtns(false); showErr("Tap NOT recorded: " + e.message + ". Tap again."); }
  }
  function renderFollow() {
    $("conf").innerHTML = [1, 2, 3, 4, 5].map((n) => `<button class="conf" data-n="${n}" aria-pressed="${tags.confidence === n}">${n}</button>`).join("");
    $("chips").innerHTML = REASONS.map((r, i) => `<button class="chip" data-i="${i}" aria-pressed="${tags.reasons.has(r)}">${esc(r)}</button>`).join("");
  }
  async function saveTags() {
    if (!lastTap) return true;
    try {
      await api("/api/tag", null, { game_id: gid, tap_id: lastTap.tap_id, confidence: tags.confidence,
        reasons: [...tags.reasons], note: $("note").value.trim() });
      tags.dirty = false; $("savemsg").textContent = "Tags saved."; return true;
    } catch (e) { showErr("Tags not saved: " + e.message); return false; }
  }

  /* ------- prompts ------- */
  async function pollPrompt() {
    if (!session || promptShown) return;
    try {
      const p = await api("/api/prompt", { session_id: session.session_id });
      if (p && p.prompt_id && !handled.has(p.prompt_id) && (p.due_in_s || 0) <= 0) showPrompt(p.prompt_id);
    } catch (e) {
      if (/session/i.test(e.message)) { localStorage.removeItem(STORE); session = null; showSession(false); showErr("Session ended."); }
    }
  }
  function showPrompt(id) {
    promptShown = id; let left = PROMPT_TIMEOUT_S;
    $("overlay").classList.remove("hidden");
    if (navigator.vibrate) navigator.vibrate([120, 60, 120]);
    const upd = () => { $("countdown").textContent = `Auto-skip in ${left} s`; };
    upd();
    promptTimer = setInterval(() => { left -= 1; upd(); if (left <= 0) answerPrompt("skipped"); }, 1000);
  }
  function hideOverlay() { clearInterval(promptTimer); promptShown = null; $("overlay").classList.add("hidden"); }
  async function answerPrompt(direction) {
    const id = promptShown; if (!id) return;
    handled.add(id); hideOverlay();
    if (navigator.vibrate) navigator.vibrate(40);
    try { await postTap(direction, "prompted", id); showErr(""); }
    catch (e) { showErr("Prompt answer not recorded: " + e.message); }
  }

  /* ------- wiring ------- */
  $("startform").addEventListener("submit", startSession);
  $("gamesel").addEventListener("change", () => { gid = $("gamesel").value; pollState(); });
  $("b-home").addEventListener("click", () => spontaneous("home"));
  $("b-away").addEventListener("click", () => spontaneous("away"));
  $("b-none").addEventListener("click", () => spontaneous("none"));
  $("p-home").addEventListener("click", () => answerPrompt("home"));
  $("p-away").addEventListener("click", () => answerPrompt("away"));
  $("p-none").addEventListener("click", () => answerPrompt("none"));
  $("p-skip").addEventListener("click", () => answerPrompt("skipped"));
  $("end").addEventListener("click", endSession);
  $("sync").addEventListener("click", sync);
  $("save").addEventListener("click", saveTags);
  $("next").addEventListener("click", async () => { if (tags.dirty || $("note").value.trim()) await saveTags(); arm(); });
  $("conf").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    const n = +b.dataset.n; tags.confidence = tags.confidence === n ? null : n; tags.dirty = true; renderFollow(); });
  $("chips").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return;
    const r = REASONS[+b.dataset.i]; tags.reasons.has(r) ? tags.reasons.delete(r) : tags.reasons.add(r); tags.dirty = true; renderFollow(); });
  $("note").addEventListener("input", () => { tags.dirty = true; });

  try {
    const games = await api("/api/games");
    const want = new URLSearchParams(location.search).get("game_id");
    $("gamesel").innerHTML = games.map((g) => `<option value="${esc(g.game_id)}"${g.game_id === want ? " selected" : ""}>${esc(g.title)}</option>`).join("");
    gid = want || (games[0] && games[0].game_id);
    const saved = JSON.parse(localStorage.getItem(STORE) || "null");
    if (saved && saved.game_id === gid) { session = saved; enterSession(); } else { showSession(false); pollState(); }
  } catch (e) { showErr("Cannot load games: " + e.message); }
  setInterval(() => { if (gid) pollState(); }, 2000);
  setInterval(pollPrompt, 2000);
})();
