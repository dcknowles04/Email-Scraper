#!/usr/bin/env python3
"""Find the best contact method for graduating college athletes.

  python pipeline.py run    --input data/seniors_cleaned.xlsx --out output/full      # stages 0-3 + export
  python pipeline.py social --out output/full --platform instagram                    # stage 4, one day's batch
  python pipeline.py export --out output/full                                         # rewrite outputs
  python linkedin_daily.py  --out output/full                                         # stage 5, daily

Everything is checkpointed in <out>/state.db and every page is cached in ./cache, so any
command can be stopped and re-run; it continues where it left off without refetching.
"""
from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from contactfinder import output as O
from contactfinder import stages as S
from contactfinder.config import Settings
from contactfinder.fetch import ChallengeError, Fetcher, KillSwitch, RunLog
from contactfinder.state import State

STAGES = ["s1", "s1r", "s2", "s3"]


def load_or_init(args, s: Settings, state: State):
    sheets = args.sheets.split(",") if getattr(args, "sheets", None) else None
    frames, fresh = S.load_rows(args.input, sheets=sheets, limit=getattr(args, "limit", None))
    if state.count() == 0:
        S.stage0_clean(fresh)
        state.put_many(fresh)
        state.meta_set("input", str(args.input))
        state.meta_set("sheets", sheets)
        state.meta_set("limit", getattr(args, "limit", None))
        print(f"stage 0: loaded {len(fresh)} athletes from {args.input}; "
              f"{sum(1 for r in fresh if r.get('duplicate_of'))} duplicates, "
              f"{sum(1 for r in fresh if 'suspect_instagram_handle' in r['flags'])} suspect IG handles, "
              f"{sum(1 for r in fresh if r['common_name'])} common names")
    return frames, state.all()


def progress(tag: str, rows: list[dict], done: int, total: int, fetcher: Fetcher) -> None:
    emails = sum(1 for r in rows if r.get("emails"))
    od = sum(1 for r in rows if r.get("opendorse_confidence") == "verified")
    q = sum(1 for r in rows if not r.get("emails") and not r.get("linkedin_url") and not r.get("duplicate_of"))
    print(f"[{time.strftime('%H:%M:%S')}] {tag}: {done}/{total} rows | with email {emails} | "
          f"opendorse verified {od} | linkedin queue ~{q} | requests {fetcher.network_requests} | "
          f"hosts skipped {len(fetcher.blocked_hosts)}", flush=True)


def interleave_by_host(rows: list[dict]) -> list[dict]:
    """Round-robin rows across school sites (the input is sorted by school, which serializes workers)."""
    from collections import OrderedDict
    from urllib.parse import urlsplit
    groups: OrderedDict[str, list] = OrderedDict()
    for r in rows:
        host = (urlsplit(r.get("bio_url") or r.get("roster_url") or "").hostname or "")
        groups.setdefault(host, []).append(r)
    out, queues = [], [list(g) for g in groups.values()]
    while queues:
        queues = [q for q in queues if q]
        for q in queues:
            out.append(q.pop(0))
    return out


def run_stage(name, fn, rows, state, fetcher, s: Settings, parallel: bool):
    todo = [r for r in rows if not r["stages"].get(name)]
    if parallel:
        todo = interleave_by_host(todo)  # spread each chunk over many schools so the workers run in parallel
    total = len(todo)
    for i in range(0, total, s.chunk_size):
        chunk = todo[i:i + s.chunk_size]
        if parallel:
            with ThreadPoolExecutor(max_workers=s.workers) as ex:
                for fut in [ex.submit(fn, fetcher, r) for r in chunk]:
                    fut.result()
        else:
            for r in chunk:
                fn(fetcher, r)
        state.put_many(chunk)  # checkpoint
        progress(name, rows, min(i + s.chunk_size, total), total, fetcher)


def cmd_run(args):
    s = Settings(workdir=Path(args.out), cache_dir=Path(args.cache))
    if args.workers:
        s.workers = args.workers
    s.ensure_dirs()
    state = State(s.state_db)
    log = RunLog(s.run_log)
    fetcher = Fetcher(s, log, offline=args.offline)
    frames, rows = load_or_init(args, s, state)
    wanted = set(args.stages.split(","))
    try:
        if "1" in wanted:
            run_stage("s1", S.stage1_fetch, rows, state, fetcher, s, parallel=True)
            S.stage1_resolve(rows)
            state.put_many(rows)
        if "2" in wanted:
            run_stage("s2", S.stage2_sites, rows, state, fetcher, s, parallel=True)
        if "3" in wanted:
            reopened = S.reopen_unchecked_opendorse(fetcher, rows, guess=not args.no_guess)
            if reopened:
                state.put_many(rows)
                print(f"stage 3: {reopened} athletes were never actually checked on Opendorse; checking them now")
            fn = (lambda f, r: S.stage3_opendorse(f, r, guess=not args.no_guess))
            run_stage("s3", fn, rows, state, fetcher, s, parallel=False)
            left = sum(1 for r in rows if not r["stages"].get("s3") and not r.get("duplicate_of"))
            if left:
                print(f"\nOpendorse did not answer for {left} athletes (see hosts skipped below). "
                      f"Run the same command again later to finish them.")
    except ChallengeError as e:
        print(f"\nSTOPPED: {e}\nA bot check or rate limit was served. Nothing was bypassed. "
              f"Progress is saved; re-run later to continue.", file=sys.stderr)
        state.put_many(rows)
    except KillSwitch as e:
        print(f"\nSTOPPED (kill switch): {e}", file=sys.stderr)
        state.put_many(rows)
    finally:
        log.close()
    if fetcher.blocked_hosts:
        print("hosts skipped this run:")
        for h, why in sorted(fetcher.blocked_hosts.items()):
            print(f"  {h}: {why}")
    export(args.out, frames, state.all(), Path(state.meta_get("input", args.input)))


def export(out_dir, frames, rows, input_path):
    out = Path(out_dir)
    O.apply_duplicates(rows)
    for r in rows:
        O.finalize(r)
    name = Path(input_path).stem + "_contacts.xlsx"
    O.write_workbook(Path(input_path), frames, rows, out / name)
    qn = O.linkedin_queue(rows, out / "linkedin_queue.csv")
    hn = O.provider_handles(rows, out / "social_handles_for_provider.csv")
    O.write_summary(rows, out / "summary.md", extra={
        "input": input_path, "output workbook": out / name, "LinkedIn queue (pending)": qn,
        "handles exported for a data provider": hn})
    print(f"wrote {out / name}, summary.md, linkedin_queue.csv ({qn} pending), social_handles_for_provider.csv")


def cmd_export(args):
    s = Settings(workdir=Path(args.out))
    state = State(s.state_db)
    inp = state.meta_get("input")
    sheets = state.meta_get("sheets")
    frames, _ = S.load_rows(inp, sheets=sheets, limit=1)  # frames = every sheet of the input
    export(args.out, frames, state.all(), Path(inp))


def cmd_social(args):
    from contactfinder.social import DailyCounter, run_social
    s = Settings(workdir=Path(args.out))
    state = State(s.state_db)
    log = RunLog(s.run_log)
    counter = DailyCounter(s.workdir / f"{args.platform}_daily_counter.json", args.cap or s.social_daily_cap)
    print(f"{args.platform}: {counter.used} profiles already checked today, cap {counter.cap}")
    rows = state.all()
    robots = Fetcher(s, log).allowed
    stats = run_social(state, rows, args.platform, counter, s.social_delay_range, log, headless=not args.headed,
                       robots_check=robots)
    print(f"checked {stats['checked']}, new emails {stats['emails']}, remaining {stats['remaining']}")
    # Follow website / link-in-bio / Opendorse links found on the profiles.
    rows = state.all()
    fetcher = Fetcher(s, log)
    try:
        run_stage("s2", S.stage2_sites, rows, state, fetcher, s, parallel=True)
        run_stage("s3", S.stage3_opendorse, rows, state, fetcher, s, parallel=False)
    except (ChallengeError, KillSwitch) as e:
        print(f"STOPPED following profile links: {e}", file=sys.stderr)
        state.put_many(rows)
    log.close()
    if stats["stopped"]:
        print(f"\nSTOPPED: {stats['stopped']}\nPublic {args.platform} pages are not usable this way right now. "
              f"Nothing was bypassed. The handle list for a data provider is in "
              f"{s.workdir / 'social_handles_for_provider.csv'} (run `export` to refresh it).")
    cmd_export(args)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="stages 0-3 (clean, bio pages, personal sites, Opendorse) then export")
    r.add_argument("--input", required=True)
    r.add_argument("--out", default="output/full")
    r.add_argument("--cache", default="cache")
    r.add_argument("--sheets", help="comma-separated sheet names (default: first sheet)")
    r.add_argument("--limit", type=int)
    r.add_argument("--stages", default="1,2,3")
    r.add_argument("--workers", type=int)
    r.add_argument("--no-guess", action="store_true", help="only use Opendorse links found on pages")
    r.add_argument("--offline", action="store_true", help="use cached pages only")
    r.set_defaults(func=cmd_run)
    e = sub.add_parser("export", help="rewrite the workbook, summary and queues from saved state")
    e.add_argument("--out", default="output/full")
    e.set_defaults(func=cmd_export)
    so = sub.add_parser("social", help="stage 4: one day's batch of public Instagram or X pages")
    so.add_argument("--out", default="output/full")
    so.add_argument("--platform", choices=["instagram", "x"], required=True)
    so.add_argument("--cap", type=int)
    so.add_argument("--headed", action="store_true")
    so.set_defaults(func=cmd_social)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
