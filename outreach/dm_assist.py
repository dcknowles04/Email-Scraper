#!/usr/bin/env python3
"""Hand-sent Instagram / X DMs: the script prepares each message, you send it yourself.

    python outreach/dm_assist.py --out output/full
    python outreach/dm_assist.py --out output/full --platform x

For each athlete in <out>/outreach_targets.csv (built by outreach/build_targets.py; wave 1 by default,
most-certain graduates first) it:
  1. shows who they are,
  2. copies their personal message (outreach/message.txt, filled in) to your clipboard,
  3. opens their profile in your normal browser.
You click Message, paste, send, and answer in Terminal:

  Enter = sent      f = failed to send (X refused it)      c = can't message (DMs closed / no button)
  w = wrong person  s = skip for now  q = save and quit

Nothing here controls the browser or logs in. It stops at 15 sent per day on Instagram and, on X, at a
ramp-up from 25 graduates on the first day to 250 a day from the seventh (separate from the 250 portal athletes a day sent with outreach/portal_assist.py)
(~/.coachreport_dm_counter.json) and at 2 sent per school per day (counted from dm_tracker.csv, so it
holds across runs); athletes past the school limit wait for another day. It never messages an athlete
twice (on either platform) and records everything in <out>/dm_tracker.csv. Anyone who already got the portal message on X
(outreach/portal_assist.py) is left out. It only reads the pipeline's files; it never changes them.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import random
import subprocess
import sys
import time
import webbrowser
from collections import Counter as Tally
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from contactfinder.names import norm_key, norm_school, split_name  # noqa: E402

HERE = Path(__file__).resolve().parent
TRACK_FIELDS = ["row_id", "name", "school", "platform", "handle", "status", "sent_at", "note"]
POSITION_WORDS = {"QB": "QB", "RB": "RB", "WR": "WR", "TE": "TE", "OL": "O-line", "DL": "D-line",
                  "LB": "LB", "DB": "DB", "K/P": "kicker and punter"}
DEFAULT_CAPS = {"instagram": 15, "x": 250}  # graduates per day; portal athletes on X have their own 250
# X ramp-up, per helper (graduates and portal each): day 1 = 10 ... day 12 onward = 250 (500 X DMs a day).
X_RAMP = [10, 15, 20, 30, 40, 60, 80, 100, 130, 160, 200, 250]  # slower after early 'failed to send'
X_KEYS = ("x", "x_graduates")
COUNTER_PATH = Path.home() / ".coachreport_dm_counter.json"


PROMPT = "Enter = sent | f = failed to send | c = can't message | w = wrong person | s = skip | q = quit > "
ANSWERS = {"": "sent", "f": "failed", "c": "cant_message", "w": "wrong_person", "s": "skipped"}
STOP_AFTER_FAILS = 2  # X refusing messages twice in a row = the account is limited for now


def ask() -> str:
    """Your answer for this athlete: a status from ANSWERS, or 'quit'."""
    try:
        ans = input(PROMPT).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "quit"
    return "quit" if ans == "q" else ANSWERS.get(ans, "skipped")


def parse_gap(gap: str) -> tuple[float, float]:
    lo, _, hi = gap.partition("-")
    return float(lo), float(hi or lo)


def pause(gap: tuple[float, float]) -> bool:
    """Wait a random time in the gap range before the next profile; False if you pressed Ctrl-C."""
    secs = int(random.uniform(*gap))
    try:
        for left in range(secs, 0, -1):
            print(f"\rnext profile in {left:>3}s (Ctrl-C to stop) ", end="", flush=True)
            time.sleep(1)
        print("\r" + " " * 45 + "\r", end="")
        return True
    except KeyboardInterrupt:
        print()
        return False


def fails_message() -> str:
    return ("\nX failed to send twice in a row: your account is probably limited for now. Stop X for today "
            "(retrying makes it last longer); those athletes come up again next time.")


def counter_key(helper: str, account: str) -> str:
    """Daily-count key: each X account (business / personal) has its own counts and its own ramp-up."""
    return helper if account == "business" else f"{helper}_personal"


def x_ramp_cap(full: int = 250, path: Path = COUNTER_PATH, today: str | None = None,
               account: str = "business") -> tuple[int, int]:
    """(today's X cap, ramp day): the cap grows with each earlier day on which this account sent an X DM."""
    today = today or date.today().isoformat()
    data = json.loads(path.read_text()) if path.exists() else {}
    keys = [counter_key(k, account) for k in X_KEYS]
    days = sum(1 for d, v in data.items() if d < today and any(int(v.get(k, 0)) for k in keys))
    return min(full, X_RAMP[min(days, len(X_RAMP) - 1)]), days + 1
DONE_ANY = {"sent", "wrong_person"}  # never contact this athlete again, on either platform


def person_key(name: str, school: str) -> str:
    """Same athlete across lists: first + last name and school, punctuation and 'University of' ignored."""
    n = split_name(name)
    return f"{norm_key(n['first'])}{norm_key(n['last'])}|{norm_key(norm_school(school))}"


# Names athletes actually use, where dropping the state would leave the wrong school or an awkward name.
SCHOOL_DISPLAY = {"washington (st. louis)": "WashU", "university of california, davis": "UC Davis",
                  "the citadel, the military college of south carolina": "The Citadel",
                  "concordia university, saint paul": "Concordia-St. Paul",
                  "minnesota state university, mankato": "Minnesota State"}


def school_name(school: str) -> str:
    """Plain school name for a message: 'Carroll (WI)' -> 'Carroll' (state tags read like a template)."""
    school = (school or "").strip()
    return SCHOOL_DISPLAY.get(school.lower()) or re.sub(r"\s*\([^)]*\)", "", school).strip()


def school_phrase(school: str) -> str:
    school = school_name(school)
    return f"the {school}" if school.lower().startswith("university of") else school


def position_clause(group: str) -> str:
    word = POSITION_WORDS.get((group or "").strip().upper())
    return f", especially {word} guys" if word else ""


# {link} in the message files. On X the link goes in your profile bio, not the DM: X blocks first messages
# carrying the same link to many people who don't follow you.
LINK_TEXT = {"instagram": "Here's the link if you want to check it out!\n\nhttps://thecoachreport.net",
             "x": "The link's in my bio if you want to check it out!"}


def render(template: str, t: dict, platform: str = "instagram") -> str:
    first = split_name(t["name"])["first"] or t["name"]
    return template.format(first=first, school=school_phrase(t["school"]), link=LINK_TEXT[platform],
                           position_clause=position_clause(t.get("position_group", "")))


def profile_url(platform: str, handle: str) -> str:
    return f"https://www.instagram.com/{handle}/" if platform == "instagram" else f"https://x.com/{handle}"


def copy_to_clipboard(text: str) -> bool:
    for cmd in (["pbcopy"], ["xclip", "-selection", "clipboard"], ["clip"]):
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True)
            return True
        except (OSError, subprocess.CalledProcessError):
            continue
    return False


def print_qr(url: str) -> bool:
    """Draw a QR code for url in Terminal (scan it with the phone camera). False if qrcode isn't installed."""
    try:
        import qrcode
    except ImportError:
        return False
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    try:
        qr.print_ascii(tty=sys.stdout.isatty())
    except OSError:
        qr.print_ascii()
    return True


def show_target(url: str, msg: str, phone: bool, what: str = "Profile") -> None:
    """Copy the message, then open the profile here (browser) or hand it to the phone (QR code)."""
    copied = copy_to_clipboard(msg)
    if not phone:
        print(f"Message copied to clipboard. {what} opening in your browser." if copied
              else f"Copy the message above. {what} opening in your browser.")
        webbrowser.open(url)
        return
    if not print_qr(url):
        print("(For a QR code here, run once: pip install qrcode)")
    print(f"Scan with your phone camera to open {url} in the app.")
    print("Message copied: on your iPhone, tap the message box, then Paste (Universal Clipboard)." if copied
          else "Copy the message above.")


class Counter:
    def __init__(self, path: Path, platform: str, cap: int):
        self.path, self.platform, self.cap = path, platform, cap
        self.today = date.today().isoformat()
        self.data = json.loads(path.read_text()) if path.exists() else {}

    @property
    def used(self) -> int:
        return int(self.data.get(self.today, {}).get(self.platform, 0))

    def bump(self, n: int = 1) -> None:
        self.data.setdefault(self.today, {})[self.platform] = max(0, self.used + n)
        self.path.write_text(json.dumps(self.data, indent=1))


def mark_failed(tracker: list[dict], n: int, match=lambda r: True) -> int:
    """Turn the last n of today's 'sent' rows into 'failed' (they come up again). Returns how many."""
    today = date.today()
    changed = 0
    for r in reversed(tracker):
        if changed >= n:
            break
        if r.get("status") == "sent" and match(r) and r.get("sent_at"):
            if datetime.fromisoformat(r["sent_at"]).astimezone().date() == today:
                r["status"], r["note"] = "failed", "marked failed afterwards"
                changed += 1
    return changed


def load_statuses(out: Path) -> dict:
    """instagram_status / x_status / flags from the pipeline workbook, by row_id (read only)."""
    books = sorted(out.glob("*_contacts.xlsx"))
    if not books:
        return {}
    import pandas as pd
    xl = pd.ExcelFile(books[0])
    df = xl.parse(xl.sheet_names[0], dtype=str).fillna("")
    cols = [c for c in ("instagram_status", "x_status", "flags") if c in df.columns]
    return {f"{xl.sheet_names[0]}:{i}": {c: df.at[i, c] for c in cols} for i in df.index}


def pick_targets(targets: list[dict], tracker: list[dict], statuses: dict, platform: str, waves: set,
                 confidence: str = "all", portal_keys: set = frozenset()) -> list[dict]:
    field = "instagram" if platform == "instagram" else "x"
    done_any = {t["row_id"] for t in tracker if t["status"] in DONE_ANY}
    done_here = {t["row_id"] for t in tracker if t["platform"] == platform and t["status"] not in ("skipped", "failed")}
    out = []
    for t in targets:
        if t.get("wave") not in waves or not t.get(field):
            continue
        if confidence == "high" and t.get("graduation_confidence") != "high":
            continue
        if t["row_id"] in done_any or t["row_id"] in done_here:
            continue
        if portal_keys and person_key(t["name"], t["school"]) in portal_keys:
            continue  # already got the portal (customer) message on X
        st = statuses.get(t["row_id"], {})
        if st.get(f"{field}_status") in ("unavailable", "wrong_account"):
            continue
        if f"suspect_{field}_handle" in st.get("flags", "") and "handle_corrected" not in st.get("flags", ""):
            continue
        out.append(t)
    return out


def sent_today_by_school(tracker: list[dict], today: date | None = None) -> Tally:
    """DMs sent today (your local date), per school, on any platform."""
    today = today or date.today()
    tally = Tally()
    for r in tracker:
        if r.get("status") != "sent" or not r.get("sent_at"):
            continue
        try:
            day = datetime.fromisoformat(r["sent_at"]).astimezone().date()
        except ValueError:
            continue
        if day == today:
            tally[r.get("school", "")] += 1
    return tally


def save_tracker(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=TRACK_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output/full")
    ap.add_argument("--platform", choices=["instagram", "x"], default="instagram",
                    help="instagram or x (X: 250 graduates a day, counted apart from the 250 portal athletes)")
    ap.add_argument("--cap", type=int, default=None,
                    help="DMs sent per day (default: 15 on Instagram; on X a ramp-up from 25 to 250 graduates)")
    ap.add_argument("--per-school", type=int, default=2, help="DMs sent per school per day (all platforms)")
    ap.add_argument("--waves", default="1,2,3",
                    help="1 = D-II/D-III/NAIA, 2 = FCS, 3 = FBS (all by default; 'hold' is never included unless named)")
    ap.add_argument("--confidence", choices=["high", "all"], default="all",
                    help="high = only 5th/6th-year, graduate and redshirt seniors (the list already puts them first)")
    ap.add_argument("--opener", action="store_true",
                    help="send the short opener (outreach/grad_opener.txt); send the full pitch with "
                         "outreach/pitch.py to those who reply")
    ap.add_argument("--account", choices=["business", "personal"], default="business",
                    help="which of your accounts you're sending from: picks the message and keeps separate daily counts")
    ap.add_argument("--message", default=None,
                    help="message file (default: message.txt on Instagram; message_no_handles.txt on X or with "
                         "--account personal)")
    ap.add_argument("--gap", default=None, help="seconds to wait between profiles, e.g. 30-60 (default on X: 15)")
    ap.add_argument("--mark-failed", type=int, default=0, metavar="N",
                    help="you pressed Enter on N messages today that didn't send: mark the last N as failed and stop")
    ap.add_argument("--phone", action="store_true",
                    help="send from your phone: shows a QR code for the profile instead of opening the browser")
    ap.add_argument("--portal-tracker", default="output/portal/portal_tracker.csv")
    args = ap.parse_args()
    if args.cap is None and args.platform == "x":
        args.cap, day = x_ramp_cap(DEFAULT_CAPS["x"], account=args.account)
        print(f"X ramp-up day {day}: up to {args.cap} graduates today (250 a day from day {len(X_RAMP)}).")
    elif args.cap is None:
        args.cap = DEFAULT_CAPS[args.platform]
    out = Path(args.out)
    tpath = out / "outreach_targets.csv"
    if not tpath.exists():
        sys.exit(f"{tpath} not found. Run `python outreach/build_targets.py --out {out}` first.")
    with open(tpath, newline="", encoding="utf-8") as fh:
        targets = list(csv.DictReader(fh))
    track_path = out / "dm_tracker.csv"
    tracker = []
    if track_path.exists():
        with open(track_path, newline="", encoding="utf-8") as fh:
            tracker = list(csv.DictReader(fh))
    # On X, X refused the version that lists your personal @handles, so X (and the personal account) gets
    # message_no_handles.txt; Instagram keeps message.txt.
    no_handles = args.account == "personal" or args.platform == "x"
    args.message = args.message or str(HERE / ("grad_opener.txt" if args.opener else
                                                "message_no_handles.txt" if no_handles else "message.txt"))
    template = Path(args.message).read_text(encoding="utf-8").strip()
    # Graduates on X have their own count, separate from the portal athletes' X count (portal_assist.py).
    counter = Counter(COUNTER_PATH,
                      counter_key("x_graduates" if args.platform == "x" else args.platform, args.account), args.cap)
    if args.mark_failed:
        n = mark_failed(tracker, args.mark_failed, lambda r: r.get("platform") == args.platform)
        counter.bump(-n)
        save_tracker(track_path, tracker)
        print(f"Marked {n} of today's {args.platform} sends as failed; they'll come up again. "
              f"Today: {counter.used}/{counter.cap} sent.")
        return
    if counter.used >= counter.cap:
        print(f"Already sent {counter.used}/{counter.cap} {args.platform} DMs today. Run again tomorrow.")
        return
    portal_keys = set()
    if Path(args.portal_tracker).exists():
        with open(args.portal_tracker, newline="", encoding="utf-8") as fh:
            portal_keys = {person_key(r["name"], r["school"]) for r in csv.DictReader(fh) if r["status"] == "sent"}
    queue = pick_targets(targets, tracker, load_statuses(out), args.platform, set(args.waves.split(",")),
                         args.confidence, portal_keys)
    print(f"{len(queue)} athletes to message on {args.platform} (waves {args.waves}, "
          f"{'high confidence only' if args.confidence == 'high' else 'high confidence first'}); "
          f"{counter.used}/{counter.cap} sent today.")
    field = "instagram" if args.platform == "instagram" else "x"
    per_school = sent_today_by_school(tracker)
    deferred = fails = 0
    gap = parse_gap(args.gap or ("15" if args.platform == "x" else "0"))
    for t in queue:
        if counter.used >= counter.cap:
            print(f"\nDaily limit reached ({counter.cap}). Run again tomorrow.")
            break
        if per_school[t["school"]] >= args.per_school:
            deferred += 1
            continue
        msg = render(template, t, args.platform)
        url = profile_url(args.platform, t[field])
        print("\n" + "=" * 70)
        print(f"{t['name']}  |  {t['school']} ({t['division']})  |  {t.get('position', '')}  |  "
              f"{t.get('class_year', '')} ({t.get('graduation_confidence', '')} confidence)  |  @{t[field]}")
        print("-" * 70 + "\n" + msg + "\n" + "-" * 70)
        show_target(url, msg, args.phone)
        status = ask()
        if status == "quit":
            break
        tracker.append({"row_id": t["row_id"], "name": t["name"], "school": t["school"], "platform": args.platform,
                        "handle": t[field], "status": status,
                        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds") if status == "sent" else "",
                        "note": "; ".join(n for n in ("personal account" if args.account == "personal" else "",
                                                      "opener" if args.opener else "") if n)})
        if status == "sent":
            counter.bump()
            per_school[t["school"]] += 1
        save_tracker(track_path, tracker)
        fails = fails + 1 if status == "failed" else 0
        if fails >= STOP_AFTER_FAILS and args.platform == "x":
            print(fails_message())
            break
        if status == "sent" and gap[1] > 0 and not pause(gap):
            break
    save_tracker(track_path, tracker)
    if deferred:
        print(f"\n{deferred} athletes passed over today because their school already had "
              f"{args.per_school} DMs today; they come up again tomorrow.")
    sent_total = sum(1 for r in tracker if r["status"] == "sent")
    print(f"\nToday on {args.platform}{' (graduates)' if args.platform == 'x' else ''}: {counter.used}/{counter.cap} sent | all-time DMs sent: {sent_total} | "
          f"tracker: {track_path}")


if __name__ == "__main__":
    main()
