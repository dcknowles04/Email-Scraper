#!/usr/bin/env python3
"""Build the Opendorse outreach list (and tracker) from the pipeline's results.

    python opendorse_targets.py --out output/full

Writes <out>/opendorse_targets.csv: one row per athlete with an Opendorse profile, in send order.

* Waves by when seasons end (only athletes out of eligibility may take part):
    1 = D-II / D-III / NAIA (now), 2 = FCS (late December), 3 = FBS (after bowls / playoff),
    hold = flagged as possibly not graduating, or Opendorse match only "possible" (check by hand first).
* Within a wave, programs are covered first: every school's first position group before anyone's
  second, so early batches reach as many programs and position groups as possible.
* Tracker columns (offer_status, offer_date, conversations_completed, amount_paid, notes) are kept
  when the file is rebuilt, so you can fill them in as you go.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import pandas as pd

WAVES = {"D-II": "1", "D-III": "1", "NAIA": "1", "FCS": "2", "FBS": "3"}
WAVE_NOTE = {"1": "D-II / D-III / NAIA: send now", "2": "FCS: send after FCS playoffs (late December)",
             "3": "FBS: send after bowls / playoff (January)", "hold": "check by hand before sending"}
TRACK = ["offer_status", "offer_date", "conversations_completed", "amount_paid", "notes"]
FIELDS = ["send_order", "wave", "wave_note", "division", "conference", "school", "position_group", "position",
          "name", "opendorse_url", "opendorse_confidence", "hold_reason", "instagram", "x", "email",
          "best_contact_method", "row_id"] + TRACK


def s(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v.lower() in {"nan", "none"} else v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output/full")
    args = ap.parse_args()
    out = Path(args.out)
    books = sorted(out.glob("*_contacts.xlsx"))
    if not books:
        raise SystemExit(f"No *_contacts.xlsx in {out}. Run `python pipeline.py export --out {out}` first.")
    df = pd.read_excel(books[0], sheet_name=0, dtype=str)
    sheet = pd.ExcelFile(books[0]).sheet_names[0]
    df["row_id"] = [f"{sheet}:{i}" for i in df.index]
    df = df[df["opendorse_url"].map(s) != ""].copy()

    rows = []
    for _, r in df.iterrows():
        flags = s(r.get("flags"))
        hold = []
        if "may_not_be_graduating" in flags:
            hold.append("may still have eligibility")
        if s(r.get("opendorse_confidence")) != "verified":
            hold.append("Opendorse match not verified")
        if "duplicate_of" in flags:
            continue
        div = s(r.get("division"))
        rows.append({
            "wave": "hold" if hold else WAVES.get(div, "1"), "division": div,
            "conference": s(r.get("conference")), "school": s(r.get("school")),
            "position_group": s(r.get("position_group")) or s(r.get("position")), "position": s(r.get("position")),
            "name": s(r.get("name")), "opendorse_url": s(r.get("opendorse_url")),
            "opendorse_confidence": s(r.get("opendorse_confidence")), "hold_reason": "; ".join(hold),
            "instagram": s(r.get("instagram_handle_used")), "x": s(r.get("x_handle_used")), "email": s(r.get("email")),
            "best_contact_method": s(r.get("best_contact_method")), "row_id": r["row_id"],
        })

    # Coverage-first order inside each wave: rank athletes within their school so that each position
    # group appears once before any group repeats; then interleave schools by that rank.
    order = {"1": 0, "2": 1, "3": 2, "hold": 3}
    by_wave = defaultdict(list)
    for r in rows:
        by_wave[r["wave"]].append(r)
    ordered = []
    for wave in sorted(by_wave, key=lambda w: order[w]):
        by_school = defaultdict(list)
        for r in by_wave[wave]:
            by_school[r["school"]].append(r)
        ranked = []
        for school, rs in by_school.items():
            seen = defaultdict(int)
            for r in sorted(rs, key=lambda x: (x["position_group"], x["name"])):
                seen[r["position_group"]] += 1
                r["_rank"] = seen[r["position_group"]]
            rs.sort(key=lambda x: (x["_rank"], x["position_group"]))
            for i, r in enumerate(rs):
                ranked.append((i, school, r))
        ordered += [r for _, _, r in sorted(ranked, key=lambda t: (t[0], t[1]))]

    path = out / "opendorse_targets.csv"
    old = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            old = {row["row_id"]: row for row in csv.DictReader(fh)}
    for n, r in enumerate(ordered, 1):
        r["send_order"], r["wave_note"] = n, WAVE_NOTE[r["wave"]]
        for k in TRACK:
            r[k] = old.get(r["row_id"], {}).get(k, "not_sent" if k == "offer_status" else "")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(ordered)

    print(f"wrote {path}: {len(ordered)} athletes with an Opendorse profile")
    for wave in sorted(by_wave, key=lambda w: order[w]):
        rs = by_wave[wave]
        print(f"  wave {wave:>4}: {len(rs):>5} athletes, {len({r['school'] for r in rs}):>4} schools  ({WAVE_NOTE[wave]})")


if __name__ == "__main__":
    main()
