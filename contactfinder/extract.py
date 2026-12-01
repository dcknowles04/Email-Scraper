"""HTML parsing helpers shared by every stage: links, emails, phones, rep handles, flags."""
from __future__ import annotations

import html as htmlmod
import json
import re
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from .names import handle_from

EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24})(?![A-Za-z0-9-])")
# "email: davonterebels10" with no domain -> recorded as a note, never as an email.
PARTIAL_EMAIL_RE = re.compile(r"\b(?:e-?mail|gmail)\s*[:\-]\s*([A-Za-z0-9._%+-]{3,64})(?!\s*@)(?![A-Za-z0-9._%+-]*@)\b", re.I)
PHONE_RE = re.compile(r"(?<!\d)(\+?1[\s.-]?)?\(?([2-9]\d{2})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")
PHONE_CONTEXT = re.compile(r"\b(phone|cell|call|text|contact|tel|mobile)\b", re.I)
REP_RE = re.compile(
    r"(business|nil|booking|bookings|inquir(?:y|ies)|management|mgmt|managed by|rep(?:resented)? by|agent|agency|"
    r"partnerships?|collabs?|for deals)[^@\n]{0,40}?@([A-Za-z0-9_.]{2,30})", re.I)
ELIGIBILITY_RE = re.compile(
    r"(\b(one|two|three|four|1|2|3|4)\s+(more\s+)?(years?|seasons?)\s+(of\s+)?(eligibility|remaining)\b|"
    r"\beligibility remaining\b|\bclass of 20(2[7-9]|3\d)\b|\b20(2[7-9])\s+graduate\b)", re.I)

JUNK_EMAIL_DOMAINS = {
    "example.com", "domain.com", "email.com", "sentry.io", "wixpress.com", "sentry-next.wixpress.com",
    "squarespace.com", "godaddy.com", "linktr.ee", "beacons.ai", "yourdomain.com", "test.com",
    "sidearmsports.com", "wmt.digital", "wmtdigital.com", "opendorse.com", "ingest.sentry.io",
    "mysite.com", "company.com", "website.com",
}
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")

LINK_IN_BIO_DOMAINS = (
    "linktr.ee", "beacons.ai", "bio.link", "campsite.bio", "solo.to", "lnk.bio", "stan.store",
    "allmylinks.com", "carrd.co", "linkin.bio", "hoo.be", "taplink.cc", "komi.io", "msha.ke",
    "snipfeed.co", "withkoji.com", "linkpop.com", "direct.me", "tap.bio", "flow.page", "linkr.bio",
)
SOCIAL_DOMAINS = {
    "instagram.com": "instagram", "twitter.com": "x", "x.com": "x", "tiktok.com": "tiktok",
    "linkedin.com": "linkedin", "facebook.com": "facebook", "youtube.com": "youtube",
    "snapchat.com": "snapchat", "threads.net": "threads",
}
# Domains that are never an athlete's personal site.
NOT_PERSONAL = (
    "hudl.com", "maxpreps.com", "247sports.com", "on3.com", "rivals.com", "espn.com", "ncaa.com",
    "ncaa.org", "sidearmsports.com", "sidearmstats.com", "ticketmaster.com", "google.com", "apple.com",
    "spotify.com", "youtube.com", "youtu.be", "vimeo.com", "facebook.com", "fb.com", "twitter.com", "x.com",
    "instagram.com", "tiktok.com", "snapchat.com", "linkedin.com", "wmt.digital", "learfield.com",
    "nil-store", "fanatics.com", "paciolan.com", "seatgeek.com", "stubhub.com", "cbssports.com",
    "foxsports.com", "si.com", "usatoday.com", "yahoo.com", "bleacherreport.com", "wikipedia.org",
    "gofundme.com", "venmo.com", "cash.app", "paypal.me", "cameo.com", "fanbase.app", "gofan.co",
    "nilclub.com", "theplayerstrunk.com", "athletesvoice", "shopify.com", "amazon.com",
    "pff.com", "profootballfocus.com", "teamworkonline.com", "prestosports.com", "d3football.com",
    "herosports.com", "fcs.football", "stats.ncaa.org", "hero-sports", "nfl.com", "nfldraftbuzz.com",
)

CONTENT_STRIP_SELECTORS = [
    "footer", "nav", "script[type='text/javascript']", "noscript", "style",
    "[role=navigation]", "[role=banner]", "[role=contentinfo]",
]
CHROME_CLASS_RE = re.compile(r"(^|[-_ ])(footer|navbar|nav|menu|masthead|sponsors?|cookie|share|sharing|"
                             r"breadcrumbs?|ads|advert|site-social|main-header|site-header)([-_ ]|$)", re.I)
PERSON_CLASS_RE = re.compile(r"(player|athlete|bio|roster|person|profile)", re.I)


def soup_of(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "lxml")


def main_content(soup: BeautifulSoup) -> BeautifulSoup:
    """Remove site chrome (header, footer, nav, share bars, sponsor strips) in place and return the soup."""
    for sel in CONTENT_STRIP_SELECTORS:
        for el in soup.select(sel):
            el.decompose()
    # Page-level <header> (site masthead), but not a header inside the athlete's bio card.
    for el in soup.find_all("header"):
        if getattr(el, "decomposed", False):
            continue
        cls = " ".join(el.get("class", []) or []) + " " + (el.get("id") or "")
        if el.find_parent(["main", "article"]) is None and not PERSON_CLASS_RE.search(cls):
            el.decompose()
    for el in soup.find_all(True):
        if getattr(el, "decomposed", False):
            continue
        attrs = getattr(el, "attrs", None)
        if not attrs:
            continue
        cls = " ".join(attrs.get("class", []) or []) + " " + (attrs.get("id") or "")
        if cls.strip() and CHROME_CLASS_RE.search(cls):
            # Keep the element if it is the athlete's own social block ("roster-player-social").
            if PERSON_CLASS_RE.search(cls):
                continue
            el.decompose()
    return soup


def visible_text(soup: BeautifulSoup) -> str:
    for el in soup(["script", "style", "noscript", "template"]):
        el.decompose()
    return re.sub(r"[ \t\r\f\v]+", " ", soup.get_text("\n")).strip()


def decode_cf_email(hexstr: str) -> str:
    """Cloudflare email obfuscation (/cdn-cgi/l/email-protection#...)."""
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))
    except ValueError:
        return ""


def clean_email(e: str) -> str:
    e = unquote(htmlmod.unescape(e)).strip().strip(".,;:<>()[]\"'").lower()
    e = e.split("?")[0]
    if e.startswith("mailto:"):
        e = e[7:]
    if not EMAIL_RE.fullmatch(e):
        return ""
    dom = e.split("@", 1)[1]
    if dom in JUNK_EMAIL_DOMAINS or any(dom.endswith("." + j) for j in JUNK_EMAIL_DOMAINS):
        return ""
    if e.endswith(IMAGE_EXT) or re.search(r"@\d+x\.", e):
        return ""
    if re.fullmatch(r"[0-9a-f]{20,}@.*", e):  # tracking ids (sentry etc.)
        return ""
    return e


def emails_in(html: str, text: str | None = None) -> list[str]:
    """Emails from mailto: links, Cloudflare-protected links, and visible text."""
    found: list[str] = []
    soup = soup_of(html)
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("mailto:"):
            for part in href[7:].split(","):
                e = clean_email(part)
                if e:
                    found.append(e)
        m = re.search(r"/cdn-cgi/l/email-protection#([0-9a-fA-F]+)", href)
        if m:
            e = clean_email(decode_cf_email(m.group(1)))
            if e:
                found.append(e)
    for el in soup.select("[data-cfemail]"):
        e = clean_email(decode_cf_email(el.get("data-cfemail", "")))
        if e:
            found.append(e)
    if text is None:
        text = visible_text(soup)
    for m in EMAIL_RE.finditer(text):
        e = clean_email(m.group(1))
        if e:
            found.append(e)
    return list(dict.fromkeys(found))


def json_blob_emails(html: str) -> list[str]:
    """Emails inside embedded JSON (Linktree/Beacons __NEXT_DATA__ etc.), only when given as mailto or email fields."""
    out = []
    for m in re.finditer(r'"(?:url|href|email|value)"\s*:\s*"(mailto:)?([^"\\]{3,120}@[^"\\]{3,120})"', html):
        e = clean_email(m.group(2))
        if e:
            out.append(e)
    return list(dict.fromkeys(out))


def partial_emails(text: str) -> list[str]:
    return [m.group(1) for m in PARTIAL_EMAIL_RE.finditer(text or "")]


def phones_in(text: str) -> list[str]:
    """Only phone numbers posted as a contact (a contact word within 40 characters)."""
    out = []
    for m in PHONE_RE.finditer(text or ""):
        ctx = text[max(0, m.start() - 40): m.end() + 10]
        if PHONE_CONTEXT.search(ctx):
            out.append(f"({m.group(2)}) {m.group(3)}-{m.group(4)}")
    return list(dict.fromkeys(out))


def rep_handles(text: str) -> list[str]:
    out = []
    for m in REP_RE.finditer(text or ""):
        h = m.group(2).strip(".").lower()
        # Skip the domain half of an email address ("nil@agency.com" -> '@agency.com' is not a handle).
        if "." in h and re.search(r"\.(com|net|org|io|co|us)$", h):
            continue
        out.append(h)
    return list(dict.fromkeys(out))


def eligibility_flags(text: str) -> list[str]:
    return ["may_not_be_graduating"] if ELIGIBILITY_RE.search(text or "") else []


def classify_link(href: str) -> tuple[str, str]:
    """Return (kind, value). kinds: instagram, x, tiktok, linkedin, opendorse, linkinbio, mailto, other."""
    href = (href or "").strip()
    inner = [m.start() for m in re.finditer(r"https?:/{1,2}", href)]
    if len(inner) > 1:
        href = href[inner[-1]:]
    low = href.lower()
    if low.startswith("mailto:"):
        return "mailto", href[7:]
    if not low.startswith(("http://", "https://", "//")):
        return "", ""
    parts = urlsplit(href if not href.startswith("//") else "https:" + href)
    host = (parts.hostname or "").lower()
    host_nowww = host[4:] if host.startswith("www.") else host
    path = parts.path
    if host_nowww in ("opendorse.com", "app.opendorse.com") and path.lower().startswith("/profile/"):
        slug = path.split("/")[2] if len(path.split("/")) > 2 else ""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-]{1,80}", slug):
            return "", ""
        return "opendorse", f"https://opendorse.com/profile/{slug.lower()}"
    if host_nowww == "opndr.se":
        return "opendorse_short", href
    for dom, kind in SOCIAL_DOMAINS.items():
        if host_nowww == dom or host_nowww.endswith("." + dom):
            if kind in ("instagram", "x", "tiktok"):
                if kind == "x" and ("/status/" in path or "/intent" in path or "/share" in path):
                    return "", ""
                h = handle_from(href, kind)
                return (kind, h) if h else ("", "")
            if kind == "linkedin":
                if path.lower().startswith("/in/"):
                    return "linkedin", f"https://www.linkedin.com{path.rstrip('/')}"
                return "", ""
            return kind, href
    if any(host_nowww == d or host_nowww.endswith("." + d) for d in LINK_IN_BIO_DOMAINS):
        return "linkinbio", href
    return "other", href


def extract_links(soup: BeautifulSoup, base_url: str) -> list[dict]:
    out = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"])
        kind, value = classify_link(href if not a["href"].lower().startswith("mailto:") else a["href"])
        if not kind:
            continue
        out.append({"kind": kind, "value": value, "href": href,
                    "text": re.sub(r"\s+", " ", a.get_text(" ")).strip()[:80],
                    "label": (a.get("aria-label") or a.get("title") or "")[:80]})
    return out


def is_not_personal(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(n in host for n in NOT_PERSONAL)


def nuxt_or_next_json(html: str) -> list:
    """Embedded JSON payloads (Nuxt / Next.js), for templates that render links client-side."""
    blobs = []
    for m in re.finditer(r'<script[^>]*id="(__NEXT_DATA__|__NUXT_DATA__)"[^>]*>(.*?)</script>', html or "", re.S):
        try:
            blobs.append(json.loads(m.group(2)))
        except ValueError:
            pass
    return blobs


def page_title(html: str) -> str:
    soup = soup_of(html)
    for sel, attr in (("meta[property='og:title']", "content"), ("title", None)):
        el = soup.select_one(sel)
        if el:
            t = el.get(attr) if attr else el.get_text()
            if t and t.strip():
                return re.sub(r"\s+", " ", htmlmod.unescape(t)).strip()
    return ""


def meta_description(html: str) -> str:
    soup = soup_of(html)
    for sel in ("meta[property='og:description']", "meta[name='description']"):
        el = soup.select_one(sel)
        if el and el.get("content"):
            return re.sub(r"\s+", " ", htmlmod.unescape(el["content"])).strip()
    return ""
