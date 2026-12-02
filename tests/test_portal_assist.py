from pathlib import Path

import pandas as pd

from outreach.dm_assist import person_key, pick_targets
from outreach.portal_assist import detect_columns, merge, newest_first, pick, read_portal_file, render, x_handle

TEMPLATE = (Path(__file__).resolve().parents[1] / "outreach" / "portal_message.txt").read_text().strip()


def test_handles_from_any_form():
    assert x_handle("@JDoe_5") == "JDoe_5"
    assert x_handle("https://x.com/JDoe_5") == "JDoe_5"
    assert x_handle("twitter.com/JDoe_5/status/18234") == "JDoe_5"
    assert x_handle("https://x.com/i/status/1") == ""
    assert x_handle("John Doe") == "" and x_handle("") == ""


def test_reads_a_portal_file(tmp_path):
    df = pd.DataFrame({
        "Player Name": ["John Doe", "Al Smith", "Bo Jones", "Cy Young"],
        "Previous School": ["Findlay", "Texas", "Ohio State", "Akron"],
        "Pos": ["WR", "QB", "LB", "DB"],
        "Date Entered": ["2026-12-01", "2026-12-02", "2026-11-30", "2026-12-02"],
        "Post Link": ["https://x.com/JDoe/status/1", "https://twitter.com/al_smith/status/2", "", "https://x.com/cy/status/4"],
        "Status": ["Entered", "Entered", "Entered", "Committed"],
    })
    f = tmp_path / "portal.xlsx"
    df.to_excel(f, index=False)
    rows, cols = read_portal_file(f)
    assert cols["post"] == "Post Link" and cols["school"] == "Previous School" and cols["entered"] == "Date Entered"
    assert [r["x_handle"] for r in rows] == ["JDoe", "al_smith", "", "cy"]
    master, added = merge([], rows, "2026-12-02")
    assert added == 4
    master, added = merge(master, rows[:1], "2026-12-03")     # seen again next day: no duplicate
    assert added == 0 and len(master) == 4
    queue = pick(master, [{"key": "jdoe", "status": "skipped"}], set())
    assert [r["name"] for r in queue] == ["Al Smith", "John Doe"]   # newest first; no handle / committed left out
    assert [r["name"] for r in pick(master, [{"key": "jdoe", "status": "sent"}], set())] == ["Al Smith"]
    assert [r["name"] for r in pick(master, [], {person_key("Al Smith", "University of Texas")})] == ["John Doe"]


def test_handle_column_detected_by_header():
    df = pd.DataFrame({"Name": ["A B", "C D"], "School": ["X", "Y"], "Twitter": ["@ab1", "https://x.com/cd2"]})
    assert detect_columns(df)["handle"] == "Twitter"


def test_portal_message():
    msg = render(TEMPLATE, {"name": "John Doe Jr.", "school": "Findlay"})
    assert msg.startswith("Hey John! Saw you entered the portal.")
    assert msg.endswith("https://thecoachreport.net\n\nDylan Knowles\nThe Coach Report")


def test_graduate_list_skips_portal_messaged_athletes():
    targets = [{"row_id": "S:1", "name": "Al Smith", "school": "Texas", "wave": "1", "instagram": "al"},
               {"row_id": "S:2", "name": "Bo Lee", "school": "Texas", "wave": "1", "instagram": "bo"}]
    got = pick_targets(targets, [], {}, "instagram", {"1"}, portal_keys={person_key("Al Smith", "Texas")})
    assert [t["row_id"] for t in got] == ["S:2"]
