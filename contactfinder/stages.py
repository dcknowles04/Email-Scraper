"""Stages 0-3: clean, roster bio pages, personal / link-in-bio sites, Opendorse."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import pandas as pd

from . import extract as X
from .fetch import ChallengeError, Fetcher
from .names import (clean_text, handle_from, handle_name_score, handle_problem, name_tokens, names_match,
                    norm_key, opendorse_slugs, parse_previous_schools, split_name, team_matches_school)

FREE_MAIL = {"gmail.com", "yahoo.com", "icloud.com", "me.com", "mac.com", "outlook.com", "hotmail.com",
             "live.com", "msn.com", "aol.com", "protonmail.com", "proton.me", "ymail.com", "comcast.net",
             "att.net", "sbcglobal.net", "verizon.net", "gmx.com", "mail.com", "zoho.com"}
AGENCY_WORDS = re.compile(r"(nil|sports|sport|mgmt|management|agency|agent|group|marketing|ent|entertainment|"
                          r"collective|partners|athletes?|talent|reps?|advisors?|global|brand)", re.I)

COMMON_LAST = set("""smith johnson williams brown jones davis miller wilson moore taylor anderson thomas jackson white
harris martin thompson garcia martinez robinson clark lewis lee walker hall allen young king wright scott green baker
adams nelson hill campbell mitchell roberts carter phillips evans turner parker collins edwards stewart morris murphy
cook rogers bell brooks gray james washington butler simmons foster bryant alexander russell griffin hayes myers ford
graham wallace hamilton coleman jenkins perry powell long patterson hughes price sanders ross henderson barnes reed
watson howard ward cox richardson wood peterson johnson""".split())
COMMON_FIRST = set("""james john robert michael william david chris christopher daniel matthew anthony mark joshua josh
andrew ryan jacob jake jayden jaden tyler brandon justin nick nicholas kevin brian eric jordan cameron austin noah ethan
logan caleb isaiah elijah jalen josiah dylan zach zachary luke ben benjamin alex alexander aaron adam kyle sam samuel
joseph joe thomas mike matt will jack chase mason trey marcus darius derek devin jaylen xavier isaac gabriel tj cj aj
jj dj""".split())

FOOTBALL_POS = re.compile(
    r"\b(qb|rb|wr|te|ol|ot|og|oc|c|dl|de|dt|nt|lb|ilb|olb|mlb|db|cb|s|fs|ss|saf|k|p|ls|ath|kr|pr|edge|nickel|"
    r"quarterback|running back|wide receiver|tight end|offensive (line(man)?|tackle|guard)|defensive (line(man)?|end|"
    r"tackle|back)|linebacker|cornerback|safety|kicker|punter|long snapper|athlete|fullback|center|guard|tackle|"
    r"football)\b", re.I)
OTHER_SPORT = re.compile(
    r"\b(baseball|softball|basketball|soccer|volleyball|lacrosse|hockey|track|cross country|swimming|swim|golf|"
    r"tennis|wrestling|gymnastics|rowing|pitcher|catcher|infielder|outfielder|shortstop|first base|second base|"
    r"third base|point guard|shooting guard|forward|setter|libero|midfielder|goalkeeper|goalie|attacker|sprinter|"
    r"thrower|jumper|distance|beach)\b", re.I)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_flag(r: dict, flag: str) -> None:
    if flag not in r["flags"]:
        r["flags"].append(flag)


def add_note(r: dict, note: str) -> None:
    if note not in r["notes"]:
        r["notes"].append(note)


def checked(r: dict, src: str) -> None:
    if src and src not in r["sources_checked"]:
        r["sources_checked"].append(src)


# ======================================================================== Stage 0
def load_rows(path, sheets: list[str] | None = None, limit: int | None = None) -> tuple[dict, list[dict]]:
    """Read the workbook (or CSV) and build one state record per athlete. Never reads answer columns."""
    frames = {}
    if str(path).lower().endswith(".csv"):
        frames["Sheet1"] = pd.read_csv(path, dtype=str)
    else:
        xl = pd.ExcelFile(path)
        for s in xl.sheet_names:
            frames[s] = xl.parse(s, dtype=str)
    use = sheets or [list(frames)[0]]
    rows = []
    ord_ = 0
    for sheet in use:
        df = frames[sheet]
        for idx, rec in df.iterrows():
            if limit and len(rows) >= limit:
                break
            g = lambda c: clean_text(rec.get(c)) if c in df.columns else ""
            r = {
                "row_id": f"{sheet}:{idx}", "ord": ord_, "sheet": sheet, "idx": int(idx),
                "name": g("name"), "school": g("school"), "division": g("division"),
                "conference": g("conference"), "position": g("position"), "sport": g("sport") or "football",
                "hometown": g("hometown"), "high_school": g("high_school"),
                "previous_school_raw": g("previous_school"),
                "prev_schools": parse_previous_schools(g("previous_school")),
                "class_year": g("class_year_raw"), "class_year_norm": g("class_year_normalized"),
                "eligibility_raw": g("eligibility_raw"),
                "bio_url": g("bio_url"), "roster_url": g("roster_url"), "platform": g("platform"),
                "in_instagram": g("instagram") or g("instagram_url"), "in_x": g("x") or g("x_url"),
                "in_tiktok": g("tiktok") or g("tiktok_url"),
                "in_linkedin": g("linkedin_url") or g("linkedin"),
                "in_personal_links": g("personal_links"),
                "flags": [], "notes": [], "sources_checked": [], "emails": [], "rep_handles": [],
                "phones": [], "opendorse_links": [], "linkinbio": [], "personal_sites": [],
                "bio_links": [], "stages": {},
                "linkedin_url": "", "linkedin_confidence": "", "linkedin_source": "",
                "opendorse_url": "", "opendorse_confidence": "", "opendorse_title": "",
                "instagram_status": "not_checked", "x_status": "not_checked",
            }
            ord_ += 1
            rows.append(r)
    return frames, rows


def stage0_clean(rows: list[dict]) -> None:
    full_counts = Counter(norm_key(split_name(r["name"])["display"]) for r in rows)
    first_seen: dict[tuple, str] = {}
    for r in rows:
        n = split_name(r["name"])
        r["first"], r["last"], r["suffix"] = n["first"], n["last"], n["suffix"]
        if not n["first"] or not n["last"]:
            add_flag(r, "incomplete_name")
        common = (n["first"].lower() in COMMON_FIRST and n["last"].lower() in COMMON_LAST) or \
            full_counts[norm_key(n["display"])] > 1
        r["common_name"] = bool(common)
        if common:
            add_flag(r, "common_name")

        ig = handle_from(r["in_instagram"], "instagram")
        x = handle_from(r["in_x"], "x")
        r["instagram"], r["x"], r["tiktok"] = ig, x, handle_from(r["in_tiktok"], "tiktok")
        r["instagram_source"] = "input" if ig else ""
        r["x_source"] = "input" if x else ""
        p = handle_problem(ig, "instagram", r["name"])
        if p:
            add_flag(r, "suspect_instagram_handle")
            add_note(r, f"instagram @{ig}: {p}")
        p = handle_problem(x, "x", r["name"])
        if p:
            add_flag(r, "suspect_x_handle")
            add_note(r, f"x @{x}: {p}")

        cy = (r["class_year"] + " " + r["class_year_norm"]).lower()
        if re.search(r"\b(fr|freshman|so|soph|sophomore|jr|junior)\b", cy) and not re.search(r"\b(sr|senior|gr|grad|5th|fifth)", cy):
            add_flag(r, "may_not_be_graduating")
        if X.eligibility_flags(r["eligibility_raw"]):
            add_flag(r, "may_not_be_graduating")

        if r["in_linkedin"] and "linkedin.com/in/" in r["in_linkedin"].lower():
            r["linkedin_url"] = re.sub(r"[?#].*$", "", r["in_linkedin"]).rstrip("/")
            r["linkedin_confidence"] = "verified"
            r["linkedin_source"] = "roster input"

        # Dedupe: same person-name + same hometown (or high school) on two rosters.
        key = (norm_key(n["display"]), norm_key(r["hometown"]) or norm_key(r["high_school"]))
        if key[0] and key[1]:
            if key in first_seen:
                r["duplicate_of"] = first_seen[key]
                add_flag(r, f"duplicate_of:{first_seen[key]}")
            else:
                first_seen[key] = r["row_id"]
        r["stages"]["s0"] = now_iso()


# ======================================================================== Stage 1
def find_bio_on_roster(fetcher: Fetcher, r: dict) -> str:
    if not r["roster_url"]:
        return ""
    res = fetcher.get(r["roster_url"], r["row_id"], "s1-roster", raise_on_challenge=False)
    if not res.ok:
        return ""
    soup = X.soup_of(res.text)
    hits = []
    for a in soup.find_all("a", href=True):
        txt = re.sub(r"\s+", " ", a.get_text(" ")).strip()
        if txt and "/roster/" in a["href"] and names_match(txt, r["name"]):
            hits.append(urljoin(res.final_url or r["roster_url"], a["href"]))
    hits = list(dict.fromkeys(hits))
    if len(hits) == 1:
        return hits[0]
    # Several matches (e.g. two players with the same name): narrow by jersey number in the URL/text.
    return ""


def stage1_fetch(fetcher: Fetcher, r: dict) -> None:
    """Fetch the roster bio page and record raw findings (resolved later across the whole school)."""
    if r.get("duplicate_of"):
        r["stages"]["s1"] = now_iso()
        return
    url = r["bio_url"]
    if not url:
        url = find_bio_on_roster(fetcher, r)
        if url:
            r["bio_url"] = url
            add_note(r, "bio_url found on roster page")
        else:
            add_flag(r, "no_bio_url")
            r["stages"]["s1"] = now_iso()
            return
    # A school site that serves a bot check is skipped (host only, never bypassed); the row is retried next run.
    res = fetcher.get(url, r["row_id"], "s1-bio", raise_on_challenge=False)
    checked(r, url)
    if not res.ok:
        add_flag(r, "bio_page_unavailable")
        add_note(r, f"bio page {res.status or res.error}")
        if res.status and not res.error:  # a real answer (404, 410...) is final; errors/bot checks retried next run
            r["stages"]["s1"] = now_iso()
        else:
            r["stages"]["s1_failed"] = now_iso()
        return
    if r["stages"].pop("s1_failed", None):
        # Earlier run could not load this page: redo the later stages with what it contains.
        for k in ("s1r", "s2", "s3"):
            r["stages"].pop(k, None)
        r["flags"] = [f for f in r["flags"] if f != "bio_page_unavailable"]
    soup = X.main_content(X.soup_of(res.text))
    links = X.extract_links(soup, res.final_url or url)
    # JSON payloads for client-rendered templates.
    for blob in X.nuxt_or_next_json(res.text):
        for m in re.finditer(r"https?://(?:www\.)?(?:instagram\.com|twitter\.com|x\.com|opendorse\.com/profile|opndr\.se)/[^\s\"'\\<>]+", str(blob)):
            k, v = X.classify_link(m.group(0))
            if k:
                links.append({"kind": k, "value": v, "href": m.group(0), "text": "", "label": "json"})
    text = X.visible_text(soup)
    r["bio_links"] = links
    r["bio_host"] = (urlsplit(res.final_url or url).hostname or "").lower()
    school_host = r["bio_host"].removeprefix("www.")
    for e in X.emails_in(str(soup), text):
        dom = e.split("@", 1)[1]
        if dom.endswith(".edu") or dom == school_host or dom.endswith("." + school_host):
            if handle_name_score(e.split("@")[0], r["name"]) < 1:
                continue  # staff / sports-information contact, not the athlete
        r["emails"].append({"email": e, "source": url, "via": "roster bio"})
    for p in X.partial_emails(text):
        add_note(r, f"incomplete email in bio: '{p}' (no domain)")
        add_flag(r, "incomplete_email")
    for ph in X.phones_in(text):
        r["phones"].append({"phone": ph, "source": url})
        add_flag(r, "phone_in_public_bio")
    for h in X.rep_handles(text):
        r["rep_handles"].append({"handle": h, "source": url})
    for f in X.eligibility_flags(text):
        add_flag(r, f)
    r["stages"]["s1"] = now_iso()


def stage1_resolve(rows: list[dict]) -> None:
    """Drop links that appear on many bio pages of the same site (school accounts), then settle handles."""
    per_host: dict[str, Counter] = defaultdict(Counter)
    host_rows: Counter = Counter()
    for r in rows:
        if not r.get("bio_host"):
            continue
        host_rows[r["bio_host"]] += 1
        for v in {(l["kind"], l["value"].lower()) for l in r.get("bio_links", [])}:
            per_host[r["bio_host"]][v] += 1
    for r in rows:
        if r["stages"].get("s1r") or not r["stages"].get("s1"):
            continue
        host = r.get("bio_host", "")
        chrome = {k for k, c in per_host[host].items() if c >= 3 and c >= 0.3 * host_rows[host]}
        links = [l for l in r.get("bio_links", []) if (l["kind"], l["value"].lower()) not in chrome]
        for kind, field in (("instagram", "instagram"), ("x", "x"), ("tiktok", "tiktok")):
            cands = list(dict.fromkeys(l["value"] for l in links if l["kind"] == kind))
            if not cands:
                continue
            stored = r.get(field, "")
            if stored and any(c.lower() == stored.lower() for c in cands):
                r[f"{field}_source"] = "input+bio" if r.get(f"{field}_source") else "bio"
                continue
            best = max(cands, key=lambda c: (handle_name_score(c, r["name"]),
                                             -abs(len(c) - len(stored)) if stored else 0))
            if not stored:
                if len(cands) == 1 or handle_name_score(best, r["name"]) > 0:
                    r[field] = best
                    r[f"{field}_source"] = "bio"
                continue
            suspect = f"suspect_{'instagram' if field == 'instagram' else field}_handle" in r["flags"]
            if suspect and (stored.lower().startswith(best.lower()) or handle_name_score(best, r["name"]) > 0):
                add_note(r, f"{field} handle corrected @{stored} -> @{best} (from bio page)")
                r[field] = best
                r[f"{field}_source"] = "bio (corrected)"
                add_flag(r, "handle_corrected")
            elif len(cands) == 1 and handle_name_score(best, r["name"]) >= handle_name_score(stored, r["name"]):
                add_note(r, f"{field} handle on bio page @{best} differs from input @{stored}; using bio page")
                r[field] = best
                r[f"{field}_source"] = "bio (corrected)"
                add_flag(r, "handle_corrected")
            else:
                add_note(r, f"bio page also links {field} @{', @'.join(cands)}; kept input @{stored}")
        od = list(dict.fromkeys(l["value"] for l in links if l["kind"] in ("opendorse", "opendorse_short")))
        if len(od) > 2:
            # A roster carousel with teammates' profiles: keep only links that carry the athlete's name.
            keep = [u for u in od if handle_name_score(u.rsplit("/", 1)[-1], r["name"]) > 0]
            add_note(r, f"bio page lists {len(od)} Opendorse links (teammates); kept {len(keep)} with this name")
            od = keep
        for u in od:
            r["opendorse_links"].append({"url": u, "source": r["bio_url"]})
        for l in links:
            if l["kind"] in ("opendorse", "opendorse_short"):
                continue
            elif l["kind"] == "linkinbio":
                r["linkinbio"].append(l["value"])
            elif l["kind"] == "linkedin" and not r["linkedin_url"]:
                r["linkedin_url"], r["linkedin_confidence"], r["linkedin_source"] = l["value"], "verified", r["bio_url"]
            elif l["kind"] == "mailto":
                e = X.clean_email(l["value"])
                if e and not any(x["email"] == e for x in r["emails"]):
                    dom = e.split("@", 1)[1]
                    if not dom.endswith(".edu") or handle_name_score(e.split("@")[0], r["name"]) > 0:
                        r["emails"].append({"email": e, "source": r["bio_url"], "via": "roster bio"})
            elif l["kind"] == "other" and looks_personal(l, r):
                r["personal_sites"].append(l["value"])
        # personal_links column from the roster scrape.
        for u in re.split(r"\s+", r.get("in_personal_links", "")):
            k, v = X.classify_link(u)
            if k in ("opendorse", "opendorse_short"):
                r["opendorse_links"].append({"url": v, "source": "personal_links (roster)"})
            elif k == "linkinbio":
                r["linkinbio"].append(v)
            elif k == "other" and not X.is_not_personal(v):
                r["personal_sites"].append(v)
        r["linkinbio"] = list(dict.fromkeys(r["linkinbio"]))
        r["personal_sites"] = list(dict.fromkeys(r["personal_sites"]))
        seen, uniq = set(), []
        for o in r["opendorse_links"]:
            if o["url"].lower() not in seen:
                seen.add(o["url"].lower())
                uniq.append(o)
        r["opendorse_links"] = uniq
        r["stages"]["s1r"] = now_iso()


def looks_personal(link: dict, r: dict) -> bool:
    url = link["value"]
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if not host or X.is_not_personal(url) or host == r.get("bio_host", "").removeprefix("www."):
        return False
    if host.endswith(".edu") or host.endswith(".gov"):
        return False
    label = (link.get("text", "") + " " + link.get("label", "")).lower()
    if re.search(r"\b(personal )?(website|my site|official site|portfolio)\b", label):
        return True
    toks = [t for t in name_tokens(r["name"]) if len(t) >= 4]
    return any(norm_key(t) in norm_key(host) for t in toks)


# ======================================================================== Stage 2
def stage2_sites(fetcher: Fetcher, r: dict) -> None:
    if r.get("duplicate_of"):
        r["stages"]["s2"] = now_iso()
        return
    targets = [(u, "link-in-bio") for u in r["linkinbio"]] + [(u, "personal site") for u in r["personal_sites"]]
    for url, kind in targets[:6]:
        res = fetcher.get(url, r["row_id"], "s2", raise_on_challenge=False)
        checked(r, url)
        if not res.ok:
            add_note(r, f"{kind} {url}: {res.status or res.error}")
            continue
        add_site_findings(r, res.text, res.final_url or url, kind)
        if kind == "personal site":
            soup = X.soup_of(res.text)
            base_host = urlsplit(res.final_url or url).hostname
            contacts = []
            for a in soup.find_all("a", href=True):
                href = urljoin(res.final_url or url, a["href"])
                if urlsplit(href).hostname != base_host:
                    continue
                if re.search(r"contact|inquir|book|nil|business", href + " " + a.get_text(" "), re.I):
                    contacts.append(href.split("#")[0])
            for c in list(dict.fromkeys(contacts))[:2]:
                if c.rstrip("/") == (res.final_url or url).rstrip("/"):
                    continue
                cres = fetcher.get(c, r["row_id"], "s2-contact", raise_on_challenge=False)
                checked(r, c)
                if cres.ok:
                    add_site_findings(r, cres.text, cres.final_url or c, "personal site contact page")
    r["stages"]["s2"] = now_iso()


def add_site_findings(r: dict, html: str, url: str, kind: str) -> None:
    soup = X.soup_of(html)
    text = X.visible_text(X.soup_of(html))
    emails = X.emails_in(html, text) + X.json_blob_emails(html)
    for e in dict.fromkeys(emails):
        if not any(x["email"] == e for x in r["emails"]):
            r["emails"].append({"email": e, "source": url, "via": kind})
    for l in X.extract_links(soup, url):
        if l["kind"] in ("opendorse", "opendorse_short"):
            if not any(o["url"].lower() == l["value"].lower() for o in r["opendorse_links"]):
                r["opendorse_links"].append({"url": l["value"], "source": url})
        elif l["kind"] == "linkedin" and not r["linkedin_url"]:
            r["linkedin_url"], r["linkedin_confidence"], r["linkedin_source"] = l["value"], "verified", url
    for blob in re.findall(r"https?://(?:www\.|app\.)?opendorse\.com/profile/[A-Za-z0-9\-]+|https?://opndr\.se/[A-Za-z0-9]+", html):
        k, v = X.classify_link(blob)
        if k and not any(o["url"].lower() == v.lower() for o in r["opendorse_links"]):
            r["opendorse_links"].append({"url": v, "source": url})
    for h in X.rep_handles(text):
        if not any(x["handle"] == h for x in r["rep_handles"]):
            r["rep_handles"].append({"handle": h, "source": url})
    for p in X.partial_emails(text):
        add_note(r, f"incomplete email on {kind}: '{p}' (no domain)")


# ======================================================================== Stage 3
def parse_opendorse_title(title: str) -> dict:
    t = re.sub(r"\s*[-|–]\s*(NIL Profile\s*[-|–]\s*)?Opendorse\s*$", "", title or "", flags=re.I).strip()
    t = re.sub(r"\s*[-|–]\s*NIL Profile\s*$", "", t, flags=re.I).strip()
    parts = [p.strip() for p in t.split(",") if p.strip()]
    out = {"name": "", "position": "", "team": ""}
    if not parts:
        return out
    out["name"] = parts[0]
    rest = parts[1:]
    if re.fullmatch(r"(jr|sr|ii|iii|iv|v)\.?", rest[0], re.I) if rest else False:
        out["name"] += ", " + rest.pop(0)
    if not rest:
        return out
    # "Name, Linebacker, Defensive End, Defensive Line, Chattanooga Mocs": the team is the last part.
    last = rest[-1]
    if FOOTBALL_POS.fullmatch(last) or (OTHER_SPORT.fullmatch(last)) or len(last) <= 3:
        out["position"] = ", ".join(rest)
    else:
        out["position"], out["team"] = ", ".join(rest[:-1]), last
    return out


def judge_opendorse(r: dict, title: str, desc: str, explicit: bool) -> tuple[str, str]:
    """Returns (confidence, reason). confidence: verified / possible / '' (discard)."""
    p = parse_opendorse_title(title)
    if not p["name"]:
        return "", "no profile title"
    name_ok = names_match(p["name"], r["name"])
    if not name_ok:
        last_ok = norm_key(split_name(p["name"])["last"]) == norm_key(r["last"])
        if not (explicit and last_ok):
            return "", f"name differs ({p['name']})"
    other = OTHER_SPORT.search(p["position"] + " " + p["team"]) or (
        OTHER_SPORT.search(desc) and not re.search(r"football", desc, re.I))
    plays_football = bool(FOOTBALL_POS.search(p["position"]))
    if other and not plays_football:
        return "", f"different sport ({p['position'] or ''} {p['team'] or ''})".strip()
    if p["team"]:
        verdicts = [team_matches_school(p["team"], s) for s in [r["school"]] + r["prev_schools"]]
        if "match" in verdicts:
            return "verified", f"team '{p['team']}' matches"
        if "partial" in verdicts:
            return "possible", f"team '{p['team']}' partly matches"
        if explicit:
            return "possible", f"linked from athlete's page but team '{p['team']}' not recognized"
        return "", f"team '{p['team']}' is a different school"
    if explicit:
        return "verified" if name_ok else "possible", "linked from athlete's own page (no team listed)"
    if r.get("common_name"):
        return "", "no team listed and common name"
    return "possible", "no team listed"


def fetch_opendorse(fetcher: Fetcher, url: str, r: dict) -> tuple[str, str, str]:
    """Returns (profile_url or '', title, description). A redirect to the homepage means no profile."""
    res = fetcher.get(url, r["row_id"], "s3")
    checked(r, url)
    if res.error:
        r["_s3_error"] = res.error  # no real answer (network error / site skipped): check again next run
    if not res.ok:
        return "", "", ""
    final = res.final_url or url
    path = urlsplit(final).path.lower()
    if not path.startswith("/profile/"):
        return "", "", ""
    title = X.page_title(res.text)
    if not title or title.strip().lower() in {"opendorse", "opendorse | nil deals"} or "nil profile" not in title.lower() and "," not in title:
        return "", title, ""
    slug = path.split("/")[2]
    return f"https://opendorse.com/profile/{slug}", title, X.meta_description(res.text)


def stage3_opendorse(fetcher: Fetcher, r: dict, guess: bool = True) -> None:
    if r.get("duplicate_of"):
        r["stages"]["s3"] = now_iso()
        return
    candidates = [(o["url"], True, o["source"]) for o in r["opendorse_links"]]
    best = ("", "", "", "")  # url, confidence, title, reason
    tried = set()
    for url, explicit, source in candidates:
        if "opndr.se" in url:
            res = fetcher.get(url, r["row_id"], "s3-short")
            checked(r, url)
            if res.error:
                r["_s3_error"] = res.error
            if not res.ok:
                continue
            k, v = X.classify_link(res.final_url or "")
            if k != "opendorse":
                continue
            url = v
        if url.lower() in tried:
            continue
        tried.add(url.lower())
        prof, title, desc = fetch_opendorse(fetcher, url, r)
        if not prof:
            add_note(r, f"opendorse link {url} has no live profile")
            continue
        conf, why = judge_opendorse(r, title, desc, explicit=True)
        if conf and (not best[1] or (conf == "verified" and best[1] != "verified")):
            best = (prof, conf, title, why)
        elif not conf:
            add_note(r, f"opendorse {prof} rejected: {why}")
    if best[1] != "verified" and guess:
        for slug in opendorse_slugs(r["name"]):
            url = f"https://opendorse.com/profile/{slug}"
            if url in tried:
                continue
            tried.add(url)
            prof, title, desc = fetch_opendorse(fetcher, url, r)
            if not prof:
                continue
            conf, why = judge_opendorse(r, title, desc, explicit=False)
            if not conf:
                add_note(r, f"opendorse {prof} rejected (same name): {why}")
                add_flag(r, "opendorse_same_name_rejected")
                continue
            if not best[1] or (conf == "verified" and best[1] != "verified"):
                best = (prof, conf, title, why)
            if conf == "verified":
                break
    if best[0]:
        r["opendorse_url"], r["opendorse_confidence"], r["opendorse_title"] = best[0], best[1], best[2]
        add_note(r, f"opendorse {best[1]}: {best[3]}")
    err = r.pop("_s3_error", "")
    if err and best[1] != "verified":
        r["stages"].pop("s3", None)  # incomplete: retried on the next run
        return
    r["stages"]["s3"] = now_iso()


def opendorse_candidates(r: dict, guess: bool = True) -> list[str]:
    urls = [o["url"] for o in r.get("opendorse_links", [])]
    if guess:
        urls += [f"https://opendorse.com/profile/{slug}" for slug in opendorse_slugs(r["name"])]
    return urls


def reopen_unchecked_opendorse(fetcher: Fetcher, rows: list[dict], guess: bool = True) -> int:
    """Rows marked done whose Opendorse pages never got a real answer (not in the cache) are checked again."""
    n = 0
    for r in rows:
        if not r["stages"].get("s3") or r.get("duplicate_of") or r.get("opendorse_confidence") == "verified":
            continue
        if any(fetcher.cached(u) is None for u in opendorse_candidates(r, guess)):
            r["stages"].pop("s3", None)
            n += 1
    return n


# ======================================================================== email ownership
def email_owner(email: str, r: dict) -> str:
    local, dom = email.split("@", 1)
    named = handle_name_score(local, r["name"]) > 0 or any(
        h and len(h) >= 4 and norm_key(h) in norm_key(local) for h in (r.get("instagram"), r.get("x")))
    # Initial + last name ("jmathews") counts as the athlete only when the first initial matches.
    if not named and r.get("last") and len(r["last"]) >= 4 and norm_key(r["last"]) in norm_key(local):
        named = norm_key(local).startswith(norm_key(r["first"])[:1])
    if dom in FREE_MAIL:
        return "athlete" if named else "unclear"
    if named:
        dom_root = dom.split(".")[0]
        if any(norm_key(t) in norm_key(dom_root) for t in name_tokens(r["name"]) if len(t) >= 4):
            return "athlete"  # personal domain, e.g. me@janedoe.com
        return "athlete (agency domain)"
    return "agency"


def pick_emails(r: dict) -> None:
    """Choose email + email_alt. Prefer athlete-owned, then the source checked most recently."""
    order = {"athlete": 0, "athlete (agency domain)": 1, "agency": 2, "unclear": 3}
    seen = {}
    for e in r["emails"]:
        seen.setdefault(e["email"], e)
    ranked = sorted(seen.values(), key=lambda e: (order[email_owner(e["email"], r)], r["emails"].index(e)))
    r["email"] = ranked[0]["email"] if ranked else ""
    r["email_owner"] = email_owner(ranked[0]["email"], r) if ranked else ""
    r["email_source"] = ranked[0]["source"] if ranked else ""
    r["email_alt"] = ranked[1]["email"] if len(ranked) > 1 else ""
    if len(ranked) > 2:
        add_note(r, "more emails: " + ", ".join(e["email"] for e in ranked[2:]))
    if r["email_alt"]:
        add_note(r, f"email_alt from {ranked[1]['source']}")
