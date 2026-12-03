#!/usr/bin/env python3
"""Build the DM list: every athlete with a usable Instagram or X handle, most-certain graduates first.

    python outreach/build_targets.py --out output/full

Writes <out>/outreach_targets.csv in send order:
  0. non-Power 4 schools (everything but the SEC, Big Ten, Big 12, ACC and Notre Dame) before Power 4,
  1. graduation confidence: high (5th / 6th year, graduate, redshirt senior: last year of eligibility)
     before medium (senior: could still return for a 5th year),
  2. program coverage: every school's first position group before anyone's second, schools taken in
     turn from FBS, FCS, D-II, D-III and NAIA so each day's batch is spread out.
The wave column (1 = D-II / D-III / NAIA, 2 = FCS, 3 = FBS) is kept for filtering with --waves.
Athletes whose bio or class year suggests remaining eligibility are put in wave "hold".
Reads the pipeline workbook only; never changes it.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import pandas as pd

WAVES = {"D-II": "1", "D-III": "1", "NAIA": "1", "FCS": "2", "FBS": "3"}
WAVE_ORDER = {"1": 0, "2": 1, "3": 2, "hold": 3}
HIGH = {"5th year", "6th year", "graduate", "graduate student", "r-senior", "redshirt senior"}
FIELDS = ["send_order", "wave", "graduation_confidence", "power4", "division", "conference", "school", "position_group",
          "position", "class_year", "name", "instagram", "x", "instagram_status", "x_status", "email",
          "opendorse_url", "opendorse_confidence", "best_contact_method", "hold_reason", "row_id"]


def s(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v.lower() in {"nan", "none"} else v


def confidence(class_year: str) -> str:
    return "high" if class_year.lower() in HIGH else "medium"


def usable(handle: str, status: str) -> bool:
    return bool(handle) and status not in ("unavailable", "wrong_account", "no_handle")


DIVISION_TURNS = ["FBS", "FCS", "D-II", "D-III", "NAIA"]
POWER4_CONFERENCES = {"sec", "big ten", "big 12", "acc"}
POWER4_SCHOOLS = {"notre dame"}  # independent, scheduled and resourced as Power 4


def power4(division: str, conference: str, school: str) -> bool:
    return division == "FBS" and (conference.strip().lower() in POWER4_CONFERENCES
                                  or school.strip().lower() in POWER4_SCHOOLS)


def coverage_order(rows: list[dict]) -> list[dict]:
    """Every school's first position group before any school's second; schools taken in turn from
    each division (FBS, FCS, D-II, D-III, NAIA), so a day's batch is spread across divisions and schools."""
    by_school = defaultdict(list)
    for r in rows:
        by_school[r["school"]].append(r)
    levels = defaultdict(lambda: defaultdict(list))  # rank -> division -> [(school, row)]
    for school, rs in by_school.items():
        seen = defaultdict(int)
        for r in sorted(rs, key=lambda x: (x["position_group"], x["name"])):
            seen[r["position_group"]] += 1
            r["_rank"] = seen[r["position_group"]]
        rs.sort(key=lambda x: (x["_rank"], x["position_group"]))
        for i, r in enumerate(rs):
            levels[i][r["division"]].append((school, r))
    divisions = DIVISION_TURNS + sorted({d for lv in levels.values() for d in lv} - set(DIVISION_TURNS))
    out = []
    for i in sorted(levels):
        queues = [sorted(levels[i][d], key=lambda t: t[0]) for d in divisions if levels[i].get(d)]
        while any(queues):
            for q in queues:
                if q:
                    out.append(q.pop(0)[1])
    return out


def build(df: pd.DataFrame, sheet: str) -> list[dict]:
    rows = []
    for i, r in df.iterrows():
        flags = s(r.get("flags"))
        if "duplicate_of" in flags:
            continue
        ig, x = s(r.get("instagram_handle_used")), s(r.get("x_handle_used"))
        igs, xs = s(r.get("instagram_status")), s(r.get("x_status"))
        if "suspect_instagram_handle" in flags and "handle_corrected" not in flags:
            ig = ""
        if not (usable(ig, igs) or usable(x, xs)):
            continue
        cy = s(r.get("class_year_normalized")) or s(r.get("class_year_raw"))
        hold = "may still have eligibility" if "may_not_be_graduating" in flags else ""
        div = s(r.get("division"))
        rows.append({
            "wave": "hold" if hold else WAVES.get(div, "1"), "graduation_confidence": "" if hold else confidence(cy),
            "division": div, "conference": s(r.get("conference")), "school": s(r.get("school")),
            "position_group": s(r.get("position_group")) or s(r.get("position")), "position": s(r.get("position")),
            "class_year": cy, "name": s(r.get("name")),
            "instagram": ig if usable(ig, igs) else "", "x": x if usable(x, xs) else "",
            "instagram_status": igs, "x_status": xs, "email": s(r.get("email")),
            "opendorse_url": s(r.get("opendorse_url")), "opendorse_confidence": s(r.get("opendorse_confidence")),
            "best_contact_method": s(r.get("best_contact_method")), "hold_reason": hold, "row_id": f"{sheet}:{i}",
        })
    # Non-Power 4 schools first, then Power 4; within each, most certain graduates first; hold last.
    groups = defaultdict(list)
    for r in rows:
        r["power4"] = "yes" if power4(r["division"], r["conference"], r["school"]) else ""
        groups[(r["wave"] == "hold", r["power4"] == "yes",
                0 if r["graduation_confidence"] == "high" else 1)].append(r)
    ordered = []
    for key in sorted(groups):
        ordered += coverage_order(groups[key])
    for n, r in enumerate(ordered, 1):
        r["send_order"] = n
    return ordered


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output/full")
    args = ap.parse_args()
    out = Path(args.out)
    books = sorted(out.glob("*_contacts.xlsx"))
    if not books:
        raise SystemExit(f"No *_contacts.xlsx in {out}. Run `python pipeline.py export --out {out}` first.")
    xl = pd.ExcelFile(books[0])
    rows = build(xl.parse(xl.sheet_names[0], dtype=str), xl.sheet_names[0])
    path = out / "outreach_targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {path}: {len(rows)} athletes with a usable Instagram or X handle")
    counts = defaultdict(lambda: [0, 0])  # group -> [Instagram, X]
    for r in rows:
        if r["wave"] == "hold":
            key = "4 on hold (may still have eligibility)"
        else:
            key = f"{'3 Power 4' if r['power4'] else '1 non-Power 4'}, {r['graduation_confidence']} confidence"
            key = key.replace("1 non-Power 4, medium", "2 non-Power 4, medium").replace("3 Power 4, medium",
                                                                                      "4 Power 4, medium")
        counts[key][0] += bool(r["instagram"])
        counts[key][1] += bool(r["x"])
    print("  send order                                 Instagram      X")
    for key in sorted(counts):
        ig, x = counts[key]
        print(f"  {key[2:]:<42} {ig:>9} {x:>6}")


if __name__ == "__main__":
    main()
