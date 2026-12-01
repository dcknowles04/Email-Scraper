#!/usr/bin/env python3
"""Compare pipeline output with the hand-verified 100-athlete file.

    python evaluate.py --pred output/test100/100_with_socials_contacts.xlsx \
                       --truth data/100_with_socials_emails.xlsx --out output/test100/evaluation.md

Rows are matched on (name, school). Reports precision / recall for email, Opendorse and
Instagram/X status, and lists every disagreement next to the pipeline's own notes.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd


def s(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v.lower() in {"nan", "none", "n/a", "-"} else v


def emails(v) -> set[str]:
    return {e.lower() for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", s(v))}


def od_slug(v) -> str:
    m = re.search(r"opendorse\.com/profile/([A-Za-z0-9\-]+)", s(v))
    return m.group(1).lower() if m else ""


def prf(tp, fp, fn) -> str:
    p = tp / (tp + fp) if tp + fp else float("nan")
    r = tp / (tp + fn) if tp + fn else float("nan")
    return f"precision {p:.0%} ({tp}/{tp + fp}), recall {r:.0%} ({tp}/{tp + fn})"


def ig_truth_status(row) -> str:
    """Instagram status from whichever verified column carries it (explicit column or notes)."""
    for c in ("instagram_status", "ig_status"):
        if c in row and s(row[c]):
            return s(row[c]).lower()
    notes = " ".join(s(row.get(c)) for c in ("bio_contact_notes", "notes") if c in row).lower()
    if re.search(r"(instagram|ig)[^.;|]{0,40}(unavailable|isn.t available|not available|deleted)", notes):
        return "unavailable"
    if re.search(r"(instagram|ig)[^.;|]{0,40}(wrong|different person|not (him|the athlete))", notes):
        return "wrong_account"
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--out", default="evaluation.md")
    a = ap.parse_args()
    pred = pd.read_excel(a.pred, dtype=str)
    truth = pd.read_excel(a.truth, dtype=str)
    key = lambda df: df["name"].str.strip().str.lower() + "|" + df["school"].str.strip().str.lower()
    pred["_k"], truth["_k"] = key(pred), key(truth)
    m = truth.merge(pred, on="_k", suffixes=("_t", "_p"), how="left")
    L = ["# Evaluation against the hand-verified sample", "", f"Rows compared: {len(m)}", ""]
    dis = []

    # ---- email
    tp = fp = fn = 0
    own_ok = own_n = 0
    for _, r in m.iterrows():
        t, p = emails(r.get("email_t")), emails(r.get("email_p")) | emails(r.get("email_alt"))
        if p & t:
            tp += 1
            if "email_owner_t" in r and s(r.get("email_owner_t")):
                own_n += 1
                own_ok += s(r.get("email_owner_t")).lower().split()[0] == s(r.get("email_owner_p")).lower().split()[0] if s(r.get("email_owner_p")) else 0
        if p - t:
            fp += 1
        if t and not (p & t):
            fn += 1
        if p != t and (p or t):
            dis.append(("email", r["name_t"], r["school_t"], ", ".join(sorted(t)) or "-", ", ".join(sorted(p)) or "-",
                        s(r.get("email_source_p")) or s(r.get("contact_notes"))[:200]))
    L += ["## Email", "", "- " + prf(tp, fp, fn), f"- owner label agreement: {own_ok}/{own_n}", ""]

    # ---- opendorse
    tp = fp = fn = 0
    conf_rows = []
    for _, r in m.iterrows():
        t = od_slug(r.get("opendorse_url_t"))
        tm = s(r.get("opendorse_match")).lower()
        if tm and re.search(r"(false|wrong|no match|different|reject)", tm):
            t = ""  # the hand check rejected this profile
        p = od_slug(r.get("opendorse_url_p"))
        if p and t and p == t:
            tp += 1
        if p and p != t:
            fp += 1
        if t and p != t:
            fn += 1
        if p != t:
            dis.append(("opendorse", r["name_t"], r["school_t"], (t or "-") + (f" [{tm}]" if tm else ""),
                        (p or "-") + (f" [{s(r.get('opendorse_confidence'))}]" if p else ""),
                        " | ".join(n for n in s(r.get("contact_notes")).split(" | ") if "opendorse" in n)[:300]))
        conf_rows.append((tm, s(r.get("opendorse_confidence"))))
    L += ["## Opendorse", "", "- " + prf(tp, fp, fn), ""]

    # ---- instagram / x status
    for plat in ("instagram", "x"):
        tp = fp = fn = 0
        n = 0
        for _, r in m.iterrows():
            t = ig_truth_status(r) if plat == "instagram" else s(r.get("x_status_t")).lower()
            p = s(r.get(f"{plat}_status_p") if f"{plat}_status_p" in r else r.get(f"{plat}_status")).lower()
            if not t or p in ("", "not_checked"):
                continue
            n += 1
            bad_t, bad_p = t in ("unavailable", "wrong_account"), p in ("unavailable", "wrong_account")
            tp += bad_t and bad_p and t == p
            fp += bad_p and t != p
            fn += bad_t and t != p
            if t != p:
                dis.append((f"{plat} status", r["name_t"], r["school_t"], t, p, ""))
        L += [f"## {plat} status (unavailable / wrong account)", "",
              ("- " + prf(tp, fp, fn) + f" over {n} rows checked") if n else
              "- not scored: no verified status column found, or stage 4 did not check these profiles", ""]

    # ---- linkedin (if any)
    if "linkedin_url_found" in m:
        both = sum(1 for _, r in m.iterrows() if s(r.get("linkedin_url_found")) and s(r.get("linkedin_url_p")))
        L += ["## LinkedIn", "", f"- verified file has {sum(1 for v in m['linkedin_url_found'] if s(v))} profiles; "
              f"pipeline has {sum(1 for v in m.get('linkedin_url_p', []) if s(v))}; both: {both}", ""]

    L += ["## Every disagreement", "", "| field | athlete | school | hand-verified | pipeline | pipeline notes |",
          "|---|---|---|---|---|---|"]
    for d in dis:
        L.append("| " + " | ".join(str(x).replace("|", "/").replace("\n", " ") for x in d) + " |")
    Path(a.out).write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:40]))
    print(f"... full report in {a.out}")


if __name__ == "__main__":
    main()
