"""Stage 4: public Instagram / X profile pages, read the way a logged-out visitor sees them.

Rules (from the brief):
* Only normally rendered public pages: no private/internal APIs, no tokens, no personal login session.
* Slow, randomized pace and a daily cap per platform (default 300), tracked in a counter file.
* Stop immediately on a login wall, challenge/CAPTCHA, "suspicious activity" page, or a run of errors.
  Nothing here ever tries to solve or get around a check.
* Athletes with no known handle are not searched for; they are marked no_handle.
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from datetime import date
from pathlib import Path

from . import extract as X
from .names import handle_name_score, name_tokens, norm_key
from .stages import add_flag, add_note, checked, now_iso

STOP_TEXT = re.compile(
    r"(suspicious (login|activity)|unusual activity|verify (it'?s|that it'?s) you|confirm (it'?s|you'?re) you|"
    r"captcha|are you a robot|help us confirm|challenge|try again later|rate limit|temporarily (locked|blocked)|"
    r"something went wrong\. try reloading)", re.I)


class StopStage(RuntimeError):
    pass


class DailyCounter:
    def __init__(self, path: Path, cap: int):
        self.path, self.cap = path, cap
        self.today = date.today().isoformat()
        self.data = json.loads(path.read_text()) if path.exists() else {}

    @property
    def used(self) -> int:
        return int(self.data.get(self.today, 0))

    def remaining(self) -> int:
        return max(0, self.cap - self.used)

    def bump(self) -> None:
        self.data[self.today] = self.used + 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1))


def parse_count(s: str) -> int:
    s = s.replace(",", "").strip().lower()
    m = re.match(r"([\d.]+)\s*([km]?)", s)
    if not m:
        return -1
    n = float(m.group(1))
    return int(n * {"k": 1_000, "m": 1_000_000}.get(m.group(2), 1))


def judge_account(r: dict, handle: str, display_name: str, followers: int) -> str:
    """'wrong_account' when nothing ties the profile to the athlete; otherwise 'active'."""
    name_hit = display_name and any(
        norm_key(t) in norm_key(display_name) for t in name_tokens(r["name"]) if len(t) >= 3)
    handle_hit = handle_name_score(handle, r["name"]) > 0
    if not name_hit and not handle_hit and display_name:
        return "wrong_account"
    if 0 <= followers < 15 and not name_hit:
        return "wrong_account"
    return "active"


def read_instagram(page, handle: str) -> dict:
    page.goto(f"https://www.instagram.com/{handle}/", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(random.randint(2500, 5000))
    url = page.url
    html = page.content()
    text = page.inner_text("body")[:20000] if page.query_selector("body") else ""
    if "/accounts/login" in url or "/challenge" in url:
        raise StopStage(f"Instagram login wall at {url}")
    if STOP_TEXT.search(text[:3000]):
        raise StopStage(f"Instagram check page: {STOP_TEXT.search(text[:3000]).group(0)}")
    if re.search(r"(sorry, this page isn.t available|page not found|profile isn.t available)", text, re.I):
        return {"status": "unavailable"}
    desc = X.meta_description(html)
    m = re.search(r"([\d.,]+[KkMm]?)\s+Followers.*?-\s+See Instagram photos and videos from (.*?) \(@", desc)
    followers = parse_count(m.group(1)) if m else -1
    display = m.group(2).strip() if m else ""
    if not m and not desc:
        # Rendered page without profile data: treat as a login wall rather than guess.
        raise StopStage("Instagram returned a page without public profile data (likely login-only)")
    bio, link = "", ""
    header = page.query_selector("header section") or page.query_selector("header")
    if header:
        bio = header.inner_text()[:2000]
        for a in header.query_selector_all("a[href]"):
            href = a.get_attribute("href") or ""
            m = re.search(r"l\.instagram\.com/\?u=([^&]+)", href)
            if m:
                from urllib.parse import unquote
                link = unquote(m.group(1))
                break
    return {"status": "ok", "display": display, "followers": followers, "bio": bio, "link": link}


def read_x(page, handle: str) -> dict:
    page.goto(f"https://x.com/{handle}", wait_until="domcontentloaded", timeout=30000)
    try:
        page.wait_for_selector("[data-testid='UserName'], [data-testid='emptyState'], [data-testid='error-detail']",
                               timeout=15000)
    except Exception:
        pass
    url = page.url
    text = page.inner_text("body")[:20000] if page.query_selector("body") else ""
    if "/i/flow/login" in url or "/login" in url or "/account/access" in url:
        raise StopStage(f"X login wall at {url}")
    if STOP_TEXT.search(text[:3000]):
        raise StopStage(f"X check page: {STOP_TEXT.search(text[:3000]).group(0)}")
    if re.search(r"(this account doesn.t exist|account suspended|these posts are protected)", text, re.I):
        return {"status": "unavailable"}
    name_el = page.query_selector("[data-testid='UserName']")
    if not name_el:
        raise StopStage("X showed no public profile data (likely requires login)")
    display = name_el.inner_text().split("\n")[0]
    bio_el = page.query_selector("[data-testid='UserDescription']")
    bio = bio_el.inner_text() if bio_el else ""
    fol = -1
    m = re.search(r"([\d.,]+[KkMm]?)\s+Followers", text)
    if m:
        fol = parse_count(m.group(1))
    url_el = page.query_selector("[data-testid='UserUrl']")
    link = url_el.inner_text().strip() if url_el else ""  # display text, e.g. 'linktr.ee/name' (href is t.co)
    if link and not link.startswith("http"):
        link = "https://" + link.rstrip("…")
    return {"status": "ok", "display": display, "followers": fol, "bio": bio, "link": link}


def follow_profile_link(r: dict, link: str, source: str) -> None:
    """Queue the profile's website / link-in-bio for stage 2 (and an Opendorse link for stage 3)."""
    if not link:
        return
    kind, value = X.classify_link(link)
    if kind == "linkinbio" and value not in r["linkinbio"]:
        r["linkinbio"].append(value)
    elif kind in ("opendorse", "opendorse_short"):
        if not any(o["url"] == value for o in r["opendorse_links"]):
            r["opendorse_links"].append({"url": value, "source": source})
            if r.get("opendorse_confidence") != "verified":
                r["stages"].pop("s3", None)
        return
    elif kind == "other" and not X.is_not_personal(value) and value not in r["personal_sites"]:
        r["personal_sites"].append(value)
    else:
        return
    add_note(r, f"profile link {value} (from {source})")
    r["stages"].pop("s2", None)  # follow it in stage 2


def run_social(state, rows: list[dict], platform: str, counter: DailyCounter, delay_range, log, headless=True,
               max_errors: int = 5, robots_check=None) -> dict:
    from playwright.sync_api import sync_playwright

    field = "instagram" if platform == "instagram" else "x"
    status_field = f"{field}_status"
    queue = [r for r in rows if not r.get("duplicate_of") and r.get(status_field) == "not_checked"]
    for r in queue:
        if not r.get(field):
            r[status_field] = "no_handle"
    state.put_many([r for r in queue if r[status_field] == "no_handle"])
    queue = [r for r in queue if r.get(field) and r[status_field] == "not_checked"]
    stats = {"checked": 0, "emails": 0, "stopped": "", "remaining": len(queue)}
    if not queue or counter.remaining() == 0:
        return stats
    if robots_check is not None:
        probe = f"https://www.instagram.com/{queue[0][field]}/" if field == "instagram" else f"https://x.com/{queue[0][field]}"
        if not robots_check(probe):
            stats["stopped"] = f"{platform} robots.txt disallows automated access to profile pages"
            log.write("", f"s4-{field}", probe, 0, False, "STOP: disallowed by robots.txt")
            return stats
    errors = 0
    with sync_playwright() as p:
        launch = {"headless": headless}
        if os.environ.get("CHROMIUM_PATH"):
            launch["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = p.chromium.launch(**launch)
        # Fresh, cookie-less context every run: never a personal login session.
        ctx = browser.new_context(locale="en-US", viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        for r in queue:
            if counter.remaining() == 0:
                break
            handle = r[field]
            url = f"https://www.instagram.com/{handle}/" if field == "instagram" else f"https://x.com/{handle}"
            try:
                info = read_instagram(page, handle) if field == "instagram" else read_x(page, handle)
                errors = 0
            except StopStage as e:
                log.write(r["row_id"], f"s4-{field}", url, 0, False, f"STOP: {e}")
                stats["stopped"] = str(e)
                break
            except Exception as e:  # network / timeout
                errors += 1
                log.write(r["row_id"], f"s4-{field}", url, 0, False, f"error: {e.__class__.__name__}")
                if errors >= max_errors:
                    stats["stopped"] = f"{errors} consecutive errors"
                    break
                continue
            finally:
                counter.bump()
            checked(r, url)
            if info["status"] == "unavailable":
                r[status_field] = "unavailable"
            else:
                r[status_field] = judge_account(r, handle, info.get("display", ""), info.get("followers", -1))
                if r[status_field] == "wrong_account":
                    add_note(r, f"{field} @{handle} looks like a different person "
                                f"('{info.get('display', '')}', {info.get('followers')} followers)")
                else:
                    bio = info.get("bio", "")
                    for e in X.emails_in("", bio):
                        if not any(x["email"] == e for x in r["emails"]):
                            r["emails"].append({"email": e, "source": url, "via": f"{field} bio"})
                            stats["emails"] += 1
                    for h in X.rep_handles(bio):
                        if not any(x["handle"] == h for x in r["rep_handles"]):
                            r["rep_handles"].append({"handle": h, "source": url})
                    for pe in X.partial_emails(bio):
                        add_note(r, f"incomplete email in {field} bio: '{pe}'")
                        add_flag(r, "incomplete_email")
                    for f in X.eligibility_flags(bio):
                        add_flag(r, f)
                    follow_profile_link(r, info.get("link", ""), url)
            log.write(r["row_id"], f"s4-{field}", url, 200, False, r[status_field])
            r["stages"][f"s4_{field}"] = now_iso()
            state.put_many([r])
            stats["checked"] += 1
            time.sleep(random.uniform(*delay_range))
        browser.close()
    stats["remaining"] = sum(1 for r in queue if r[status_field] == "not_checked")
    return stats
