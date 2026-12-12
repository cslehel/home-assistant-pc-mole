"""The small local pages served by the API: the setup / status page (``api.enabled``) and,
in workplace mode, the employees' "My activity" page."""
from __future__ import annotations

SETUP_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PC Mole</title>
<style>
  :root { --bg:#f5f6f8; --card:#fff; --fg:#1d232a; --muted:#6b7480; --line:#e2e5ea; --ok:#2ea043; --warn:#e6a217; --bad:#c0392b; --acc:#2563eb; }
  @media (prefers-color-scheme: dark) { :root { --bg:#14181d; --card:#1c2129; --fg:#e6e9ee; --muted:#98a2b3; --line:#2b323c; } }
  * { box-sizing: border-box; }
  body { margin:0; font:15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:var(--fg); }
  header { display:flex; align-items:center; gap:12px; padding:14px 18px; border-bottom:1px solid var(--line); background:var(--card); position:sticky; top:0; }
  header h1 { font-size:18px; margin:0; flex:1; }
  header .dot { width:10px; height:10px; border-radius:50%; background:var(--muted); display:inline-block; }
  header .dot.on { background:var(--ok); }
  main { max-width:1100px; margin:0 auto; padding:18px; display:grid; gap:18px; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; }
  .card h2 { margin:0 0 10px; font-size:15px; letter-spacing:.02em; text-transform:uppercase; color:var(--muted); }
  .wide { grid-column: 1 / -1; }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; }
  .pill { display:inline-block; padding:1px 8px; border-radius:999px; font-size:12px; background:var(--line); }
  .pill.active,.pill.passive,.pill.ok { background:#dff5e3; color:#116329; }
  .pill.idle,.pill.warn { background:#fff3d6; color:#7a4b00; }
  .pill.away,.pill.blocked,.pill.used_up,.pill.outside_hours,.pill.bad { background:#fde2e1; color:#8a1c14; }
  .muted { color:var(--muted); }
  input, select, button, textarea { font:inherit; color:inherit; background:var(--bg); border:1px solid var(--line); border-radius:6px; padding:6px 8px; }
  button { cursor:pointer; background:var(--acc); color:#fff; border-color:transparent; }
  button.secondary { background:var(--line); color:var(--fg); }
  button:disabled { opacity:.5; cursor:default; }
  .row { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:6px 0; }
  textarea { width:100%; min-height:380px; font:13px/1.4 ui-monospace, SFMono-Regular, Consolas, monospace; white-space:pre; }
  #msg { min-height:1.4em; }
  .bar { height:6px; background:var(--line); border-radius:3px; overflow:hidden; }
  .bar > i { display:block; height:100%; background:var(--ok); }
  .bar.warn > i { background:var(--warn); } .bar.bad > i { background:var(--bad); }
  details summary { cursor:pointer; color:var(--muted); }
  code { font-size:13px; }
</style>
</head>
<body>
<header>
  <span class="dot" id="dot"></span>
  <h1 id="title">PC Mole</h1>
  <span class="muted" id="sub"></span>
  <input id="token" type="password" placeholder="API token" size="22">
  <button class="secondary" id="saveTok">Use token</button>
  <button class="secondary" id="forgetTok" title="Remove the token from this page">Forget token</button>
</header>
<main>
  <section class="card wide">
    <h2>Users</h2>
    <table><thead><tr><th>User</th><th>Status</th><th>Presence</th><th>Activity</th><th>Today</th><th>Remaining</th><th>Rules / mode</th><th>Actions</th></tr></thead>
    <tbody id="users"></tbody></table>
  </section>
  <section class="card">
    <h2>This PC</h2>
    <table id="pc"></table>
  </section>
  <section class="card">
    <h2>Recent events</h2>
    <table><tbody id="events"></tbody></table>
  </section>
  <section class="card wide">
    <h2>Configuration <span class="muted" id="cfgpath"></span></h2>
    <div class="row">
      <button class="secondary" id="loadCfg">Load config.yaml</button>
      <button id="saveCfg" disabled>Validate, save &amp; reload</button>
      <button class="secondary" id="reload">Reload from disk</button>
      <span id="msg"></span>
    </div>
    <textarea id="cfg" spellcheck="false" placeholder="Enter the API token above, then load the configuration."></textarea>
    <details><summary>Notes</summary>
      <p class="muted">Saving validates the YAML first and refuses invalid files. Changes to <code>storage</code>, <code>logging</code>, the agent's IPC port and the API section need a service restart; everything else applies immediately. The token is <code>api.token</code> in the config. Loading and saving the configuration here needs <code>api.admin_token</code> when one is set, otherwise <code>api.token</code> with <code>api.allow_config_edit: true</code>.</p>
    </details>
  </section>
</main>
<script>
(() => {
  const $ = (id) => document.getElementById(id);
  // The token lives in this tab only (sessionStorage: gone when the tab closes), never in
  // localStorage, where it stayed on the PC for every later user of this browser profile.
  const store = (() => { try { return window.sessionStorage; } catch { return null; } })();
  try { localStorage.removeItem("pcmole_token"); } catch {}   // what an earlier version left behind
  let token = "";
  try { token = (store && store.getItem("pcmole_token")) || ""; } catch {}
  $("token").value = token;
  $("saveTok").onclick = () => { token = $("token").value.trim(); try { store && store.setItem("pcmole_token", token); } catch {} refresh(); };
  $("forgetTok").onclick = () => { token = ""; $("token").value = ""; try { store && store.removeItem("pcmole_token"); } catch {}
    $("cfg").value = ""; $("saveCfg").disabled = true; $("msg").textContent = "Token forgotten."; refresh(); };
  const headers = () => token ? { "Authorization": "Bearer " + token, "Content-Type": "application/json" } : { "Content-Type": "application/json" };
  const fmtMin = (m) => m == null ? "–" : (m >= 60 ? Math.floor(m / 60) + " h " + String(Math.round(m % 60)).padStart(2, "0") + " min" : Math.round(m) + " min");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  // (escaped like everything else that comes from the PC: the states are fixed words today, and
  // nothing here may depend on that staying so)
  const pill = (t) => `<span class="pill ${esc(t || "")}">${esc(t || "–")}</span>`;
  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: headers() }, opts || {}));
    const text = await r.text();
    let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!r.ok) throw new Error((data && data.error) || r.statusText);
    return data;
  }
  async function command(payload) {
    try { const r = await api("/api/command", { method: "POST", body: JSON.stringify(payload) });
      $("msg").textContent = r.ok ? "OK" : ("Refused: " + (r.error || "")); }
    catch (e) { $("msg").textContent = "Error: " + e.message; }
    setTimeout(refresh, 400);
  }
  // The buttons carry their command as data attributes and one listener runs them: nothing a
  // user name could contain ever becomes script (the page's CSP allows no inline handlers anyway).
  const button = (label, action, user, extra, secondary) =>
    `<button${secondary ? ' class="secondary"' : ""} data-action="${esc(action)}" data-user="${esc(user)}"${extra ? ` data-minutes="${Number(extra) || 0}"` : ""}>${esc(label)}</button>`;
  $("users").addEventListener("click", (ev) => {
    const b = ev.target.closest("button[data-action]");
    if (!b) return;
    const payload = { action: b.dataset.action, user: b.dataset.user };
    if (b.dataset.minutes) payload.minutes = Number(b.dataset.minutes);
    command(payload);
  });
  function userRow(u) {
    const rem = u.remaining_minutes;
    const lim = u.limit_minutes;
    let bar = "";
    if (u.managed && lim) {
      const pct = Math.max(0, Math.min(100, 100 * (u.used_minutes || 0) / (lim + (u.bonus_minutes || 0) + (u.rollover_minutes || 0))));
      bar = `<div class="bar ${rem <= 0 ? "bad" : rem <= 15 ? "warn" : ""}"><i style="width:${pct}%"></i></div>`;
    }
    const rules = Object.entries(u.rules || {}).map(([k, r]) => `${esc(r.name)}: ${pill(r.state)}`).join("<br>");
    const mode = [u.focus_active ? pill("focus " + fmtMin(u.focus_remaining_minutes)) : "", u.blocked ? pill("paused") : "", u.past_bedtime ? pill("bedtime") : "", u.login_blocked ? pill("login blocked") : ""].filter(Boolean).join(" ");
    const act = [u.activity, u.app, u.domain, u.now_playing ? "♪ " + u.now_playing : ""].filter(Boolean).map(esc).join(" · ");
    const n = esc(u.user);
    const actions = u.managed ? [
      button("+15", "add_minutes", u.user, 15), button("+30", "add_minutes", u.user, 30),
      button(u.blocked ? "Resume" : "Pause", u.blocked ? "unblock" : "block", u.user, 0, true),
      button(u.focus_active ? "End focus" : "Focus", u.focus_active ? "focus_off" : "focus", u.user, 0, true),
      button("Log off", "logoff", u.user, 0, true)].join(" ") :
      button("Log off", "logoff", u.user, 0, true);
    return `<tr><td><b>${esc(u.name || u.user)}</b><br><span class="muted">${n}${u.managed ? "" : " · unlimited"}</span></td>
      <td>${pill(u.status)}</td><td>${pill(u.presence)}<br><span class="muted">${esc((u.presence_details || {}).reason || "")}</span></td>
      <td>${act || "–"}</td><td>${fmtMin(u.used_minutes)}${bar}</td>
      <td>${u.managed ? fmtMin(rem) + (u.weekly_limit_minutes ? "<br><span class='muted'>week " + fmtMin(u.weekly_remaining_minutes) + "</span>" : "") : "–"}</td>
      <td>${rules}<br>${mode}</td><td class="row">${actions}</td></tr>`;
  }
  async function refresh() {
    try {
      const [pc, users, events] = await Promise.all([api("/api/status"), api("/api/users"), api("/api/events?n=12")]);
      $("dot").classList.add("on");
      $("title").textContent = "PC Mole · " + (pc.device_name || "");
      const info = pc.service_info || {};
      $("sub").textContent = `v${info.version || ""} · ${pc.logged_in_users || "nobody logged in"}`;
      $("cfgpath").textContent = info.config || "";
      $("users").innerHTML = Object.values(users).sort((a, b) => (a.user > b.user ? 1 : -1)).map(userRow).join("") || "<tr><td colspan=8 class=muted>No users yet.</td></tr>";
      const rows = [["CPU", (pc.cpu_percent ?? "–") + " %"], ["Memory", (pc.memory_percent ?? "–") + " %"], ["Active sessions", pc.active_sessions],
        ["Time limits", pc.time_limits_enabled ? "on" : "off"], ["Parent at home", pc.parent_present ? "yes" : "no"],
        ["Parent PIN", pc.parent_pin_enabled ? (pc.parent_unlocked ? "unlocked" : "locked") : "not set"],
        ["Pending updates", pc.pending_updates ?? "–"], ["Reboot pending", pc.reboot_pending == null ? "–" : (pc.reboot_pending ? "yes" : "no")],
        ["USB devices", pc.usb_devices ?? "–"], ["Printer", pc.printer_status ?? "–"], ["Top process", pc.top_process ?? "–"],
        ["Uptime", pc.uptime_hours != null ? pc.uptime_hours.toFixed(1) + " h" : "–"]];
      $("pc").innerHTML = rows.map(([k, v]) => `<tr><th>${k}</th><td>${esc(v)}</td></tr>`).join("");
      $("events").innerHTML = events.map((e) => `<tr><td class="muted">${new Date(e.ts * 1000).toLocaleTimeString()}</td><td>${esc(e.user || "")}</td><td>${esc(e.kind)}</td><td class="muted">${esc(e.detail || "")}</td></tr>`).join("");
    } catch (e) { $("dot").classList.remove("on"); $("sub").textContent = e.message === "unauthorized" ? "enter the API token (or the read token) to see this PC" : "not connected: " + e.message; }
  }
  $("loadCfg").onclick = async () => { try { $("cfg").value = await api("/api/config"); $("saveCfg").disabled = false; $("msg").textContent = "Loaded."; } catch (e) { $("msg").textContent = "Error: " + e.message; } };
  $("saveCfg").onclick = async () => {
    $("msg").textContent = "Validating…";
    try { const r = await api("/api/config", { method: "PUT", body: $("cfg").value, headers: Object.assign(headers(), { "Content-Type": "text/yaml" }) });
      // (an empty list is "true" in JavaScript: without the length every save ended in "Restart the service for: ")
      $("msg").textContent = r.ok ? ("Saved and reloaded." + (r.restart_needed && r.restart_needed.length ? " Restart the service for: " + r.restart_needed.join(", ") : "")) : ("Rejected: " + r.error); }
    catch (e) { $("msg").textContent = "Error: " + e.message; }
    refresh();
  };
  $("reload").onclick = () => api("/api/reload", { method: "POST" }).then((r) => { $("msg").textContent = r.ok ? "Reloaded." : ("Failed: " + r.error); refresh(); }).catch((e) => { $("msg").textContent = "Error: " + e.message; });
  refresh();
  setInterval(refresh, 5000);
})();
</script>
</body>
</html>
"""


# The employees' own figures in workplace mode ("My activity" in the tray; docs/WORKPLACE.md).
# Served by the "My activity" server on 127.0.0.1 only.  The page holds no data: the tray
# opens it as /me?t=<link>, it moves the link out of the address bar into this tab's
# sessionStorage and sends it with every request; the service answers with the figures of
# the employee it gave that link to.
MY_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>My activity</title>
<style>
  :root { --bg:#f5f6f8; --card:#fff; --fg:#1d232a; --muted:#6b7480; --line:#e2e5ea; --work:#2563eb; --other:#e6a217;
          --idle:#9aa4b2; --away:#c7cdd6; --locked:#5b6470; --ok:#2ea043; }
  @media (prefers-color-scheme: dark) { :root { --bg:#14181d; --card:#1c2129; --fg:#e6e9ee; --muted:#98a2b3; --line:#2b323c;
          --idle:#5d6673; --away:#3a424d; --locked:#8a94a3; } }
  * { box-sizing: border-box; }
  body { margin:0; font:15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:var(--fg); }
  header { display:flex; flex-wrap:wrap; align-items:center; gap:12px; padding:14px 18px; border-bottom:1px solid var(--line); background:var(--card); }
  header h1 { font-size:18px; margin:0; flex:1; }
  main { max-width:1000px; margin:0 auto; padding:18px; display:grid; gap:18px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; min-width:0; overflow-x:auto; }
  .card h2 { margin:0 0 10px; font-size:14px; letter-spacing:.02em; text-transform:uppercase; color:var(--muted); }
  .wide { grid-column: 1 / -1; }
  .muted { color:var(--muted); }
  .pill { display:inline-block; padding:2px 10px; border-radius:999px; font-size:13px; background:var(--line); }
  .pill.on { background:#e7e2fb; color:#4c1d95; } .pill.off { background:var(--line); color:var(--muted); }
  .tiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap:10px; }
  .tile { border:1px solid var(--line); border-radius:8px; padding:10px; }
  .tile b { display:block; font-size:22px; }
  .tile i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px; vertical-align:baseline; }
  .stack { display:flex; height:12px; border-radius:6px; overflow:hidden; background:var(--line); margin:12px 0 4px; }
  .stack > span { display:block; height:100%; }
  .work { background:var(--work); } .other { background:var(--other); } .idle { background:var(--idle); }
  .away { background:var(--away); } .locked { background:var(--locked); }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; }
  th.num, td.num { text-align:right; white-space:nowrap; }
  td.day { white-space:nowrap; }
  @media (max-width: 640px) { .daybar { display:none; } main { padding:10px; gap:10px; } }
  .tag { display:inline-block; padding:0 8px; border-radius:999px; font-size:12px; }
  .tag.work { background:#dbe7fe; color:#1e40af; } .tag.other { background:#fff3d6; color:#7a4b00; }
  .tag.partly { background:#e8eefc; color:#3b4a6b; } .tag.browser { background:var(--line); color:var(--muted); }
  ul { margin:6px 0; padding-left:20px; }
  #msg { padding:16px 18px; }
  button { font:inherit; cursor:pointer; color:var(--fg); background:var(--line); border:1px solid transparent; border-radius:6px; padding:4px 10px; }
</style>
</head>
<body>
<header>
  <h1 id="title">My activity</h1>
  <span id="state" class="pill off">…</span>
  <button id="download" type="button" title="Everything recorded about you in the last 90 days, as a CSV file">Download</button>
  <button id="refresh" type="button">Refresh</button>
</header>
<div id="msg" class="muted">Loading…</div>
<main id="main" hidden>
  <section class="card wide">
    <h2>Today <span class="muted" id="today"></span></h2>
    <div class="tiles" id="tiles"></div>
    <div class="stack" id="stack"></div>
    <div class="muted" id="week"></div>
  </section>
  <section class="card wide">
    <h2>Last 7 days</h2>
    <table><thead><tr><th>Day</th><th class="num">Work</th><th class="num">Other</th><th class="num">Idle</th><th class="num">Away</th><th class="num">Locked</th><th class="daybar" style="width:35%"></th></tr></thead>
    <tbody id="days"></tbody></table>
  </section>
  <section class="card">
    <h2>Programs today</h2>
    <table><tbody id="apps"></tbody></table>
  </section>
  <section class="card">
    <h2>Websites today</h2>
    <table><tbody id="sites"></tbody></table>
  </section>
  <section class="card wide">
    <h2>What is recorded</h2>
    <div id="about"></div>
  </section>
</main>
<script>
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const fmt = (m) => { m = Math.round(Number(m) || 0); return m >= 60 ? Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0") + " min" : m + " min"; };
  // The link arrives as ?t=...: kept in this tab only and taken out of the address bar (and so out of the history).
  const store = (() => { try { return window.sessionStorage; } catch { return null; } })();
  let link = "";
  try {
    const params = new URLSearchParams(location.search);
    if (params.get("t")) { link = params.get("t"); store && store.setItem("pcmole_me", link); history.replaceState(null, "", location.pathname); }
    else { link = (store && store.getItem("pcmole_me")) || ""; }
  } catch {}
  const KINDS = [["work", "Work"], ["other", "Other"], ["idle", "Idle"], ["away", "Away"], ["locked", "Locked"]];
  function tiles(t) {
    return KINDS.map(([k, label]) => `<div class="tile"><span class="muted"><i class="${k}"></i>${label}</span><b>${fmt(t[k + "_minutes"])}</b></div>`).join("");
  }
  function stack(t) {
    const total = KINDS.reduce((s, [k]) => s + (Number(t[k + "_minutes"]) || 0), 0);
    if (!total) return "";
    return KINDS.map(([k, label]) => { const v = Number(t[k + "_minutes"]) || 0;
      return v ? `<span class="${k}" style="width:${(100 * v / total).toFixed(2)}%" title="${label}: ${fmt(v)}"></span>` : ""; }).join("");
  }
  const tag = (v) => `<span class="tag ${esc(v)}">${esc({work: "work", other: "other", partly: "partly work", browser: "browser"}[v] || v)}</span>`;
  const rows = (items, empty) => items.length ? items.map((x) => `<tr><td>${esc(x.name)}</td><td>${tag(x.verdict)}</td><td class="num">${fmt(x.minutes)}</td></tr>`).join("")
    : `<tr><td class="muted">${empty}</td></tr>`;
  function render(d) {
    $("title").textContent = "My activity · " + (d.name || d.user) + " on " + (d.device || "this PC");
    const st = $("state");
    st.textContent = d.recording ? "Recording now" : (d.excluded ? "Your activity is not recorded" : "Not recording now (outside work hours)");
    st.className = "pill " + (d.recording ? "on" : "off");
    $("today").textContent = d.date || "";
    $("tiles").innerHTML = tiles(d.today || {});
    $("stack").innerHTML = stack(d.today || {});
    const w = d.week || {};
    $("week").textContent = `This week: ${fmt(w.work_minutes)} work, ${fmt(w.other_minutes)} other, ${fmt(w.idle_minutes)} idle.`;
    $("days").innerHTML = (d.days || []).slice().reverse().map((day) =>
      `<tr><td class="day">${esc(day.date)}</td>${KINDS.map(([k]) => `<td class="num">${fmt(day[k + "_minutes"])}</td>`).join("")}<td class="daybar"><div class="stack">${stack(day)}</div></td></tr>`).join("");
    $("apps").innerHTML = rows(d.apps || [], "Nothing recorded today.");
    $("sites").innerHTML = rows(d.sites || [], "Nothing recorded today.");
    const dec = d.declared || {};
    const list = (xs) => xs && xs.length ? xs.map(esc).join(", ") : "<span class='muted'>none</span>";
    const hours = d.work_hours ? Object.entries(d.work_hours).map(([day, h]) => `${esc(day)} ${esc(h)}`).join(" · ") : "all day, every day";
    $("about").innerHTML = `
      <p><b>Recorded:</b></p><ul>${(d.recorded || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p><b>Never recorded:</b></p><ul>${(d.not_recorded || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p><b>Counts as work:</b> programs ${list(dec.apps)}; websites ${list(dec.sites)}${dec.categories && dec.categories.length ? "; site categories " + list(dec.categories) : ""}.
         A browser is judged by the website in front of it.</p>
      <p><b>Recorded during:</b> ${hours}.</p>
      <p class="muted">The figures are kept for ${esc(d.retention_days)} days. This page shows exactly what is recorded about you on this PC.
         It refreshes every minute; this link works for ${esc(d.link_hours || 8)} hours - open "My activity" from the PC Mole icon for a new one.</p>`;
    $("msg").hidden = true;
    $("main").hidden = false;
  }
  async function refresh() {
    if (!link) { $("msg").textContent = "Open \"My activity\" from the PC Mole icon in the notification area."; return; }
    try {
      const r = await fetch("/api/me", { headers: { "Authorization": "Bearer " + link }, cache: "no-store" });
      if (r.status === 401) {
        $("main").hidden = true; $("msg").hidden = false;
        $("msg").textContent = "This link has expired. Open \"My activity\" from the PC Mole icon again.";
        try { store && store.removeItem("pcmole_me"); } catch {}
        link = "";
        return;
      }
      if (!r.ok) throw new Error(r.statusText);
      render(await r.json());
    } catch (e) {
      $("msg").hidden = false;
      $("msg").textContent = "The PC Mole service cannot be reached right now (" + e.message + ").";
    }
  }
  // Everything that is recorded, as a file: fetched with the link (never put into an address) and handed to the browser.
  async function download() {
    if (!link) return;
    try {
      const r = await fetch("/api/me/export?format=csv&days=90", { headers: { "Authorization": "Bearer " + link }, cache: "no-store" });
      if (!r.ok) throw new Error(r.status === 401 ? "the link has expired" : r.statusText);
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url; a.download = "my-activity.csv";
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      $("msg").hidden = false;
      $("msg").textContent = "The download did not work (" + e.message + ").";
    }
  }
  $("refresh").addEventListener("click", refresh);
  $("download").addEventListener("click", download);
  refresh();
  setInterval(refresh, 60000);
})();
</script>
</body>
</html>
"""


# The page for a limited user ("My time", parental mode): what is left, why something was closed,
# and the place to ask for more.  Like "My activity" it holds no data itself: it shows what the
# service answers to the link it was opened with.  Every text on it can be replaced (and so
# translated): the service sends the labels of the language in force with the figures.
MY_TIME_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>My time</title>
<style>
  :root { --bg:#f5f6f8; --card:#fff; --fg:#1d232a; --muted:#6b7480; --line:#e2e5ea; --open:#2ea043; --hours:#9aa4b2;
          --bedtime:#5b6470; --warn:#e6a217; --bad:#c0392b; --focus:#2563eb; }
  @media (prefers-color-scheme: dark) { :root { --bg:#14181d; --card:#1c2129; --fg:#e6e9ee; --muted:#98a2b3; --line:#2b323c;
          --hours:#4a5360; --bedtime:#2f3640; } }
  * { box-sizing: border-box; }
  body { margin:0; font:15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:var(--fg); }
  header { display:flex; flex-wrap:wrap; align-items:center; gap:12px; padding:14px 18px; border-bottom:1px solid var(--line); background:var(--card); }
  header h1 { font-size:18px; margin:0; flex:1; }
  main { max-width:1000px; margin:0 auto; padding:18px; display:grid; gap:18px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; min-width:0; overflow-x:auto; }
  .card h2 { margin:0 0 10px; font-size:14px; letter-spacing:.02em; text-transform:uppercase; color:var(--muted); }
  .wide { grid-column: 1 / -1; }
  .muted { color:var(--muted); }
  .pill { display:inline-block; padding:2px 10px; border-radius:999px; font-size:13px; background:var(--line); }
  .pill.ok { background:#dcf5e3; color:#14532d; } .pill.warn { background:#fff3d6; color:#7a4b00; }
  .pill.blocked { background:#fde3df; color:#7f1d1d; } .pill.focus { background:#dbe7fe; color:#1e40af; }
  .tiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap:10px; }
  .tile { border:1px solid var(--line); border-radius:8px; padding:10px; }
  .tile b { display:block; font-size:22px; }
  .day { position:relative; display:flex; height:16px; border-radius:8px; overflow:hidden; background:var(--line); margin:14px 0 2px; }
  .day > span { display:block; height:100%; }
  .day .open { background:var(--open); } .day .hours { background:var(--hours); } .day .bedtime { background:var(--bedtime); }
  .day .now { position:absolute; left:0; top:0; height:100%; background:transparent; border-right:2px solid var(--fg); }
  .scale { display:flex; justify-content:space-between; font-size:12px; color:var(--muted); }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; }
  th.num, td.num { text-align:right; white-space:nowrap; }
  .tag { display:inline-block; padding:0 8px; border-radius:999px; font-size:12px; background:var(--line); color:var(--muted); }
  .tag.ok { background:#dcf5e3; color:#14532d; } .tag.used_up, .tag.blocked, .tag.outside_hours { background:#fde3df; color:#7f1d1d; }
  #msg { padding:16px 18px; }
  button { font:inherit; cursor:pointer; color:var(--fg); background:var(--line); border:1px solid transparent; border-radius:6px; padding:6px 12px; }
  button.ask { background:var(--focus); color:#fff; margin:0 8px 8px 0; }
  button:disabled { opacity:.5; cursor:default; }
  input { font:inherit; padding:6px 10px; border:1px solid var(--line); border-radius:6px; background:var(--bg); color:var(--fg); width:9em; letter-spacing:.15em; }
  #answer { margin:10px 0 0; min-height:1.4em; }
  #answer.good { color:var(--open); } #answer.bad { color:var(--bad); }
  @media (max-width: 640px) { main { padding:10px; gap:10px; } }
</style>
</head>
<body>
<header>
  <h1 id="title">My time</h1>
  <span id="state" class="pill">…</span>
  <button id="refresh" type="button">Refresh</button>
</header>
<div id="msg" class="muted">Loading…</div>
<main id="main" hidden>
  <section class="card wide">
    <h2 id="h_today">Today</h2>
    <div class="tiles" id="tiles"></div>
    <div class="day" id="day"></div>
    <div class="scale"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>
    <div class="muted" id="daynote"></div>
  </section>
  <section class="card">
    <h2 id="h_more">More time</h2>
    <div id="pending" class="muted"></div>
    <div id="asks"></div>
    <div id="codebox" hidden>
      <p class="muted" id="codehint"></p>
      <input id="code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="7" placeholder="000000">
      <button id="usecode" type="button">Use code</button>
    </div>
    <p id="answer" role="status"></p>
  </section>
  <section class="card">
    <h2 id="h_closed">Closed lately</h2>
    <table><tbody id="closed"></tbody></table>
  </section>
  <section class="card wide">
    <h2 id="h_rules">Programs and websites with a limit</h2>
    <table><thead><tr><th id="c_rule">Rule</th><th id="c_what">Applies to</th><th id="c_state">Now</th><th class="num" id="c_used">Used today</th><th class="num" id="c_left">Left</th></tr></thead>
    <tbody id="rules"></tbody></table>
  </section>
  <section class="card wide">
    <h2 id="h_week">Last 7 days</h2>
    <table><tbody id="history"></tbody></table>
    <p class="muted" id="foot"></p>
  </section>
</main>
<script>
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  // Every text of the page, in English; the service sends the ones of the language in force (labels).
  const TEXT = {
    title: "My time", on: "on", refresh: "Refresh", today: "Today", more: "More time", closed: "Closed lately",
    rules: "Programs and websites with a limit", week: "Last 7 days",
    left_today: "Left today", used_today: "Used today", left_week: "Left this week", bedtime: "Bedtime", limit: "Limit today",
    no_limit: "no limit", none: "none", minutes: "{m} min", hours_minutes: "{h} h {m} min",
    day_open: "open", day_hours: "outside your hours", day_bedtime: "bedtime",
    ends_at: "If you stay on, your time is up at {time}.", opens_at: "The PC opens for you again at {time}.",
    paused_until: "Paused until {time}.", bonus: "Includes {m} extra minutes.",
    ask: "Ask for {m} minutes", asked: "You asked for {m} minutes. Waiting for an answer.",
    ask_unavailable: "Asking for more time is not available right now.",
    code_hint: "Got a code from a parent? Type its six digits here.", use_code: "Use code",
    nothing_closed: "Nothing was closed.", no_rules: "No program or website has a limit of its own.",
    c_rule: "Rule", c_what: "Applies to", c_state: "Now", c_used: "Used today", c_left: "Left",
    state_ok: "allowed", state_used_up: "used up", state_blocked: "not allowed", state_outside_hours: "not at this time",
    only_hours: "only {hours}", per_week: "{m} left this week",
    foot: "This page shows what PC Mole counts for you on this PC. It refreshes every minute; the link works for {hours} hours - open \"My time\" from the PC Mole icon for a new one.",
    open_from_icon: "Open \"My time\" from the PC Mole icon in the notification area.",
    expired: "This link has expired. Open \"My time\" from the PC Mole icon again.",
    unreachable: "The PC Mole service cannot be reached right now ({error}).",
    failed: "That did not work ({error})."
  };
  let labels = {};
  const T = (key, values) => String(labels[key] || TEXT[key] || key).replace(/\{(\w+)\}/g, (_, name) => (values && name in values) ? values[name] : "");
  const fmt = (m) => { m = Math.max(0, Math.round(Number(m) || 0)); return m >= 60 ? T("hours_minutes", {h: Math.floor(m / 60), m: String(m % 60).padStart(2, "0")}) : T("minutes", {m}); };
  const clock = (iso) => { const m = /T(\d\d:\d\d)/.exec(String(iso || "")); return m ? m[1] : String(iso || ""); };
  // The link arrives as ?t=...: kept in this tab only and taken out of the address bar (and so out of the history).
  const store = (() => { try { return window.sessionStorage; } catch { return null; } })();
  let link = "";
  try {
    const params = new URLSearchParams(location.search);
    if (params.get("t")) { link = params.get("t"); store && store.setItem("pcmole_me", link); history.replaceState(null, "", location.pathname); }
    else { link = (store && store.getItem("pcmole_me")) || ""; }
  } catch {}
  const tile = (label, value) => `<div class="tile"><span class="muted">${esc(label)}</span><b>${esc(value)}</b></div>`;
  function dayBar(s) {
    const spans = (s && s.spans) || [];
    const bar = spans.map((x) => { const w = (Number(x.to_minute) - Number(x.from_minute)) / 14.4;
      return w > 0 ? `<span class="${esc(x.kind)}" style="width:${w.toFixed(3)}%" title="${esc(x.from)}-${esc(x.to)}: ${esc(T("day_" + x.kind))}"></span>` : ""; }).join("");
    const now = /T(\d\d):(\d\d)/.exec(String((s && s.now) || ""));
    const at = now ? (Number(now[1]) * 60 + Number(now[2])) / 14.4 : -1;
    // (the mark for "now": a transparent span from the left edge, its right border the line)
    return bar + (at >= 0 ? `<span class="now" style="width:${at.toFixed(3)}%"></span>` : "");
  }
  function ruleRow(r) {
    const what = [].concat(r.apps || [], r.sites || [], r.categories || []).map(esc).join(", ");
    const extra = [r.hours_today ? T("only_hours", {hours: r.hours_today}) : "",
                   r.weekly_remaining_minutes != null ? T("per_week", {m: fmt(r.weekly_remaining_minutes)}) : ""].filter(Boolean).map(esc).join(" · ");
    const left = r.blocked ? "" : (r.remaining_minutes == null ? T("no_limit") : fmt(r.remaining_minutes));
    return `<tr><td>${esc(r.name)}</td><td>${what}${extra ? `<div class="muted">${extra}</div>` : ""}</td>` +
      `<td><span class="tag ${esc(r.state)}">${esc(T("state_" + r.state))}</span></td>` +
      `<td class="num">${esc(fmt(r.used_minutes))}</td><td class="num">${esc(left)}</td></tr>`;
  }
  function render(d) {
    labels = (d.labels && typeof d.labels === "object") ? d.labels : {};
    for (const [id, key] of [["refresh", "refresh"], ["h_today", "today"], ["h_more", "more"], ["h_closed", "closed"], ["h_rules", "rules"],
                             ["h_week", "week"], ["c_rule", "c_rule"], ["c_what", "c_what"], ["c_state", "c_state"], ["c_used", "c_used"],
                             ["c_left", "c_left"], ["usecode", "use_code"], ["codehint", "code_hint"]]) $(id).textContent = T(key);
    document.title = T("title");
    $("title").textContent = T("title") + " · " + (d.name || d.user) + " " + T("on") + " " + (d.device || "PC");
    const st = $("state");
    st.textContent = d.status || "";
    st.className = "pill " + (["ok", "warn", "blocked", "focus"].includes(d.state) ? d.state : "");
    const sch = d.schedule || {};
    const tiles = [tile(T("left_today"), d.remaining_minutes == null ? T("no_limit") : fmt(d.remaining_minutes)),
                   tile(T("used_today"), fmt(d.used_minutes)),
                   tile(T("limit"), d.limit_minutes == null ? T("no_limit") : fmt(d.limit_minutes))];
    if (d.weekly_limit_minutes != null) tiles.push(tile(T("left_week"), fmt(d.weekly_remaining_minutes)));
    if (sch.bedtime) tiles.push(tile(T("bedtime"), sch.bedtime));
    $("tiles").innerHTML = tiles.join("");
    $("day").innerHTML = dayBar(sch);
    const notes = [];
    if (sch.paused_until) notes.push(T("paused_until", {time: clock(sch.paused_until)}));
    else if (sch.next_open_at) notes.push(T("opens_at", {time: clock(sch.next_open_at)}));
    else if (sch.time_ends_at) notes.push(T("ends_at", {time: clock(sch.time_ends_at)}));
    if (Number(d.bonus_minutes) > 0) notes.push(T("bonus", {m: Math.round(Number(d.bonus_minutes))}));
    $("daynote").textContent = notes.join(" ");
    const pending = d.time_request;
    const options = Array.isArray(d.request_options) ? d.request_options : [];
    $("pending").textContent = pending ? T("asked", {m: pending.minutes}) : (options.length || d.offline_codes ? "" : T("ask_unavailable"));
    $("asks").innerHTML = pending ? "" : options.map((m) => `<button class="ask" data-action="ask" data-minutes="${esc(m)}">${esc(T("ask", {m}))}</button>`).join("");
    $("codebox").hidden = !d.offline_codes;
    const closed = Array.isArray(d.closed) ? d.closed : [];
    $("closed").innerHTML = closed.length ? closed.map((c) =>
      `<tr><td class="muted">${esc(clock(c.at))}</td><td><b>${esc(c.what)}</b><div>${esc(c.reason)}</div></td></tr>`).join("")
      : `<tr><td class="muted">${esc(T("nothing_closed"))}</td></tr>`;
    const rules = Array.isArray(d.rules) ? d.rules : [];
    $("rules").innerHTML = rules.length ? rules.map(ruleRow).join("") : `<tr><td class="muted" colspan="5">${esc(T("no_rules"))}</td></tr>`;
    $("history").innerHTML = (Array.isArray(d.history) ? d.history : []).slice().reverse().map((h) =>
      `<tr><td>${esc(h.date)}</td><td class="num">${esc(fmt(h.active_minutes))}</td></tr>`).join("");
    $("foot").textContent = T("foot", {hours: d.link_hours || 8});
    $("msg").hidden = true;
    $("main").hidden = false;
  }
  function expired() {
    $("main").hidden = true; $("msg").hidden = false;
    $("msg").textContent = T("expired");
    try { store && store.removeItem("pcmole_me"); } catch {}
    link = "";
  }
  async function refresh() {
    if (!link) { $("msg").textContent = T("open_from_icon"); return; }
    try {
      const r = await fetch("/api/me", { headers: { "Authorization": "Bearer " + link }, cache: "no-store" });
      if (r.status === 401) { expired(); return; }
      if (!r.ok) throw new Error(r.statusText);
      render(await r.json());
    } catch (e) {
      $("msg").hidden = false;
      $("msg").textContent = T("unreachable", {error: e.message});
    }
  }
  // Asking for more time and redeeming a code: the answer is a sentence, shown as it comes.
  async function send(path, body) {
    const out = $("answer");
    if (!link) return;
    try {
      const r = await fetch(path, { method: "POST", cache: "no-store", body: JSON.stringify(body),
                                    headers: { "Authorization": "Bearer " + link, "Content-Type": "application/json" } });
      if (r.status === 401) { expired(); return; }
      if (!r.ok) throw new Error(r.statusText);
      const result = await r.json();
      out.textContent = result.message || "";
      out.className = result.ok ? "good" : "bad";
      if (result.ok) { $("code").value = ""; }
      await refresh();
    } catch (e) {
      out.textContent = T("failed", {error: e.message});
      out.className = "bad";
    }
  }
  $("asks").addEventListener("click", (event) => {
    const button = event.target && event.target.closest ? event.target.closest("button") : null;
    const minutes = Number(button && button.dataset ? button.dataset.minutes : 0);
    if (button && minutes > 0) return send("/api/me/request", { minutes });
  });
  $("usecode").addEventListener("click", () => { const code = $("code").value.trim(); if (code) return send("/api/me/code", { code }); });
  $("code").addEventListener("keydown", (event) => { if (event.key === "Enter") $("usecode").click(); });
  $("refresh").addEventListener("click", refresh);
  refresh();
  setInterval(refresh, 60000);
})();
</script>
</body>
</html>
"""
