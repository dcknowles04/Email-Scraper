#!/usr/bin/env python3
"""Stage 5, hand-driven: you look at each LinkedIn search yourself; this script keeps the list.

    python linkedin_assist.py --out output/full

For each athlete in linkedin_queue.csv (no-contact athletes first) it:
  1. prints who you are looking for (name, school, previous schools, position, hometown),
  2. opens the LinkedIn people search in your normal browser, where you are already signed in,
  3. records what you type back.

Nothing here controls the browser or reads LinkedIn pages. It stops at 50 searches per day
(shared with linkedin_daily.py via ~/.coachreport_linkedin_counter.json).

Answers at the prompt:
  paste a profile URL   -> match; then type v (verified: school/previous school/hometown on the card) or l (likely)
  n                     -> no match
  p                     -> open a second search with the previous school (counts as a search)
  s                     -> skip for now (stays pending)
  q                     -> save and quit
"""
from __future__ import annotations

import argparse
import csv
import math
import re
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from contactfinder.social import DailyCounter
from contactfinder.state import State

PROFILE_RE = re.compile(r"https?://([a-z]{2,3}\.)?linkedin\.com/in/[^/?#\s]+", re.I)


def save(path: Path, items: list[dict], fields: list[str]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(items)
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output/full")
    ap.add_argument("--cap", type=int, default=50)
    args = ap.parse_args()
    out = Path(args.out)
    qpath = out / "linkedin_queue.csv"
    if not qpath.exists():
        sys.exit(f"{qpath} not found. Run `python pipeline.py export --out {out}` first.")
    with open(qpath, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames)
        items = list(reader)
    for f in ("linkedin_url", "linkedin_confidence", "searched_at", "note"):
        if f not in fields:
            fields.append(f)
    counter = DailyCounter(Path.home() / ".coachreport_linkedin_counter.json", min(args.cap, 50))
    state = State(out / "state.db")
    rows = {r["row_id"]: r for r in state.all()}
    matches = 0
    for item in [i for i in items if i.get("status", "pending") == "pending"]:
        if counter.remaining() == 0:
            print(f"\nDaily limit reached ({counter.used}/{counter.cap}). Run again tomorrow.")
            break
        r = rows.get(item["row_id"], {})
        print("\n" + "=" * 70)
        print(f"{item['name']}  |  {item['school']} ({item.get('division', '')})  |  {r.get('position', '')}")
        print(f"previous: {item.get('previous_school') or '-'}  |  hometown: {item.get('hometown') or '-'}"
              f"  |  high school: {r.get('high_school') or '-'}")
        print("Match only if the card shows the school, a previous school, 'Student-Athlete at ...' "
              "or the hometown. Never just because it is the only result.")
        webbrowser.open(item["search_url"])
        counter.bump()
        print(f"(search {counter.used}/{counter.cap} today)")
        while True:
            ans = input("profile URL / n / p / s / q > ").strip()
            if ans.lower() == "q":
                save(qpath, items, fields)
                print("Saved.")
                return finish(items, counter, matches, out)
            if ans.lower() == "s":
                break
            if ans.lower() == "p":
                prev = (item.get("previous_school") or "").split(";")[0].strip()
                if not prev:
                    print("No previous school on file.")
                    continue
                if counter.remaining() == 0:
                    print("Daily limit reached; answer n, s or q.")
                    continue
                name = " ".join(item["name"].replace(",", "").split()[:2])
                webbrowser.open("https://www.linkedin.com/search/results/people/?keywords="
                                + quote(f'"{name}" {prev}'))
                counter.bump()
                print(f"(search {counter.used}/{counter.cap} today)")
                continue
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if ans.lower() == "n":
                item.update(status="no_match", searched_at=now)
                break
            m = PROFILE_RE.search(ans)
            if not m:
                print("Paste a linkedin.com/in/... URL, or n / p / s / q.")
                continue
            url = "https://www.linkedin.com/in/" + m.group(0).rstrip("/").split("/in/")[1]
            conf = ""
            while conf not in ("v", "l"):
                conf = input("v = verified (school / previous school / hometown on card), l = likely > ").strip().lower()
            conf = "verified" if conf == "v" else "likely"
            item.update(status="matched", linkedin_url=url, linkedin_confidence=conf, searched_at=now,
                        note="checked by hand")
            if r:
                r.update(linkedin_url=url, linkedin_confidence=conf, linkedin_source="linkedin search (by hand)")
                r.setdefault("stages", {})["s5"] = now
                state.put_many([r])
            matches += 1
            break
        save(qpath, items, fields)
    finish(items, counter, matches, out)


def finish(items, counter, matches, out):
    left = sum(1 for i in items if i.get("status", "pending") == "pending")
    print(f"\nToday: searches {counter.used}/{counter.cap} | matches this session {matches} | "
          f"queue remaining {left} | about {math.ceil(left / max(counter.cap, 1))} days at {counter.cap}/day")
    print(f"Run `python pipeline.py export --out {out}` to put the LinkedIn results in the workbook.")


if __name__ == "__main__":
    main()
