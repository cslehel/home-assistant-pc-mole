"""The two web pages (``pcmole/webui.py``) as a browser runs them, and the tray icon.

* The setup / status page and the employees' "My activity" page hold all their logic in one
  script each.  Here that script really runs - under Node.js, against a small stand-in for
  the page's elements, the browser's storage and ``fetch`` - with the answers the API gives,
  including names a monitored user controls (programs, websites, window titles, account
  names).  What the script then puts into the page is read back with a real HTML parser.
  Skipped where no ``node`` is installed; the checks that need none always run.
* The tray icon is put into the notification area for real, on Windows with pywin32 and a
  desktop (skipped elsewhere): added, updated, a balloon queued, its menu commands, removed.

(Fourth review.  The pages' headers and their content security policy are in
tests/test_fix_security.py and tests/test_workplace.py.)
"""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from html.parser import HTMLParser

import pytest

from pcmole.api import ApiServer
from pcmole.webui import MY_PAGE, SETUP_PAGE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

# What a monitored user can put into a name: none of it may ever become markup.
HOSTILE = [
    "<img src=x onerror=alert(1)>",
    "\"><script>alert(2)</script>",
    "' onmouseover='alert(3)",
    "</td></tr></table><svg/onload=alert(4)>",
    "&lt;b&gt;already escaped&amp;",
    "javascript:alert(5)",
    "${alert(6)}`",
]


# -- reading a page as a browser would ------------------------------------------------------------------

class Page(HTMLParser):
    """The elements of a page (or of a piece of markup a script made): tags, attributes, text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []
        self.text: list[str] = []
        self.ids: dict[str, dict] = {}

    def handle_starttag(self, tag, attrs):
        attributes = {name: (value if value is not None else "") for name, value in attrs}
        self.tags.append((tag, attributes))
        if "id" in attributes:
            assert attributes["id"] not in self.ids, f"the id {attributes['id']!r} is there twice"
            self.ids[attributes["id"]] = dict(attributes, tag=tag)

    def handle_data(self, data):
        self.text.append(data)

    @classmethod
    def of(cls, markup: str) -> "Page":
        page = cls()
        page.feed(markup)
        page.close()
        return page

    @property
    def all_text(self) -> str:
        return "".join(self.text)


def script_of(page: str) -> str:
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1
    return scripts[0]


def assert_harmless(markup: str, allowed: set[str], where: str) -> Page:
    """``markup`` holds only the tags the page itself writes, no event handler and no script address."""
    page = Page.of(markup)
    for tag, attributes in page.tags:
        assert tag in allowed, f"{where}: <{tag}> came out of a value ({markup[:300]!r})"
        for name, value in attributes.items():
            assert not name.startswith("on"), f"{where}: the handler {name}= came out of a value"
            assert name in ("class", "style", "title", "colspan", "data-action", "data-user", "data-minutes"), (where, name)
            if name == "style":
                assert re.fullmatch(r"width:(\d+(\.\d+)?|NaN)%", value), (where, value)
    return page


# -- running a page's script under Node --------------------------------------------------------------------

RUNNER = r"""
const fs = require("fs");
const scenario = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const script = fs.readFileSync(process.argv[3], "utf8");

const elements = {};
for (const [id, initial] of Object.entries(scenario.ids)) {
  const classes = new Set((initial.class || "").split(/\s+/).filter(Boolean));
  const listeners = {};
  const el = { id, value: initial.value || "", textContent: "", innerHTML: "", disabled: "disabled" in initial,
               hidden: "hidden" in initial, onclick: null, _listeners: listeners,
               classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c) },
               addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); } };
  Object.defineProperty(el, "className", { get: () => [...classes].join(" "),
    set: (v) => { classes.clear(); String(v).split(/\s+/).filter(Boolean).forEach((c) => classes.add(c)); } });
  elements[id] = el;
}
const missing = [];
const document = { getElementById: (id) => { if (!(id in elements)) { missing.push(id); return null; } return elements[id]; } };

function storage(seed) {
  const data = Object.assign({}, seed || {});
  return { getItem: (k) => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); },
           removeItem: (k) => { removed.push(k); delete data[k]; }, _data: data };
}
const removed = [];
const session = storage(scenario.sessionStorage);
const local = storage(scenario.localStorage);

let responses = scenario.responses || [];
const fetches = [];
async function fetch(path, opts) {
  opts = opts || {};
  const method = opts.method || "GET";
  fetches.push({ path, method, headers: opts.headers || {}, body: opts.body === undefined ? null : opts.body,
                 cache: opts.cache || null });
  const hit = responses.find((r) => (r.method || "GET") === method && (r.exact ? path === r.path : path.startsWith(r.path)));
  if (!hit) throw new TypeError("Failed to fetch");
  if (hit.network_error) throw new TypeError(hit.network_error);
  const status = hit.status || 200;
  const text = typeof hit.body === "string" ? hit.body : JSON.stringify(hit.body);
  return { ok: status >= 200 && status < 300, status, statusText: hit.statusText || ("HTTP " + status),
           text: async () => text, json: async () => JSON.parse(text) };
}

const timeouts = [];
const intervals = [];
const historyCalls = [];
const errors = [];
const sandbox = {
  document, fetch, URLSearchParams, Date, Math, JSON, Number, String, Object, Promise, Error, console,
  window: { sessionStorage: session }, sessionStorage: session, localStorage: local,
  location: { search: scenario.search || "", pathname: scenario.pathname || "/" },
  history: { replaceState: (...args) => historyCalls.push(args) },
  setTimeout: (fn, ms) => { timeouts.push(fn); return timeouts.length; },
  setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
};
process.on("unhandledRejection", (e) => errors.push("unhandled: " + (e && e.message)));

const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const decode = (s) => s.replace(/&(amp|lt|gt|quot|#39);/g, (m, n) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[n]));
function buttons(markup) {
  const found = [];
  const re = /<button([^>]*)>([\s\S]*?)<\/button>/g;
  let m;
  while ((m = re.exec(markup))) {
    const dataset = {};
    const attrs = /data-([a-z]+)="([^"]*)"/g;
    let a;
    while ((a = attrs.exec(m[1]))) dataset[a[1]] = decode(a[2]);
    found.push({ dataset, label: decode(m[2]) });
  }
  return found;
}
function snapshot(name) {
  const out = { step: name, elements: {}, fetches: fetches.slice(), session: Object.assign({}, session._data),
                local: Object.assign({}, local._data), removed: removed.slice(), history: historyCalls.slice(),
                intervals: intervals.map((i) => i.ms), timeouts: timeouts.length, errors: errors.slice(),
                missing: missing.slice() };
  for (const [id, el] of Object.entries(elements)) {
    out.elements[id] = { value: el.value, text: el.textContent, html: el.innerHTML, disabled: el.disabled,
                         hidden: el.hidden, cls: el.className };
  }
  return out;
}

(async () => {
  const snapshots = [];
  try {
    new Function(...Object.keys(sandbox), script)(...Object.values(sandbox));
  } catch (e) { errors.push("load: " + e.message); }
  await settle();
  snapshots.push(snapshot("load"));
  for (const step of scenario.steps || []) {
    try {
      if (step.responses) responses = step.responses;
      if (step.do === "set") elements[step.id].value = step.value;
      else if (step.do === "click") {
        const el = elements[step.id];
        if (el.onclick) await el.onclick({});
        for (const fn of el._listeners.click || []) await fn({});
      } else if (step.do === "button") {
        const all = buttons(elements[step.container].innerHTML);
        const b = all.find((x) => x.dataset.action === step.action && (step.user === undefined || x.dataset.user === step.user));
        if (!b) throw new Error("no such button: " + JSON.stringify(step) + " among " + JSON.stringify(all));
        for (const fn of elements[step.container]._listeners.click || []) await fn({ target: { closest: () => b } });
      } else if (step.do === "outside") {
        for (const fn of elements[step.container]._listeners.click || []) await fn({ target: { closest: () => null } });
      } else if (step.do === "timeouts") { const due = timeouts.splice(0); for (const fn of due) await fn(); }
      else if (step.do === "interval") { for (const i of intervals) await i.fn(); }
    } catch (e) { errors.push(step.do + ": " + e.message); }
    await settle();
    snapshots.push(snapshot(step.name || step.do));
  }
  process.stdout.write(JSON.stringify(snapshots));
})();
"""


def run_page(tmp_path, page: str, scenario: dict) -> dict[str, dict]:
    """Run ``page``'s script through ``scenario``; the state after loading and after every step, by name."""
    ids = {name: {k: v for k, v in attrs.items() if k != "tag"} for name, attrs in Page.of(page).ids.items()}
    (tmp_path / "runner.js").write_text(RUNNER, encoding="utf-8")
    (tmp_path / "page.js").write_text(script_of(page), encoding="utf-8")
    (tmp_path / "scenario.json").write_text(json.dumps(dict(scenario, ids=ids)), encoding="utf-8")
    done = subprocess.run([NODE, str(tmp_path / "runner.js"), str(tmp_path / "scenario.json"), str(tmp_path / "page.js")],
                          capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    snapshots = json.loads(done.stdout.decode("utf-8"))
    for snap in snapshots:
        assert snap["missing"] == [], f"the script asks for elements the page does not have: {snap['missing']}"
    return {snap["step"]: snap for snap in snapshots}


# -- without a browser: the pages as text ------------------------------------------------------------------

@pytest.mark.parametrize("page", [SETUP_PAGE, MY_PAGE], ids=["setup", "my-activity"])
def test_every_element_the_script_uses_is_on_the_page(page):
    parsed = Page.of(page)                                           # (also: no id twice)
    used = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', script_of(page)))
    assert used and used <= set(parsed.ids), used - set(parsed.ids)
    unused = set(parsed.ids) - used
    assert unused == set(), f"elements with an id that no script uses: {unused}"


@pytest.mark.parametrize("page", [SETUP_PAGE, MY_PAGE], ids=["setup", "my-activity"])
def test_the_pages_load_nothing_from_anywhere_else(page):
    """One file each: no script, style sheet, font or image from another server (the PC may have
    no internet, and the content security policy allows none)."""
    parsed = Page.of(page)
    for tag, attributes in parsed.tags:
        for name in ("src", "href", "action", "srcset", "data"):
            assert name not in attributes, (tag, name)
        assert tag not in ("iframe", "object", "embed", "link", "form", "img", "base"), tag
        assert not [name for name in attributes if name.startswith("on")], (tag, attributes)
    assert not re.search(r"https?://", page), "an address of another server in the page"
    assert not re.search(r"\beval\(|new Function|document\.write|innerText\s*=|outerHTML", page)
    assert parsed.tags[0][0] == "html" and parsed.tags[0][1].get("lang") == "en"
    assert ("meta", {"charset": "utf-8"}) in parsed.tags
    assert any(tag == "meta" and attrs.get("name") == "viewport" for tag, attrs in parsed.tags)


def test_the_policy_of_each_page_allows_exactly_its_own_script():
    import base64
    import hashlib

    for page in (SETUP_PAGE, MY_PAGE):
        digest = base64.b64encode(hashlib.sha256(script_of(page).encode("utf-8")).digest()).decode("ascii")
        policy = ApiServer._page_headers(page)["Content-Security-Policy"]
        assert f"script-src 'sha256-{digest}';" in policy and "default-src 'none'" in policy
        assert "frame-ancestors 'none'" in policy and "form-action 'none'" in policy


# -- the setup / status page -----------------------------------------------------------------------------------

def user_payload(user="kevin", **more):
    base = {"user": user, "name": user.title(), "managed": True, "status": "active", "presence": "active",
            "presence_details": {"reason": "recent input"}, "activity": "browsing", "app": "chrome.exe",
            "domain": "khanacademy.org", "now_playing": None, "used_minutes": 30, "remaining_minutes": 90,
            "limit_minutes": 120, "bonus_minutes": 0, "rollover_minutes": 0, "weekly_limit_minutes": None,
            "rules": {"youtube": {"name": "YouTube", "state": "ok"}}, "focus_active": False, "blocked": False,
            "past_bedtime": False, "login_blocked": False}
    return dict(base, **more)


PC = {"device_name": "Den-PC", "service_info": {"version": "0.7.1", "config": "C:\\ProgramData\\PC Mole\\config.yaml"},
      "logged_in_users": "kevin", "cpu_percent": 12.5, "memory_percent": 40, "active_sessions": 1,
      "time_limits_enabled": True, "parent_present": False, "parent_pin_enabled": True, "parent_unlocked": False,
      "pending_updates": None, "reboot_pending": None, "usb_devices": 3, "printer_status": "idle",
      "top_process": "chrome.exe", "uptime_hours": 5.25}
EVENTS = [{"ts": 1790000000, "user": "kevin", "kind": "bonus", "detail": "+15 min"}]
USER_TAGS = {"tr", "td", "b", "br", "span", "div", "i", "button"}


def api(users=None, pc=None, events=None, extra=()):
    return [{"path": "/api/status", "body": PC if pc is None else pc},
            {"path": "/api/users", "body": {"kevin": user_payload()} if users is None else users},
            {"path": "/api/events", "body": EVENTS if events is None else events}, *extra]


@needs_node
def test_setup_page_shows_the_pc_the_users_and_the_events(tmp_path):
    users = {"kevin": user_payload(weekly_limit_minutes=600, weekly_remaining_minutes=75, now_playing="Song"),
             "dad": user_payload("dad", managed=False, status="locked", presence="away", rules={}, limit_minutes=None,
                                 remaining_minutes=None, used_minutes=125)}
    snap = run_page(tmp_path, SETUP_PAGE, {"responses": api(users)})["load"]
    assert snap["errors"] == []
    assert [f["path"] for f in snap["fetches"]] == ["/api/status", "/api/users", "/api/events?n=12"]
    assert all(f["headers"] == {"Content-Type": "application/json"} for f in snap["fetches"])   # no token yet: none sent
    el = snap["elements"]
    assert el["title"]["text"] == "PC Mole · Den-PC" and el["sub"]["text"] == "v0.7.1 · kevin"
    assert el["dot"]["cls"] == "dot on" and el["cfgpath"]["text"].endswith("config.yaml")
    rows = assert_harmless(el["users"]["html"], USER_TAGS, "users")
    cells = [" ".join(t.split()) for t in rows.text if t.strip()]
    assert cells[:2] == ["Dad", "dad · unlimited"] and "Kevin" in cells and "kevin" in cells
    assert "2 h 05 min" in cells and "30 min" in cells and "1 h 30 min" in cells and "week 1 h 15 min" in cells
    assert "browsing · chrome.exe · khanacademy.org · ♪ Song" in cells and "YouTube:" in cells and "ok" in cells
    assert cells.count("–") == 1                                                       # no remaining time for an unlimited user
    labels = [(a["data-action"], a["data-user"], a.get("data-minutes")) for tag, a in rows.tags if tag == "button"]
    assert labels == [("logoff", "dad", None),                                         # sorted by account name
                      ("add_minutes", "kevin", "15"), ("add_minutes", "kevin", "30"), ("block", "kevin", None),
                      ("focus", "kevin", None), ("logoff", "kevin", None)]
    bars = [a for tag, a in rows.tags if tag == "i"]
    assert bars == [{"style": "width:25%"}]                                            # 30 of 120 minutes, managed users only
    pc = assert_harmless(el["pc"]["html"], {"tr", "th", "td"}, "pc")
    assert "CPU12.5 %" in pc.all_text and "Parent PINlocked" in pc.all_text and "Uptime5.3 h" in pc.all_text \
        and "Pending updates–" in pc.all_text
    events = assert_harmless(el["events"]["html"], {"tr", "td"}, "events")
    assert "kevin" in events.all_text and "+15 min" in events.all_text
    assert snap["intervals"] == [5000]                                                 # and again every five seconds
    assert el["saveCfg"]["disabled"] is True and el["cfg"]["value"] == ""


@needs_node
@pytest.mark.parametrize("hostile", HOSTILE)
def test_setup_page_never_turns_a_value_into_markup(tmp_path, hostile):
    """Account names, program names, websites, window titles, media titles and event details come
    from the monitored user's side; states and reasons from the service.  All of it is text."""
    users = {hostile: user_payload(hostile, name=hostile, status=hostile, presence=hostile,
                                   presence_details={"reason": hostile}, activity=hostile, app=hostile, domain=hostile,
                                   now_playing=hostile, rules={hostile: {"name": hostile, "state": hostile}},
                                   focus_active=True, focus_remaining_minutes=hostile, blocked=True, past_bedtime=True,
                                   login_blocked=True, weekly_limit_minutes=1, weekly_remaining_minutes=hostile,
                                   used_minutes=hostile, remaining_minutes=hostile, limit_minutes=60)}
    pc = dict(PC, device_name=hostile, logged_in_users=hostile, cpu_percent=hostile, memory_percent=hostile,
              active_sessions=hostile, pending_updates=hostile, usb_devices=hostile, printer_status=hostile,
              top_process=hostile, service_info={"version": hostile, "config": hostile})
    events = [{"ts": hostile, "user": hostile, "kind": hostile, "detail": hostile}]
    result = run_page(tmp_path, SETUP_PAGE, {
        "responses": api(users, pc, events, extra=[{"path": "/api/command", "method": "POST", "body": {"ok": False, "error": hostile}}]),
        "steps": [{"do": "button", "container": "users", "action": "add_minutes", "name": "click"}]})
    snap = result["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    rows = assert_harmless(el["users"]["html"], USER_TAGS, "users")
    assert_harmless(el["pc"]["html"], {"tr", "th", "td"}, "pc")
    assert_harmless(el["events"]["html"], {"tr", "td"}, "events")
    # it is all there, as text
    assert rows.all_text.count(hostile) >= 6
    assert hostile in Page.of(el["pc"]["html"]).all_text and hostile in Page.of(el["events"]["html"]).all_text
    assert el["title"]["text"] == "PC Mole · " + hostile and el["title"]["html"] == ""      # textContent, never innerHTML
    assert hostile in el["sub"]["text"] and el["sub"]["html"] == ""
    # ... and the button still names exactly that user, whatever the name holds
    clicked = result["click"]
    sent = [f for f in clicked["fetches"] if f["method"] == "POST"]
    assert len(sent) == 1 and json.loads(sent[0]["body"]) == {"action": "add_minutes", "user": hostile, "minutes": 15}
    assert clicked["elements"]["msg"]["text"] == "Refused: " + hostile and clicked["elements"]["msg"]["html"] == ""


@needs_node
def test_setup_page_token_is_kept_in_the_tab_and_sent_with_every_request(tmp_path):
    result = run_page(tmp_path, SETUP_PAGE, {
        "localStorage": {"pcmole_token": "left-by-an-old-version"},
        "responses": api(extra=[{"path": "/api/command", "method": "POST", "body": {"ok": True}}]),
        "steps": [{"do": "set", "id": "token", "value": "  s3cret-token  "},
                  {"do": "click", "id": "saveTok", "name": "saved"},
                  {"do": "button", "container": "users", "action": "block", "user": "kevin", "name": "paused"},
                  {"do": "timeouts", "name": "refreshed"},
                  {"do": "outside", "container": "users", "name": "outside"},
                  {"do": "click", "id": "forgetTok", "name": "forgotten"}]})
    load = result["load"]
    assert load["local"] == {} and "pcmole_token" in load["removed"]      # what an older version left is removed
    assert load["elements"]["token"]["value"] == ""
    saved = result["saved"]
    assert saved["session"] == {"pcmole_token": "s3cret-token"} and saved["local"] == {}
    after = saved["fetches"][len(load["fetches"]):]
    assert [f["path"] for f in after] == ["/api/status", "/api/users", "/api/events?n=12"]
    assert all(f["headers"]["Authorization"] == "Bearer s3cret-token" for f in after)
    paused = result["paused"]
    command = paused["fetches"][-1]
    assert (command["path"], command["method"]) == ("/api/command", "POST")
    assert json.loads(command["body"]) == {"action": "block", "user": "kevin"}      # no minutes on this button
    assert command["headers"] == {"Authorization": "Bearer s3cret-token", "Content-Type": "application/json"}
    assert paused["elements"]["msg"]["text"] == "OK" and paused["timeouts"] == 1    # the state is fetched again shortly
    assert len(result["refreshed"]["fetches"]) == len(paused["fetches"]) + 3
    assert len(result["outside"]["fetches"]) == len(result["refreshed"]["fetches"])   # a click next to the buttons: nothing
    forgotten = result["forgotten"]
    assert forgotten["session"] == {} and forgotten["elements"]["token"]["value"] == ""
    assert forgotten["elements"]["msg"]["text"] == "Token forgotten." and forgotten["elements"]["saveCfg"]["disabled"] is True
    assert "Authorization" not in forgotten["fetches"][-1]["headers"]


@needs_node
def test_setup_page_takes_the_token_of_this_tab_up_again(tmp_path):
    snap = run_page(tmp_path, SETUP_PAGE, {"sessionStorage": {"pcmole_token": "kept"}, "responses": api()})["load"]
    assert snap["elements"]["token"]["value"] == "kept"
    assert all(f["headers"]["Authorization"] == "Bearer kept" for f in snap["fetches"])


@needs_node
@pytest.mark.parametrize("answer, shown", [
    ({"status": 401, "body": {"error": "unauthorized"}}, "enter the API token (or the read token) to see this PC"),
    ({"status": 403, "body": {"error": "this host name is not known as this PC; use its IP address, or a token"}},
     "not connected: this host name is not known as this PC; use its IP address, or a token"),
    ({"status": 429, "body": {"error": "too many wrong tokens; try again in 42 s"}}, "not connected: too many wrong tokens; try again in 42 s"),
    ({"status": 500, "body": "<html>boom</html>", "statusText": "Internal Server Error"}, "not connected: Internal Server Error"),
    ({"network_error": "Failed to fetch"}, "not connected: Failed to fetch"),
])
def test_setup_page_says_why_it_shows_nothing(tmp_path, answer, shown):
    responses = [dict(answer, path="/api/status"), dict(answer, path="/api/users"), dict(answer, path="/api/events")]
    snap = run_page(tmp_path, SETUP_PAGE, {"responses": responses})["load"]
    assert snap["errors"] == []
    assert snap["elements"]["sub"]["text"] == shown and snap["elements"]["dot"]["cls"] == "dot"
    assert snap["elements"]["users"]["html"] == ""


@needs_node
def test_setup_page_with_nobody_yet(tmp_path):
    snap = run_page(tmp_path, SETUP_PAGE, {"responses": api(users={}, pc={}, events=[])})["load"]
    assert snap["errors"] == []
    assert "No users yet." in Page.of(snap["elements"]["users"]["html"]).all_text
    assert snap["elements"]["sub"]["text"] == "v · nobody logged in" and snap["elements"]["events"]["html"] == ""
    assert "Uptime–" in Page.of(snap["elements"]["pc"]["html"]).all_text


@needs_node
def test_setup_page_edits_the_configuration(tmp_path):
    config = "mode: parental\ntime_limits:\n  users:\n    - name: kevin\n"
    result = run_page(tmp_path, SETUP_PAGE, {
        "sessionStorage": {"pcmole_token": "admin"},
        "responses": api(extra=[{"path": "/api/config", "body": config}]),
        "steps": [
            {"do": "click", "id": "loadCfg", "name": "loaded"},
            {"do": "set", "id": "cfg", "value": config + "# edited\n"},
            {"do": "click", "id": "saveCfg", "name": "saved",
             "responses": api(extra=[{"path": "/api/config", "method": "PUT", "body": {"ok": True, "restart_needed": []}}])},
            {"do": "click", "id": "saveCfg", "name": "restart",
             "responses": api(extra=[{"path": "/api/config", "method": "PUT", "body": {"ok": True, "restart_needed": ["api.port", "storage"]}}])},
            {"do": "click", "id": "saveCfg", "name": "rejected",
             "responses": api(extra=[{"path": "/api/config", "method": "PUT", "status": 400,
                                      "body": {"ok": False, "error": "invalid configuration: mode must be parental or workplace"}}])},
            {"do": "click", "id": "reload", "name": "reloaded",
             "responses": api(extra=[{"path": "/api/reload", "method": "POST", "body": {"ok": True}}])},
            {"do": "click", "id": "reload", "name": "reload-failed",
             "responses": api(extra=[{"path": "/api/reload", "method": "POST", "body": {"ok": False, "error": "no config file to reload"}}])},
            {"do": "click", "id": "loadCfg", "name": "refused",
             "responses": api(extra=[{"path": "/api/config", "status": 403, "body": {"error": "admin token required (api.admin_token)"}}])},
        ]})
    loaded = result["loaded"]
    assert loaded["elements"]["cfg"]["value"] == config and loaded["elements"]["saveCfg"]["disabled"] is False
    assert loaded["elements"]["msg"]["text"] == "Loaded."
    saved = result["saved"]
    put = [f for f in saved["fetches"] if f["method"] == "PUT"][-1]
    assert put["path"] == "/api/config" and put["body"] == config + "# edited\n"
    assert put["headers"] == {"Authorization": "Bearer admin", "Content-Type": "text/yaml"}
    assert saved["elements"]["msg"]["text"] == "Saved and reloaded."
    assert result["restart"]["elements"]["msg"]["text"] == "Saved and reloaded. Restart the service for: api.port, storage"
    assert result["rejected"]["elements"]["msg"]["text"] == "Error: invalid configuration: mode must be parental or workplace"
    assert result["rejected"]["elements"]["cfg"]["value"] == config + "# edited\n"      # what was typed is not lost
    assert result["reloaded"]["elements"]["msg"]["text"] == "Reloaded."
    assert result["reloaded"]["fetches"][-4]["path"] == "/api/reload"                    # then the state again
    assert result["reload-failed"]["elements"]["msg"]["text"] == "Failed: no config file to reload"
    assert result["refused"]["elements"]["msg"]["text"] == "Error: admin token required (api.admin_token)"
    assert all(snap["errors"] == [] for snap in result.values())


@needs_node
def test_setup_page_buttons_follow_the_users_state(tmp_path):
    users = {"kevin": user_payload(blocked=True, focus_active=True, focus_remaining_minutes=65, past_bedtime=True,
                                   login_blocked=True, remaining_minutes=0, used_minutes=120)}
    result = run_page(tmp_path, SETUP_PAGE, {
        "responses": api(users, extra=[{"path": "/api/command", "method": "POST", "status": 403,
                                        "body": {"ok": False, "error": "admin token required (api.admin_token)"}}]),
        "steps": [{"do": "button", "container": "users", "action": "unblock", "name": "resume"},
                  {"do": "button", "container": "users", "action": "focus_off", "name": "end-focus"}]})
    rows = assert_harmless(result["load"]["elements"]["users"]["html"], USER_TAGS, "users")
    labels = {attrs["data-action"] for tag, attrs in rows.tags if tag == "button"}
    assert labels == {"add_minutes", "unblock", "focus_off", "logoff"}                  # Resume / End focus now
    cells = [" ".join(t.split()) for t in rows.text if t.strip()]
    assert {"focus 1 h 05 min", "paused", "bedtime", "login blocked"} <= set(cells)
    assert [attrs for tag, attrs in rows.tags if tag == "div"] == [{"class": "bar bad"}]
    assert [attrs for tag, attrs in rows.tags if tag == "i"] == [{"style": "width:100%"}]
    assert json.loads(result["resume"]["fetches"][-1]["body"]) == {"action": "unblock", "user": "kevin"}
    assert result["resume"]["elements"]["msg"]["text"] == "Error: admin token required (api.admin_token)"
    assert json.loads(result["end-focus"]["fetches"][-1]["body"]) == {"action": "focus_off", "user": "kevin"}


# -- the employees' "My activity" page -------------------------------------------------------------------------

def my_data(**more):
    day = {"work_minutes": 200, "other_minutes": 40, "idle_minutes": 20, "away_minutes": 60, "locked_minutes": 5,
           "unknown_minutes": 0}
    base = {"user": "anna", "name": "anna", "device": "Office-3", "date": "2026-12-11", "recording": True,
            "excluded": False, "in_work_hours": True, "today": dict(day, date="2026-12-11"),
            "days": [dict(day, date=f"2026-12-{n:02d}") for n in range(5, 12)],
            "week": {"work_minutes": 1210, "other_minutes": 95, "idle_minutes": 59.4},
            "apps": [{"name": "excel", "minutes": 120, "verdict": "work"}, {"name": "chrome", "minutes": 90, "verdict": "browser"},
                     {"name": "spotify", "minutes": 12.4, "verdict": "other"}],
            "sites": [{"name": "github.com", "minutes": 61, "verdict": "work"}, {"name": "google.com", "minutes": 9, "verdict": "partly"}],
            "declared": {"apps": ["excel.exe"], "sites": ["github.com"], "categories": [], "unknown_sites_are_work": False},
            "work_hours": {"mon": "08:00-17:00", "sat": "off"}, "retention_days": 90, "link_hours": 8,
            "recorded": ["the name of the program in front"], "not_recorded": ["screenshots", "what you type"]}
    return dict(base, **more)


ME_TAGS = {"tr", "td", "div", "span", "b", "i", "p", "ul", "li"}


@needs_node
def test_my_activity_takes_the_link_out_of_the_address_bar_and_shows_the_figures(tmp_path):
    snap = run_page(tmp_path, MY_PAGE, {"search": "?t=LINK-TOKEN", "pathname": "/me",
                                        "responses": [{"path": "/api/me", "body": my_data()}]})["load"]
    assert snap["errors"] == []
    assert snap["history"] == [[None, "", "/me"]]                                   # no token left in the address or history
    assert snap["session"] == {"pcmole_me": "LINK-TOKEN"}
    assert snap["fetches"] == [{"path": "/api/me", "method": "GET", "headers": {"Authorization": "Bearer LINK-TOKEN"},
                                "body": None, "cache": "no-store"}]
    el = snap["elements"]
    assert el["title"]["text"] == "My activity · anna on Office-3" and el["today"]["text"] == "2026-12-11"
    assert el["state"]["text"] == "Recording now" and el["state"]["cls"] == "pill on"
    assert el["msg"]["hidden"] is True and el["main"]["hidden"] is False
    assert el["week"]["text"] == "This week: 20 h 10 min work, 1 h 35 min other, 59 min idle."
    tiles = assert_harmless(el["tiles"]["html"], ME_TAGS, "tiles")
    assert tiles.all_text == "Work3 h 20 minOther40 minIdle20 minAway1 h 00 minLocked5 min"
    widths = [float(a["style"][6:-1]) for tag, a in assert_harmless(el["stack"]["html"], ME_TAGS, "stack").tags]
    assert widths == [61.54, 12.31, 6.15, 18.46, 1.54] and abs(sum(widths) - 100) < 0.05
    days = assert_harmless(el["days"]["html"], ME_TAGS, "days")
    assert [t for t in days.text if t.startswith("2026-")] == [f"2026-12-{n:02d}" for n in range(11, 4, -1)]   # newest first
    apps = assert_harmless(el["apps"]["html"], ME_TAGS, "apps")
    assert apps.text == ["excel", "work", "2 h 00 min", "chrome", "browser", "1 h 30 min", "spotify", "other", "12 min"]
    sites = assert_harmless(el["sites"]["html"], ME_TAGS, "sites")
    assert sites.text == ["github.com", "work", "1 h 01 min", "google.com", "partly work", "9 min"]
    about = " ".join(assert_harmless(el["about"]["html"], ME_TAGS, "about").all_text.split())
    assert "Counts as work: programs excel.exe; websites github.com." in about
    assert "Recorded during: mon 08:00-17:00 · sat off." in about and "kept for 90 days" in about and "works for 8 hours" in about
    assert snap["intervals"] == [60000]


@needs_node
@pytest.mark.parametrize("hostile", HOSTILE)
def test_my_activity_never_turns_a_value_into_markup(tmp_path, hostile):
    day = {"date": hostile, "work_minutes": hostile, "other_minutes": 10, "idle_minutes": hostile, "away_minutes": 0,
           "locked_minutes": 0}
    data = my_data(user=hostile, name=hostile, device=hostile, date=hostile, today=day, days=[day, day],
                   week={"work_minutes": hostile, "other_minutes": hostile, "idle_minutes": hostile},
                   apps=[{"name": hostile, "minutes": hostile, "verdict": hostile}],
                   sites=[{"name": hostile, "minutes": 5, "verdict": hostile}],
                   declared={"apps": [hostile], "sites": [hostile], "categories": [hostile]},
                   work_hours={hostile: hostile}, retention_days=hostile, link_hours=hostile,
                   recorded=[hostile], not_recorded=[hostile])
    snap = run_page(tmp_path, MY_PAGE, {"sessionStorage": {"pcmole_me": "LINK"}, "responses": [{"path": "/api/me", "body": data}]})["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    for name in ("tiles", "stack", "days", "apps", "sites", "about"):
        assert_harmless(el[name]["html"], ME_TAGS, name)
    assert Page.of(el["apps"]["html"]).text[:2] == [hostile, hostile]
    assert Page.of(el["about"]["html"]).all_text.count(hostile) >= 7
    assert hostile in Page.of(el["days"]["html"]).all_text
    for name in ("title", "today", "week", "state", "msg"):
        assert el[name]["html"] == ""                                               # set as text
    assert hostile in el["title"]["text"] and el["today"]["text"] == hostile


@needs_node
@pytest.mark.parametrize("data, shown", [
    (my_data(recording=False, excluded=False), "Not recording now (outside work hours)"),
    (my_data(recording=False, excluded=True), "Your activity is not recorded"),
])
def test_my_activity_says_when_nothing_is_recorded(tmp_path, data, shown):
    snap = run_page(tmp_path, MY_PAGE, {"sessionStorage": {"pcmole_me": "LINK"}, "responses": [{"path": "/api/me", "body": data}]})["load"]
    assert snap["elements"]["state"]["text"] == shown and snap["elements"]["state"]["cls"] == "pill off"
    assert snap["history"] == []                                                    # nothing in the address to take out


@needs_node
def test_my_activity_with_nothing_recorded_and_no_work_hours(tmp_path):
    data = my_data(today={}, days=[], week={}, apps=[], sites=[], work_hours=None,
                   declared={"apps": [], "sites": [], "categories": ["development"]})
    snap = run_page(tmp_path, MY_PAGE, {"sessionStorage": {"pcmole_me": "LINK"}, "responses": [{"path": "/api/me", "body": data}]})["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    assert el["stack"]["html"] == "" and el["days"]["html"] == ""
    assert Page.of(el["apps"]["html"]).all_text == "Nothing recorded today."
    assert Page.of(el["tiles"]["html"]).all_text == "Work0 minOther0 minIdle0 minAway0 minLocked0 min"
    about = " ".join(Page.of(el["about"]["html"]).all_text.split())
    assert "programs none; websites none; site categories development." in about and "Recorded during: all day, every day." in about
    assert el["week"]["text"] == "This week: 0 min work, 0 min other, 0 min idle."


@needs_node
def test_my_activity_link_that_has_expired_is_forgotten(tmp_path):
    result = run_page(tmp_path, MY_PAGE, {
        "sessionStorage": {"pcmole_me": "OLD"},
        "responses": [{"path": "/api/me", "body": my_data()}],
        "steps": [{"do": "interval", "name": "expired", "responses": [{"path": "/api/me", "status": 401, "body": {"error": "expired"}}]},
                  {"do": "click", "id": "refresh", "name": "again"}]})
    assert result["load"]["elements"]["main"]["hidden"] is False
    expired = result["expired"]
    assert expired["elements"]["main"]["hidden"] is True and expired["elements"]["msg"]["hidden"] is False
    assert expired["elements"]["msg"]["text"] == "This link has expired. Open \"My activity\" from the PC Mole icon again."
    assert expired["session"] == {}
    again = result["again"]                                                        # no link any more: nothing is asked
    assert len(again["fetches"]) == len(expired["fetches"])
    assert again["elements"]["msg"]["text"] == "Open \"My activity\" from the PC Mole icon in the notification area."


@needs_node
def test_my_activity_without_a_link_asks_nothing(tmp_path):
    snap = run_page(tmp_path, MY_PAGE, {"responses": [{"path": "/api/me", "body": my_data()}]})["load"]
    assert snap["fetches"] == [] and snap["session"] == {}
    assert snap["elements"]["msg"]["text"] == "Open \"My activity\" from the PC Mole icon in the notification area."
    assert snap["elements"]["main"]["hidden"] is True


@needs_node
@pytest.mark.parametrize("answer, part", [
    ({"status": 500, "body": {"error": "boom"}, "statusText": "Internal Server Error"}, "Internal Server Error"),
    ({"network_error": "Failed to fetch"}, "Failed to fetch"),
])
def test_my_activity_keeps_the_link_while_the_service_is_away(tmp_path, answer, part):
    result = run_page(tmp_path, MY_PAGE, {
        "sessionStorage": {"pcmole_me": "LINK"}, "responses": [dict(answer, path="/api/me")],
        "steps": [{"do": "click", "id": "refresh", "name": "back", "responses": [{"path": "/api/me", "body": my_data()}]}]})
    load = result["load"]
    assert load["elements"]["msg"]["text"] == f"The PC Mole service cannot be reached right now ({part})."
    assert load["session"] == {"pcmole_me": "LINK"}                                 # a restart of the service is no reason to lose it
    back = result["back"]
    assert back["elements"]["main"]["hidden"] is False and back["elements"]["msg"]["hidden"] is True
    assert back["fetches"][-1]["headers"] == {"Authorization": "Bearer LINK"}


# -- the page and its data from a real server -------------------------------------------------------------------

@needs_node
def test_the_page_a_real_server_serves_runs_against_that_servers_answers(tmp_path):
    """End to end without a browser: the orchestrator's real state, through the real HTTP server,
    into the page's script."""
    import http.client
    from datetime import datetime

    from pcmole.config import ApiConfig
    from tests.test_orchestrator import build, report, session, attach

    now = datetime(2026, 9, 28, 12, 0, 0)
    orch, sessions, _blocker, _api = build(now, agent=True)
    sessions.sessions = [session(), session("dad", 3)]
    orch._agent.connected.add(2)
    orch.tick()
    attach(orch, sessions, 2, report(domain="khanacademy.org", title="<b>Khan</b> & friends"))
    orch.store.add_usage("kevin", now.date(), active=45 * 60)
    orch.tick()
    server = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0, token="t0ken-t0ken-t0ken"), orch, html=SETUP_PAGE)
    server.start()
    try:
        def get(path, token=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            conn.request("GET", path, headers={"Authorization": f"Bearer {token}"} if token else {})
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            conn.close()
            return response.status, body

        status, page = get("/")
        assert status == 200 and page == SETUP_PAGE
        answers = [{"path": path, "body": json.loads(get(path)[1])} for path in ("/api/status", "/api/users", "/api/events?n=12")]
    finally:
        server.stop()
    snap = run_page(tmp_path, page, {"responses": answers})["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    assert el["title"]["text"] == "PC Mole · TestPC" and el["dot"]["cls"] == "dot on"
    rows = assert_harmless(el["users"]["html"], USER_TAGS, "users")
    cells = [" ".join(t.split()) for t in rows.text if t.strip()]
    assert "kevin" in cells and "dad · unlimited" in cells and "45 min" in cells and "15 min" in cells
    assert "browsing · chrome.exe · khanacademy.org" in cells
    assert [attrs["style"] for tag, attrs in rows.tags if tag == "i"] == ["width:75%"]


# -- the tray icon, for real -------------------------------------------------------------------------------------

def _desktop_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        __import__("win32gui")                                   # pywin32 is there
        return bool(ctypes.windll.user32.GetShellWindow())       # ... and so is Explorer's taskbar
    except Exception:  # noqa: BLE001
        return False


needs_desktop = pytest.mark.skipif(not _desktop_available(), reason="needs Windows with pywin32 and a desktop")


@pytest.fixture()
def tray():
    from pcmole.agent.tray import TrayIcon

    calls = {"open": 0, "requests": [], "my_data": 0, "quit": 0}
    icon = TrayIcon(tooltip="PC Mole test", on_open=lambda: calls.__setitem__("open", calls["open"] + 1),
                    on_time_request=calls["requests"].append,
                    on_my_data=lambda: calls.__setitem__("my_data", calls["my_data"] + 1),
                    on_quit=lambda: calls.__setitem__("quit", calls["quit"] + 1), allow_quit=True)
    icon.calls = calls
    icon.start()
    yield icon
    icon.stop()
    if icon._thread is not None:
        icon._thread.join(5)


def wait_until(condition, seconds=5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


@needs_desktop
def test_tray_icon_is_added_updated_and_removed(tray):
    import win32gui

    assert wait_until(lambda: tray.can_notify), "the icon did not get into the notification area"
    hwnd = tray._hwnd
    assert win32gui.IsWindow(hwnd) and win32gui.GetClassName(hwnd) == "PcmoleTrayWindow"
    assert not win32gui.IsWindowVisible(hwnd)                     # a window for messages only: nothing on the desktop
    from pcmole.agent.tray import STATE_COLORS

    for state in STATE_COLORS:                                    # every state has an icon that can be drawn
        tray.update(state, detail=f"{state}: 12 min left")
        assert wait_until(lambda: state in tray._icons), state
        assert tray._icons[state] and tray._tooltip_text() == f"PC Mole test\n{state}: 12 min left"
    tray.update("no such state", tooltip="Renamed", detail="x" * 300)
    assert tray._state == "offline" and len(tray._tooltip_text()) == 127       # what Windows takes
    assert tray._icon_added is True
    thread = tray._thread
    tray.stop()
    thread.join(5)
    assert not thread.is_alive() and not win32gui.IsWindow(hwnd)  # the window - and with it the icon - is gone


@needs_desktop
def test_tray_icon_comes_back_when_explorer_restarts(tray):
    import win32gui

    assert wait_until(lambda: tray.can_notify)
    tray._icon_added = False                                      # as after Explorer went away
    win32gui.PostMessage(tray._hwnd, tray._WM_TASKBARCREATED, 0, 0)            # what Explorer broadcasts when it is back
    assert wait_until(lambda: tray._icon_added)


@needs_desktop
def test_tray_balloons_are_queued_one_after_the_other(tray):
    assert wait_until(lambda: tray.can_notify)
    shown = []
    tray._show_balloon = shown.append                             # what would go on the screen
    assert tray.notify("First", "5 minutes left", "warning") is True
    assert tray.notify("Second", "A parent took a screenshot", "info") is True
    assert wait_until(lambda: len(shown) == 1)                    # the first at once ...
    assert shown == [("First", "5 minutes left", "warning")]
    time.sleep(0.3)
    assert len(shown) == 1                                        # ... the second has to wait its turn
    tray._balloon_shown_at -= 10                                  # (its time is up)
    assert wait_until(lambda: len(shown) == 2, 8)
    assert shown[1] == ("Second", "A parent took a screenshot", "info")


@needs_desktop
def test_a_real_balloon_does_not_break_the_icon(tray):
    assert wait_until(lambda: tray.can_notify)
    assert tray.notify("PC Mole test", "A test notification (it can be ignored).", "info") is True
    time.sleep(0.5)
    assert tray._icon_added is True and tray.can_notify
    assert tray.notify("T" * 200, "M" * 2000, "critical") is True  # cut to what Windows takes, not refused
    time.sleep(0.3)
    assert tray._icon_added is True


@needs_desktop
def test_tray_menu_commands_reach_the_agent(tray):
    """The menu itself needs a hand on the mouse; what its entries send is a WM_COMMAND, as here."""
    import win32con
    import win32gui

    from pcmole.agent.tray import ID_REQUEST_BASE

    assert wait_until(lambda: tray.can_notify)
    tray.set_time_requests([15, 30, 60, 30, "x", 999])
    assert tray._request_options == [15, 30, 60]
    tray._menu_options = list(tray._request_options)              # as when the menu was opened
    calls = tray.calls

    def command(ident):
        win32gui.PostMessage(tray._hwnd, win32con.WM_COMMAND, ident, 0)

    command(ID_REQUEST_BASE + 1)
    assert wait_until(lambda: calls["requests"] == [30])
    command(ID_REQUEST_BASE + 7)                                  # not an entry of this menu: nothing
    command(tray.ID_OPEN)
    assert wait_until(lambda: calls["open"] == 1)
    command(tray.ID_MY_DATA)
    assert wait_until(lambda: calls["my_data"] == 1)
    command(tray.ID_QUIT)
    assert wait_until(lambda: calls["quit"] == 1)
    assert calls["requests"] == [30]
    # a click on the icon opens the status, a callback that fails does not end the icon
    tray._on_time_request = lambda minutes: 1 / 0
    command(ID_REQUEST_BASE)
    win32gui.PostMessage(tray._hwnd, tray._WM_TRAY, 0, win32con.WM_LBUTTONUP)
    assert wait_until(lambda: calls["open"] == 2)
    assert tray._thread.is_alive()


@needs_desktop
def test_r4_10_tray_messages_are_answered_with_a_number(tray, capfd):
    """Every tooltip update, balloon and close made pywin32 report "WNDPROC return value cannot be
    converted to LRESULT" (the handlers answered nothing); unseen under the windowless agent, on
    every message in a console."""
    assert wait_until(lambda: tray.can_notify)
    tray._show_balloon = lambda balloon: None
    tray.update("warn", detail="5 min left")
    tray.notify("a", "b", "info")
    assert wait_until(lambda: "warn" in tray._icons and not tray._balloons)
    thread = tray._thread
    tray.stop()
    thread.join(5)
    assert not thread.is_alive()
    err = capfd.readouterr().err
    assert "WNDPROC" not in err and "LRESULT" not in err and "TypeError" not in err, err


@needs_desktop
def test_r4_11_a_second_icon_in_the_same_process_gets_its_own_handlers():
    """The window class kept the first icon's handlers: the callbacks of an icon made after it were
    never called (its window answered with the first one's)."""
    import win32con
    import win32gui

    from pcmole.agent.tray import TrayIcon

    opened = []
    for name in ("first", "second", "third"):
        icon = TrayIcon(tooltip=f"PC Mole test {name}", on_open=lambda name=name: opened.append(name))
        icon.start()
        try:
            assert wait_until(lambda: icon.can_notify)
            win32gui.PostMessage(icon._hwnd, win32con.WM_COMMAND, icon.ID_OPEN, 0)
            assert wait_until(lambda: opened and opened[-1] == name), opened
        finally:
            thread = icon._thread
            icon.stop()
            thread.join(5)
        assert not thread.is_alive() and icon._hwnd is None and icon.can_notify is False
    assert opened == ["first", "second", "third"]


def test_tray_without_a_desktop_is_a_no_op(monkeypatch):
    """On another system (and in a session without pywin32) the agent runs without the icon."""
    import pcmole.agent.tray as tray_module

    monkeypatch.setattr(tray_module, "_IS_WIN", False)
    icon = tray_module.TrayIcon(on_open=lambda: None)
    icon.start()
    assert icon.can_notify is False and icon.notify("a", "b") is False
    icon.update("ok", detail="x")
    icon.set_time_requests([15])
    icon.stop()
    assert icon._thread is None


def test_tray_threads_do_not_outlive_their_icon():
    assert not [t for t in threading.enumerate() if t.name == "tray" and not t.daemon]
