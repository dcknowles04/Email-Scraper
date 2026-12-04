from pathlib import Path

from outreach.dm_assist import pick_targets, render

TEMPLATE = (Path(__file__).resolve().parents[1] / "outreach" / "message.txt").read_text().strip()


def t(row_id, name="Delon Hurt", school="University of Findlay", pos="WR", wave="1", ig="delonhurt", x="DelonHurt"):
    return {"row_id": row_id, "name": name, "school": school, "position_group": pos, "wave": wave,
            "instagram": ig, "x": x, "division": "D-II"}


def test_message_is_filled_in():
    msg = render(TEMPLATE, t("S:1"))
    assert msg.startswith("Hey Delon! Congrats on finishing your career at the University of Findlay.")
    assert "brand-new platform" in msg
    assert "about the team, coaches, and culture at the University of Findlay. No commitment" in msg
    assert msg.endswith("@DylanKnowles11 on X and @dylannknowles on Instagram.\n\nDylan Knowles\nThe Coach Report")
    other = render(TEMPLATE, t("S:2", name="Sam Campbell, Jr.", school="Carroll (WI)", pos="Other"))
    assert "Hey Sam! Congrats on finishing your career at Carroll." in other and "(" not in other


def test_school_names_without_state_tags():
    from outreach.dm_assist import school_phrase
    assert school_phrase("Saint John's (MN)") == "Saint John's"
    assert school_phrase("University of St. Francis (IL)") == "the University of St. Francis"
    assert school_phrase("Washington (St. Louis)") == "WashU"
    assert school_phrase("The Citadel, The Military College of South Carolina") == "The Citadel"
    assert school_phrase("Wisconsin-Whitewater") == "Wisconsin-Whitewater"


def test_selection_rules():
    targets = [t("S:1"), t("S:2", wave="3"), t("S:3", ig=""), t("S:4"), t("S:5"), t("S:6"), t("S:7")]
    tracker = [{"row_id": "S:4", "platform": "x", "status": "sent"},          # already messaged on X
               {"row_id": "S:5", "platform": "instagram", "status": "skipped"},  # skipped: offer again
               {"row_id": "S:6", "platform": "instagram", "status": "cant_message"}]
    statuses = {"S:7": {"instagram_status": "unavailable"}}
    got = [x["row_id"] for x in pick_targets(targets, tracker, statuses, "instagram", {"1"})]
    assert got == ["S:1", "S:5"]


def test_build_targets_orders_certain_graduates_first():
    import pandas as pd
    from outreach.build_targets import build
    df = pd.DataFrame([
        {"name": "A Senior", "school": "Findlay", "division": "D-II", "class_year_normalized": "Senior",
         "position_group": "WR", "instagram_handle_used": "asenior", "instagram_status": "not_checked", "flags": ""},
        {"name": "B Fifth", "school": "Findlay", "division": "D-II", "class_year_normalized": "5th Year",
         "position_group": "WR", "instagram_handle_used": "bfifth", "instagram_status": "not_checked", "flags": ""},
        {"name": "C Fbs", "school": "Texas", "division": "FBS", "class_year_normalized": "Graduate",
         "position_group": "DB", "instagram_handle_used": "cfbs", "instagram_status": "not_checked", "flags": ""},
        {"name": "D Maybe", "school": "Findlay", "division": "D-II", "class_year_normalized": "5th Year",
         "position_group": "DB", "instagram_handle_used": "dmaybe", "instagram_status": "not_checked",
         "flags": "may_not_be_graduating"},
        {"name": "E Gone", "school": "Findlay", "division": "D-II", "class_year_normalized": "5th Year",
         "position_group": "LB", "instagram_handle_used": "egone", "instagram_status": "unavailable", "flags": ""},
    ])
    rows = build(df, "S")
    assert [(r["name"], r["wave"], r["graduation_confidence"]) for r in rows] == [
        ("C Fbs", "3", "high"), ("B Fifth", "1", "high"), ("A Senior", "1", "medium"), ("D Maybe", "hold", "")]


def test_high_confidence_only_option():
    targets = [dict(t("S:1"), graduation_confidence="high"), dict(t("S:2"), graduation_confidence="medium")]
    assert [x["row_id"] for x in pick_targets(targets, [], {}, "instagram", {"1"}, "high")] == ["S:1"]


def test_school_limit_counts_todays_sends_on_any_platform():
    from datetime import date, datetime, timedelta
    from outreach.dm_assist import sent_today_by_school
    now = datetime.now().astimezone()
    tracker = [{"school": "Findlay", "status": "sent", "sent_at": now.isoformat()},
               {"school": "Findlay", "status": "sent", "sent_at": (now - timedelta(days=1)).isoformat()},
               {"school": "Findlay", "status": "cant_message", "sent_at": ""},
               {"school": "Texas", "status": "sent", "sent_at": now.isoformat()}]
    tally = sent_today_by_school(tracker, date.today())
    assert tally["Findlay"] == 1 and tally["Texas"] == 1 and tally["Ashland"] == 0


def test_x_ramp_up(tmp_path):
    import json
    from outreach.dm_assist import x_ramp_cap
    path = tmp_path / "c.json"
    assert x_ramp_cap(250, path, "2026-12-04") == (10, 1)
    path.write_text(json.dumps({"2026-12-03": {"x": 3}, "2026-12-04": {"instagram": 9, "x_graduates": 0}}))
    assert x_ramp_cap(250, path, "2026-12-04") == (15, 2)   # today's sends don't move the ramp
    path.write_text(json.dumps({f"2026-11-{d:02d}": {"x_graduates": 1} for d in range(1, 20)}))
    assert x_ramp_cap(250, path, "2026-12-04") == (250, 20)


def test_coverage_spreads_divisions():
    from outreach.build_targets import coverage_order
    rows = [{"school": s, "division": d, "position_group": "WR", "name": f"{s}{i}"}
            for s, d in [("Alabama", "FBS"), ("Auburn", "FBS"), ("Akron", "FBS"), ("Ashland", "D-II"),
                         ("Albany", "FCS")] for i in range(2)]
    order = [(r["school"], r["division"]) for r in coverage_order(rows)]
    assert [d for _, d in order[:3]] == ["FBS", "FCS", "D-II"]
    assert len({s for s, _ in order[:5]}) == 5      # every school once before any school twice


def test_non_power4_first():
    import pandas as pd
    from outreach.build_targets import build
    base = {"position_group": "WR", "instagram_status": "not_checked", "flags": ""}
    df = pd.DataFrame([
        dict(base, name="A Bama", school="Alabama", division="FBS", conference="SEC",
             class_year_normalized="5th Year", instagram_handle_used="abama"),
        dict(base, name="B Irish", school="Notre Dame", division="FBS", conference="Independent",
             class_year_normalized="5th Year", instagram_handle_used="birish"),
        dict(base, name="C Senior", school="Toledo", division="FBS", conference="MAC",
             class_year_normalized="Senior", instagram_handle_used="csenior"),
        dict(base, name="D Fifth", school="Montana", division="FCS", conference="Big Sky",
             class_year_normalized="5th Year", instagram_handle_used="dfifth"),
    ])
    assert [r["name"] for r in build(df, "S")] == ["D Fifth", "C Senior", "A Bama", "B Irish"]


def test_link_on_instagram_bio_on_x():
    from outreach.portal_assist import render as portal_render
    ig = render(TEMPLATE, t("S:1"), "instagram")
    x = render(TEMPLATE, t("S:1"), "x")
    assert "Here's the link if you want to check it out!\n\nhttps://thecoachreport.net\n\n" in ig
    assert "http" not in x and "The link's in my bio if you want to check it out!\n\nWe are brand new" in x
    portal = portal_render((Path(__file__).resolve().parents[1] / "outreach" / "portal_message.txt").read_text(),
                           {"name": "John Doe"})
    assert "http" not in portal and "The link's in my bio" in portal


def test_personal_account_messages_and_counts(tmp_path):
    import json
    from outreach.dm_assist import counter_key, x_ramp_cap
    here = Path(__file__).resolve().parents[1] / "outreach"
    for name in ("message", "portal_message"):
        business, personal = (here / f"{name}.txt").read_text(), (here / f"{name}_no_handles.txt").read_text()
        assert "message me on my personals" in business and "personals" not in personal
        assert personal.endswith("Dylan Knowles\nThe Coach Report\n")
    assert counter_key("x", "personal") == "x_personal" and counter_key("x", "business") == "x"
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"2026-12-03": {"x": 9}}))
    assert x_ramp_cap(250, path, "2026-12-04", "business") == (15, 2)
    assert x_ramp_cap(250, path, "2026-12-04", "personal") == (10, 1)


def test_openers_and_full_pitch():
    from outreach.pitch import pitch
    from outreach.portal_assist import render as portal_render
    here = Path(__file__).resolve().parents[1] / "outreach"
    grad = render((here / "grad_opener.txt").read_text().strip(), t("S:1"), "x")
    assert grad == ("Hey Delon! Congrats on wrapping up your career at the University of Findlay. Quick question: "
                    "would you be open to getting paid to talk to transfer-portal athletes about your experience there?")
    assert portal_render((here / "portal_opener.txt").read_text().strip(), {"name": "John Doe"}).startswith(
        "Hey John! Saw your portal announcement.")
    full = pitch("graduate", "Delon Hurt", "University of Findlay")
    assert "https://thecoachreport.net" in full and "$10" in full
    assert "https://thecoachreport.net" in pitch("portal", "John Doe") and "in my bio" not in pitch("portal", "John Doe")
