"""The "My time" page, run like the other pages: its script under Node.js against scripted answers
of the service, and what it wrote read with an HTML parser (tests/test_review4_gui.py has the
stand-in for the page).  Without ``node`` on the path those tests are skipped."""
import json
from datetime import datetime

import pytest

from pcmole.messages import Messages
from pcmole.webui import MY_TIME_PAGE

from tests.test_review4_gui import (HOSTILE, Page, assert_harmless, needs_node, run_page, script_of,
                                    test_the_pages_load_nothing_from_anywhere_else as nothing_else_check)
from tests.test_review4_usecases import Sim

TAGS = {"tr", "td", "div", "span", "b", "button"}
CONTAINERS = ("tiles", "day", "asks", "closed", "rules", "history")


def my_time(**more):
    base = {
        "kind": "time", "user": "kevin", "name": "Kevin", "device": "Den-PC", "date": "2026-12-14", "now": "2026-12-14T15:00",
        "status": "50 min left today", "state": "ok", "enforcing": True,
        "limit_minutes": 60, "used_minutes": 10.0, "remaining_minutes": 50.0, "bonus_minutes": 15,
        "weekly_limit_minutes": 300, "weekly_used_minutes": 10.0, "weekly_remaining_minutes": 290.0,
        "out_of_time": False, "limiting_factor": None,
        "schedule": {"now": "2026-12-14T15:00", "bedtime": "21:00", "time_ends_at": "2026-12-14T15:50", "next_open_at": None,
                     "paused_until": None,
                     "spans": [{"from": "00:00", "to": "07:00", "from_minute": 0, "to_minute": 420, "kind": "bedtime", "allowed": False},
                               {"from": "07:00", "to": "21:00", "from_minute": 420, "to_minute": 1260, "kind": "open", "allowed": True},
                               {"from": "21:00", "to": "24:00", "from_minute": 1260, "to_minute": 1440, "kind": "bedtime", "allowed": False}]},
        "rules": [{"name": "YouTube", "state": "ok", "blocked": False, "apps": [], "sites": ["youtube.com"], "categories": [],
                   "limit_minutes": 30, "used_minutes": 12.0, "remaining_minutes": 18.0, "weekly_limit_minutes": 120,
                   "weekly_remaining_minutes": 100.0, "hours_today": None},
                  {"name": "Games", "state": "outside_hours", "blocked": False, "apps": ["game.exe"], "sites": [], "categories": [],
                   "limit_minutes": None, "used_minutes": 0.0, "remaining_minutes": None, "weekly_limit_minutes": None,
                   "weekly_remaining_minutes": None, "hours_today": "16:00-18:00"},
                  {"name": "TikTok", "state": "blocked", "blocked": True, "apps": [], "sites": ["tiktok.com"], "categories": [],
                   "limit_minutes": None, "used_minutes": 0.0, "remaining_minutes": None, "weekly_limit_minutes": None,
                   "weekly_remaining_minutes": None, "hours_today": None}],
        "closed": [{"at": "2026-12-14T14:42:00", "what": "youtube.com", "reason": "Your daily time for YouTube (30 min) is used up.",
                    "rule": "youtube", "source": "rule", "tab": True}],
        "time_request": None, "request_options": [15, 30], "offline_codes": True, "profile": "normal",
        "history": [{"date": "2026-12-13", "active_minutes": 75.0}, {"date": "2026-12-14", "active_minutes": 10.0}],
        "link_hours": 8, "labels": {},
    }
    return dict(base, **more)


def load(tmp_path, data, **scenario):
    return run_page(tmp_path, MY_TIME_PAGE, {"sessionStorage": {"pcmole_me": "LINK"},
                                             "responses": [{"path": "/api/me", "exact": True, "body": data}], **scenario})


# -- the page as text ---------------------------------------------------------------------------------------

def test_the_page_uses_its_elements_and_loads_nothing_from_elsewhere():
    import re

    script = script_of(MY_TIME_PAGE)
    ids = set(Page.of(MY_TIME_PAGE).ids)                               # (also: no id twice)
    # asked for by name, or - the headings and labels that only get their text - in the table of labels
    used = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', script)) | set(re.findall(r'\["([a-z_]+)", "[a-z_]+"\]', script))
    assert used == ids, used ^ ids
    nothing_else_check(MY_TIME_PAGE)
    assert len(script_of(MY_TIME_PAGE)) > 3000 and "<title>My time</title>" in MY_TIME_PAGE


def test_every_text_of_the_page_can_be_replaced():
    """What the page says comes through T(): only the first words (before the service answered)
    and the scale of the day are written into the page itself."""
    parsed = Page.of(MY_TIME_PAGE)
    fixed = [text for text in parsed.text if text.strip() and not text.strip().isdigit()
             and "{" not in text]                                      # (not the style sheet and the script)
    assert set(fixed) <= {"My time", "…", "Refresh", "Loading…", "Today", "More time", "Use code", "Closed lately",
                          "Programs and websites with a limit", "Rule", "Applies to", "Now", "Used today", "Left",
                          "Last 7 days"}, fixed


# -- run ----------------------------------------------------------------------------------------------------------

@needs_node
def test_the_link_leaves_the_address_bar_and_the_figures_are_shown(tmp_path):
    snap = run_page(tmp_path, MY_TIME_PAGE, {"search": "?t=LINK-TOKEN", "pathname": "/me",
                                             "responses": [{"path": "/api/me", "body": my_time()}]})["load"]
    assert snap["errors"] == []
    assert snap["history"] == [[None, "", "/me"]] and snap["session"] == {"pcmole_me": "LINK-TOKEN"}
    assert snap["fetches"] == [{"path": "/api/me", "method": "GET", "headers": {"Authorization": "Bearer LINK-TOKEN"},
                                "body": None, "cache": "no-store"}]
    el = snap["elements"]
    assert el["title"]["text"] == "My time · Kevin on Den-PC"
    assert el["state"]["text"] == "50 min left today" and el["state"]["cls"] == "pill ok"
    assert el["msg"]["hidden"] is True and el["main"]["hidden"] is False
    tiles = assert_harmless(el["tiles"]["html"], TAGS, "tiles")
    assert tiles.text == ["Left today", "50 min", "Used today", "10 min", "Limit today", "1 h 00 min", "Left this week",
                          "4 h 50 min", "Bedtime", "21:00"]
    bar = assert_harmless(el["day"]["html"], TAGS, "day")
    spans = [(a["class"], float(a["style"].split(":")[1].rstrip("%"))) for _tag, a in bar.tags]
    assert [kind for kind, _w in spans] == ["bedtime", "open", "bedtime", "now"]
    assert abs(sum(width for kind, width in spans if kind != "now") - 100) < 0.01 and spans[3][1] == 62.5      # 15:00
    assert el["daynote"]["text"] == "If you stay on, your time is up at 15:50. Includes 15 extra minutes."
    asks = assert_harmless(el["asks"]["html"], TAGS, "asks")
    assert asks.text == ["Ask for 15 minutes", "Ask for 30 minutes"] and el["pending"]["text"] == ""
    assert el["codebox"]["hidden"] is False and el["codehint"]["text"].startswith("Got a code from a parent?")
    closed = assert_harmless(el["closed"]["html"], TAGS, "closed")
    assert closed.text == ["14:42", "youtube.com", "Your daily time for YouTube (30 min) is used up."]
    rules = assert_harmless(el["rules"]["html"], TAGS, "rules")
    assert rules.text == ["YouTube", "youtube.com", "1 h 40 min left this week", "allowed", "12 min", "18 min",
                          "Games", "game.exe", "only 16:00-18:00", "not at this time", "0 min", "no limit",
                          "TikTok", "tiktok.com", "not allowed", "0 min"]
    history = assert_harmless(el["history"]["html"], TAGS, "history")
    assert history.text == ["2026-12-14", "10 min", "2026-12-13", "1 h 15 min"]                               # newest first
    assert "works for 8 hours" in el["foot"]["text"] and snap["intervals"] == [60000]


@needs_node
@pytest.mark.parametrize("hostile", HOSTILE)
def test_no_value_becomes_markup(tmp_path, hostile):
    span = {"from": hostile, "to": hostile, "from_minute": 0, "to_minute": 720, "kind": hostile, "allowed": hostile}
    rule = {"name": hostile, "state": hostile, "blocked": False, "apps": [hostile], "sites": [hostile], "categories": [hostile],
            "limit_minutes": hostile, "used_minutes": hostile, "remaining_minutes": hostile, "weekly_limit_minutes": hostile,
            "weekly_remaining_minutes": hostile, "hours_today": hostile}
    data = my_time(user=hostile, name=hostile, device=hostile, status=hostile, state=hostile, limit_minutes=hostile,
                   used_minutes=hostile, remaining_minutes=hostile, bonus_minutes=hostile, weekly_limit_minutes=hostile,
                   weekly_remaining_minutes=hostile,
                   schedule={"now": hostile, "bedtime": hostile, "time_ends_at": hostile, "next_open_at": hostile,
                             "paused_until": hostile, "spans": [span, span]},
                   rules=[rule], closed=[{"at": hostile, "what": hostile, "reason": hostile}],
                   time_request=None, request_options=[hostile, 15], history=[{"date": hostile, "active_minutes": hostile}],
                   link_hours=hostile, labels={key: hostile for key in Messages().group("page_")})
    snap = load(tmp_path, data)["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    for name in CONTAINERS:
        assert_harmless(el[name]["html"], TAGS, name)
    for name in ("title", "state", "daynote", "pending", "foot", "codehint", "h_today"):
        assert el[name]["html"] == ""                       # written as text, never as markup
    assert el["main"]["hidden"] is False


@needs_node
def test_the_texts_of_another_language_replace_the_built_in_ones(tmp_path):
    german = Messages("de").group("page_")
    snap = load(tmp_path, my_time(labels=german, status="Heute noch 50 Min."))["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    assert el["title"]["text"] == "Meine Zeit · Kevin auf Den-PC" and el["refresh"]["text"] == "Aktualisieren"
    assert el["h_more"]["text"] == "Mehr Zeit" and el["usecode"]["text"] == "Code einlösen"
    assert assert_harmless(el["tiles"]["html"], TAGS, "tiles").text[:4] == ["Heute noch übrig", "50 Min.", "Heute verbraucht", "10 Min."]
    assert assert_harmless(el["asks"]["html"], TAGS, "asks").text == ["Um 15 Minuten bitten", "Um 30 Minuten bitten"]
    assert el["daynote"]["text"] == "Wenn du am Computer bleibst, ist deine Zeit um 15:50 Uhr um. Darin sind 15 Minuten extra."
    rules = assert_harmless(el["rules"]["html"], TAGS, "rules").text
    assert "erlaubt" in rules and "nicht zu dieser Zeit" in rules and "kein Limit" in rules
    # a text the service did not send stays English; a label that is no text is not used
    partial = load(tmp_path, my_time(labels={"today": "Heute", "more": None, "refresh": ""}))["load"]["elements"]
    assert partial["h_today"]["text"] == "Heute" and partial["h_more"]["text"] == "More time" and partial["refresh"]["text"] == "Refresh"
    assert load(tmp_path, my_time(labels="nonsense"))["load"]["elements"]["h_today"]["text"] == "Today"


@needs_node
def test_asking_for_more_time(tmp_path):
    asked = my_time(time_request={"minutes": 15, "at": "2026-12-14T15:00:10", "expires": "2026-12-14T15:30:10"})
    steps = [{"do": "button", "container": "asks", "action": "ask", "name": "asked",
              "responses": [{"path": "/api/me/request", "method": "POST", "body": {"ok": True, "message": "You asked for 15 more minutes. Waiting for an answer."}},
                            {"path": "/api/me", "exact": True, "body": asked}]},
             {"do": "outside", "container": "asks", "name": "elsewhere"}]
    snaps = load(tmp_path, my_time(), steps=steps)
    snap = snaps["asked"]
    assert snap["errors"] == []
    post = snap["fetches"][1]
    assert (post["path"], post["method"]) == ("/api/me/request", "POST") and json.loads(post["body"]) == {"minutes": 15}
    assert post["headers"] == {"Authorization": "Bearer LINK", "Content-Type": "application/json"} and post["cache"] == "no-store"
    assert snap["fetches"][2]["path"] == "/api/me"                       # the page is read again
    el = snap["elements"]
    assert el["answer"]["text"] == "You asked for 15 more minutes. Waiting for an answer." and el["answer"]["cls"] == "good"
    assert el["pending"]["text"] == "You asked for 15 minutes. Waiting for an answer." and el["asks"]["html"] == ""
    assert len(snaps["elsewhere"]["fetches"]) == 3                       # a click next to the buttons asks for nothing


@needs_node
def test_a_code_is_sent_and_the_answer_is_shown(tmp_path):
    steps = [{"do": "click", "id": "usecode", "name": "empty"},
             {"do": "set", "id": "code", "value": " 123 456 "},
             {"do": "click", "id": "usecode", "name": "wrong",
              "responses": [{"path": "/api/me/code", "method": "POST", "body": {"ok": False, "message": "That code is not right (or no longer valid)."}},
                            {"path": "/api/me", "exact": True, "body": my_time()}]},
             {"do": "click", "id": "usecode", "name": "right",
              "responses": [{"path": "/api/me/code", "method": "POST", "body": {"ok": True, "message": "You got 15 more minutes."}},
                            {"path": "/api/me", "exact": True, "body": my_time(remaining_minutes=65.0, status="1 h 05 min left today")}]}]
    snaps = load(tmp_path, my_time(), steps=steps)
    assert len(snaps["empty"]["fetches"]) == 1                           # nothing typed: nothing sent
    wrong = snaps["wrong"]
    post = wrong["fetches"][1]
    assert (post["path"], post["method"], json.loads(post["body"])) == ("/api/me/code", "POST", {"code": "123 456"})
    assert wrong["elements"]["answer"]["text"].startswith("That code is not right") and wrong["elements"]["answer"]["cls"] == "bad"
    assert wrong["elements"]["code"]["value"] == " 123 456 "             # still there to correct
    right = snaps["right"]
    assert right["errors"] == []
    assert right["elements"]["answer"]["text"] == "You got 15 more minutes." and right["elements"]["answer"]["cls"] == "good"
    assert right["elements"]["code"]["value"] == "" and right["elements"]["state"]["text"] == "1 h 05 min left today"


@needs_node
@pytest.mark.parametrize("data, shown", [
    (my_time(request_options=[], offline_codes=False), "Asking for more time is not available right now."),
    (my_time(request_options=[], offline_codes=True), ""),
])
def test_what_the_more_time_card_shows_when_nothing_can_be_asked(tmp_path, data, shown):
    el = load(tmp_path, data)["load"]["elements"]
    assert el["pending"]["text"] == shown and el["asks"]["html"] == "" and el["codebox"]["hidden"] is not data["offline_codes"]


@needs_node
def test_out_of_time_paused_and_empty(tmp_path):
    el = load(tmp_path, my_time(status="Bedtime", state="blocked", remaining_minutes=0, weekly_limit_minutes=None, limit_minutes=None,
                                bonus_minutes=0, rules=[], closed=[], history=[],
                                schedule={"now": "2026-12-14T22:00", "bedtime": None, "next_open_at": "2026-12-15T07:00",
                                          "time_ends_at": None, "paused_until": None, "spans": []}))["load"]["elements"]
    assert el["state"]["cls"] == "pill blocked" and el["daynote"]["text"] == "The PC opens for you again at 07:00."
    assert assert_harmless(el["tiles"]["html"], TAGS, "tiles").text == ["Left today", "0 min", "Used today", "10 min", "Limit today", "no limit"]
    assert assert_harmless(el["closed"]["html"], TAGS, "closed").text == ["Nothing was closed."]
    assert assert_harmless(el["rules"]["html"], TAGS, "rules").text == ["No program or website has a limit of its own."]
    paused = load(tmp_path, my_time(schedule={"now": "2026-12-14T15:00", "paused_until": "2026-12-14T18:30", "spans": []}))["load"]["elements"]
    assert paused["daynote"]["text"] == "Paused until 18:30. Includes 15 extra minutes."


@needs_node
def test_a_link_that_has_expired_is_forgotten_also_when_asking(tmp_path):
    snap = run_page(tmp_path, MY_TIME_PAGE, {"sessionStorage": {"pcmole_me": "OLD"},
                                             "responses": [{"path": "/api/me", "status": 401, "body": {"error": "expired"}}]})["load"]
    assert snap["elements"]["msg"]["text"] == 'This link has expired. Open "My time" from the PC Mole icon again.'
    assert snap["elements"]["main"]["hidden"] is True and snap["removed"] == ["pcmole_me"] and snap["session"] == {}
    steps = [{"do": "button", "container": "asks", "action": "ask", "name": "asked",
              "responses": [{"path": "/api/me/request", "method": "POST", "status": 401, "body": {"error": "expired"}}]},
             {"do": "interval", "name": "later"}]
    snaps = load(tmp_path, my_time(), steps=steps)
    assert snaps["asked"]["removed"] == ["pcmole_me"] and snaps["asked"]["elements"]["main"]["hidden"] is True
    assert len(snaps["later"]["fetches"]) == len(snaps["asked"]["fetches"])          # without a link nothing more is asked


@needs_node
def test_without_a_link_nothing_is_asked_and_a_service_that_is_away_keeps_the_link(tmp_path):
    snap = run_page(tmp_path, MY_TIME_PAGE, {"responses": []})["load"]
    assert snap["fetches"] == [] and snap["elements"]["msg"]["text"] == 'Open "My time" from the PC Mole icon in the notification area.'
    away = run_page(tmp_path, MY_TIME_PAGE, {"sessionStorage": {"pcmole_me": "LINK"},
                                             "responses": [{"path": "/api/me", "network_error": "Failed to fetch"}]})["load"]
    assert away["elements"]["msg"]["text"] == "The PC Mole service cannot be reached right now (Failed to fetch)."
    assert away["session"] == {"pcmole_me": "LINK"} and away["removed"] == []
    failing = load(tmp_path, my_time(), steps=[{"do": "button", "container": "asks", "action": "ask", "name": "asked",
                                                "responses": [{"path": "/api/me/request", "method": "POST", "status": 500, "body": {}}]}])
    assert failing["asked"]["elements"]["answer"]["text"] == "That did not work (HTTP 500)."
    assert failing["asked"]["elements"]["answer"]["cls"] == "bad"


@needs_node
def test_the_page_shows_what_the_service_really_answers(tmp_path):
    """The script against the answer of a real orchestrator - in Hungarian, with a rule, a close and a pause."""
    sim = Sim("""
device: {name: Den-PC}
telemetry: {interval_seconds: 0}
language: hu
time_limits:
  time_requests: {options: [15, 30]}
  users:
    - name: kevin
      display_name: Kevin
      daily_limit_minutes: 60
      bedtime: "21:00"
      wake_time: "07:00"
      rules: [{name: YouTube, sites: [youtube.com], daily_limit_minutes: 1}]
""", start=datetime(2026, 12, 14, 15, 0))
    sim.login()
    sim.show(name="chrome.exe", domain="youtube.com", url="https://youtube.com/", host="youtube.com", title="YouTube")
    sim.run(90)
    data = json.loads(json.dumps(sim.orch.api_my_data(sim.orch.my_data_links.issue("kevin"))))
    snap = load(tmp_path, data)["load"]
    assert snap["errors"] == []
    el = snap["elements"]
    assert el["title"]["text"] == "Az időm · Kevin - Den-PC" and el["state"]["text"] == "Ma még 58 perc van hátra"
    assert assert_harmless(el["tiles"]["html"], TAGS, "tiles").text[:2] == ["Ma még hátravan", "59 perc"]
    closed = assert_harmless(el["closed"]["html"], TAGS, "closed").text
    assert closed[1] == "youtube.com" and closed[2].startswith("A napi idő erre: YouTube (1 perc) elfogyott.")
    assert assert_harmless(el["asks"]["html"], TAGS, "asks").text == ["15 perc kérése", "30 perc kérése"]
    assert "elfogyott" in assert_harmless(el["rules"]["html"], TAGS, "rules").text
    bar = assert_harmless(el["day"]["html"], TAGS, "day")
    assert [a["class"] for _t, a in bar.tags] == ["bedtime", "open", "bedtime", "now"]
