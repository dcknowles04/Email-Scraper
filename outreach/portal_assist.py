#!/usr/bin/env python3
"""Hand-sent X DMs to transfer-portal athletes (our customers): newest portal entries first.

    python outreach/portal_assist.py --file ~/Downloads/portal_list.xlsx   # add today's file, then start
    python outreach/portal_assist.py                                         # carry on with what's loaded

Each day's Excel file from your portal scraper is added to <out>/portal_athletes.csv (one row per
athlete, kept across days; an athlete seen again is updated, not duplicated). Columns are recognised
by their headers (name, school, position, X handle or profile link, portal post link, date entered /
posted, status, post text); the X handle is taken from the post link when there's no handle column.
The script prints which column it used for what, so check that the first time.

When the file is a feed of X posts (it has the post text), only athletes announcing their OWN portal
entry are kept: reporters, portal-news and fan accounts, reposts and other sports are left out (the
handle on those posts isn't the athlete's), and listed with the reason in <out>/portal_left_out.csv.
The athlete's post is shown before each message so you can check it.

Then, for each athlete (newest date entered first; committed / withdrawn athletes left out), it:
  1. shows who they are and their portal post link,
  2. copies their message (outreach/portal_message.txt, filled in) to your clipboard,
  3. opens their X profile in your normal browser.
You click Message, paste, send, and answer in Terminal:

  Enter = sent      f = failed to send (X refused it)      c = can't message (DMs closed / no button)
  w = wrong person  s = skip for now  q = save and quit

Nothing here controls the browser or logs in. It stops at a ramp-up from 25 sent on the first day to 250 a day from the seventh (X portal counter in
~/.coachreport_dm_counter.json; graduates on X are counted apart), never messages anyone twice, skips anyone who already got the
graduate message on Instagram, and records everything in <out>/portal_tracker.csv.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from contactfinder.names import X_RE, X_RESERVED, clean_text, split_name  # noqa: E402
from outreach.dm_assist import (COUNTER_PATH, STOP_AFTER_FAILS, X_RAMP, Counter, ask, fails_message,  # noqa: E402
                                LINK_TEXT, counter_key, mark_failed, parse_gap, pause, person_key, show_target,
                                x_ramp_cap)

HERE = Path(__file__).resolve().parent
MASTER_FIELDS = ["key", "name", "school", "position", "x_handle", "post_url", "entered", "status",
                 "first_seen", "last_seen", "source_file", "file_row", "post_text"]
LEFT_OUT_FIELDS = ["reason", "name", "handle", "posted", "post_url", "post_text", "source_file", "file_row"]
TRACK_FIELDS = ["key", "name", "school", "handle", "status", "sent_at", "note"]
DONE = {"sent", "wrong_person"}
SKIP_STATUS = re.compile(r"commit|withdr|signed|enrolled|returning|pulled", re.I)

# Header names (lower case, letters and digits only), best first.
NAME_COLS = ["name", "fullname", "playername", "athletename", "player", "athlete"]
FIRST_COLS, LAST_COLS = ["firstname", "first"], ["lastname", "last"]
SCHOOL_COLS = ["previousschool", "formerschool", "fromschool", "oldschool", "lastschool", "transferringfrom",
               "from", "school", "college", "currentschool", "team", "previousteam"]
POSITION_COLS = ["position", "pos", "positions", "primaryposition"]
STATUS_COLS = ["status", "portalstatus", "commitstatus", "commitmentstatus"]
HANDLE_HINTS = ["xhandle", "twitterhandle", "handle", "x", "twitter", "xurl", "twitterurl", "xprofile",
                "twitterprofile", "xusername", "twitterusername", "username", "profile"]
POST_HINTS = ["post", "postlink", "posturl", "tweet", "tweetlink", "tweeturl", "link", "url", "xpost"]
TEXT_HINTS = ["post", "text", "tweet", "content", "posttext", "tweettext", "body", "message"]

# --- Is this post an athlete announcing their own portal entry? (a feed of posts also holds reporters,
# portal-news accounts, fans and other sports; only the athlete's own post means the handle is theirs)
QUOTED = re.compile(r"[“\"][^”\"]*[”\"]")
FIRST_PERSON = r"(?:\bI\b|\bI[’']m\b|\bI[’']ll\b|\bI[’']ve\b|\bI[’']d\b|\bmy\b|\bme\b)"
NOT_ME = (r"\b(?:they|he|she|his|her|athletes?|players?|guys|kids|who|those|someone|anyone|people|every|we|our|"
          r"team|favou?rite|fans?|if)\b")
OWN_ENTRY = re.compile(FIRST_PERSON + r"(?:(?!" + NOT_ME + r")[^.!?\n]){0,60}?"
                       r"\b(?:enter\w*)\b|\bI(?:[’']m| am) (?:officially )?in the (?:ncaa )?(?:transfer )?portal\b"
                       r"|\benter\w*\s+my name\b|\bmy name in(?:to)? the (?:ncaa )?(?:transfer )?portal\b", re.I)
# No subject, at the start of a sentence ("Officially entering the transfer portal ..."): only counts
# with the details athletes put in their own post (eligibility, measurables, film, stats).
BARE_ENTRY = re.compile(r"(?:^|[.!?\n]|[^\w\s,'’])\s*(?:officially\s+|will\s+be\s+|plan(?:ning)?\s+(?:on|to)\s+)?"
                        r"enter(?:ing|ed)\s+(?:the\s+)?(?:ncaa\s+)?(?:d[1-3i]+\s+)?transfer\s+portal", re.I)
OWN_DETAILS = re.compile(r"eligib|\bjan(?:uary|\.)?\b|\bgpa\b|hudl|film|\d\s?['’]\s?\d|\blbs?\b|tackles|tckles|"
                         r"\btfls?\b|yards|thankful|grateful|graduate transfer", re.I)
PORTAL_WORD = re.compile(r"portal|transfer", re.I)
IF_CLAUSE = re.compile(r"\bif\b[^.!?]{0,60}\benter", re.I)
# An announcement reads like one: eligibility, thanks, January, measurables, film, coaches...
ANNOUNCEMENT = re.compile(r"eligib|\bjan(?:uary|\.)?\b|thank|grateful|blessed|hudl|film|\bgpa\b|ncaa|recruit|"
                          r"football|coach|teammate|opportunit|graduate|grad transfer|agtg|\bgod\b|\d\s?['’]\s?\d|"
                          r"\blbs?\b|\byears?\b|\btfls?\b|tackles|tckles|\bstats\b", re.I)
REPORTED = re.compile(r"\b(?:his agents?|her agents?|tells? @|per (?:a )?sources?|per his|per her|sources? say|"
                      r"plans to enter|intends to enter|is entering|has entered|BREAKING|NEW:|REPORT:)", re.I)
MEDIA_NAME = re.compile(r"portal|sports|news|nation|247|on3|rivals|espn|report|recruit|cfb|edits|graphics|insider|"
                        r"network|podcast|daily|\bhq\b|\bnil\b", re.I)
OTHER_SPORT = re.compile(r"volleyball|basketball|baseball|softball|soccer|tennis|lacrosse|wrestling|hockey|swim|"
                         r"golf|\bRHP\b|\bLHP\b|pitcher|catcher|\bvelo\b|\binfield|\b[123]B\b|\bUTL\b|\bAVG\b|\bOBP\b|\bMPH\b|\bPPG\b|\bRPG\b|\bAPG\b|libero|\bdigs\b", re.I)
FOOTBALL_WORDS = re.compile(r"football|ftbl|tackles?|sacks?|touchdowns?|yards|linebacker|lineman|quarterback|"
                            r"receiver|cornerback|safety|kicker|punter|snapper|pancakes", re.I)
FOOTBALL_POS = re.compile(r"\b(?:TDs?|INTs?|QB|WR|RB|TE|I?OL|DL|LB|DB|CB|OT|OG|EDGE|ATH|FB)\b")  # capitals: 'lb' is a weight


def left_out_reason(text: str, name: str, posts_by_handle: int) -> str:
    """'' when the post is an athlete announcing their own portal entry, else why it was left out."""
    if text.startswith("RT @"):
        return "repost"
    if posts_by_handle > 3:
        return "account posts about many players (news / fan account)"
    body = QUOTED.sub(" ", text)
    if MEDIA_NAME.search(name) or REPORTED.search(body):
        return "news or report about a player, not the player's own post"
    own = (OWN_ENTRY.search(body) and ANNOUNCEMENT.search(body)) or \
        (BARE_ENTRY.search(body) and OWN_DETAILS.search(body))
    if IF_CLAUSE.search(body) or not (PORTAL_WORD.search(body) and own):
        return "not an athlete announcing their own portal entry"
    if OTHER_SPORT.search(text) and not (FOOTBALL_WORDS.search(text) or FOOTBALL_POS.search(text)):
        return "other sport"
    return ""
X_HOST = re.compile(r"(?:^|//|\.)(?:x|twitter)\.com/", re.I)
STATUS_URL = re.compile(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/\d+", re.I)


def hnorm(h) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h).lower())


def s(v) -> str:
    v = clean_text(v)
    return "" if v.lower() in {"nan", "none", "nat"} else v


def x_handle(value: str) -> str:
    """'@name', 'name', 'x.com/name', 'twitter.com/name/status/1' -> 'name' (or '' if not a handle)."""
    v = s(value)
    if not v:
        return ""
    m = STATUS_URL.search(v)
    if m:
        h = m.group(1)
    elif X_HOST.search(v):
        h = X_HOST.split(v, 1)[1].split("/")[0].split("?")[0]
    elif "/" in v or "." in v.strip("@"):
        return ""
    else:
        h = v.strip().lstrip("@")
    return h if X_RE.match(h) and h.lower() not in X_RESERVED else ""


def _pick(headers: dict, wanted: list[str]):
    for w in wanted:
        if w in headers:
            return headers[w]
    return None


def detect_columns(df) -> dict:
    headers = {}
    for c in df.columns:
        headers.setdefault(hnorm(c), c)
    cols = {"name": _pick(headers, NAME_COLS), "first": None, "last": None,
            "school": _pick(headers, SCHOOL_COLS), "position": _pick(headers, POSITION_COLS),
            "status": _pick(headers, STATUS_COLS), "handle": None, "post": None, "entered": None, "text": None}
    if not cols["name"]:
        cols["first"], cols["last"] = _pick(headers, FIRST_COLS), _pick(headers, LAST_COLS)
    # Date entered: a header mentioning entered / portal date, else any date-like header.
    dates = [c for c in df.columns if re.search(r"enter|portal.?date|date|posted|created|time", str(c), re.I)]
    dates.sort(key=lambda c: (not re.search(r"enter", str(c), re.I), not re.search(r"portal", str(c), re.I)))
    cols["entered"] = dates[0] if dates else None
    # Handle and post columns: decided by what the cells hold, headers break ties.
    best_post, best_handle = (0, None), (0, None)
    for c in df.columns:
        vals = [s(v) for v in df[c].tolist() if s(v)]
        if not vals:
            continue
        post_share = sum(bool(STATUS_URL.search(v)) for v in vals) / len(vals)
        handle_share = sum(bool(x_handle(v)) and not STATUS_URL.search(v) for v in vals) / len(vals)
        h = hnorm(c)
        if post_share >= 0.5 or (h in POST_HINTS and post_share > 0):
            score = post_share + (0.5 if h in POST_HINTS else 0)
            if score > best_post[0]:
                best_post = (score, c)
        elif h in HANDLE_HINTS and handle_share >= 0.5:
            if handle_share > best_handle[0]:
                best_handle = (handle_share, c)
    cols["post"], cols["handle"] = best_post[1], best_handle[1]
    # Post text (a feed of X posts): long free text, not the link column.
    for c in df.columns:
        if hnorm(c) in TEXT_HINTS and c != cols["post"]:
            vals = [s(v) for v in df[c].tolist() if s(v)]
            if vals and sum(len(v) for v in vals) / len(vals) > 40:
                cols["text"] = c
                break
    return cols


def read_portal_file(path: Path) -> tuple[list[dict], dict, list[dict]]:
    import pandas as pd
    df = pd.read_excel(path, sheet_name=0, dtype=str) if path.suffix.lower() in (".xlsx", ".xls", ".xlsm") \
        else pd.read_csv(path, dtype=str)
    cols = detect_columns(df)
    if not (cols["name"] or (cols["first"] and cols["last"])):
        raise SystemExit(f"Couldn't find a name column in {path.name}. Columns are: {list(df.columns)}")
    if not (cols["handle"] or cols["post"]):
        raise SystemExit(f"Couldn't find an X handle or X post link column in {path.name}. "
                         f"Columns are: {list(df.columns)}")
    entered = pd.to_datetime(df[cols["entered"]], errors="coerce") if cols["entered"] else None
    handle_counts = {}
    if cols["handle"]:
        for v in df[cols["handle"]].tolist():
            h = x_handle(v).lower()
            handle_counts[h] = handle_counts.get(h, 0) + 1
    rows, left_out = [], []
    for i in df.index:
        name = s(df.at[i, cols["name"]]) if cols["name"] else \
            f"{s(df.at[i, cols['first']])} {s(df.at[i, cols['last']])}".strip()
        post = s(df.at[i, cols["post"]]) if cols["post"] else ""
        handle = x_handle(df.at[i, cols["handle"]]) if cols["handle"] else ""
        handle = handle or x_handle(post)
        if not name:
            continue
        school = s(df.at[i, cols["school"]]) if cols["school"] else ""
        when = entered[i] if entered is not None else None
        when = "" if when is None or pd.isna(when) else \
            when.strftime("%Y-%m-%d %H:%M") if (when.hour or when.minute) else when.date().isoformat()
        text = s(df.at[i, cols["text"]]) if cols["text"] else ""
        if cols["text"]:
            why = left_out_reason(text, name, handle_counts.get(handle.lower(), 1))
            if why:
                left_out.append({"reason": why, "name": name, "handle": handle, "posted": when, "post_url": post,
                                 "post_text": text, "source_file": path.name, "file_row": str(i + 2)})
                continue
        rows.append({"name": name, "school": school,
                     "position": s(df.at[i, cols["position"]]) if cols["position"] else "",
                     "x_handle": handle, "post_url": post if STATUS_URL.search(post) else "",
                     "entered": when, "post_text": text,
                     "status": s(df.at[i, cols["status"]]) if cols["status"] else "",
                     "source_file": path.name, "file_row": str(i + 2),
                     "key": handle.lower() if handle else person_key(name, school)})
    return rows, cols, left_out


def merge(master: list[dict], new: list[dict], today: str) -> tuple[list[dict], int]:
    by_key = {m["key"]: m for m in master}
    added = 0
    for r in new:
        old = by_key.get(r["key"])
        if old:
            for k in ("name", "school", "position", "x_handle", "post_url", "entered", "status", "post_text"):
                if r.get(k):
                    old[k] = r[k]
            old["last_seen"] = today
        else:
            by_key[r["key"]] = dict(r, first_seen=today, last_seen=today)
            master.append(by_key[r["key"]])
            added += 1
    return master, added


def newest_first(rows: list[dict]) -> list[dict]:
    """Date entered (newest first); athletes without one by the day their file arrived; then file order."""
    def k(r):
        d = r.get("entered") or r.get("first_seen") or ""
        return (d, r.get("first_seen", ""), -int(r.get("file_row") or 0))
    return sorted(rows, key=k, reverse=True)


def pick(master: list[dict], tracker: list[dict], graduate_keys: set) -> list[dict]:
    done = {t["key"] for t in tracker if t["status"] in DONE or t["status"] == "cant_message"}  # 'failed' comes back
    out = []
    for r in newest_first(master):
        if not r.get("x_handle") or r["key"] in done:
            continue
        if SKIP_STATUS.search(r.get("status", "")):
            continue
        if person_key(r["name"], r["school"]) in graduate_keys:
            continue
        out.append(r)
    return out


def greeting_name(name: str) -> str:
    """First name for 'Hey {first}!' from an X display name ('tyus jackson 🏈' -> 'Tyus'); '' if unclear."""
    cleaned = re.sub(r"[^\w'’.\- ]|[\d_]", " ", name or "")
    first = split_name(cleaned)["first"].strip(".-'’")
    if not re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’.\-]+", first):
        return ""
    if first.islower() or (first.isupper() and len(first) > 3):
        first = first.capitalize()
    return first


def render(template: str, r: dict) -> str:
    first = greeting_name(r["name"])

    class Blank(dict):
        def __missing__(self, key):
            return ""
    msg = template.format_map(Blank(first=first, school=r.get("school", ""), position=r.get("position", ""),
                                    link=LINK_TEXT["x"]))
    return re.sub(r"\bHey\s+!", "Hey!", msg)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def graduate_keys(path: Path) -> set:
    """Athletes who already got the graduate message on Instagram (outreach/dm_assist.py)."""
    return {person_key(t["name"], t["school"]) for t in read_csv(path) if t.get("status") == "sent"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", help="today's Excel (or CSV) file from the portal scraper")
    ap.add_argument("--out", default="output/portal")
    ap.add_argument("--cap", type=int, default=None, help="portal X DMs per day (default: ramp-up from 25 to 250; graduates on X are counted apart)")
    ap.add_argument("--graduate-tracker", default="output/full/dm_tracker.csv")
    ap.add_argument("--opener", action="store_true",
                    help="send the short opener (outreach/portal_opener.txt); send the full pitch with "
                         "outreach/pitch.py to those who reply")
    ap.add_argument("--account", choices=["business", "personal"], default="business",
                    help="which of your X accounts you're sending from: picks the message and keeps separate daily counts")
    ap.add_argument("--message", default=None,
                    help="message file (default: portal_message.txt, or portal_message_no_handles.txt with --account personal)")
    ap.add_argument("--gap", default="15", help="seconds to wait between profiles, e.g. 15 or 20-40 (0 = no wait)")
    ap.add_argument("--mark-failed", type=int, default=0, metavar="N",
                    help="you pressed Enter on N messages today that didn't send: mark the last N as failed and stop")
    ap.add_argument("--phone", action="store_true",
                    help="send from your phone: shows a QR code for the profile instead of opening the browser")
    ap.add_argument("--open", choices=["profile", "post"], default="profile",
                    help="what to open in the browser (the post shows their announcement; DM from the profile)")
    ap.add_argument("--load-only", action="store_true", help="add the file to the list and stop")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    master_path, track_path = out / "portal_athletes.csv", out / "portal_tracker.csv"
    master = read_csv(master_path)
    today = date.today().isoformat()

    if args.file:
        path = Path(args.file).expanduser()
        if not path.exists():
            sys.exit(f"{path} not found.")
        new, cols, left_out = read_portal_file(path)
        seen, unique = set(), []
        for r in new:  # one row per athlete (some post more than once)
            if r["key"] not in seen:
                seen.add(r["key"])
                unique.append(r)
        new = unique
        print(f"Read {path.name}. Columns used:")
        for k, v in cols.items():
            if v is not None:
                print(f"  {k:>8} <- {v}")
        if not cols["entered"]:
            print("  (no date-entered column: athletes are ordered by the day their file was added, "
                  "then by their order in the file)")
        if cols["text"]:
            reasons = {}
            for r in left_out:
                reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
            print(f"{len(new)} athletes announcing their own portal entry. Left out {len(left_out)} posts:")
            for why, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
                print(f"  {n:>5}  {why}")
            write_csv(out / "portal_left_out.csv", LEFT_OUT_FIELDS, left_out)
            print(f"  (listed in {out / 'portal_left_out.csv'})")
        no_handle = sum(1 for r in new if not r["x_handle"])
        master, added = merge(master, new, today)
        write_csv(master_path, MASTER_FIELDS, master)
        print(f"{added} new athletes added, {len(new) - added} already on the list (updated). "
              f"{no_handle} have no X handle and can't be messaged.")
        if args.load_only:
            return
    if not master:
        sys.exit("No portal athletes loaded yet. Run with --file <today's Excel file>.")

    tracker = read_csv(track_path)
    args.message = args.message or str(HERE / ("portal_opener.txt" if args.opener else
                                                "portal_message_no_handles.txt" if args.account == "personal"
                                                else "portal_message.txt"))
    template = Path(args.message).read_text(encoding="utf-8").strip()
    if args.cap is None:
        args.cap, day = x_ramp_cap(250, account=args.account)
        print(f"X ramp-up day {day}: up to {args.cap} portal athletes today (250 a day from day {len(X_RAMP)}).")
    counter = Counter(COUNTER_PATH, counter_key("x", args.account), args.cap)
    if args.mark_failed:
        n = mark_failed(tracker, args.mark_failed)
        counter.bump(-n)
        write_csv(track_path, TRACK_FIELDS, tracker)
        print(f"Marked {n} of today's portal sends as failed; they'll come up again. Today: {counter.used}/{counter.cap} sent.")
        return
    if counter.used >= counter.cap:
        print(f"Already sent {counter.used}/{counter.cap} portal X DMs today. Run again tomorrow.")
        return
    queue = pick(master, tracker, graduate_keys(Path(args.graduate_tracker)))
    print(f"{len(queue)} portal athletes to message on X, newest first; {counter.used}/{counter.cap} sent today.")
    fails, gap = 0, parse_gap(args.gap)
    for r in queue:
        if counter.used >= counter.cap:
            print(f"\nDaily limit reached ({counter.cap}). Run again tomorrow.")
            break
        msg = render(template, r)
        profile = f"https://x.com/{r['x_handle']}"
        print("\n" + "=" * 70)
        print("  |  ".join(x for x in (r["name"], f"from {r['school']}" if r.get("school") else "",
                                         r.get("position", ""), f"posted {r['entered']}" if r.get("entered") else "",
                                         f"@{r['x_handle']}") if x))
        if r.get("post_text"):
            text = re.sub(r"\s+", " ", r["post_text"]).strip()
            print(f"their post: {text[:280]}{'…' if len(text) > 280 else ''}")
        if r.get("post_url"):
            print(f"post link: {r['post_url']}")
        print("-" * 70 + "\n" + msg + "\n" + "-" * 70)
        show_target(r["post_url"] if args.open == "post" and r.get("post_url") else profile, msg, args.phone, "X")
        status = ask()
        if status == "quit":
            break
        tracker.append({"key": r["key"], "name": r["name"], "school": r["school"], "handle": r["x_handle"],
                        "status": status,
                        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds") if status == "sent" else "",
                        "note": "; ".join(n for n in ("personal account" if args.account == "personal" else "",
                                                      "opener" if args.opener else "") if n)})
        if status == "sent":
            counter.bump()
        write_csv(track_path, TRACK_FIELDS, tracker)
        fails = fails + 1 if status == "failed" else 0
        if fails >= STOP_AFTER_FAILS:
            print(fails_message())
            break
        if status == "sent" and gap[1] > 0 and not pause(gap):
            break
    write_csv(track_path, TRACK_FIELDS, tracker)
    print(f"\nToday on X (portal): {counter.used}/{counter.cap} sent | all-time portal DMs sent: "
          f"{sum(1 for t in tracker if t['status'] == 'sent')} | tracker: {track_path}")


if __name__ == "__main__":
    main()
