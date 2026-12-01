#!/usr/bin/env python3
"""Stage 5: LinkedIn people search, at most 50 searches per calendar day.

Run this on YOUR computer, once a day (or schedule it):

    pip install -r requirements.txt && python -m playwright install chromium
    python linkedin_daily.py --out output/full

What it does
* Opens a normal Chrome window with its own profile folder (.linkedin_profile/). The first time,
  you sign in to LinkedIn yourself in that window. This script never sees, types or stores your
  password, and never automates the sign-in. The session is remembered in that folder.
* Works through output/full/linkedin_queue.csv (athletes with no contact method first).
* Opens only the people-search results page ("First Last" School). It never opens a profile,
  connects, follows, messages or clicks anything else.
* Waits 45-120 seconds (random) between searches; hard cap of 50 searches per day, counted in
  ~/.coachreport_linkedin_counter.json so the cap survives restarts and covers every output folder.
* Stops for the day on any security check, CAPTCHA, "unusual activity", search-limit notice or
  sign-out, and tells you. It never tries to get around these.
"""
from __future__ import annotations

import argparse
import csv
import math
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from contactfinder.names import names_match, norm_key, norm_school, school_mentioned
from contactfinder.social import DailyCounter
from contactfinder.state import State

STOP_RE = re.compile(
    r"(security verification|quick security check|unusual activity|verify (you'?re|you are) (a )?human|captcha|"
    r"reached the (monthly )?(commercial use )?limit|monthly limit for profile searches|commercial use limit|"
    r"let'?s do a quick|we restrict|account (has been )?restricted|temporarily restricted)", re.I)
CARDS_JS = """
() => {
  const out = []; const seen = new Set();
  document.querySelectorAll('main a[href*="/in/"]').forEach(a => {
    const m = a.href.match(/linkedin\\.com\\/in\\/([^/?#]+)/);
    if (!m) return;
    const slug = decodeURIComponent(m[1]);
    if (seen.has(slug)) return;
    const card = a.closest('li') || a.closest('[data-chameleon-result-urn]') || a.closest('div[data-view-name]');
    if (!card) return;
    seen.add(slug);
    out.push({url: 'https://www.linkedin.com/in/' + slug, text: card.innerText.slice(0, 2000)});
  });
  return out;
}
"""


def card_name(text: str) -> str:
    for line in text.split("\n"):
        line = re.sub(r"(View .*?profile|• ?\d(st|nd|rd|th)\+?|Status is \w+)", "", line).strip()
        if line and not line.lower().startswith(("linkedin member", "status")):
            return line
    return ""


def judge_card(item: dict, card: dict) -> tuple[str, str]:
    text = card["text"]
    name = card_name(text)
    if not name or not names_match(name, item["name"]):
        return "", ""
    rest = text[len(name):] if text.startswith(name) else text
    schools = [item["school"]] + [p for p in item.get("previous_school", "").split(";") if p.strip()]
    for s in schools:
        if s.strip() and school_mentioned(rest, s.strip()):
            return "verified", f"card mentions {s.strip()}"
    city = norm_key((item.get("hometown") or "").split(",")[0])
    low = rest.lower()
    if city and len(city) >= 4 and city in norm_key(rest):
        return "likely", f"location matches hometown {item['hometown']}"
    if re.search(r"student[- ]athlete|football", low):
        toks = {t for t in norm_school(item["school"]).split() if len(t) >= 4}
        if toks and any(t in norm_school(rest).split() for t in toks):
            return "likely", "student-athlete card shares school name word"
    return "", ""


def wait_for_sign_in(page) -> None:
    page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
    if "/feed" in page.url:
        return
    print("\nPlease sign in to LinkedIn in the browser window that just opened.\n"
          "This script will not touch the sign-in form. Waiting up to 10 minutes...", flush=True)
    deadline = time.time() + 600
    while time.time() < deadline:
        time.sleep(5)
        if "/feed" in page.url:
            print("Signed in. Starting searches.", flush=True)
            return
    sys.exit("Not signed in after 10 minutes; nothing searched. Run again when ready.")


def check_stop(page) -> str:
    url = page.url
    if any(p in url for p in ("/checkpoint/", "/authwall", "/login", "/uas/", "/signup")):
        return f"redirected to {url} (signed out or security check)"
    body = page.inner_text("body")[:6000] if page.query_selector("body") else ""
    m = STOP_RE.search(body)
    return f"LinkedIn says: '{m.group(0)}'" if m else ""


def search(page, url: str) -> list[dict]:
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_selector("main", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(random.randint(3000, 6000))  # let results render; no scrolling or clicking
    return page.evaluate(CARDS_JS)


def save_queue(path: Path, items: list[dict], fields: list[str]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(items)
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output/full")
    ap.add_argument("--cap", type=int, default=50, help="searches per calendar day (max 50)")
    ap.add_argument("--profile-dir", default=".linkedin_profile")
    ap.add_argument("--min-delay", type=float, default=45)
    ap.add_argument("--max-delay", type=float, default=120)
    args = ap.parse_args()
    cap = min(args.cap, 50)
    out = Path(args.out)
    qpath = out / "linkedin_queue.csv"
    if not qpath.exists():
        sys.exit(f"{qpath} not found. Run `python pipeline.py export --out {out}` first.")
    with open(qpath, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames
        items = list(reader)
    # One counter per computer (not per output folder), so test runs and the full run share the 50/day limit.
    counter = DailyCounter(Path.home() / ".coachreport_linkedin_counter.json", cap)
    pending = [i for i in items if i.get("status", "pending") == "pending"]
    if counter.remaining() == 0:
        print(f"Daily limit reached ({counter.used}/{cap}). Queue remaining: {len(pending)}. Run again tomorrow.")
        return
    if not pending:
        print("LinkedIn queue is empty.")
        return

    from playwright.sync_api import sync_playwright
    state = State(out / "state.db")
    matches = searches = 0
    stopped = ""
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(args.profile_dir, headless=False, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        wait_for_sign_in(page)
        for item in pending:
            if counter.remaining() == 0:
                break
            urls = [item["search_url"]]
            prevs = [s.strip() for s in item.get("previous_school", "").split(";") if s.strip()]
            if prevs and item.get("common_name") == "yes":  # second try only for very common names
                kw = f'"{" ".join(item["name"].replace(",", "").split()[:2])}" {prevs[0]}'
                urls.append("https://www.linkedin.com/search/results/people/?keywords=" + quote(kw))
            found = ("", "", "")
            for n, url in enumerate(urls):
                if counter.remaining() == 0:
                    break
                if n == 1 and found[0]:
                    break
                cards = search(page, url)
                counter.bump()
                searches += 1
                stop = check_stop(page)
                if stop:
                    stopped = stop
                    break
                for c in cards:
                    conf, why = judge_card(item, c)
                    if conf == "verified" or (conf == "likely" and not found[0]):
                        found = (c["url"], conf, why)
                        if conf == "verified":
                            break
                time.sleep(random.uniform(args.min_delay, args.max_delay))
                if found[1] == "verified":
                    break
            if stopped:
                break
            item["searched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if found[0]:
                item.update(status="matched", linkedin_url=found[0], linkedin_confidence=found[1], note=found[2])
                matches += 1
                r = state.get(item["row_id"])
                if r:
                    r.update(linkedin_url=found[0], linkedin_confidence=found[1], linkedin_source="linkedin search")
                    r.setdefault("notes", []).append(f"linkedin {found[1]}: {found[2]}")
                    r.setdefault("stages", {})["s5"] = item["searched_at"]
                    state.put_many([r])
            else:
                item.update(status="no_match")
            save_queue(qpath, items, fields)
        ctx.close()
    save_queue(qpath, items, fields)
    left = sum(1 for i in items if i.get("status", "pending") == "pending")
    print(f"\nLinkedIn today: searches used {counter.used}/{cap} | matches this run {matches} | "
          f"queue remaining {left} | about {math.ceil(left * 1.3 / cap)} days left at {cap}/day")
    if stopped:
        print(f"STOPPED FOR THE DAY: {stopped}. Nothing was bypassed; progress is saved.")
    print(f"Run `python pipeline.py export --out {out}` to refresh the workbook with LinkedIn results.")


if __name__ == "__main__":
    main()
