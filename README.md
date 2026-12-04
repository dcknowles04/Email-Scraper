# Athlete contact finder (The Coach Report)

Finds the best way to reach graduating college athletes, in this order: **email → LinkedIn →
Opendorse → Instagram DM → X DM**. Every value comes with its source URL and a confidence label.
Accuracy beats coverage: anything that cannot be tied to the athlete is left blank.

> **Data stays local.** This repository is public. `.gitignore` excludes `data/`, `output/`,
> `cache/`, every `.xlsx`/`.csv` and the browser profile folders. Keep it that way.

## Setup

```bash
pip install -r requirements.txt
```

```bash
python -m playwright install chromium   # only needed for stage 4 and LinkedIn
```

## Run

1. Test on the hand-checked 100 first:

```bash
python pipeline.py run --input data/100_with_socials.xlsx --out output/test100
```

```bash
python evaluate.py --pred output/test100/100_with_socials_contacts.xlsx --truth data/100_with_socials_emails.xlsx --out output/test100/evaluation.md
```

2. Full list (stages 0–3; resumable, re-run the same command after any interruption):

```bash
python pipeline.py run --input data/seniors_cleaned.xlsx --out output/full
```

   Add `--sheets "Likely final year,Review"` to include the Review sheet.

3. Stage 4, public Instagram / X pages, one capped batch per day per platform:

```bash
python pipeline.py social --out output/full --platform instagram
```

```bash
python pipeline.py social --out output/full --platform x
```

4. Stage 5, LinkedIn, once a day on your own computer. Recommended: the hand-driven helper. It opens
   each search in your normal browser and you type back the match (about 25 minutes for 50):

```bash
python linkedin_assist.py --out output/full
```

   `linkedin_daily.py` automates the same searches in a separate browser window, but LinkedIn may answer
   it with a security check at sign-in. If it does, stop and use `linkedin_assist.py`; never work around it.

5. Refresh the workbook and summary at any time:

```bash
python pipeline.py export --out output/full
```

6. Opendorse outreach list and tracker (waves by season end, programs and position groups covered first):

```bash
python opendorse_targets.py --out output/full
```

7. Instagram DMs to graduates, sent by hand with a helper (15 per day, at most 2 per school per day;
   edit the text in `outreach/message.txt`). X is kept for transfer-portal athletes:

```bash
python outreach/build_targets.py --out output/full
```

```bash
python outreach/dm_assist.py --out output/full
```

   The list puts non-Power 4 schools first (Power 4 = SEC, Big Ten, Big 12, ACC and Notre Dame, saved for
   last), then the most certain graduates (5th/6th year, graduate, redshirt senior) before seniors, and
   spreads each day's batch across schools, taking them in turn from FBS, FCS, D-II, D-III and NAIA. Add
   `--confidence high` to message only the most certain graduates. Athletes whose school already had 2 DMs that day wait
   for the next day (`--per-school` changes the limit).

   If Instagram won't let you message from the browser, add `--phone`: instead of opening the browser it
   shows a QR code for the profile. Scan it with your iPhone camera to open the profile in the Instagram
   app, then paste the message (copied on the Mac; Universal Clipboard carries it to the iPhone). Run
   `pip install qrcode` once first. `outreach/portal_assist.py` takes `--phone` too.

8. X DMs to transfer-portal athletes (our customers), from your portal scraper's daily Excel file. Newest
   portal entries first, committed / withdrawn left out, up to 250 per day (ramp-up below); edit the text in
   `outreach/portal_message.txt`. Nobody gets both the graduate and the portal message.

```bash
python outreach/portal_assist.py --file ~/Downloads/portal_list.xlsx
```

   When the file is a feed of X posts, only athletes announcing their own portal entry are kept (reporters,
   portal-news and fan accounts, reposts and other sports are left out and listed with the reason in
   `output/portal/portal_left_out.csv`). Each athlete's post is shown before the message so you can check it.

   Graduates can also be messaged on X, counted apart from the portal athletes. Both X helpers ramp up
   together: 10 each on the first day, then 15, 20, 30, 40, 60, 80, 100, 130, 160, 200 and 250 each from
   day 12 (500 X DMs a day), with a 15 second pause between profiles (`--gap`). Press `f` when X fails to
   send: it doesn't count and the athlete comes back later; two failures in a row stop the session (the
   account is limited for now). If you pressed Enter on messages that didn't send, `--mark-failed N` puts
   the last N back.

   Graduates on X get `outreach/message_no_handles.txt` (X refused the version listing your personal
   @handles); Instagram keeps `outreach/message.txt`.

   On X the messages say "The link's in my bio" instead of carrying the link (X blocks first messages with
   the same link to many people who don't follow you); keep thecoachreport.net in the sending account's
   bio. Instagram messages keep the link. The message files mark the spot with `{link}`.

   Short openers: add `--opener` to either X helper to send a one-line question first
   (`outreach/grad_opener.txt`, `outreach/portal_opener.txt`). When someone replies, copy them the full pitch:
   `python outreach/pitch.py graduate "Delon Hurt" "University of Findlay"` or
   `python outreach/pitch.py portal "John Doe"`.

   Sending from your personal X account instead of the business one: add `--account personal` to either X
   helper. It uses `outreach/message_no_handles.txt` / `outreach/portal_message_no_handles.txt` (no "message me
   on my personals" line) and keeps that account's daily counts and ramp-up separate. Nobody is messaged
   twice, whichever account sent the first message.
   Someone already messaged on Instagram is never messaged again on X:

```bash
python outreach/dm_assist.py --out output/full --platform x
```

   Without `--file` it carries on with the athletes already loaded (`output/portal/portal_athletes.csv`;
   sends are recorded in `output/portal/portal_tracker.csv`).

## Outputs (in `--out`)

| file | what |
|---|---|
| `<input>_contacts.xlsx` | copy of the input with the contact columns added (original never modified) |
| `summary.md` | hit rates by division and source, athlete vs. agency emails, most common agencies |
| `run_log.csv` | one line per request: time, row, stage, URL, status, cache hit, result |
| `linkedin_queue.csv` | athletes still without email; no-contact athletes first; status per search |
| `social_handles_for_provider.csv` | one handle per row with a platform column, for a creator-data provider |
| `opendorse_targets.csv` | Opendorse outreach list in send order, with waves and tracker columns |
| `state.db` | checkpointed per-row state (resume point) |

Added columns: `best_contact_method`, `best_contact_value`, `email`, `email_alt`, `email_owner`,
`email_source`, `linkedin_url`, `linkedin_confidence`, `opendorse_url`, `opendorse_confidence`,
`instagram_status`, `x_status`, `instagram_handle_used`, `x_handle_used`, `rep_handle`, `phone`,
`flags`, `contact_notes`, `sources_checked`, `checked_at`.

## How each stage works

| stage | what it reads | pace |
|---|---|---|
| 0 clean | the input file: names (Jr./II/III), previous schools, handles, duplicates, common names | local |
| 1 bio pages | each roster bio page (finds it on the roster page when `bio_url` is missing). Site header/footer/nav are stripped and links that appear on many bios of one school (school accounts) are dropped. Extracts handles, Opendorse links, link-in-bio and personal sites, LinkedIn, emails, rep handles, eligibility hints, contact phone numbers | 1 req/s per host, robots.txt honored |
| 2 sites | link-in-bio pages and personal sites, plus one or two same-site contact pages. `mailto:`, plain-text and Cloudflare-protected emails | 1 req/s per host (2 s for Linktree/Beacons) |
| 3 Opendorse | links found in stages 1–2 (short links resolved), then `opendorse.com/profile/first-last[-suffix]`. A redirect to the homepage = no profile. Title `Name, Position, Team - NIL Profile - Opendorse` is checked: team = current or previous school → `verified`; no team → `possible` (rejected for common names); other school or other sport → rejected and noted | 1 req / 2 s |
| 4 Instagram / X | logged-out public profile pages in a clean browser, never a personal session or internal API. Status, bio emails, "business inquiries: @rep" | 20–60 s random, 300/day/platform |
| 5 LinkedIn | search results page only, verified from the result card (school, previous school, hometown) | 45–120 s random, **hard cap 50/day** |

Stop rules: any bot check, CAPTCHA, login wall, "unusual activity" or rate-limit page stops that
stage (school sites: that one host is skipped) and is reported. Nothing tries to get around them.
25 consecutive request errors stop the run. Emails are never guessed or constructed.

## Tests

```bash
python -m pytest -q tests
```
