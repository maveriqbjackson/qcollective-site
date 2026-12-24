"""Power Back Weekly, Thursday episodes: Mav in his own voice.

Runs every hour (GitHub Actions, "Power Back Weekly: Thursday episode"): Thursday episodes go out on their Thursday,
and bonus episodes or the trailer go out within the hour once Mav records them and sets them to Ready.
Mav writes and records each episode in Ash HQ → The Q Collective → Podcast. Ash HQ only hands the episode
over once it's recorded, it's that Thursday (or later), and it isn't marked "skip". This script levels the
audio, adds it to the podcast feed (Apple Podcasts and Spotify pick it up within hours), writes its
Q Notes post, and emails team@ and Mav that it's live. If it isn't ready, it does nothing.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import urllib.request
from zoneinfo import ZoneInfo

import podcast_lib as P
import hq_outbox

HQ = (os.environ.get("HQ_ORIGIN") or "https://aetherandash.digital").rstrip("/")
RESEND_KEY = os.environ.get("RESEND_API_KEY") or ""
SEND_FROM = os.environ.get("SEND_FROM") or "The Q Collective <noreply@auth.theqcollective.org>"
TO = ["team@theqcollective.org", "maveriqbjackson@proton.me"]


def log(s):
    print("[thursday]", s, flush=True)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "QCollective-podcast/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def _ts(s):
    """An ISO time (with Z or an offset) -> aware datetime, or None."""
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def too_short(secs, ep):
    """A recording far shorter than its script (under a third of the read-aloud time, or under 45 seconds) waits,
    unless Mav tapped "Post it anyway" in Ash HQ. Added Nov 30, 2026, after a 13-second recording posted as a full episode."""
    exp = int(ep.get("expected_seconds") or 0)
    return bool(exp) and not ep.get("short_ok") and secs < max(45, exp // 3)


def fetch_and_level(date, out):
    code, audio = get(f"{HQ}/api/podcast/thursday?date={date}&audio=1")
    if code != 200 or len(audio) < 20000:
        log(f"{date}: the recording couldn't be downloaded ({code}).")
        return None
    os.makedirs(os.path.join(P.DIR, "episodes"), exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as f:
        f.write(audio)
        raw = f.name
    # Dec 22, 2026: a near-silent recording (the Nov 29 re-recording, 13 seconds) made the loudness step fail, and
    # that stopped every run from Dec 12 on, so no newer episode could go out. Now a recording that can't be
    # leveled is reported and left alone, and the run carries on.
    try:
        P.level(raw, out)
    except Exception as ex:
        log(f"{date}: the recording couldn't be leveled (it may be silent or broken), so it's left alone: {str(ex).splitlines()[0][:160]}")
        if os.path.exists(out):
            os.remove(out)
        return None
    finally:
        if os.path.exists(raw):
            os.remove(raw)
    return P.seconds(out)


def team_email(subject, html):
    if not RESEND_KEY:
        return
    req = urllib.request.Request("https://api.resend.com/emails", method="POST",
                                 data=json.dumps({"from": SEND_FROM, "to": TO, "reply_to": "team@theqcollective.org", "subject": subject, "html": html}).encode(),
                                 headers={"Authorization": "Bearer " + RESEND_KEY, "Content-Type": "application/json", "User-Agent": "QCollective-podcast/1.0"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
        hq_outbox.record(TO, subject, html, SEND_FROM, via="The Q Collective (GitHub: podcast)")
    except Exception as e:
        hq_outbox.record(TO, subject, html, SEND_FROM, ok=False, error=str(e), via="The Q Collective (GitHub: podcast)")
        log(f"email didn't go out: {e}")


def newer_recording(pub, ep):
    """Mav recorded this episode again after it went out (more than a minute after the audio that's live)."""
    rec, live = _ts(ep.get("recorded_at")), _ts(pub.get("audio_at") or pub.get("published"))
    return bool(rec and live and rec > live + dt.timedelta(minutes=1))


def replace_audio(d, pub, ep, date):
    """Swap a re-recorded episode's audio into the live episode: same episode, number, page and feed entry, new
    audio (under a new file name, so podcast apps fetch it again). No listener email; the team gets a note."""
    eid = pub["id"]
    stamp = (_ts(ep["recorded_at"]) or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%d%H%M")
    out = os.path.join(P.DIR, "episodes", f"{eid}-r{stamp}.mp3")
    secs = fetch_and_level(date, out)
    if secs is None:
        return False
    live_secs = int(pub.get("seconds") or 0)
    if live_secs and secs < live_secs // 3:   # Dec 22, 2026: a re-recording far shorter than the live audio never replaces it
        log(f"{eid}: the new recording is only {secs}s and the live audio is {live_secs}s; the live audio stays.")
        os.remove(out)
        return False
    if too_short(secs, ep):
        log(f"{eid}: the new recording is only {secs}s for a script of about {ep.get('expected_seconds')}s; the live audio stays.")
        os.remove(out)
        return False
    old = pub.get("audio")
    if old and old != out and os.path.exists(old):
        os.remove(old)
    tr, trt = pub.get("transcript"), pub.get("transcript_type")
    try:
        if tr and os.path.exists(tr):
            os.remove(tr)
        tr, trt = P.make_transcript(eid, out, ep.get("script") or "")
    except Exception as ex:
        log(f"transcript skipped: {ex}")
    # Who read it can change with the new audio, so the description, the page and the transcript change with it.
    pub.update({"ai": bool(ep.get("ai")), "summary": ep.get("summary") or pub.get("summary") or "", "script": ep.get("script") or pub.get("script") or ""})
    pub.update({"audio": out, "bytes": os.path.getsize(out), "seconds": secs, "audio_at": ep["recorded_at"],
                "transcript": tr, "transcript_type": trt, "audio_replaced": dt.datetime.now(ZoneInfo("America/Denver")).isoformat(timespec="seconds")})
    P.save(d)
    log(f"replaced the audio for {eid}: now {secs // 60}:{secs % 60:02d}")
    team_email(f"New audio: {ep['title']}",
               f"<p>The re-recorded audio for <b>{ep['title']}</b> replaced the live episode ({secs // 60} min {secs % 60} s). "
               "Same episode, number and page; podcast apps pick up the new audio within a few hours.</p>"
               f"<p><a href='{P.SITE}/podcast.html#{eid}'>Podcast page</a></p>")
    return True


def publish_one(d, date, kind_hint=None):
    """Publish one episode from Ash HQ if it's ready and not already in the feed, or swap in new audio if Mav
    re-recorded a live one. Returns True if anything went out."""
    code, body = get(f"{HQ}/api/podcast/thursday?date={date}")
    if code != 200:
        log(f"{date}: not ready in Ash HQ (not recorded, not set to Ready, skipped, or the recording is holding). Nothing posted.")
        return False
    ep = json.loads(body)
    kind = ep.get("kind") or kind_hint or "thursday"
    eid = ep.get("id") or f"thu-{date}"
    pub = next((e for e in d["episodes"] if e["id"] == eid), None)
    if pub and os.environ.get("FORCE") != "1":
        if newer_recording(pub, ep):
            return replace_audio(d, pub, ep, date)
        log(f"{eid} is already published; nothing to do.")
        return False
    out = os.path.join(P.DIR, "episodes", f"{eid}.mp3")
    secs = fetch_and_level(date, out)
    if secs is None:
        log(f"{date}: nothing posted.")
        return False
    if too_short(secs, ep):
        log(f"{eid}: the recording is only {secs}s for a script of about {ep.get('expected_seconds')}s, so it's holding. Record it again in Ash HQ, or tap Post it anyway.")
        os.remove(out)
        return False
    P.add_episode(d, eid=eid, kind=kind, title=ep["title"], date=date, summary=ep.get("summary") or "", audio_path=out, script=ep.get("script") or "",
                  tags=ep.get("tags") or [], season=ep.get("season"), ai=bool(ep.get("ai")))
    for e in d["episodes"]:
        if e["id"] == eid and ep.get("recorded_at"):
            e["audio_at"] = ep["recorded_at"]
    P.save(d)
    secs = P.seconds(out)
    log(f"published {eid}: {ep['title']} ({secs // 60}:{secs % 60:02d})")
    P.email_new_episode({"id": eid, "type": kind, "title": ep["title"], "summary": ep.get("summary") or "", "seconds": secs})
    if RESEND_KEY:
        html = (f"<p><b>{ep['title']}</b> is live on Power Back Weekly ({secs // 60} min).</p>"
                f"<p><a href='{P.SITE}/podcast.html#{eid}'>Podcast page</a> · <a href='{P.SITE}/notes/pbw-{eid}.html'>Q Notes post</a></p>"
                "<p>Apple Podcasts and Amazon Music pick it up from the feed within a few hours.</p>")
        req = urllib.request.Request("https://api.resend.com/emails", method="POST",
                                     data=json.dumps({"from": SEND_FROM, "to": TO, "reply_to": "team@theqcollective.org",
                                                      "subject": f"Live: {ep['title']}", "html": html}).encode(),
                                     headers={"Authorization": "Bearer " + RESEND_KEY, "Content-Type": "application/json", "User-Agent": "QCollective-podcast/1.0"})
        try:
            urllib.request.urlopen(req, timeout=30).read()
            hq_outbox.record(TO, f"Live: {ep['title']}", html, SEND_FROM, via="The Q Collective (GitHub: podcast)")
        except Exception as e:
            hq_outbox.record(TO, f"Live: {ep['title']}", html, SEND_FROM, ok=False, error=str(e), via="The Q Collective (GitHub: podcast)")
            log(f"email didn't go out: {e}")
    return True


def main():
    d = P.load()
    date = (os.environ.get("EP_DATE") or "").strip()
    if date:
        publish_one(d, date)
        return
    # Hourly: everything Ash HQ says is ready (Thursday episodes, bonus episodes, the trailer), today or earlier.
    code, body = get(f"{HQ}/api/podcast/thursday?pending=1")
    if code != 200:
        log(f"couldn't ask Ash HQ what's ready ({code}).")
        return
    live = {x["id"]: x for x in d["episodes"]}
    # new episodes, plus live ones Mav recorded again since they went out
    pend = [e for e in json.loads(body).get("episodes", []) if e["id"] not in live or newer_recording(live[e["id"]], e)]
    if not pend:
        log("nothing new to publish.")
        return
    # Dec 22, 2026: one episode that fails no longer stops the others (Dec 24 was stuck behind Nov 29).
    failed = []
    for e in pend:
        try:
            publish_one(d, e["date"], e.get("kind"))
        except Exception as ex:
            log(f"{e.get('id') or e['date']}: failed ({str(ex).splitlines()[0][:200]}); moving on to the next episode.")
            failed.append(e.get("id") or e["date"])
    if failed:
        raise RuntimeError("these episodes failed: " + ", ".join(failed))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"failed: {e}")
        sys.exit(1)
