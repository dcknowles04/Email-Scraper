"""Name, school and handle normalization plus matching helpers."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "vi"}

GENERIC_SCHOOL_WORDS = {
    "university", "college", "of", "the", "at", "and", "state", "st", "tech", "institute",
    "north", "south", "east", "west", "northern", "southern", "eastern", "western", "central",
    "a", "m", "am", "in", "on", "for", "christian", "baptist", "methodist", "lutheran",
    "community", "cc", "jc", "junior", "technical", "polytechnic", "poly", "new", "saint",
    "main", "campus", "football", "athletics", "fl", "oh", "wis", "tenn", "texas", "florida",
}

# Words that, directly after a school name, mean a *different* school ("Kansas" vs "Kansas State").
SCHOOL_CONTINUATIONS = {"state", "st", "tech", "am", "a&m", "christian", "southern", "northern",
                        "eastern", "western", "central", "international", "baptist", "wesleyan",
                        "lutheran", "methodist", "poly", "polytechnic", "college", "university"}

# Short names that appear on Opendorse / LinkedIn for schools listed differently in the roster file.
SCHOOL_ALIASES = {
    "miami fl": ["miami hurricanes", "university of miami", "miami (fl)", "miami fl"],
    "miami oh": ["miami redhawks", "miami (oh)", "miami university"],
    "mississippi": ["ole miss"],
    "southern california": ["usc"], "usc": ["southern california"],
    "central florida": ["ucf"], "ucf": ["central florida"],
    "pittsburgh": ["pitt"], "pitt": ["pittsburgh"],
    "louisiana state": ["lsu"], "lsu": ["louisiana state"],
    "southern methodist": ["smu"], "smu": ["southern methodist"],
    "texas christian": ["tcu"], "tcu": ["texas christian"],
    "brigham young": ["byu"], "byu": ["brigham young"],
    "nevada las vegas": ["unlv"], "unlv": ["nevada las vegas"],
    "texas el paso": ["utep"], "utep": ["texas el paso"],
    "texas san antonio": ["utsa"], "utsa": ["texas san antonio"],
    "florida international": ["fiu"], "fiu": ["florida international"],
    "florida atlantic": ["fau"], "fau": ["florida atlantic"],
    "alabama birmingham": ["uab"], "uab": ["alabama birmingham"],
    "connecticut": ["uconn"], "uconn": ["connecticut"],
    "massachusetts": ["umass"], "umass": ["massachusetts"],
    "north carolina state": ["nc state"], "nc state": ["north carolina state"],
    "louisiana monroe": ["ulm"], "ulm": ["louisiana monroe"],
    "tennessee chattanooga": ["chattanooga"], "chattanooga": ["tennessee chattanooga"],
    "texas rio grande valley": ["utrgv"], "utrgv": ["texas rio grande valley"],
    "tennessee martin": ["ut martin"], "ut martin": ["tennessee martin"],
    "virginia military": ["vmi"], "vmi": ["virginia military"],
    "long island": ["liu"], "liu": ["long island"],
    "southern illinois carbondale": ["southern illinois"],
    "texas a&m kingsville": ["texas a&m-kingsville", "tamuk", "javelinas"],
    "wisconsin stout": ["uw-stout", "uw stout"], "wisconsin whitewater": ["uw-whitewater"],
    "south florida": ["usf"], "usf": ["south florida"],
    "middle tennessee": ["mtsu", "middle tennessee state"], "western kentucky": ["wku"],
    "new mexico state": ["nmsu"], "east carolina": ["ecu"], "northern illinois": ["niu"],
    "southern mississippi": ["southern miss", "usm"], "southern miss": ["southern mississippi"],
    "virginia tech": ["vt"], "georgia tech": ["gt"], "texas am": ["texas a&m"],
    "eastern michigan": ["emu"], "western michigan": ["wmu"], "central michigan": ["cmu"],
    "colorado mesa": ["cmu"], "stephen f austin": ["sfa"], "sam houston": ["shsu", "sam houston state"],
    "upenn": ["penn", "pennsylvania"], "penn": ["pennsylvania", "upenn"],
}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def clean_text(s) -> str:
    if s is None:
        return ""
    s = str(s)
    if s.lower() in {"nan", "none"}:
        return ""
    return re.sub(r"\s+", " ", s).strip()


def split_name(name: str) -> dict:
    """'Sam Campbell, Jr.' -> first=Sam, last=Campbell, suffix=jr."""
    raw = clean_text(name)
    s = strip_accents(raw).replace(",", " ")
    toks = [t for t in re.split(r"\s+", s) if t]
    suffix = ""
    while toks and toks[-1].lower().strip(".") in SUFFIXES:
        suffix = toks.pop().lower().strip(".")
    # Drop middle initials ("Ihson E. Jackson-Anderson").
    core = [t for i, t in enumerate(toks) if not (0 < i < len(toks) - 1 and re.fullmatch(r"[A-Za-z]\.?", t))]
    first = core[0] if core else ""
    last = " ".join(core[1:]) if len(core) > 1 else ""
    return {"full": raw, "first": first, "last": last, "suffix": suffix,
            "display": " ".join(x for x in [first, last] if x)}


def name_tokens(name: str) -> list[str]:
    n = split_name(name)
    toks = re.split(r"[\s\-'.]+", (n["first"] + " " + n["last"]).lower())
    return [t for t in toks if len(t) >= 2]


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", strip_accents(clean_text(s)).lower())


def names_match(a: str, b: str) -> bool:
    """True if two person names are the same person-name (ignoring suffix, punctuation, middle initials)."""
    na, nb = split_name(a), split_name(b)
    if not na["first"] or not nb["first"]:
        return False
    fa, fb = norm_key(na["first"]), norm_key(nb["first"])
    la, lb = norm_key(na["last"]), norm_key(nb["last"])
    if la != lb:
        # Hyphenated last names: accept if one is a hyphen-part of the other.
        pa = {norm_key(p) for p in re.split(r"[\s\-]", na["last"]) if p}
        pb = {norm_key(p) for p in re.split(r"[\s\-]", nb["last"]) if p}
        if not (pa & pb) or not (la.startswith(lb) or lb.startswith(la) or pa <= pb or pb <= pa):
            return False
    return fa == fb or (len(fa) >= 3 and len(fb) >= 3 and (fa.startswith(fb) or fb.startswith(fa)))


# ---------------------------------------------------------------- schools
def norm_school(s: str) -> str:
    s = strip_accents(clean_text(s)).lower()
    s = s.replace("a&m", "am").replace("&", " and ")
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"\(([^)]*)\)", r" \1 ", s)
    s = re.sub(r"\bst\.(?=\s|$)", "state", s)
    s = re.sub(r"\buniv\.?\b", "university", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(the|university|of|college|at|main campus)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def distinctive_tokens(s: str) -> set[str]:
    return {t for t in norm_school(s).split() if t not in GENERIC_SCHOOL_WORDS and len(t) >= 3}


HS_PAT = re.compile(r"\b(high school|h\.?s\.?|prep|academy)\b", re.I)


def parse_previous_schools(raw: str) -> list[str]:
    """'Previous School: UMass / Rutgers' -> ['UMass', 'Rutgers']. High schools are dropped."""
    s = clean_text(raw)
    if not s:
        return []
    s = re.sub(r"^(previous (school|college)s?(\(s\))?|previous|transfer|last team)\s*:\s*", "", s, flags=re.I)
    parts = re.split(r"\s*[/|,;]\s*", s)
    out = []
    for p in parts:
        p = p.strip(" .")
        if not p or HS_PAT.search(p):
            continue
        out.append(p)
    return out


STATE_QUALIFIERS = {"tenn", "wis", "fl", "fla", "oh", "ohio", "pa", "tx", "ca", "ny", "mn", "minn", "ind", "ill",
                    "ia", "iowa", "ky", "va", "md", "mo", "ks", "kan", "ga", "al", "ala", "nc", "sc", "wi", "mi",
                    "mich", "neb", "ne", "ok", "okla", "ark", "la", "miss", "ms", "co", "colo", "or", "ore", "wash",
                    "wa", "nj", "ct", "ma", "mass", "vt", "nh", "me", "wv", "w va", "tn", "texas"}


def acronyms(school: str) -> set[str]:
    """'University of South Florida' -> {'usf', 'sfu', 'sf'}; 'Middle Tennessee State' -> {'mtsu', ...}."""
    words = [w for w in re.sub(r"[^a-z ]", " ", strip_accents(clean_text(school)).lower()).split()
             if w not in {"of", "the", "at", "and", "university", "college"}]
    if len(words) < 2:
        return set()
    a = "".join(w[0] for w in words)
    return {x for x in (a, "u" + a, a + "u") if len(x) >= 3}


def school_variants(school: str) -> list[str]:
    base = norm_school(school)
    variants = {base}
    toks = base.split()
    if len(toks) >= 2 and toks[-1] in STATE_QUALIFIERS:  # "Cumberland (Tenn.)" -> "cumberland"
        variants.add(" ".join(toks[:-1]))
    for k, vals in SCHOOL_ALIASES.items():
        if base == k or base.replace(" ", "") == k.replace(" ", ""):
            variants.update(norm_school(v) for v in vals)
    # "University of Tennessee at Chattanooga" -> also "tennessee chattanooga" already; add bare last word for
    # "X University" forms like "Weber State University" -> "weber state".
    return [v for v in variants if v]


def team_matches_school(team: str, school: str) -> str:
    """Compare an Opendorse/LinkedIn team string (e.g. 'Kansas Jayhawks') with a roster school name.

    Returns 'match', 'partial' (shares a distinctive word but not clearly the same school) or ''.
    """
    t = norm_school(team)
    if not t:
        return ""
    for v in school_variants(school):
        if not v:
            continue
        if t == v:
            return "match"
        if t.startswith(v + " "):
            nxt = t[len(v) + 1:].split()[0]
            if nxt not in SCHOOL_CONTINUATIONS:
                return "match"
        if re.search(r"(^| )" + re.escape(v) + r"( |$)", t) and len(v.split()) >= 2:
            return "match"
    first = t.split()[0]
    if first in acronyms(school) and (len(t.split()) == 1 or t.split()[1] not in SCHOOL_CONTINUATIONS):
        return "partial"  # acronyms collide (USC = Southern California / South Carolina): never verified alone
    dt, ds = distinctive_tokens(team), distinctive_tokens(school)
    if dt & ds:
        return "partial"
    return ""


# ---------------------------------------------------------------- handles
IG_RE = re.compile(r"^[a-z0-9._]{1,30}$")
X_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
IG_RESERVED = {"p", "reel", "reels", "explore", "accounts", "stories", "tv", "direct", "about", "legal",
               "developer", "web", "s", "share"}
X_RESERVED = {"intent", "share", "home", "search", "hashtag", "i", "login", "signup", "settings",
              "explore", "notifications", "messages", "compose", "tos", "privacy"}


def handle_from(value: str, platform: str) -> str:
    """Accepts '@handle', 'handle' or a profile URL. Returns the bare handle or ''."""
    v = clean_text(value)
    if not v:
        return ""
    # Broken school links like 'https://instagram.com/https://instagram.com/name': use the innermost URL.
    inner = [m.start() for m in re.finditer(r"https?:/{1,2}", v)]
    if len(inner) > 1:
        v = v[inner[-1]:]
    if "://" in v or v.startswith("www.") or ".com/" in v:
        if "://" not in v:
            v = "https://" + v
        parts = urlsplit(v)
        path = [p for p in parts.path.split("/") if p]
        if not path:
            return ""
        h = path[0]
        if h.endswith(":"):
            return ""
        if platform == "tiktok":
            h = h.lstrip("@")
        reserved = IG_RESERVED if platform == "instagram" else X_RESERVED
        if h.lower() in reserved:
            return ""
        v = h
    v = v.strip().lstrip("@").strip()
    v = v.split("?")[0].strip("/")
    return v.lower() if platform in ("instagram", "tiktok") else v


def handle_problem(handle: str, platform: str, name: str = "") -> str:
    """Return a short problem description for a malformed/suspicious handle, or ''."""
    if not handle:
        return ""
    if platform == "instagram":
        h = handle.lower()
        if not IG_RE.match(h):
            return "invalid characters"
        if h.startswith(".") or h.endswith(".") or ".." in h:
            return "invalid dots"
        # Two handles glued together, e.g. 'ethann.greenwoodally.wright17'.
        if len(h) >= 24:
            return "unusually long (possibly two handles merged)"
    elif platform == "x":
        if not X_RE.match(handle):
            return "invalid for X (letters, digits, _ ; max 15)"
    return ""


def handle_name_score(handle: str, name: str) -> int:
    """How many name tokens (>=3 chars) appear in the handle."""
    h = norm_key(handle)
    return sum(1 for t in name_tokens(name) if len(t) >= 3 and norm_key(t) in h)


def opendorse_slugs(name: str) -> list[str]:
    n = split_name(name)
    def slug(s):
        s = strip_accents(s).lower().replace("'", "").replace("’", "").replace(".", "")
        s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
        return s
    base = slug(f"{n['first']} {n['last']}")
    out = [base]
    if n["suffix"]:
        out.append(f"{base}-{n['suffix']}")
    full = slug(n["full"].replace(",", ""))
    if full not in out:
        out.append(full)
    return [s for s in dict.fromkeys(out) if s and "-" in s]


def school_mentioned(text: str, school: str) -> bool:
    """True if the school (or a known alias) appears in free text, e.g. 'Student-Athlete at Monmouth University'.
    A single-word school must not be followed by 'State', 'Tech', etc. ('Kansas' vs 'Kansas State')."""
    t = " " + norm_school(text) + " "
    for v in school_variants(school):
        if not v:
            continue
        for m in re.finditer(r"(?<= )" + re.escape(v) + r"(?= )", t):
            nxt = t[m.end():].split()[:1]
            if len(v.split()) >= 2 or not nxt or nxt[0] not in SCHOOL_CONTINUATIONS:
                return True
    return False
