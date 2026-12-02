#!/usr/bin/env python3
"""Build the DM list: every athlete with a usable Instagram or X handle, most-certain graduates first.

    python outreach/build_targets.py --out output/full

Writes <out>/outreach_targets.csv in send order:
  1. wave: 1 = D-II / D-III / NAIA (seasons over), 2 = FCS (after playoffs), 3 = FBS (after bowls),
  2. graduation confidence: high (5th / 6th year, graduate, redshirt senior: last year of eligibility)
     before medium (senior: could still return for a 5th year),
  3. program coverage: every school's first position group before anyone's second.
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
FIELDS = ["send_order", "wave", "graduation_confidence", "division", "conference", "school", "position_group",
          "position", "class_year", "name", "instagram", "x", "instagram_status", "x_status", "email",
          "opendorse_url", "opendorse_confidence", "best_contact_method", "hold_reason", "row_id"]


def s(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v.lower() in {"nan", "none"} else v


def confidence(class_year: str) -> str:
    return "high" if class_year.lower() in HIGH else "medium"


def usable(handle: str, status: str) -> bool:
    return bool(handle) and status not in ("unavailable", "wrong_account", "no_handle")


def coverage_order(rows: list[dict]) -> list[dict]:
    """Every school's first position group before any school's second, schools interleaved."""
    by_school = defaultdict(list)
    for r in rows:
        by_school[r["school"]].append(r)
    ranked = []
    for school, rs in by_school.items():
        seen = defaultdict(int)
        for r in sorted(rs, key=lambda x: (x["position_group"], x["name"])):
            seen[r["position_group"]] += 1
            r["_rank"] = seen[r["position_group"]]
        rs.sort(key=lambda x: (x["_rank"], x["position_group"]))
        ranked += [(i, school, r) for i, r in enumerate(rs)]
    return [r for _, _, r in sorted(ranked, key=lambda t: (t[0], t[1]))]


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
    groups = defaultdict(list)
    for r in rows:
        groups[(WAVE_ORDER[r["wave"]], 0 if r["graduation_confidence"] == "high" else 1)].append(r)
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
    counts = defaultdict(int)
    for r in rows:
        counts[(r["wave"], r["graduation_confidence"] or "-")] += 1
    for (wave, conf), n in sorted(counts.items(), key=lambda kv: (WAVE_ORDER[kv[0][0]], kv[0][1])):
        print(f"  wave {wave:>4} | {conf:>6} confidence | {n:>5} athletes")


if __name__ == "__main__":
    main()
