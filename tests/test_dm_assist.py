from pathlib import Path

from outreach.dm_assist import pick_targets, render

TEMPLATE = (Path(__file__).resolve().parents[1] / "outreach" / "message.txt").read_text().strip()


def t(row_id, name="Delon Hurt", school="University of Findlay", pos="WR", wave="1", ig="delonhurt", x="DelonHurt"):
    return {"row_id": row_id, "name": name, "school": school, "position_group": pos, "wave": wave,
            "instagram": ig, "x": x, "division": "D-II"}


def test_message_is_filled_in():
    msg = render(TEMPLATE, t("S:1"))
    assert msg.startswith("Hey Delon! Congrats on finishing your career at the University of Findlay.")
    assert "$10 for every text conversation you have with a portal athlete about the University of Findlay, especially WR guys." in msg
    assert msg.endswith("https://thecoachreport.net\n\nDylan Knowles\nThe Coach Report")
    other = render(TEMPLATE, t("S:2", name="Sam Campbell, Jr.", school="Texas", pos="Other"))
    assert "Hey Sam!" in other and "about Texas. No commitment" in other


def test_selection_rules():
    targets = [t("S:1"), t("S:2", wave="3"), t("S:3", ig=""), t("S:4"), t("S:5"), t("S:6"), t("S:7")]
    tracker = [{"row_id": "S:4", "platform": "x", "status": "sent"},          # already messaged on X
               {"row_id": "S:5", "platform": "instagram", "status": "skipped"},  # skipped: offer again
               {"row_id": "S:6", "platform": "instagram", "status": "cant_message"}]
    statuses = {"S:7": {"instagram_status": "unavailable"}}
    got = [x["row_id"] for x in pick_targets(targets, tracker, statuses, "instagram", {"1"})]
    assert got == ["S:1", "S:5"]
