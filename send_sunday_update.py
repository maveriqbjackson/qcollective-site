#!/usr/bin/env python3
"""
THE Q COLLECTIVE — SUNDAY UPDATE SENDER
Runs in GitHub Actions (.github/workflows/sunday-update.yml).

Modes (set by the workflow):
  confirm  Every hour. Sends each new sign-up their first email:
             - a WELCOME (no action needed) in normal times, or
             - a CONFIRMATION (they must press a button) when the database has
               switched confirmation back on because sign-ups are flooding in.
           Also keeps Supabase awake so the free plan doesn't pause it.
  recap    Sunday evening. Sends first emails, then the weekly Sunday Update
           to every active subscriber. Saves what it reported so next week
           can say what moved.
  test     Manual only. Builds this week's recap and sends it to TEST_TO
           (team@theqcollective.org and Mav's Proton) and nobody else. Changes nothing.
  samples  Manual only. Sends one copy of the welcome, confirmation and reminder
           emails to TEST_TO and nobody else. Changes nothing.
  remind   Manual only. Sends ONE "please confirm" email to people who signed
           up, were sent a confirmation, and never pressed it. Each address
           gets it once, ever (reminder_sent in the database).

Safety:
  • Missing secrets -> prints a note and exits 0. Never fails a run.
  • The recap can only go out once every 5 days, even if the workflow is
    re-run by hand (set FORCE=1 to override on purpose).
  • First ever recap records a baseline, so nobody gets a fake list of
    "changes."

Secrets: SUPABASE_URL, SUPABASE_SERVICE_KEY, RESEND_API_KEY
"""

import datetime as dt
import base64
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import podcast_lib
import hq_outbox

SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SERVICE_KEY  = os.environ.get("SUPABASE_SERVICE_KEY") or ""
RESEND_KEY   = os.environ.get("RESEND_API_KEY") or ""
MODE         = (os.environ.get("MODE") or "confirm").strip().lower()
FORCE        = (os.environ.get("FORCE") or "").strip() in ("1", "true", "yes")
# Test and "needs you" emails go to both team@ and Mav's own inbox, so a missing team@ email never blocks an approval.
TEST_TO      = os.environ.get("TEST_TO") or "team@theqcollective.org,maveriqbjackson@proton.me"
SEND_FROM    = os.environ.get("SEND_FROM") or "The Q Collective <noreply@auth.theqcollective.org>"
REPLY_TO     = os.environ.get("REPLY_TO") or "team@theqcollective.org"
SITE         = (os.environ.get("SITE_URL") or "https://theqcollective.org").rstrip("/")
STATE        = (os.environ.get("STATE") or "CO").strip()
# Audio version of the recap (Cloudflare Workers AI voice). Off for subscribers until SUNDAY_AUDIO=1;
# test runs always try it when the token is there, so Mav can hear it before it goes live.
CF_AI_TOKEN  = os.environ.get("CF_AI_TOKEN") or ""
CF_ACCOUNT   = os.environ.get("CF_ACCOUNT_ID") or ""
SUNDAY_AUDIO = (os.environ.get("SUNDAY_AUDIO") or "").strip() in ("1", "true", "yes")

# CAN-SPAM requires a real postal address in every recap.
POSTAL = ["The Q Collective", "6212 E Pine Ln, Unit 2159", "Parker, CO 80138"]

# Every new subscriber gets the founder's direct line in their welcome email.
FOUNDER_PHONE = "(303) 385-9063"
FOUNDER_TEL = "+13033859063"

# Dates shown under "Dates to know". Only upcoming ones inside the next
# 75 days appear, so old dates fall off on their own. Add new ones here.
DATES = [
    ("2026-10-12", "Colorado mail ballots start going out"),
    ("2026-11-03", "Election Day in Colorado"),
    ("2027-01-11", "The 2027 legislative session opens"),
]

# ---------------------------------------------------------------------------
# THIS WEEK'S FEATURE: one short piece in every Sunday Update, so the email is
# worth opening even when the legislature is out of session. It rotates by week:
#   week 1  Champion spotlight   (an Accountability Champion and why they earned it)
#   week 2  A law you may have missed (an enacted bill tied to the seven pillars)
#   week 3  Your move            (one practical civic tip, from the list below)
# Everything comes from our own published data or the list below. Nothing is
# made up at send time. Edit or add tips here; they rotate in order.
CIVIC_TIPS = [
    ("Know your two lawmakers",
     "Every Coloradan has one State Representative and one State Senator. Look yours up by address, "
     "then check both of their Q Scores.", "find-officials.html"),
    ("Speak up on a bill",
     "Committee hearings at the Colorado Capitol take public testimony, in person or remotely. When a bill "
     "you care about is scheduled, sign up to testify through the legislature's website.", "https://leg.colorado.gov"),
    ("Write the email that gets read",
     "Short and specific works best: the bill number, your town, and one sentence on how it touches your life. "
     "Send it to both of your lawmakers.", "find-officials.html"),
    ("The off-season isn't off",
     "Between sessions, interim committees study issues and recommend bills for next year. Their meetings are "
     "public and posted on the legislature's website.", "https://leg.colorado.gov"),
    ("Follow a bill",
     "Every bill page on our site has a Follow button. You'll get an email the moment that bill moves.", "hub.html"),
    ("Make sure your ballot finds you",
     "Moved, changed your name, or didn't get a ballot? Check and update your voter registration at "
     "GoVoteColorado.gov. Colorado also lets you register and vote in person right up through Election Day.",
     "https://www.govotecolorado.gov"),
    ("Check the math yourself",
     "Every Q Score shows what lifted it and what held it back. Same rubric, same weights, for all 100 lawmakers.",
     "how-q-scores-work.html"),
    ("Read a bill number like a pro",
     "HB means it started in the House, SB in the Senate. The 2027 session opens January 11 and runs up to "
     "120 days, so watch for new numbers starting then.", "hub.html"),
]

# Subjects that line up with the seven pillars (Health, Income, Family, Housing,
# Food, Economic Opportunity, Protection from Disruption).
PILLAR_SUBJECTS = ("Housing", "Health Care & Health Insurance", "Public Health", "Children & Domestic Matters",
                   "Human Services", "Labor & Employment", "Business & Economic Development", "Agriculture",
                   "Insurance", "Fiscal Policy & Taxes", "Education & School Finance (Pre & K-12)")

# A personal note: write it in data/sunday_note.txt (the GitHub web editor is fine).
# It goes out at the top of the next Sunday Update, signed "mav QBJ", and the file
# is cleared after it sends. Lines starting with # are instructions and never sent.
NOTE_FILE = os.path.join("data", "sunday_note.txt")
NOTE_TEMPLATE = ("# A NOTE FROM MAV for the next Sunday Update.\n"
                 "# Write your note below these # lines. Blank lines start new paragraphs.\n"
                 "# It goes out at the top of the next Sunday Update, signed \"mav QBJ\",\n"
                 "# and this file clears itself after it sends. Leave it empty to skip a week.\n")

TZ = ZoneInfo("America/Denver")
STATE_FILE = os.path.join("data", "sunday_state.json")
CHAMPION = 80


def log(m):
    print("[sunday] " + m, flush=True)


def err(m):
    # Shows up as a red note on the run's page in GitHub Actions.
    print("::error title=Sunday Update::" + m.replace("\n", " "), flush=True)


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------
def _req(url, method="GET", headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = dict(headers or {})
    # Resend's firewall rejects Python's default User-Agent (Cloudflare 1010).
    headers.setdefault("User-Agent", "TheQCollective/1.0 (+https://theqcollective.org)")
    r = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=40) as resp:
            raw = resp.read().decode() or "null"
            try:
                return json.loads(raw)
            except Exception:
                return raw
    except urllib.error.HTTPError as e:
        err("HTTP %s on %s :: %s" % (e.code, url.split("?")[0], e.read().decode()[:300]))
        return None
    except Exception as e:
        err("request failed: %s" % e)
        return None


def sb(path, method="GET", body=None, prefer=None):
    h = {"apikey": SERVICE_KEY, "Authorization": "Bearer " + SERVICE_KEY,
         "Content-Type": "application/json"}
    if prefer:
        h["Prefer"] = prefer
    return _req(SUPABASE_URL + "/rest/v1/" + path, method, h, body)


def send_email(to, subject, html_body, text_body, token=None, scheduled_at=None):
    headers = {}
    if token:
        unsub = f"{SITE}/sunday.html?do=unsubscribe&token={urllib.parse.quote(token)}"
        headers["List-Unsubscribe"] = f"<{unsub}>, <mailto:{REPLY_TO}?subject=unsubscribe>"
    payload = {"from": SEND_FROM, "to": [a.strip() for a in str(to).split(",") if a.strip()], "reply_to": REPLY_TO,
               "subject": subject, "html": html_body, "text": text_body}
    if headers:
        payload["headers"] = headers
    if scheduled_at:
        # Resend holds the email and delivers it at this time (ISO 8601 with offset).
        payload["scheduled_at"] = scheduled_at
    res = _req("https://api.resend.com/emails", "POST",
               {"Authorization": "Bearer " + RESEND_KEY, "Content-Type": "application/json"},
               payload)
    global LAST_EMAIL_ID
    LAST_EMAIL_ID = res.get("id", "") if isinstance(res, dict) else ""
    hq_outbox.record(payload["to"], subject + (f" (scheduled for {scheduled_at})" if scheduled_at else ""), html_body, SEND_FROM,
                     ok=bool(res), error=None if res else "Resend refused it (see the run log)", ref=LAST_EMAIL_ID or None,
                     via="The Q Collective (GitHub: Sunday update)")
    return bool(res)


LAST_EMAIL_ID = ""


def delivery_status(email_id):
    """What the mail service says happened to one email: delivered, bounced, delayed..."""
    if not email_id:
        return "no id returned"
    r = urllib.request.Request("https://api.resend.com/emails/" + email_id,
                               headers={"Authorization": "Bearer " + RESEND_KEY,
                                        "User-Agent": "TheQCollective/1.0 (+https://theqcollective.org)"})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return str(json.loads(resp.read().decode()).get("last_event") or "unknown")
    except urllib.error.HTTPError as e:
        return "status not readable (HTTP %s %s)" % (e.code, e.read().decode("utf-8", "ignore")[:120])
    except Exception as e:
        return "status not readable (%s)" % e


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------
def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def snapshot():
    """Everything the recap reports on, pulled from this week's engine output."""
    co = load_json(os.path.join("data", f"{STATE}.json"), {}) or {}
    bills_doc = load_json(os.path.join("data", f"{STATE}_bills.json"), {}) or {}
    health = load_json(os.path.join("data", "health.json"), {}) or {}

    people = {}
    for l in co.get("legislators", []):
        # New members with no score yet, and returning members still showing last session's
        # score, stay out of the weekly numbers until they have a real score this session.
        if l.get("score") is None or l.get("carried"):
            continue
        people[str(l.get("id"))] = {
            "name": l.get("name", ""),
            "senate": "Senate" in (l.get("chamber") or ""),
            "party": l.get("party") or "",
            "district": str(l.get("district") or ""),
            "score": int(l.get("score") or 0),
        }

    bills = bills_doc.get("bills", bills_doc) if isinstance(bills_doc, dict) else bills_doc
    if isinstance(bills, dict):
        bills = list(bills.values())
    bill_map = {}
    for b in bills or []:
        n = str(b.get("number") or "").strip()
        if n:
            bill_map[n] = {"status": (b.get("status") or "").strip(),
                           "title": (b.get("title") or "").strip()}

    # last_success = the last time the engine finished cleanly. Older health files
    # only had last_run, which meant the same thing whenever ok was true.
    last_good = (health.get("last_success")
                 or (health.get("last_run") if health.get("ok", True) else "")
                 or co.get("updated") or "")
    return {"people": people, "bills": bill_map,
            "last_run": last_good,
            "run_ok": bool(health.get("ok", True))}


def parse_stamp(s):
    """'September 27, 2026 at 3:33 PM MDT' -> datetime in Mountain time, or None."""
    try:
        core = " ".join(str(s).split()[:6])          # drop the trailing time-zone word
        return dt.datetime.strptime(core, "%B %d, %Y at %I:%M %p").replace(tzinfo=TZ)
    except Exception:
        return None


def date_only(s):
    return str(s or "").split(" at ")[0].strip()


def is_fresh(now):
    """True when the engine finished cleanly within the last three days.
    The engine runs Sunday midday and this goes out Sunday evening, but GitHub
    can start either one hours late, so 'same calendar day' is too strict."""
    if not now.get("run_ok", True):
        return False
    when = parse_stamp(now.get("last_run"))
    if not when:
        return True     # can't tell; don't cry wolf
    return (dt.datetime.now(TZ) - when) <= dt.timedelta(days=3)


def read_note():
    try:
        with open(NOTE_FILE, encoding="utf-8") as fh:
            raw = fh.read()
    except Exception:
        return []
    text = "\n".join(l.rstrip() for l in raw.splitlines() if not l.lstrip().startswith("#")).strip()
    if not text:
        return []
    paras = [" ".join(p.split()) for p in text.split("\n\n") if p.strip()]
    return paras


def clear_note():
    try:
        with open(NOTE_FILE, "w", encoding="utf-8") as fh:
            fh.write(NOTE_TEMPLATE)
    except Exception as e:
        log(f"could not clear the note file: {e}")


def weekly_feature(today):
    """(heading, lines) for this week's feature, or None if the data isn't there."""
    week = today.isocalendar()[1]
    kind, turn = week % 3, week // 3
    co = load_json(os.path.join("data", f"{STATE}.json"), {}) or {}

    if kind == 0:
        champs = sorted([l for l in co.get("legislators", []) if (l.get("score") or 0) >= CHAMPION],
                        key=lambda l: str(l.get("id")))
        if champs:
            c = champs[turn % len(champs)]
            senate = "Senate" in (c.get("chamber") or "")
            who = f"{'Sen.' if senate else 'Rep.'} {c.get('name', '')}, {'SD' if senate else 'HD'} {c.get('district', '')}"
            why = (c.get("why") or "").strip()
            lines = [f"{who}, scored {c.get('score')} out of 100."]
            if why:
                lines.append(why)
            lines.append(f"{SITE}/legislator.html?state={STATE}&id={c.get('id')}")
            return ("CHAMPION SPOTLIGHT", lines)
        kind = 1

    if kind == 1:
        doc = load_json(os.path.join("data", f"{STATE}_bills.json"), {}) or {}
        bills = doc.get("bills", doc) if isinstance(doc, dict) else doc
        bills = list(bills.values()) if isinstance(bills, dict) else (bills or [])
        # Prefer laws our engine itself singled out as pillar-advancing in a legislator's
        # score explanation: those are the ones with real reach.
        cited = set(re.findall(r"\b(?:HB|SB)\d{3,4}\b", " ".join(l.get("why") or "" for l in co.get("legislators", []))))
        pool = sorted([b for b in bills
                       if b.get("status") == "Passed/Enacted"
                       and (not cited or b.get("number") in cited)
                       and str(b.get("number", "")).startswith(("HB", "SB"))
                       and b.get("description")
                       and any(sj in PILLAR_SUBJECTS for sj in (b.get("subjects") or []))
                       and "revisor" not in (b.get("title") or "").lower()],
                      key=lambda b: str(b.get("number")))
        if pool:
            b = pool[(turn * 37) % len(pool)]          # steps through the list without repeating for a long time
            prime = [sp.get("name") for sp in (b.get("sponsors") or []) if sp.get("primary") and sp.get("name")]
            lines = [f"{b['number']}: {b.get('title', '').strip()}", b["description"].strip()]
            if prime:
                lines.append("Prime sponsors: " + ", ".join(prime[:4]) + (" and others" if len(prime) > 4 else "") + ".")
            try:
                when = dt.date.fromisoformat(str(b.get("status_date"))).strftime("%B %-d, %Y")
                lines.append(f"Final action: {when}.")
            except Exception:
                pass
            lines.append(f"{SITE}/bill.html?state={STATE}&number={urllib.parse.quote(str(b['number']))}")
            return ("A LAW YOU MAY HAVE MISSED", lines)

    t, body, link = CIVIC_TIPS[turn % len(CIVIC_TIPS)]
    return ("YOUR MOVE THIS WEEK", [t + ".", body, link if link.startswith("http") else f"{SITE}/{link}"])


def title_for(p):
    pre = "Sen." if p["senate"] else "Rep."
    dist = ("SD " if p["senate"] else "HD ") + p["district"]
    return f"{pre} {p['name']}", dist


def avg(xs):
    return round(sum(xs) / len(xs), 1) if xs else 0.0


PARTY_NAMES = {"D": "Democrats", "R": "Republicans", "I": "Independents",
               "U": "Unaffiliated", "L": "Libertarians", "G": "Greens"}


def build_recap(now, prev, today):
    """Returns (subject, sections) where sections is a list of (heading, [lines]).
    Lines are plain text; the HTML renderer escapes them."""
    P = now["people"]
    scores = [p["score"] for p in P.values()]
    house = [p for p in P.values() if not p["senate"]]
    senate = [p for p in P.values() if p["senate"]]

    sections = []

    # ---- freshness -------------------------------------------------------
    fresh = is_fresh(now)
    last_good = date_only(now["last_run"])
    # ---- what moved ------------------------------------------------------
    moved, new_champs, lost_champs, bill_moves = [], [], [], []
    if prev:
        ps = prev.get("scores", {})
        for pid, p in P.items():
            if pid in ps and ps[pid] != p["score"]:
                moved.append((p, ps[pid], p["score"]))
                if p["score"] >= CHAMPION > ps[pid]:
                    new_champs.append(p)
                if ps[pid] >= CHAMPION > p["score"]:
                    lost_champs.append(p)
        pb = prev.get("bills", {})
        for n, b in now["bills"].items():
            if n in pb and pb[n] != b["status"]:
                bill_moves.append((n, b["title"], pb[n], b["status"]))
            elif n not in pb:
                bill_moves.append((n, b["title"], "", b["status"] or "Introduced"))

    head = []
    if not fresh:
        # Say it plainly, and never claim the engine checked anything this week.
        head.append("We hit a mild glitch refreshing the scores this week, and we're on it.")
        if last_good:
            head.append(f"Everything below is from our last completed update on {last_good}. "
                        f"Nothing is lost, and the scores will refresh as soon as the fix is in.")
        if today.month >= 6:
            head.append("The legislature is out of session, so the record rarely moves this time of year.")
    elif moved or bill_moves:
        head.append(f"{len(moved)} score change{'s' if len(moved) != 1 else ''} and "
                    f"{len(bill_moves)} bill update{'s' if len(bill_moves) != 1 else ''} this week.")
    else:
        head.append(f"Our engine checked all {len(P)} members of the Colorado General Assembly "
                    f"and found no changes this week.")
        if today.month >= 6:
            head.append("That's expected. The legislature is out of session, so the record "
                        "holds steady until the next session opens in January.")
    if fresh and last_good:
        head.append(f"Scores last updated {last_good}.")
    sections.append(("THE HEADLINE", head))

    note = read_note()
    if note:
        sections.append(("A NOTE FROM MAV", note + ["mav QBJ"]))
    feat = weekly_feature(today)
    if feat:
        sections.append(feat)

    if moved:
        lines = []
        for p, old, new in sorted(moved, key=lambda x: -abs(x[2] - x[1]))[:10]:
            t, d = title_for(p)
            arrow = "up" if new > old else "down"
            lines.append(f"{t}, {d}: {old} to {new} ({arrow} {abs(new - old)})")
        if len(moved) > 10:
            lines.append(f"...plus {len(moved) - 10} more on the Hub.")
        sections.append(("WHAT MOVED", lines))

    if new_champs or lost_champs:
        lines = []
        for p in new_champs:
            t, d = title_for(p)
            lines.append(f"New Champion: {t}, {d}, now at {p['score']}")
        for p in lost_champs:
            t, d = title_for(p)
            lines.append(f"Dropped below 80: {t}, {d}, now at {p['score']}")
        sections.append(("CHAMPION WATCH", lines))

    if bill_moves:
        lines = []
        for n, title, old, new in bill_moves[:8]:
            label = f"{n}" + (f" ({title})" if title else "")
            lines.append(f"{label}: {old + ' to ' if old else ''}{new}")
        if len(bill_moves) > 8:
            lines.append(f"...plus {len(bill_moves) - 8} more on the Hub.")
        sections.append(("BILLS ON THE MOVE", lines))

    # ---- scoreboard ------------------------------------------------------
    board = [f"Statewide average: {avg(scores)} out of 100", "",
             "By chamber:",
             f"- Senate ({len(senate)} members): {avg([p['score'] for p in senate])}",
             f"- House ({len(house)} members): {avg([p['score'] for p in house])}", "",
             "By party:"]
    parties = {}
    for p in P.values():
        parties.setdefault(p["party"] or "?", []).append(p["score"])
    for code, xs in sorted(parties.items(), key=lambda kv: -len(kv[1])):
        board.append(f"- {PARTY_NAMES.get(code, code)} ({len(xs)} members): {avg(xs)}")

    # majority note, computed so it stays true after any election
    def majority(group):
        c = {}
        for p in group:
            c[p["party"]] = c.get(p["party"], 0) + 1
        top = max(c.items(), key=lambda kv: kv[1]) if c else ("", 0)
        return top[0] if top[1] * 2 > len(group) else ""
    mh, ms = majority(house), majority(senate)
    if mh and mh == ms and len(parties) > 1:
        board += ["", f"A note on the party gap: {PARTY_NAMES.get(mh, mh)} hold the majority in "
                      f"both chambers, and majority members sponsor and pass more bills. That lifts "
                      f"the sponsorship and impact parts of the score. The rubric is the same for all "
                      f"{len(P)} members. It measures results on the seven pillars that keep a life "
                      f"stable, not party labels."]
    sections.append(("THE SCOREBOARD", board))

    # ---- champions -------------------------------------------------------
    champs = sorted([p for p in P.values() if p["score"] >= CHAMPION], key=lambda p: -p["score"])
    lines = [f"{len(champs)} legislator{'s' if len(champs) != 1 else ''} at 80 or higher:"]
    for i, p in enumerate(champs, 1):
        t, d = title_for(p)
        lines.append(f"{i}. {t}, {d}: {p['score']}")
    close = sorted([p for p in P.values() if 75 <= p["score"] < CHAMPION], key=lambda p: -p["score"])
    if close:
        near = [", ".join(title_for(p)) for p in close if p["score"] == close[0]["score"]]   # everyone tied, never just one
        lines.append(f"Closest to the line, at {close[0]['score']}: {'; '.join(near)}.")
    sections.append(("THE ACCOUNTABILITY CHAMPIONS", lines))

    # ---- session numbers -------------------------------------------------
    # Only House and Senate bills can become law. Resolutions and memorials are left out: counting them made
    # this say 501 laws instead of 435 until Dec 24, 2026.
    st = {}
    for n, b in now["bills"].items():
        if n[:2] in ("HB", "SB"):
            st[b["status"]] = st.get(b["status"], 0) + 1
    total = sum(st.values())
    if total:
        law = st.get("Passed/Enacted", 0)
        failed = st.get("Failed", 0)
        vetoed = st.get("Vetoed", 0)
        other = total - law - failed - vetoed
        lines = [f"{total} bills introduced:",
                 f"- {law} signed into law ({round(100 * law / total)}%)",
                 f"- {failed} failed",
                 f"- {vetoed} vetoed"]
        if other:
            lines.append(f"- {other} {'more did not become law by the end of the session' if today.month >= 6 else 'still in play'}")
        sections.append(("THE SESSION BY THE NUMBERS", lines))

    # ---- dates -----------------------------------------------------------
    upcoming = []
    for ds, what in DATES:
        d = dt.date.fromisoformat(ds)
        if today <= d <= today + dt.timedelta(days=75):
            upcoming.append(f"{d.strftime('%A, %B %-d')}: {what}")
    if upcoming:
        sections.append(("DATES TO KNOW", upcoming))

    sections.append(("LOOK UP YOUR LAWMAKERS", ["Look up your own House and Senate members: what they scored, "
                                   "what lifted them, and what held them back.", SITE]))

    subject = f"The Sunday Update: {today.strftime('%B %-d')}"
    if new_champs:
        subject += f" | {len(new_champs)} new Champion{'s' if len(new_champs) != 1 else ''}"
    elif moved:
        subject += f" | {len(moved)} score change{'s' if len(moved) != 1 else ''}"
    return subject, sections


# --------------------------------------------------------------------------
# audio version
# --------------------------------------------------------------------------
def audio_script(today, sections):
    """What the voice reads: the same recap, minus links, in plain spoken sentences."""
    # Mav's own opening (podcast/intro.mp3) plays first and ends with "Here's what moved this week",
    # so the voice picks up from there. Without it, the voice introduces the show itself.
    if os.path.exists(podcast_lib.INTRO):
        out = [f"For the week of {today.strftime('%B %-d')}."]
    else:
        out = [f"This is Power Back Weekly, the Sunday Update from The Q Collective, for the week of {today.strftime('%B %-d')}."]
    for h, lines in sections:
        said = [ln for ln in lines if ln and not ln.startswith("http")]
        if not said:
            continue
        out.append(h.strip().rstrip(":").capitalize() + ".")
        for ln in said:
            ln = ln.strip().lstrip("•-– ").strip()
            out.append(ln if ln.endswith((".", "!", "?")) else ln + ".")
    out.append("That's Power Back Weekly for this week. Every vote and every link is at the q collective dot org, "
               "and the show is free wherever you get your podcasts. "
               "Thanks for being here. The record was always public. Now you can actually hear it.")
    text = " ".join(out).replace("maveriQ", "Maverick").replace("Q Score", "Q score")
    return text


def make_audio(today, sections):
    """Returns the public URL of this week's mp3, or None. Saves to audio/sunday/YYYY-MM-DD.mp3 (committed by the workflow)."""
    if not (CF_AI_TOKEN and CF_ACCOUNT):
        log("audio: no CF_AI_TOKEN / CF_ACCOUNT_ID; skipping the audio version.")
        return None
    return audio_from(audio_script(today, sections), today)


def audio_from(text, today):
    chunks, rest = [], text
    while rest:
        cut = len(rest) if len(rest) <= 1800 else max(rest.rfind(". ", 0, 1800) + 1, 900)
        chunks.append(rest[:cut].strip()); rest = rest[cut:].strip()
    audio = b""
    for c in chunks:
        r = urllib.request.Request(
            f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/@cf/deepgram/aura-1",
            data=json.dumps({"text": c, "speaker": "asteria", "encoding": "mp3"}).encode(), method="POST",
            headers={"Authorization": "Bearer " + CF_AI_TOKEN, "Content-Type": "application/json", "User-Agent": "QCollective-sunday/1.0"})
        try:
            with urllib.request.urlopen(r, timeout=90) as resp:
                body, ct = resp.read(), resp.headers.get("content-type", "")
        except Exception as e:
            log(f"audio: Cloudflare said no ({e}); sending without audio.")
            return None
        if "json" in ct:
            j = json.loads(body.decode() or "{}")
            b64 = (j.get("result") or {}).get("audio") if isinstance(j.get("result"), dict) else j.get("result")
            if not isinstance(b64, str):
                log("audio: no audio came back; sending without audio.")
                return None
            body = base64.b64decode(b64)
        audio += body
    os.makedirs("audio/sunday", exist_ok=True)
    name = f"audio/sunday/{today.isoformat()}.mp3"
    body = name + ".body.mp3"
    with open(body, "wb") as f:
        f.write(audio)
    # Mav's opening first, then the voice, leveled to podcast loudness.
    podcast_lib.stitch(body, name)
    os.remove(body)
    mins = max(1, round(podcast_lib.seconds(name) / 60))
    log(f"audio: saved {name} ({len(audio)//1024} KB, about {mins} min)")
    return f"{SITE}/{name}", mins


# --------------------------------------------------------------------------
# an episode that couldn't be read yet (Cloudflare's free AI allowance runs out some days, and resets at
# 5 PM Mountain). The script waits here, and the hourly run keeps trying until the episode is made.
# --------------------------------------------------------------------------
PENDING_FILE = os.path.join("data", "sunday_audio_pending.json")


def episode_words(shown, subject, sections):
    heads = [h.strip().rstrip(":").capitalize() for h, ln in sections if ln and h.strip() not in ("LOOK UP YOUR LAWMAKERS",)]
    return (f"Week of {shown.strftime('%B %-d, %Y')}" + (f": {subject.split('|', 1)[1].strip()}" if "|" in subject else ""),
            "This week on Power Back Weekly: " + "; ".join(heads[:5]).lower() + ". Every vote and link is at theqcollective.org.")


def publish_episode(shown, title, summary, script, email=True):
    pod = podcast_lib.load()
    eid = f"weekly-{shown.isoformat()}"
    podcast_lib.add_episode(pod, eid=eid, kind="weekly", title=title, date=shown.isoformat(), summary=summary,
                            audio_path=f"audio/sunday/{shown.isoformat()}.mp3", script=script)
    podcast_lib.save(pod)
    log(f"podcast: {eid} is in the Power Back Weekly feed.")
    ep = next((x for x in pod["episodes"] if x["id"] == eid), None)
    if ep and email:
        podcast_lib.email_new_episode(ep, only_episode_only=True)  # Sunday Update readers already have it


def save_pending(items):
    with open(PENDING_FILE, "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=1, ensure_ascii=False)


def make_waiting_episodes():
    """Runs every hour. Makes any Sunday episode still waiting for its audio, one per run."""
    items = load_json(PENDING_FILE) or []
    now = dt.datetime.now(TZ)
    for it in list(items):
        if it.get("not_before") and now < dt.datetime.fromisoformat(it["not_before"]):
            continue
        shown = dt.date.fromisoformat(it["date"])
        if audio_from(it["script"], shown):
            publish_episode(shown, it["title"], it["summary"], it["script"], email=it.get("email", True))
            items.remove(it)
            save_pending(items)
        elif not it.get("told") and now - dt.datetime.fromisoformat(it["since"]) > dt.timedelta(hours=12):
            note = (f"The Sunday episode for {shown.strftime('%B %-d')} still has no audio. The email went out on time. "
                    "The usual reason is Cloudflare's free AI allowance being used up. This keeps trying every hour, "
                    "and the allowance resets at 5 PM Mountain.")
            if send_email(TEST_TO, "Needs you: this Sunday's episode isn't made yet",
                          f'<div style="font-family:Georgia,serif;font-size:15px;line-height:1.6;color:#2a3242;">{html.escape(note)}</div>', note):
                it["told"] = True
                save_pending(items)
        return


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------
def render_text(today, sections, token, audio=None):
    unsub = f"{SITE}/sunday.html?do=unsubscribe&token={token}"
    out = ["THE SUNDAY UPDATE", f"Week of {today.strftime('%B %-d, %Y')}", ""]
    if audio:
        out += [f"Listen instead (about {audio[1]} min): {audio[0]}", ""]
    for h, lines in sections:
        out += [h] + lines + [""]
    out += ["Thanks for being here. The record was always public. Now you can actually read it.", "",
            "The Q Collective Team", REPLY_TO, f"Founder direct: {FOUNDER_PHONE}", "", "---"] + POSTAL + [
            "", "You're getting this because you signed up for the Sunday Update at theqcollective.org.",
            f"Unsubscribe: {unsub}"]
    return "\n".join(out)


def render_html(today, sections, token, audio=None):
    unsub = f"{SITE}/sunday.html?do=unsubscribe&token={urllib.parse.quote(token)}"
    body = ""
    for h, lines in sections:
        body += (f'<tr><td style="padding:22px 30px 0;"><div style="font-family:Helvetica,Arial,sans-serif;'
                 f'font-size:11px;letter-spacing:2px;color:#B8962E;font-weight:bold;">{html.escape(h)}</div>')
        for ln in lines:
            if not ln:
                body += '<div style="height:8px;"></div>'
                continue
            txt = html.escape(ln)
            if ln.startswith("http"):
                txt = f'<a href="{html.escape(ln)}" style="color:#122848;font-weight:bold;">{txt.replace("https://", "")}</a>'
            body += (f'<div style="font-family:Georgia,serif;font-size:15px;line-height:1.6;'
                     f'color:#2a3242;margin-top:4px;">{txt}</div>')
        body += "</td></tr>"
    listen = (f'<tr><td style="padding:20px 30px 0;"><a href="{html.escape(audio[0])}" style="display:inline-block;background:#f2efe8;border:1px solid #e4e0d6;border-radius:999px;padding:9px 16px;font-family:Helvetica,Arial,sans-serif;font-size:13px;font-weight:bold;color:#122848;text-decoration:none;">&#9654;&nbsp; Listen instead &middot; about {audio[1]} min</a></td></tr>') if audio else ""
    return f"""<table width="100%" cellpadding="0" cellspacing="0" style="background:#f2efe8;padding:28px 0;"><tr><td align="center">
<table width="560" cellpadding="0" cellspacing="0" style="max-width:560px;width:100%;background:#ffffff;border:1px solid #e4e0d6;border-radius:14px;overflow:hidden;">
<tr><td style="background:#122848;padding:22px 30px;"><span style="font-family:Georgia,serif;font-size:22px;font-weight:bold;color:#ffffff;">The Sunday Update</span><span style="float:right;font-family:Georgia,serif;font-size:26px;font-weight:bold;color:#B8962E;">Q</span><div style="font-family:Helvetica,Arial,sans-serif;font-size:10px;letter-spacing:2px;color:#B8962E;text-transform:uppercase;margin-top:4px;">Week of {today.strftime('%B %-d, %Y')}</div></td></tr>
{listen}{body}
<tr><td style="padding:26px 30px 24px;"><div style="font-family:Georgia,serif;font-size:15px;line-height:1.6;color:#2a3242;">Thanks for being here. The record was always public. Now you can actually read it.<br><br><b>The Q Collective Team</b><br><a href="mailto:{REPLY_TO}" style="color:#122848;">{REPLY_TO}</a><br>Founder direct: <a href="tel:{FOUNDER_TEL}" style="color:#122848;">{FOUNDER_PHONE}</a></div></td></tr>
<tr><td style="border-top:1px solid #e4e0d6;padding:18px 30px;"><p style="font-family:Helvetica,Arial,sans-serif;font-size:11px;line-height:1.6;color:#9aa0ae;margin:0;">Nonpartisan. Citizen-powered. One standard for everyone.<br>{"<br>".join(POSTAL)}<br><br>You're getting this because you signed up for the Sunday Update at theqcollective.org.<br><a href="{unsub}" style="color:#9aa0ae;">Unsubscribe</a></p></td></tr>
</table></td></tr></table>"""


def confirm_email(token):
    url = f"{SITE}/sunday.html?do=confirm&token={urllib.parse.quote(token)}"
    html_body = f"""<table width="100%" cellpadding="0" cellspacing="0" style="background:#f2efe8;padding:28px 0;font-family:Helvetica,Arial,sans-serif;"><tr><td align="center">
<table width="480" cellpadding="0" cellspacing="0" style="max-width:480px;width:100%;background:#ffffff;border:1px solid #e4e0d6;border-radius:14px;overflow:hidden;">
<tr><td style="background:#122848;padding:22px 30px;"><span style="font-family:Georgia,serif;font-size:22px;font-weight:bold;color:#ffffff;">The Q Collective</span><span style="float:right;font-family:Georgia,serif;font-size:26px;font-weight:bold;color:#B8962E;">Q</span></td></tr>
<tr><td style="padding:32px 30px 10px;">
<h1 style="font-family:Georgia,serif;font-size:21px;color:#122848;margin:0 0 12px;">One click and you're in</h1>
<p style="font-size:15px;line-height:1.6;color:#2a3242;margin:0 0 22px;">You signed up for the Sunday Update: every Sunday evening, what moved in the Colorado legislature that week, whose record changed, and the dates that matter. Confirm below and it'll start landing in your inbox.</p>
<table cellpadding="0" cellspacing="0"><tr><td style="background:#B8962E;border-radius:8px;"><a href="{url}" style="display:inline-block;padding:13px 30px;font-size:14px;font-weight:bold;color:#122848;text-decoration:none;">Confirm my subscription &rarr;</a></td></tr></table>
<div style="background:#f2efe8;border:1px solid #e4e0d6;border-radius:9px;padding:14px 16px;margin:24px 0 0;"><div style="font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#B8962E;font-weight:bold;">A direct line to our founder</div><div style="font-size:14px;line-height:1.6;color:#2a3242;margin-top:4px;">maveriQ B Jackson wants every subscriber to have a direct line. Call or text Mav at <a href="tel:{FOUNDER_TEL}" style="color:#122848;font-weight:bold;">{FOUNDER_PHONE}</a> with questions, concerns, ideas, or just to get to know the person behind The Q Collective.</div></div>
<p style="font-size:13px;line-height:1.6;color:#7a808f;margin:22px 0 22px;">Didn't sign up? Ignore this email and nothing else will be sent.</p>
</td></tr>
<tr><td style="border-top:1px solid #e4e0d6;padding:18px 30px;"><p style="font-size:11px;line-height:1.6;color:#9aa0ae;margin:0;">{"<br>".join(POSTAL)}</p></td></tr>
</table></td></tr></table>"""
    text = ("One click and you're in.\n\nYou signed up for the Sunday Update from The Q Collective. "
            f"Confirm here: {url}\n\n"
            f"A direct line to our founder: maveriQ B Jackson wants every subscriber to have a direct line. "
            f"Call or text Mav at {FOUNDER_PHONE} with questions, concerns, ideas, or just to get to know "
            f"the person behind The Q Collective.\n\nDidn't sign up? Ignore this email and nothing else will be sent.\n\n"
            + "\n".join(POSTAL))
    return html_body, text


def _shell(inner):
    return f"""<table width="100%" cellpadding="0" cellspacing="0" style="background:#f2efe8;padding:28px 0;font-family:Helvetica,Arial,sans-serif;"><tr><td align="center">
<table width="480" cellpadding="0" cellspacing="0" style="max-width:480px;width:100%;background:#ffffff;border:1px solid #e4e0d6;border-radius:14px;overflow:hidden;">
<tr><td style="background:#122848;padding:22px 30px;"><span style="font-family:Georgia,serif;font-size:22px;font-weight:bold;color:#ffffff;">The Q Collective</span><span style="float:right;font-family:Georgia,serif;font-size:26px;font-weight:bold;color:#B8962E;">Q</span></td></tr>
<tr><td style="padding:32px 30px 10px;">{inner}</td></tr>
<tr><td style="border-top:1px solid #e4e0d6;padding:18px 30px;"><p style="font-size:11px;line-height:1.6;color:#9aa0ae;margin:0;">{"<br>".join(POSTAL)}</p></td></tr>
</table></td></tr></table>"""


FOUNDER_BOX = (f'<div style="background:#f2efe8;border:1px solid #e4e0d6;border-radius:9px;padding:14px 16px;margin:24px 0 0;">'
               f'<div style="font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#B8962E;font-weight:bold;">A direct line to our founder</div>'
               f'<div style="font-size:14px;line-height:1.6;color:#2a3242;margin-top:4px;">maveriQ B Jackson wants every subscriber to have a direct line. '
               f'Call or text Mav at <a href="tel:{FOUNDER_TEL}" style="color:#122848;font-weight:bold;">{FOUNDER_PHONE}</a> with questions, concerns, ideas, '
               f'or just to get to know the person behind The Q Collective.</div></div>')
FOUNDER_TEXT = ("A direct line to our founder: maveriQ B Jackson wants every subscriber to have a direct line. "
                f"Call or text Mav at {FOUNDER_PHONE} with questions, concerns, ideas, or just to get to know "
                "the person behind The Q Collective.")

# The site's pop-up quotes this subject line so people can search for it.
# If you change it, change CONFIRM_SUBJECT in q-sunday.js to match.
CONFIRM_SUBJECT = "Confirm your Sunday Update"
WELCOME_SUBJECT = "Welcome to the Sunday Update"
REMIND_SUBJECT = "Please confirm your Sunday Update"


def welcome_email(token):
    """First email in normal times: they're already in, nothing to press."""
    unsub = f"{SITE}/sunday.html?do=unsubscribe&token={urllib.parse.quote(token)}"
    html_body = _shell(f"""
<h1 style="font-family:Georgia,serif;font-size:21px;color:#122848;margin:0 0 12px;">You're in</h1>
<p style="font-size:15px;line-height:1.6;color:#2a3242;margin:0 0 14px;">Thanks for signing up for the Sunday Update. There's nothing else to do. Every Sunday evening you'll get what moved in the Colorado legislature that week, whose record changed, and the dates that matter.</p>
<p style="font-size:15px;line-height:1.6;color:#2a3242;margin:0 0 4px;">Want to look around first? <a href="{SITE}/hub.html" style="color:#122848;font-weight:bold;">Open the Accountability Hub</a>.</p>
{FOUNDER_BOX}
<p style="font-size:13px;line-height:1.6;color:#7a808f;margin:22px 0 22px;">Didn't sign up, or changed your mind? <a href="{unsub}" style="color:#7a808f;">Unsubscribe here</a> and nothing else will be sent.</p>""")
    text = ("You're in.\n\nThanks for signing up for the Sunday Update from The Q Collective. There's nothing else to do. "
            "Every Sunday evening you'll get what moved in the Colorado legislature that week, whose record changed, "
            f"and the dates that matter.\n\nThe Accountability Hub: {SITE}/hub.html\n\n{FOUNDER_TEXT}\n\n"
            f"Didn't sign up, or changed your mind? Unsubscribe: {unsub}\n\n" + "\n".join(POSTAL))
    return html_body, text


def remind_email(token):
    """One-time nudge to people who were sent a confirmation and never pressed it."""
    url = f"{SITE}/sunday.html?do=confirm&token={urllib.parse.quote(token)}"
    html_body = _shell(f"""
<h1 style="font-family:Georgia,serif;font-size:21px;color:#122848;margin:0 0 12px;">Still want the Sunday Update?</h1>
<p style="font-size:15px;line-height:1.6;color:#2a3242;margin:0 0 14px;">This email address was signed up for the Sunday Update at theqcollective.org, and we never got a confirmation. We only want to write to people who asked us to.</p>
<p style="font-size:15px;line-height:1.6;color:#2a3242;margin:0 0 22px;">If that was you and you'd like it every Sunday evening (what moved in the Colorado legislature, whose record changed, and the dates that matter), press the button.</p>
<table cellpadding="0" cellspacing="0"><tr><td style="background:#B8962E;border-radius:8px;"><a href="{url}" style="display:inline-block;padding:13px 30px;font-size:14px;font-weight:bold;color:#122848;text-decoration:none;">Yes, send me the Sunday Update &rarr;</a></td></tr></table>
<p style="font-size:14px;line-height:1.6;color:#2a3242;margin:22px 0 22px;"><b>Didn't sign up?</b> Do nothing. This is the last email you'll get from us, and we're sorry for the interruption.</p>""")
    text = ("Still want the Sunday Update?\n\nThis email address was signed up for the Sunday Update at "
            "theqcollective.org, and we never got a confirmation. We only want to write to people who asked us to.\n\n"
            f"If that was you, confirm here: {url}\n\n"
            "Didn't sign up? Do nothing. This is the last email you'll get from us, and we're sorry for the interruption.\n\n"
            + "\n".join(POSTAL))
    return html_body, text


# --------------------------------------------------------------------------
def send_confirmations():
    """First email for every new sign-up. Already-active people (the normal case)
    get a welcome. People the database is holding for confirmation get the
    confirmation email."""
    pending = sb("sunday_subscribers?confirm_sent=eq.false&unsubscribed=eq.false"
                 "&select=id,email,token,confirmed,sunday,episodes") or []
    if not isinstance(pending, list):
        log("couldn't read the subscriber list (is Supabase paused?)")
        return
    welcomed = confirms = 0
    for s in pending:
        if s.get("confirmed") and s.get("sunday") is False:
            # Signed up on the podcast page for new-episode emails only.
            off = f"{SITE}/podcast.html?do=episodes-off&token={urllib.parse.quote(s['token'])}"
            h = _shell(f"""<p>You're in. Every time Power Back Weekly has a new episode, we'll send you one short email with the link.</p>
<p>Sundays: the week's record. Thursdays: our founder, in his own voice. Plus bonus episodes when something big moves.</p>
<p><a href="{SITE}/podcast.html">Listen to the latest &rarr;</a></p>
<p style="font-size:13px;color:#777">Changed your mind? <a href="{off}" style="color:#777">Stop these emails</a>.</p>""")
            t = f"You're in. Every time Power Back Weekly has a new episode, we'll email you the link.\n\nListen: {SITE}/podcast.html\n\nStop these emails: {off}\n"
            ok = send_email(s["email"], "You're on the list for Power Back Weekly", h, t)
        elif s.get("confirmed"):
            h, t = welcome_email(s["token"])
            ok = send_email(s["email"], WELCOME_SUBJECT, h, t, token=s["token"])
        else:
            h, t = confirm_email(s["token"])
            ok = send_email(s["email"], CONFIRM_SUBJECT, h, t)
        if ok:
            sb(f"sunday_subscribers?id=eq.{s['id']}", "PATCH", {"confirm_sent": True}, "return=minimal")
            if s.get("confirmed"): welcomed += 1
            else: confirms += 1
            time.sleep(0.6)
    log(f"first emails sent: {welcomed} welcome, {confirms} confirmation, of {len(pending)} waiting")


# Phone-company "email to text" addresses. An HTML email to these arrives as a
# garbled text message on someone's phone, so reminders skip them.
SMS_GATEWAYS = ("vtext.com", "txt.att.net", "tmomail.net", "messaging.sprintpcs.com", "vzwpix.com", "mms.att.net")


def send_reminders():
    rows = sb("sunday_subscribers?confirmed=eq.false&unsubscribed=eq.false&confirm_sent=eq.true"
              "&reminder_sent=eq.false&select=id,email,token&order=id&limit=200")
    if not isinstance(rows, list):
        log("couldn't read the subscriber list; no reminders sent.")
        return False
    sent = skipped = 0
    for s in rows:
        if s["email"].lower().rsplit("@", 1)[-1] in SMS_GATEWAYS:
            skipped += 1
            continue
        h, t = remind_email(s["token"])
        if send_email(s["email"], REMIND_SUBJECT, h, t):
            sb(f"sunday_subscribers?id=eq.{s['id']}", "PATCH", {"reminder_sent": True}, "return=minimal")
            sent += 1
            time.sleep(0.6)
    log(f"reminders sent: {sent}/{len(rows)} (skipped {skipped} phone text-message addresses)")
    print(f"::notice title=Sunday Update reminders::{sent} sent, {skipped} skipped, {len(rows) - sent - skipped} failed", flush=True)
    return sent > 0 or not rows


def save_state(now, today):
    os.makedirs("data", exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump({"last_sent": today.isoformat(),
                   "scores": {k: v["score"] for k, v in now["people"].items()},
                   "bills": {k: v["status"] for k, v in now["bills"].items()}},
                  fh, indent=1, sort_keys=True)


def run_recap(test=False):
    today = dt.datetime.now(TZ).date()
    now = snapshot()
    if not now["people"]:
        log("no score data found, nothing to send.")
        return False
    prev = load_json(STATE_FILE)

    if not test and prev and not FORCE:
        last = dt.date.fromisoformat(prev.get("last_sent", "2000-01-01"))
        if (today - last).days < 5:
            log(f"recap already went out on {last}; skipping (set FORCE=1 to override).")
            return True

    # First ever recap: compare against itself, so nobody gets fake "changes".
    subject, sections = build_recap(now, prev or {"scores": {k: v["score"] for k, v in now["people"].items()},
                                                   "bills": {k: v["status"] for k, v in now["bills"].items()}},
                                    today)

    # GitHub sometimes starts the Sunday-evening run after midnight. The email is
    # still the Sunday Update, so date it for the Sunday it belongs to.
    sunday = today - dt.timedelta(days=(today.weekday() + 1) % 7)
    if sunday != today:
        subject = subject.replace(today.strftime('%B %-d'), sunday.strftime('%B %-d'), 1)
    shown = sunday

    audio = make_audio(shown, sections) if (test or SUNDAY_AUDIO) else None
    if test:
        subject = "[TEST] " + subject
        ok = send_email(TEST_TO, subject, render_html(shown, sections, "test-preview", audio),
                        render_text(shown, sections, "test-preview", audio))
        log(f"test recap to {TEST_TO}: {'sent' if ok else 'FAILED'}")
        return ok

    subs = sb("sunday_subscribers?confirmed=eq.true&unsubscribed=eq.false&sunday=eq.true&select=email,token") or []
    if not isinstance(subs, list):
        log("couldn't read the subscriber list; recap NOT sent, state NOT saved.")
        return False
    # Readers were promised Sunday evening. This run now starts right after the
    # Q Score engine finishes (Sunday afternoon), so hand each email to Resend
    # with a delivery time of 6:00 PM Mountain on that Sunday. If it is already
    # past that (a late engine run, or the Monday fallback), send right away.
    deliver_at = dt.datetime.combine(shown, dt.time(18, 0), tzinfo=TZ)
    when = None
    if dt.datetime.now(TZ) < deliver_at - dt.timedelta(minutes=5):
        when = deliver_at.isoformat()
    sent = 0
    for s in subs:
        if send_email(s["email"], subject, render_html(shown, sections, s["token"], audio),
                      render_text(shown, sections, s["token"], audio), token=s["token"], scheduled_at=when):
            sent += 1
            time.sleep(0.6)
    timing = ("scheduled for " + deliver_at.strftime("%A %B %-d at %-I:%M %p %Z")) if when else "sent immediately"
    log(f"recap sent: {sent}/{len(subs)} ({timing})")
    print(f"::notice title=Sunday Update recap::{sent} of {len(subs)} subscriber emails accepted, {timing}.", flush=True)
    if subs and sent == 0:
        log("every send failed; state NOT saved so next run can retry.")
        return False
    save_state(now, today)
    if sent:
        title, summary = episode_words(shown, subject, sections)
        script = audio_script(shown, sections)
        try:
            if audio:
                publish_episode(shown, title, summary, script)
            elif SUNDAY_AUDIO:
                waiting = [x for x in (load_json(PENDING_FILE) or []) if x["date"] != shown.isoformat()]
                save_pending(waiting + [{"date": shown.isoformat(), "title": title, "summary": summary, "script": script,
                                         "since": dt.datetime.now(TZ).isoformat(timespec="seconds"), "email": True}])
                log("podcast: no audio yet; the hourly run will keep trying.")
        except Exception as e:
            log(f"podcast: couldn't add this week's episode ({e}); the email still went out.")
    if read_note() and sent:
        clear_note()
    if not is_fresh(now):
        # The recap went out on old scores. Subscribers were told; make sure the team knows too.
        note = (f"The Sunday Update went to {sent} subscriber{'s' if sent != 1 else ''} tonight using scores from "
                f"{date_only(now['last_run']) or 'an earlier run'}, because the Q Score engine has not finished "
                f"cleanly since then. The email told readers we hit a mild glitch and are on it. "
                f"Check the Q Score Engine runs: https://github.com/maveriqbjackson/qcollective-site/actions")
        send_email(TEST_TO, "Needs you: Sunday Update went out on last week's scores",
                   f'<div style="font-family:Georgia,serif;font-size:15px;line-height:1.6;color:#2a3242;">{html.escape(note)}</div>',
                   note)
    return True


def main():
    if not (SUPABASE_URL and SERVICE_KEY and RESEND_KEY):
        log("secrets not set (SUPABASE_URL / SUPABASE_SERVICE_KEY / RESEND_API_KEY); skipping.")
        return 0
    log(f"mode: {MODE}")
    if MODE == "test":
        return 0 if run_recap(test=True) else 1
    if MODE == "remind":
        return 0 if send_reminders() else 1
    if MODE == "samples":
        # One copy of each sign-up email to the team, so you can see exactly what people get.
        ok = True
        ids = []
        for label, (h, t), subj in (("WELCOME", welcome_email("test-preview"), WELCOME_SUBJECT),
                                    ("CONFIRMATION", confirm_email("test-preview"), CONFIRM_SUBJECT),
                                    ("REMINDER", remind_email("test-preview"), REMIND_SUBJECT)):
            # "[TEST ...]" labels reach the team inbox; "[SAMPLE: ...]" ones were filtered out (Oct 2026).
            one = send_email(TEST_TO, f"[TEST {label}] {subj}", h, t)
            ok = one and ok
            ids.append((label, LAST_EMAIL_ID if one else ""))
            time.sleep(0.6)
        log(f"samples to {TEST_TO}: {'sent' if ok else 'FAILED'}")
        time.sleep(45)   # give the receiving mail server time to answer
        for label, eid in ids:
            print(f"::notice title=Sample {label}::{delivery_status(eid)}", flush=True)
        return 0 if ok else 1
    send_confirmations()
    if MODE == "confirm" and SUNDAY_AUDIO:
        make_waiting_episodes()
    if MODE == "recap":
        # A failed recap turns the run red so GitHub emails you about it.
        return 0 if run_recap() else 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        err("unexpected error: %s" % e)
        # confirm runs stay quiet; a broken recap or test should be loud
        sys.exit(1 if MODE in ("recap", "test", "remind", "samples") else 0)
