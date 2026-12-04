#!/usr/bin/env python3
"""The full pitch, for someone who replied to a short opener (--opener in the DM helpers).

    python outreach/pitch.py graduate "Delon Hurt" "University of Findlay"
    python outreach/pitch.py portal "John Doe"

Fills in outreach/message.txt (graduates) or outreach/portal_message.txt (portal athletes) with the
link written out (they replied, so it's a conversation now), prints it and copies it to your clipboard.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from outreach.dm_assist import copy_to_clipboard, render  # noqa: E402
from outreach.portal_assist import render as portal_render  # noqa: E402

HERE = Path(__file__).resolve().parent


def pitch(who: str, name: str, school: str = "", message: str | None = None) -> str:
    if who == "graduate":
        template = Path(message or HERE / "message.txt").read_text(encoding="utf-8").strip()
        return render(template, {"name": name, "school": school}, "instagram")  # 'instagram' = link written out
    template = Path(message or HERE / "portal_message.txt").read_text(encoding="utf-8").strip()
    return portal_render(template, {"name": name, "school": school}).replace(
        "The link's in my bio if you want to check it out!",
        "Here's the link if you want to check it out!\n\nhttps://thecoachreport.net")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("who", choices=["graduate", "portal"])
    ap.add_argument("name")
    ap.add_argument("school", nargs="?", default="")
    ap.add_argument("--message", help="another message file to fill in")
    args = ap.parse_args()
    if args.who == "graduate" and not args.school:
        sys.exit("Give the graduate's school too, e.g. pitch.py graduate \"Delon Hurt\" \"University of Findlay\"")
    text = pitch(args.who, args.name, args.school, args.message)
    print(text)
    print("\n(copied to clipboard)" if copy_to_clipboard(text) else "")


if __name__ == "__main__":
    main()
