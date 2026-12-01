"""Offline tests: synthetic pages shaped like Sidearm / WMT bios, personal sites, Linktree and Opendorse."""
from contactfinder import extract as X
from contactfinder import stages as S
from contactfinder.fetch import FetchResult, looks_like_challenge
from contactfinder.output import finalize, linkedin_queue


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages  # url -> (status, final_url, html)
        self.calls = []

    def get(self, url, row_id="", stage="", **kw):
        self.calls.append(url)
        if url not in self.pages:
            return FetchResult(url=url, final_url="https://opendorse.com/", status=200, text="<title>Opendorse</title>")
        st, final, html = self.pages[url]
        return FetchResult(url=url, final_url=final or url, status=st, text=html)


def bio_page(athlete_social: str, body: str = "") -> str:
    return f"""<html><head><title>Bio</title></head><body>
<header class="site-header"><a href="https://twitter.com/GoBears">X</a><a href="https://instagram.com/calfootball">IG</a></header>
<main><div class="s-person-details">
  <h1>Player</h1>
  <div class="roster-player-social">{athlete_social}</div>
  <div class="s-person-bio">{body}</div>
  <aside class="sidebar"><a href="https://instagram.com/calathletics">Follow Cal</a>
     Media contact: <a href="mailto:sid@berkeley.edu">sid@berkeley.edu</a></aside>
</div></main>
<footer><a href="https://www.facebook.com/calbears">fb</a> Tickets (510) 642-3277</footer></body></html>"""


def make_rows(specs):
    rows = []
    for i, (name, ig, bio) in enumerate(specs):
        rows.append({
            "row_id": f"S:{i}", "ord": i, "sheet": "S", "idx": i, "name": name, "school": "California",
            "division": "FBS", "position": "WR", "hometown": "Riverside, CA", "high_school": "",
            "previous_school_raw": "", "prev_schools": [], "class_year": "Sr.", "class_year_norm": "Senior",
            "eligibility_raw": "", "bio_url": bio, "roster_url": "", "in_instagram": ig, "in_x": "",
            "in_tiktok": "", "in_linkedin": "", "in_personal_links": "", "flags": [], "notes": [],
            "sources_checked": [], "emails": [], "rep_handles": [], "phones": [], "opendorse_links": [],
            "linkinbio": [], "personal_sites": [], "bio_links": [], "stages": {}, "linkedin_url": "",
            "linkedin_confidence": "", "linkedin_source": "", "opendorse_url": "", "opendorse_confidence": "",
            "opendorse_title": "", "instagram_status": "not_checked", "x_status": "not_checked"})
    S.stage0_clean(rows)
    return rows


def test_stage1_strips_school_accounts_and_corrects_merged_handle():
    pages = {
        "https://calbears.com/a": (200, None, bio_page(
            '<a href="https://www.instagram.com/ethann.greenwood/">IG</a><a href="https://x.com/egreenwood27">X</a>'
            '<a href="https://opendorse.com/profile/ethan-greenwood?from=cal">NIL</a>',
            "Business inquiries: @primeathletesmgmt. Email: davonterebels10. He has two years of eligibility remaining.")),
        "https://calbears.com/b": (200, None, bio_page('<a href="https://instagram.com/bplayer">IG</a>')),
        "https://calbears.com/c": (200, None, bio_page('<a href="https://instagram.com/cplayer_">IG</a>',
                                                       'Text or call me at 555-123-4567 for NIL. jane.doe22@gmail.com')),
    }
    rows = make_rows([("Ethan Greenwood", "@ethann.greenwoodally.wright17", "https://calbears.com/a"),
                      ("Bob Player", "", "https://calbears.com/b"),
                      ("Jane Doe", "", "https://calbears.com/c")])
    f = FakeFetcher(pages)
    for r in rows:
        S.stage1_fetch(f, r)
    S.stage1_resolve(rows)
    a, b, c = rows
    assert a["instagram"] == "ethann.greenwood" and "handle_corrected" in a["flags"]
    assert a["x"] == "egreenwood27"
    assert a["opendorse_links"][0]["url"] == "https://opendorse.com/profile/ethan-greenwood"
    assert a["rep_handles"][0]["handle"] == "primeathletesmgmt"
    assert "incomplete_email" in a["flags"] and not a["emails"]
    assert "may_not_be_graduating" in a["flags"]
    # The school's own accounts (in the sidebar on every page) are not athlete handles.
    assert b["instagram"] == "bplayer"
    for r in rows:
        assert all(e["email"] != "sid@berkeley.edu" for e in r["emails"])
    assert c["emails"][0]["email"] == "jane.doe22@gmail.com"
    assert c["phones"][0]["phone"] == "(555) 123-4567" and "phone_in_public_bio" in c["flags"]
    # Footer box-office number is not an athlete phone.
    assert not a["phones"]


def test_stage2_contact_page_cloudflare_email_and_linktree():
    cf = "".join(f"{ord(ch) ^ 0x42:02x}" for ch in "jmathews@m7management.com")
    pages = {
        "https://jaymathews.com": (200, None, '<html><body><a href="/contact">Contact</a></body></html>'),
        "https://jaymathews.com/contact": (200, None,
            f'<p>NIL inquiries: <a href="/cdn-cgi/l/email-protection#42{cf}">[email protected]</a></p>'),
        "https://linktr.ee/jaym": (200, None,
            '<script id="__NEXT_DATA__" type="application/json">{"props":{"links":[{"url":"mailto:casey@limitless-nil.com"},'
            '{"url":"https://opndr.se/abc123"}]}}</script>'),
    }
    rows = make_rows([("Jay Mathews", "", "")])
    r = rows[0]
    r["personal_sites"] = ["https://jaymathews.com"]
    r["linkinbio"] = ["https://linktr.ee/jaym"]
    S.stage2_sites(FakeFetcher(pages), r)
    got = {e["email"]: e for e in r["emails"]}
    assert got["jmathews@m7management.com"]["source"] == "https://jaymathews.com/contact"
    assert "casey@limitless-nil.com" in got
    assert any("opndr.se" in o["url"] for o in r["opendorse_links"])
    assert S.email_owner("jmathews@m7management.com", r) == "athlete (agency domain)"
    assert S.email_owner("casey@limitless-nil.com", r) == "agency"
    finalize(r)
    assert r["email"] == "jmathews@m7management.com" and r["email_alt"] == "casey@limitless-nil.com"
    assert r["best_contact_method"] == "email"


def od(title):
    return f"<html><head><title>{title}</title></head><body></body></html>"


def test_opendorse_verification():
    rows = make_rows([("Raleek Brown", "", ""), ("Anthony Smith", "", ""), ("Tucker Kilcrease", "", ""),
                      ("Kody Jones", "", "")])
    rb, asmith, tk, kj = rows
    rb["school"], asmith["school"], tk["school"], kj["school"] = "Texas", "Minnesota", "Troy", "Kennesaw State"
    kj["prev_schools"] = ["Michigan"]
    pages = {
        "https://opendorse.com/profile/raleek-brown": (200, None, od("Raleek Brown, RB, Texas Longhorns - NIL Profile - Opendorse")),
        "https://opendorse.com/profile/anthony-smith": (200, None, od("Anthony Smith, C, Iowa Hawkeyes Baseball - NIL Profile - Opendorse")),
        "https://opendorse.com/profile/tucker-kilcrease": (200, None, od("Tucker Kilcrease - NIL Profile - Opendorse")),
        "https://opendorse.com/profile/kody-jones": (200, None, od("Kody Jones, DB, Michigan Wolverines - NIL Profile - Opendorse")),
    }
    f = FakeFetcher(pages)
    for r in rows:
        S.stage3_opendorse(f, r)
    assert rb["opendorse_confidence"] == "verified"
    assert asmith["opendorse_url"] == "" and "opendorse_same_name_rejected" in asmith["flags"]
    assert tk["opendorse_confidence"] == "possible"
    assert kj["opendorse_confidence"] == "verified"  # previous school
    # Texas must not match Texas A&M / Texas Tech / Texas State.
    assert S.judge_opendorse(rb, "Raleek Brown, RB, Texas Tech Red Raiders - NIL Profile - Opendorse", "", False)[0] == ""


def test_opendorse_homepage_redirect_is_no_profile():
    rows = make_rows([("Nobody Here", "", "")])
    S.stage3_opendorse(FakeFetcher({}), rows[0])
    assert rows[0]["opendorse_url"] == ""


def test_best_contact_order_and_queue(tmp_path):
    rows = make_rows([("Al One", "@alone", ""), ("Bo Two", "", ""), ("Cy Three", "@cy3", "")])
    rows[0]["opendorse_url"], rows[0]["opendorse_confidence"] = "https://opendorse.com/profile/al-one", "verified"
    rows[2]["instagram_status"] = "unavailable"
    for r in rows:
        finalize(r)
    assert [r["best_contact_method"] for r in rows] == ["opendorse", "none", "none"]
    linkedin_queue(rows, tmp_path / "q.csv")
    lines = (tmp_path / "q.csv").read_text().splitlines()
    assert "Bo Two" in lines[1] and "Al One" in lines[-1]  # no-contact athletes first
    assert "%22Bo%20Two%22%20California" in lines[1]


def test_email_extraction_filters_junk():
    html = '<a href="mailto:me@example.com">x</a> img@2x.png 8f3a9c0b1d2e3f4a5b6c7d8e@sentry.io real.person@yahoo.com'
    assert X.emails_in(html) == ["real.person@yahoo.com"]


def test_challenge_detection():
    assert looks_like_challenge(403, "<title>Just a moment...</title>")
    assert looks_like_challenge(429, "")
    assert not looks_like_challenge(200, "<html>roster</html>")


def test_concurrent_cache_writes_same_url(tmp_path):
    """Many threads caching the same URL (e.g. one school's robots.txt) must not crash."""
    import threading
    from contactfinder.config import Settings
    from contactfinder.fetch import Fetcher, RunLog
    s = Settings(workdir=tmp_path, cache_dir=tmp_path / "cache")
    f = Fetcher(s, RunLog(tmp_path / "log.csv"))
    errors = []

    def write():
        try:
            for _ in range(20):
                f._store(FetchResult(url="https://school.edu/robots.txt", final_url="x", status=200, text="ok"))
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=write) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert f.cached("https://school.edu/robots.txt").text == "ok"
    assert not list((tmp_path / "cache").rglob("*.tmp"))


def test_opendorse_errors_are_retried():
    rows = make_rows([("Raleek Brown", "", "")])
    r = rows[0]
    r["school"] = "Texas"

    class Down(FakeFetcher):
        def get(self, url, row_id="", stage="", **kw):
            return FetchResult(url=url, error="host skipped: 5 consecutive errors")

    S.stage3_opendorse(Down({}), r)
    assert "s3" not in r["stages"]  # not marked done; next run checks again

    class Cache:
        def cached(self, url):
            return None

    r["stages"]["s3"] = "old"
    assert S.reopen_unchecked_opendorse(Cache(), rows) == 1 and "s3" not in r["stages"]


def test_waits_for_dropped_connection_then_retries(tmp_path, monkeypatch):
    import requests
    from contactfinder.config import Settings
    from contactfinder.fetch import Fetcher, RunLog
    s = Settings(workdir=tmp_path, cache_dir=tmp_path / "c", respect_robots=False, default_delay=0)
    f = Fetcher(s, RunLog(tmp_path / "log.csv"))
    calls = {"get": 0, "up": 0}

    class Resp:
        status_code, url, history, text, headers, is_redirect = 200, "https://opendorse.com/x", [], "<title>t</title>", {"Content-Type": "text/html"}, False

    def get(url, **kw):
        calls["get"] += 1
        if calls["get"] == 1:
            raise requests.ConnectionError("wifi down")
        return Resp()

    def up():
        calls["up"] += 1
        return calls["up"] >= 2  # down at first check, back on the next

    monkeypatch.setattr(f.session, "get", get)
    monkeypatch.setattr(f, "internet_up", up)
    monkeypatch.setattr("contactfinder.fetch.time.sleep", lambda s: None)
    r = f.get("https://opendorse.com/x")
    assert r.ok and calls["get"] == 2 and f.consecutive_errors == 0
