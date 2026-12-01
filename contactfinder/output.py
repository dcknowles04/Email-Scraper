"""Best-contact choice, output workbook, summary.md, LinkedIn queue, provider handle list."""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from .stages import email_owner, pick_emails

OUT_COLS = ["best_contact_method", "best_contact_value", "email", "email_alt", "email_owner", "email_source",
            "linkedin_url", "linkedin_confidence", "opendorse_url", "opendorse_confidence",
            "instagram_status", "x_status", "instagram_handle_used", "x_handle_used", "rep_handle", "phone",
            "flags", "contact_notes", "sources_checked", "checked_at"]

DIV_ORDER = ["FBS", "FCS", "D-II", "D-III", "NAIA", "other"]


def div_of(r: dict) -> str:
    d = (r.get("division") or "").upper().replace("DIVISION ", "D-")
    return d if d in DIV_ORDER else "other"


def usable_handle(r: dict, field: str) -> bool:
    if not r.get(field):
        return False
    if r.get(f"{field}_status") in ("unavailable", "wrong_account", "no_handle"):
        return False
    if f"suspect_{field}_handle" in r["flags"] and "handle_corrected" not in r["flags"]:
        return False
    return True


def finalize(r: dict) -> dict:
    pick_emails(r)
    if r.get("email"):
        m, v = "email", r["email"]
    elif r.get("linkedin_url") and r.get("linkedin_confidence") in ("verified", "likely"):
        m, v = "linkedin", r["linkedin_url"]
    elif r.get("opendorse_url") and r.get("opendorse_confidence") == "verified":
        m, v = "opendorse", r["opendorse_url"]
    elif usable_handle(r, "instagram"):
        m, v = "instagram_dm", "@" + r["instagram"]
    elif usable_handle(r, "x"):
        m, v = "x_dm", "@" + r["x"]
    elif r.get("opendorse_url"):
        m, v = "opendorse", r["opendorse_url"]
    else:
        m, v = "none", ""
    r["best_contact_method"], r["best_contact_value"] = m, v
    if r.get("instagram_status") == "not_checked" and not r.get("instagram"):
        r["instagram_status"] = "no_handle"
    if r.get("x_status") == "not_checked" and not r.get("x"):
        r["x_status"] = "no_handle"
    return r


def out_values(r: dict) -> dict:
    stamps = [v for v in r.get("stages", {}).values() if v]
    return {
        "best_contact_method": r["best_contact_method"], "best_contact_value": r["best_contact_value"],
        "email": r.get("email", ""), "email_alt": r.get("email_alt", ""), "email_owner": r.get("email_owner", ""),
        "email_source": r.get("email_source", ""), "linkedin_url": r.get("linkedin_url", ""),
        "linkedin_confidence": r.get("linkedin_confidence", ""), "opendorse_url": r.get("opendorse_url", ""),
        "opendorse_confidence": r.get("opendorse_confidence", ""),
        "instagram_status": r.get("instagram_status", ""), "x_status": r.get("x_status", ""),
        "instagram_handle_used": r.get("instagram", ""), "x_handle_used": r.get("x", ""),
        "rep_handle": ", ".join("@" + h["handle"] for h in r.get("rep_handles", [])),
        "phone": ", ".join(p["phone"] for p in r.get("phones", [])),
        "flags": "; ".join(r.get("flags", [])), "contact_notes": " | ".join(r.get("notes", [])),
        "sources_checked": " ".join(r.get("sources_checked", [])), "checked_at": max(stamps) if stamps else "",
    }


def apply_duplicates(rows: list[dict]) -> None:
    by_id = {r["row_id"]: r for r in rows}
    keep = ("emails", "rep_handles", "phones", "linkedin_url", "linkedin_confidence", "linkedin_source",
            "opendorse_url", "opendorse_confidence", "opendorse_title", "instagram", "x",
            "instagram_status", "x_status")
    for r in rows:
        src = by_id.get(r.get("duplicate_of", ""))
        if src:
            for k in keep:
                if not r.get(k) or r.get(k) in ("not_checked",):
                    r[k] = src.get(k, r.get(k))


def write_workbook(input_path: Path, frames: dict, rows: list[dict], out_path: Path) -> None:
    by_sheet: dict[str, dict[int, dict]] = {}
    for r in rows:
        by_sheet.setdefault(r["sheet"], {})[r["idx"]] = out_values(r)
    with pd.ExcelWriter(out_path, engine="openpyxl") as xw:
        for sheet, df in frames.items():
            df = df.copy()
            vals = by_sheet.get(sheet, {})
            for c in OUT_COLS:
                col = [vals.get(i, {}).get(c, "") for i in df.index]
                if c in df.columns:
                    # Fill existing (mostly empty) input columns without discarding values already there.
                    df[c] = [n if n else (o if isinstance(o, str) and o.lower() != "nan" else "")
                             for n, o in zip(col, df[c].tolist())]
                else:
                    df[c] = col
            if not vals:
                df["best_contact_method"] = "not_processed"
            df.to_excel(xw, sheet_name=sheet, index=False)


def linkedin_queue(rows: list[dict], path: Path) -> int:
    """Athletes still without an email; those with no contact method at all go first."""
    q = []
    for r in rows:
        if r.get("duplicate_of") or r.get("email") or r.get("linkedin_url"):
            continue
        has_other = bool((r.get("opendorse_url") and r.get("opendorse_confidence") == "verified")
                         or usable_handle(r, "instagram") or usable_handle(r, "x"))
        kw = f'"{r["first"]} {r["last"]}" {r["school"]}'
        q.append({
            "row_id": r["row_id"], "priority": 2 if has_other else 1, "name": r["name"], "school": r["school"],
            "previous_school": "; ".join(r.get("prev_schools", [])), "sport": r.get("sport", "football"),
            "hometown": r.get("hometown", ""), "division": r.get("division", ""),
            "common_name": "yes" if r.get("common_name") else "",
            "search_url": "https://www.linkedin.com/search/results/people/?keywords=" + quote(kw),
            "status": "pending",
        })
    q.sort(key=lambda x: (x["priority"], x["row_id"]))
    # Keep the status of rows already searched by linkedin_daily.py.
    old = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            old = {row["row_id"]: row for row in csv.DictReader(fh)}
    fields = list(q[0].keys()) + ["linkedin_url", "linkedin_confidence", "searched_at", "note"] if q else \
        ["row_id", "priority", "name", "school", "previous_school", "sport", "hometown", "division", "common_name",
         "search_url",
         "status", "linkedin_url", "linkedin_confidence", "searched_at", "note"]
    for item in q:
        o = old.get(item["row_id"])
        if o:
            for k in ("status", "linkedin_url", "linkedin_confidence", "searched_at", "note"):
                item[k] = o.get(k, "")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(q)
    return sum(1 for i in q if i.get("status", "pending") == "pending")


def provider_handles(rows: list[dict], path: Path) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["handle", "platform", "row_id", "name", "school", "status"])
        for r in rows:
            if r.get("duplicate_of"):
                continue
            for field, plat in (("instagram", "instagram"), ("x", "x")):
                if r.get(field):
                    w.writerow([r[field], plat, r["row_id"], r["name"], r["school"], r.get(f"{field}_status", "")])
                    n += 1
    return n


def pct(a: int, b: int) -> str:
    return f"{a} ({100 * a / b:.0f}%)" if b else "0"


def write_summary(rows: list[dict], path: Path, extra: dict | None = None) -> str:
    primary = [r for r in rows if not r.get("duplicate_of")]
    lines = ["# Contact finder summary", ""]
    if extra:
        for k, v in extra.items():
            lines.append(f"- **{k}:** {v}")
        lines.append("")
    n = len(primary)
    methods = Counter(r["best_contact_method"] for r in primary)
    lines += [f"Athletes processed: **{n}** (plus {len(rows) - n} duplicates that share a primary row's results)", "",
              "## Best contact method", "", "| method | athletes |", "|---|---|"]
    for m in ["email", "linkedin", "opendorse", "instagram_dm", "x_dm", "none"]:
        lines.append(f"| {m} | {pct(methods.get(m, 0), n)} |")
    lines += ["", "## Hit rates by division", "",
              "| division | athletes | email | athlete / agency / unclear | rep handle, no email | Opendorse verified + possible | LinkedIn | IG unavailable | IG wrong | no contact |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    groups = {d: [r for r in primary if div_of(r) == d] for d in DIV_ORDER}
    groups["**all**"] = primary
    for d, rs in groups.items():
        if not rs:
            continue
        k = len(rs)
        owners = Counter(r.get("email_owner", "") for r in rs if r.get("email"))
        lines.append("| {} | {} | {} | {} / {} / {} | {} | {} + {} | {} | {} | {} | {} |".format(
            d, k, pct(sum(1 for r in rs if r.get("email")), k),
            owners.get("athlete", 0) + owners.get("athlete (agency domain)", 0), owners.get("agency", 0),
            owners.get("unclear", 0),
            sum(1 for r in rs if r.get("rep_handles") and not r.get("email")),
            sum(1 for r in rs if r.get("opendorse_confidence") == "verified"),
            sum(1 for r in rs if r.get("opendorse_confidence") == "possible"),
            sum(1 for r in rs if r.get("linkedin_url")),
            sum(1 for r in rs if r.get("instagram_status") == "unavailable"),
            sum(1 for r in rs if r.get("instagram_status") == "wrong_account"),
            sum(1 for r in rs if r["best_contact_method"] == "none")))
    lines += ["", "## Where emails came from", "", "| source | emails |", "|---|---|"]
    via = Counter(e.get("via", "?") for r in primary for e in r.get("emails", []) if e["email"] == r.get("email"))
    for k, v in via.most_common():
        lines.append(f"| {k} | {v} |")
    lines += ["", "## Email owners", ""]
    owners = Counter(r.get("email_owner") for r in primary if r.get("email"))
    for k, v in owners.most_common():
        lines.append(f"- {k}: {v}")
    lines += ["", "## Most common agencies (partnership leads)", "", "| agency (email domain or rep handle) | athletes |", "|---|---|"]
    ag = Counter()
    for r in primary:
        for e in {e["email"] for e in r.get("emails", [])}:
            if email_owner(e, r) in ("agency", "athlete (agency domain)"):
                ag[e.split("@", 1)[1]] += 1
        for h in {h["handle"] for h in r.get("rep_handles", [])}:
            ag["@" + h] += 1
    for k, v in ag.most_common(25):
        lines.append(f"| {k} | {v} |")
    lines += ["", "## Flags", ""]
    fl = Counter(f.split(":")[0] for r in rows for f in r.get("flags", []))
    for k, v in fl.most_common():
        lines.append(f"- {k}: {v}")
    lines += ["", "## Instagram / X status", ""]
    for f in ("instagram_status", "x_status"):
        c = Counter(r.get(f) for r in primary)
        lines.append(f"- {f}: " + ", ".join(f"{k} {v}" for k, v in c.most_common()))
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return text
