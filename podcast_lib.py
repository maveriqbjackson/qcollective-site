"""Power Back Weekly, The Q Collective's podcast.

Shared by the Sunday Update (weekly episodes) and podcast_bonus.py (bonus episodes).

  podcast/episodes.json   every published episode, newest first, plus the Apple / Spotify links
  podcast/feed.xml        the podcast feed that Apple Podcasts and Spotify read
  podcast/intro.mp3       Mav's own opening, recorded in Ash HQ and fetched fresh before every episode
                          (aetherandash.digital/api/podcast/intro); silence at both ends is trimmed
  podcast/episodes/       the episode audio files
  podcast/drafts/         bonus episodes waiting for Mav's OK (never in the feed)
  notes/pbw-<id>.html     the auto blog: every published episode becomes a written Q Notes post
                          (summary, player and the full transcript), and a card on notes.html

Everything is hosted on theqcollective.org itself: no podcast host, no ad network, no listener tracking.
"""
import datetime as dt
import html
import json
import os
import shutil
import subprocess
import tempfile
from email.utils import format_datetime
from zoneinfo import ZoneInfo
import hq_outbox

SITE = (os.environ.get("SITE_URL") or "https://theqcollective.org").rstrip("/")
DIR = "podcast"
EPISODES = os.path.join(DIR, "episodes.json")
FEED = os.path.join(DIR, "feed.xml")
INTRO = os.path.join(DIR, "intro.mp3")
TZ = ZoneInfo("America/Denver")

SHOW = {
    "title": "Power Back Weekly",
    "author": "The Q Collective",
    "owner": "The Q Collective",
    "email": "maveriqbjackson@proton.me",  # feed owner email: Apple and Spotify send ownership codes here (Mav, Dec 12, 2026)
    "language": "en-us",
    "category": ("Government", None),
    "category2": ("News", "Politics"),
    "summary": ("The record, read out loud. Every Sunday, Power Back Weekly walks through what your "
                "lawmakers actually did that week: the votes, the bills that moved, and whose record changed, "
                "straight from the public record and in plain English. Every Thursday, founder maveriQ B Jackson, "
                "on what it means and what you can do about it, usually in his own voice; when an AI voice reads his words, the episode says so. Special Session episodes drop when "
                "something big moves, and On the Record brings lawmakers and Coloradans on the show. "
                "From The Q Collective, a nonpartisan, citizen-powered accountability project. "
                "Sunday episodes open with Mav and are read by an AI voice from our published data; "
                "every fact links back to the record at theqcollective.org."),
    "page": f"{SITE}/podcast.html",
    "cover": f"{SITE}/podcast/cover.jpg",
}


def load():
    try:
        with open(EPISODES) as f:
            d = json.load(f)
    except (FileNotFoundError, ValueError):
        d = {}
    d.setdefault("links", {"apple": None, "spotify": None, "amazon": None, "youtube": None})
    d.setdefault("episodes", [])
    return d


# ---------- seasons, episode numbers and topic tags ----------
# Full episodes (Sunday recap, Thursday with Mav, On the Record) are numbered 1, 2, 3... within their season, in date
# order. Trailers and Special Sessions stay unnumbered unless someone sets "episode" by hand. A number is stored in
# episodes.json the first time it's given and never changes after that, even if an older episode turns up later.
FULL = ("weekly", "thursday", "guest")
AUTO_TAGS = {"weekly": ["Sunday recap"], "thursday": ["Thursday with Mav"]}


def clean_tags(tags):
    out, seen = [], set()
    for t in (tags or []):
        t = " ".join(str(t or "").split())[:40]
        if t and t.lower() not in seen:
            seen.add(t.lower()); out.append(t)
    return out[:12]


def number_all(d):
    """Fills in season (default 1), tags (the kind's own tag first) and the episode number for any episode missing them."""
    eps = d["episodes"]
    for e in eps:
        try:
            e["season"] = max(1, int(e.get("season") or 1))
        except (TypeError, ValueError):
            e["season"] = 1
        if "tags" not in e or not isinstance(e.get("tags"), list):
            e["tags"] = clean_tags(AUTO_TAGS.get(e.get("type"), []))
        if "episode" not in e:
            e["episode"] = None
    top = {}
    for e in eps:
        if e.get("episode") and e.get("type") in FULL:
            top[e["season"]] = max(top.get(e["season"], 0), int(e["episode"]))
    for e in sorted(eps, key=lambda e: (e["date"], e.get("published", ""))):
        if e.get("type") in FULL and not e.get("episode"):
            top[e["season"]] = top.get(e["season"], 0) + 1
            e["episode"] = top[e["season"]]
    return d


def save(d):
    os.makedirs(DIR, exist_ok=True)
    number_all(d)
    d["episodes"].sort(key=lambda e: (e["date"], e.get("published", "")), reverse=True)
    with open(EPISODES, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
        f.write("\n")
    build_feed(d)
    build_posts(d)


def seconds(path):
    """Length of an mp3 in whole seconds (ffprobe), or a size-based guess."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return int(round(float(out)))
    except Exception:
        return int(os.path.getsize(path) / 16000)


def stitch(body_path, out_path):
    """Mav's opening (if recorded) + a short beat + the AI-read body, leveled to podcast loudness.
    Falls back to the body alone if ffmpeg or the intro isn't there."""
    have_intro = os.path.exists(INTRO)
    if not shutil.which("ffmpeg"):
        shutil.copyfile(body_path, out_path)
        return have_intro and False
    with tempfile.TemporaryDirectory() as tmp:
        parts = []
        if have_intro:
            parts += [INTRO, "SILENCE"]
        parts.append(body_path)
        inputs, filt, n = [], [], 0
        for p in parts:
            if p == "SILENCE":
                inputs += ["-f", "lavfi", "-t", "0.6", "-i", "anullsrc=r=44100:cl=mono"]
            else:
                inputs += ["-i", p]
            trim = ("silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse,") if p == INTRO else ""
            filt.append(f"[{n}:a]{trim}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono[a{n}]")
            n += 1
        # Join first, then level the whole episode once (leveling a silent gap on its own breaks the encoder).
        filt.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[out]")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filt),
               "-map", "[out]", "-ac", "1", "-ar", "44100", "-b:a", "96k", out_path]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            print("[podcast] ffmpeg failed, using the body alone:", r.stderr[-400:], flush=True)
            shutil.copyfile(body_path, out_path)
            return False
    return have_intro


def level(in_path, out_path):
    """Mav's own recording (any format a phone or browser makes) -> a mastered podcast mp3, silence trimmed at both ends.
    Dec 11, 2026: one loudness pass let quiet stretches stay quiet (episode 7 dipped 15 dB below the rest), so now it:
    cuts rumble, takes out steady hiss, evens the voice out over time (the quiet parts come up, the loud parts don't
    jump), gently compresses, then sets podcast loudness (-16 LUFS) in two measured passes so it lands right."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed")
    trim = ("silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
            "silenceremove=start_periods=1:start_threshold=-45dB,areverse,")
    master = (trim + "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono,"
              "highpass=f=70,afftdn=nr=12:nf=-45:tn=1,"
              "dynaudnorm=f=300:g=11:m=20:p=0.9:r=0.25:s=0,"
              "acompressor=threshold=-24dB:ratio=3:attack=10:release=250:makeup=2,"
              "agate=threshold=0.008:ratio=2.5:attack=8:release=300:range=0.25,"
              "alimiter=limit=0.89")
    target = "loudnorm=I=-16:TP=-1.5:LRA=6"
    # pass 1: measure
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", in_path, "-af", master + "," + target + ":print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=900)
    final = target
    try:
        m = json.loads(r.stderr[r.stderr.rindex("{"):r.stderr.rindex("}") + 1])
        final = (target + ":measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:measured_thresh={input_thresh}"
                 ":offset={target_offset}:linear=true").format(**m)
    except Exception:
        print("[podcast] loudness measure skipped, using one pass", flush=True)
    # pass 2: master and encode
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", in_path, "-af", master + "," + final + ",aresample=44100",
           "-ac", "1", "-ar", "44100", "-b:a", "96k", out_path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr[-400:])


def _vtt_time(t):
    t = max(0.0, float(t or 0)); h = int(t // 3600); m = int(t % 3600 // 60); s_ = t % 60
    return f"{h:02d}:{m:02d}:{s_:06.3f}"


# ---------- transcript clean-up (Dec 10, 2026) ----------
# Whisper hears names wrong ("Maverick B. Jackson", "Hegza", "Navy shitguards"). Three layers fix that:
#   1. a short word list goes to Whisper as context, so it leans toward the right spellings;
#   2. every episode is read from a script, so each heard word is lined up against the script and a word that was
#      plainly misheard (close in spelling, same spot) takes the script's spelling. Lines Mav adds in his own words
#      have no match in the script and stay exactly as heard;
#   3. fixed spellings that hold no matter what: his name, the shows, The Q Collective.
GLOSSARY = ("maveriQ B Jackson. Mav. The Q Collective. Power Back Weekly. Mav Unfiltered. Q Score. Q Notes. CESA. FWMRA. "
            "TABOR. SNAP. WIC. theqcollective.org. Colorado General Assembly. Capitol.")
ALWAYS = [  # heard words (lowercase, no punctuation) -> how they're written
    (["maverick", "b", "jackson"], ["maveriQ", "B", "Jackson"]),
    (["maverik", "b", "jackson"], ["maveriQ", "B", "Jackson"]),
    (["maverique", "b", "jackson"], ["maveriQ", "B", "Jackson"]),
    (["maveriq", "b", "jackson"], ["maveriQ", "B", "Jackson"]),
    (["maverick", "jackson"], ["maveriQ", "Jackson"]),
    (["maveriq", "jackson"], ["maveriQ", "Jackson"]),
    (["the", "q", "collective"], ["The", "Q", "Collective"]),
    (["q", "collective"], ["Q", "Collective"]),
    (["power", "back", "weekly"], ["Power", "Back", "Weekly"]),
    (["mav", "unfiltered"], ["Mav", "Unfiltered"]),
    (["mav"], ["Mav"]),
]


def _norm(w):
    return "".join(ch for ch in str(w).lower() if ch.isalnum())


def _split_punct(w):
    i, j = 0, len(w)
    while i < j and not w[i].isalnum():
        i += 1
    while j > i and not w[j - 1].isalnum():
        j -= 1
    return w[:i], w[i:j], w[j:]


def _script_words(script):
    clean = "\n".join(ln for ln in str(script or "").splitlines() if not ln.strip().startswith("["))
    clean = clean.replace("(pause)", " ")
    return [w for w in clean.split() if _norm(w)]


def _reword(heard, core):
    lead, _, trail = _split_punct(heard)
    return lead + core + trail


def clean_words(words, script=""):
    """words: the heard words in order. Returns the corrected list (same length, same order)."""
    import difflib
    out = list(words)
    sw = _script_words(script)
    if sw:
        a = [_norm(w) for w in out]
        b = [_norm(w) for w in sw]
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        ops = sm.get_opcodes()
        for n, (op, i1, i2, j1, j2) in enumerate(ops):
            if op == "replace" and (i2 - i1) == (j2 - j1) and (i2 - i1) <= 4:
                # one word swapped with the script matching on both sides: a mishearing ("Navy shitguards")
                boxed = (i2 - i1) == 1 and n > 0 and ops[n - 1][0] == "equal" and n + 1 < len(ops) and ops[n + 1][0] == "equal"
                for k in range(i2 - i1):
                    h, s = a[i1 + k], b[j1 + k]
                    if not h or h.isdigit() or s.isdigit():
                        continue
                    if boxed or difflib.SequenceMatcher(None, h, s).ratio() >= 0.45:
                        out[i1 + k] = _reword(out[i1 + k], _split_punct(sw[j1 + k])[1])
            elif op == "equal":
                for k in range(i2 - i1):
                    core = _split_punct(sw[j1 + k])[1]
                    # the script's spelling wins where case carries meaning: maveriQ, SNAP, WIC, CESA
                    if any(c.isupper() for c in core[1:]) or (core[:1].islower() and any(c.isupper() for c in core)):
                        out[i1 + k] = _reword(out[i1 + k], core)
    a = [_norm(w) for w in out]
    i = 0
    while i < len(out):
        for heard, fixed in ALWAYS:
            n = len(heard)
            if a[i:i + n] == heard:
                for k in range(n):
                    lead, _, trail = _split_punct(out[i + k])
                    out[i + k] = lead + fixed[k] + (trail if k == n - 1 else trail.lstrip("."))
                i += n - 1
                break
        i += 1
    return out


def clean_vtt(vtt, script=""):
    """Corrects the words in a WebVTT transcript (timings untouched) and joins Whisper's split pieces
    ("600 ,000", "U .S.", "short -term") back onto the word before them."""
    import re
    blocks = re.split(r"\n\s*\n", vtt.replace("\r\n", "\n").strip())
    head, cues = [], []
    for bl in blocks:
        lines = bl.split("\n")
        t = next((n for n, ln in enumerate(lines) if "-->" in ln), None)
        if t is None:
            (head if not cues else cues[-1]["extra"]).append(bl)
            continue
        cues.append({"pre": lines[:t], "time": lines[t], "words": " ".join(lines[t + 1:]).split(), "extra": []})
    flat = [w for c in cues for w in c["words"]]
    fixed = clean_words(flat, script)
    k = 0
    for c in cues:
        n = len(c["words"]); c["words"] = fixed[k:k + n]; k += n
    joined = []
    for c in cues:
        if joined and c["words"] and re.match(r"^([,%]|[.\-][A-Za-z0-9])", c["words"][0]) and joined[-1]["words"] and re.search(r"[A-Za-z0-9]$", joined[-1]["words"][-1]):
            prev = joined[-1]
            prev["words"][-1] += c["words"][0]
            rest = c["words"][1:]
            if not rest:
                end = c["time"].split("-->")[1].strip()
                prev["time"] = prev["time"].split("-->")[0].strip() + " --> " + end
                prev["extra"] += c["extra"]
                continue
            c["words"] = rest
        joined.append(c)
    out = ["\n".join(head) if head else "WEBVTT"]
    for c in joined:
        if not c["words"]:
            continue
        out.append("\n".join(c["pre"] + [c["time"], " ".join(c["words"])]))
        out += c["extra"]
    return "\n\n".join(out) + "\n"


RUDE = ("shit", "fuck", "bitch", "damn", "cunt", "dick", "piss", "slut", "whore", "nigg")


def rude_words(vtt, script=""):
    """Words in the transcript that look rude and aren't in the script: almost always a mishearing."""
    said = {_norm(w) for w in _script_words(script)}
    found = []
    for ln in vtt.split("\n"):
        if "-->" in ln:
            continue
        for w in ln.split():
            n = _norm(w)
            if n and n not in said and any(r in n for r in RUDE) and n not in found:
                found.append(n)
    return found


def make_transcript(eid, audio_path, script=""):
    """Captions for podcast apps. First choice: a timed transcript (WebVTT) heard from the actual recording
    (Cloudflare Workers AI, Whisper). If that isn't available, a plain-text transcript from the saved script.
    Returns (relative path, MIME type) or (None, None)."""
    import base64
    import urllib.request
    os.makedirs(os.path.join(DIR, "transcripts"), exist_ok=True)
    tok, acct = os.environ.get("CF_AI_TOKEN") or "", os.environ.get("CF_ACCOUNT_ID") or ""
    if tok and acct:
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
                small = f.name
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", audio_path, "-ac", "1", "-ar", "16000", "-b:a", "32k", small], check=True, timeout=600)
            body = json.dumps({"audio": base64.b64encode(open(small, "rb").read()).decode(), "language": "en",
                               "initial_prompt": GLOSSARY}).encode()
            os.remove(small)
            req = urllib.request.Request(f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/@cf/openai/whisper-large-v3-turbo", data=body, method="POST",
                                         headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json", "User-Agent": "QCollective-podcast/1.0"})
            with urllib.request.urlopen(req, timeout=300) as r:
                res = (json.loads(r.read()) or {}).get("result") or {}
            vtt = res.get("vtt") or ""
            if not vtt and res.get("segments"):
                vtt = "WEBVTT\n\n" + "\n".join(f"{_vtt_time(x.get('start'))} --> {_vtt_time(x.get('end'))}\n{str(x.get('text') or '').strip()}\n" for x in res["segments"] if str(x.get("text") or "").strip())
            if vtt.strip().startswith("WEBVTT"):
                try:
                    vtt = clean_vtt(vtt, script)
                    rude = rude_words(vtt, script)
                    if rude:  # never let a mishearing put a rude word on the Q: it shows as [unclear] instead
                        import re
                        for r in rude:
                            vtt = re.sub(r"(?im)^(\W*)" + re.escape(r) + r"\b", r"\1[unclear]", vtt)
                            vtt = re.sub(r"(?i)(?<=\s)" + re.escape(r) + r"\b", "[unclear]", vtt)
                        print(f"[transcript] {eid}: shown as [unclear], not in the script: {', '.join(rude)}", flush=True)
                except Exception as ex:
                    print(f"[transcript] {eid}: clean-up skipped ({ex})", flush=True)
                rel = os.path.join(DIR, "transcripts", f"{eid}.vtt")
                open(rel, "w").write(vtt)
                print(f"[transcript] {eid}: timed captions from the recording", flush=True)
                return rel, "text/vtt"
        except Exception as ex:
            print(f"[transcript] {eid}: couldn't hear it ({ex}); using the script", flush=True)
    clean = "\n".join(ln for ln in str(script or "").splitlines() if not ln.strip().startswith("[")).replace("(pause)", "").strip()
    if len(clean) > 40:
        rel = os.path.join(DIR, "transcripts", f"{eid}.txt")
        open(rel, "w").write(clean + "\n")
        return rel, "text/plain"
    return None, None


def add_episode(d, *, eid, kind, title, date, summary, audio_path, script="", tags=None, season=None, episode=None, ai=False):
    """Adds (or replaces) one episode. audio_path is relative to the repo root.
    tags: topic tags (Sunday and Thursday episodes always get their own tag first). season defaults to 1.
    episode: leave it out and save() numbers it (full episodes only); replacing an episode keeps its number.
    ai: an AI voice read it (the summary Ash HQ sends already says so; this makes the episode's page say so too)."""
    old = next((e for e in d["episodes"] if e["id"] == eid), None)
    d["episodes"] = [e for e in d["episodes"] if e["id"] != eid]
    tr, trt = (None, None)
    try:
        tr, trt = make_transcript(eid, audio_path, script)
    except Exception as ex:
        print(f"[transcript] skipped: {ex}", flush=True)
    d["episodes"].append({
        "id": eid, "type": kind, "title": title, "date": date, "summary": summary,
        "audio": audio_path, "bytes": os.path.getsize(audio_path), "seconds": seconds(audio_path),
        "published": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "script": script, "transcript": tr, "transcript_type": trt, "ai": bool(ai),
        # no season given: keep the old one, or carry on in the latest season used (so the Sunday recap follows a new season)
        "season": _int(season) or (old or {}).get("season") or max([_int(e.get("season")) or 1 for e in d["episodes"]] or [1]),
        "episode": _int(episode) or (old or {}).get("episode"),
        "tags": clean_tags(AUTO_TAGS.get(kind, []) + list(tags or [])),
    })
    return d


def _int(v):
    try:
        v = int(v)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _x(s):
    return html.escape(str(s or ""), quote=True)


def build_feed(d):
    eps = [e for e in d["episodes"] if os.path.exists(e["audio"])]
    weekly = 0
    items = []
    for e in sorted(eps, key=lambda e: (e["date"], e.get("published", ""))):
        if e["type"] == "weekly":
            weekly += 1
        when = dt.datetime.fromisoformat(e.get("published") or (e["date"] + "T18:00:00-07:00"))
        dur = e.get("seconds") or 0
        items.append(f"""    <item>
      <title>{_x(e['title'])}</title>
      <description>{_x(e['summary'])}</description>
      <itunes:summary>{_x(e['summary'])}</itunes:summary>
      <link>{_x(SHOW['page'] + '#' + e['id'])}</link>
      <guid isPermaLink="false">theqcollective-powerback-{_x(e['id'])}</guid>
      <pubDate>{format_datetime(when)}</pubDate>
      <enclosure url="{_x(SITE + '/' + e['audio'])}" length="{e['bytes']}" type="audio/mpeg"/>
      <itunes:duration>{dur // 60}:{dur % 60:02d}</itunes:duration>
      <itunes:episodeType>{'trailer' if e['type'] == 'trailer' else 'bonus' if e['type'] == 'bonus' else 'full'}</itunes:episodeType>
      <itunes:season>{int(e.get('season') or 1)}</itunes:season>{(chr(10) + '      <itunes:episode>' + str(int(e['episode'])) + '</itunes:episode>') if e.get('episode') else ''}{''.join(chr(10) + '      <category>' + _x(t) + '</category>' for t in (e.get('tags') or []))}{chr(10) + '      <itunes:image href="' + _x(SITE + '/podcast/cover-thursday.jpg') + '"/>' if e['type'] in ('thursday', 'trailer') else ''}
      <itunes:explicit>false</itunes:explicit>{chr(10) + '      <podcast:transcript url="' + _x(SITE + '/' + e['transcript']) + '" type="' + _x(e.get('transcript_type') or 'text/plain') + '" language="en"' + (' rel="captions"' if e.get('transcript_type') == 'text/vtt' else '') + '/>' if e.get('transcript') else ''}
    </item>""")
    items.reverse()
    c1, c2 = SHOW["category"], SHOW["category2"]
    cat1 = f'<itunes:category text="{_x(c1[0])}"/>'
    cat2 = f'<itunes:category text="{_x(c2[0])}"><itunes:category text="{_x(c2[1])}"/></itunes:category>'
    now = format_datetime(dt.datetime.now(TZ))
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>{_x(SHOW['title'])}</title>
    <link>{_x(SHOW['page'])}</link>
    <atom:link href="{_x(SITE + '/' + FEED)}" rel="self" type="application/rss+xml"/>
    <language>{SHOW['language']}</language>
    <copyright>© {dt.date.today().year} The Q Collective</copyright>
    <description>{_x(SHOW['summary'])}</description>
    <itunes:summary>{_x(SHOW['summary'])}</itunes:summary>
    <itunes:author>{_x(SHOW['author'])}</itunes:author>
    <itunes:owner><itunes:name>{_x(SHOW['owner'])}</itunes:name><itunes:email>{_x(SHOW['email'])}</itunes:email></itunes:owner>
    <itunes:image href="{_x(SHOW['cover'])}"/>
    <image><url>{_x(SHOW['cover'])}</url><title>{_x(SHOW['title'])}</title><link>{_x(SHOW['page'])}</link></image>
    {cat1}
    {cat2}
    <itunes:explicit>false</itunes:explicit>
    <itunes:type>episodic</itunes:type>
    <lastBuildDate>{now}</lastBuildDate>
{chr(10).join(items)}
  </channel>
</rss>
"""
    os.makedirs(DIR, exist_ok=True)
    with open(FEED, "w") as f:
        f.write(xml)
    return len(items)


# ---------- the auto blog: one Q Notes post per episode ----------
NOTES_DIR = "notes"
NOTES_INDEX = "notes.html"
START, END = "<!-- podcast-notes:start (written by podcast_lib.py, don't edit by hand) -->", "<!-- podcast-notes:end -->"
CHIP = '<button type="button" class="nf-chip" data-t="pod" aria-pressed="false">Power Back Weekly</button>'


def _when(e):
    d = dt.date.fromisoformat(e["date"])
    return d.strftime("%b ") + str(d.day), d.strftime("%B ") + str(d.day) + d.strftime(", %Y")


def _paras(script):
    out = []
    for block in str(script or "").replace("\r", "").split("\n\n"):
        block = " ".join(block.split())
        if block:
            out.append(f"<p>{_x(block)}</p>")
    return "\n".join(out)


def post_html(e):
    short, long = _when(e)
    url = f"{SITE}/{NOTES_DIR}/pbw-{e['id']}.html"
    kind = {"weekly": "Sunday recap", "thursday": "Thursday with Mav", "bonus": "Special Session", "guest": "On the Record", "trailer": "Trailer"}.get(e["type"], "Episode")
    mins = max(1, round((e.get("seconds") or 60) / 60))
    return f"""<!DOCTYPE html>
<!--
  Built by maveriQ B Jackson, founder of The Q Collective
  maveriqbjackson.com
-->
<html lang="en"><head>
<meta name="author" content="maveriQ B Jackson">
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<base href="/">
<title>{_x(e['title'])} | Power Back Weekly | The Q Collective</title>
<meta name="description" content="{_x(e['summary'])}">
<meta property="og:type" content="article"><meta property="og:site_name" content="The Q Collective">
<meta property="og:title" content="{_x(e['title'])}"><meta property="og:description" content="{_x(e['summary'])}">
<meta property="og:url" content="{url}"><meta property="og:image" content="{SITE}/og/podcast.png">
<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="{url}">
<link rel="alternate" type="application/rss+xml" title="Power Back Weekly" href="{SITE}/{FEED}">
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600&family=DM+Mono:wght@400;500&family=Playfair+Display:wght@700;900&display=swap" rel="stylesheet">
<link rel="stylesheet" href="q-chrome.css">
<style>
  body{{margin:0;background:#F9F6F0;font-family:'DM Sans',sans-serif;color:#1a1a1a;line-height:1.75;-webkit-font-smoothing:antialiased}}
  a{{color:#1B3A6B}}
  /* site header (same as every other page) */
  .top-stripe {{ height: 5px; background: linear-gradient(90deg, #B8962E 0%, #D4AF50 50%, #B8962E 100%); }}
  .topbar {{ position: sticky; top: 0; z-index: 50; background: rgba(18,40,72,0.97); backdrop-filter: blur(6px); border-bottom: 1px solid rgba(184,150,46,0.25); }}
  .topbar-inner {{ max-width: 1100px; margin: 0 auto; display: flex; align-items: center; justify-content: space-between; padding: 14px 32px; gap: 16px; }}
  .brand {{ display: flex; align-items: baseline; gap: 10px; text-decoration: none; }}
  .brand-q {{ font-family: 'Source Serif 4', Georgia, serif; font-weight: 700; font-size: 26px; color: #D4AF50; line-height: 1; }}
  .brand-name {{ font-size: 14px; font-weight: 600; color: #fff; }}
  @media(max-width:640px){{.topbar-inner{{padding:12px 18px}}}}
  .ph{{background:#122848;color:#fff;padding:56px 22px 46px}}
  .in{{max-width:760px;margin:0 auto}}
  .eb{{font-family:'DM Mono',monospace;font-size:11px;letter-spacing:3px;text-transform:uppercase;color:#D4AF50}}
  h1{{font-family:'Playfair Display',serif;font-weight:900;font-size:clamp(30px,5vw,46px);line-height:1.1;margin:12px 0 12px}}
  .sum{{color:rgba(255,255,255,.8);font-size:18px;margin:0 0 22px}}
  audio{{width:100%}}
  .row{{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}}
  .b{{font-family:'DM Mono',monospace;font-size:12px;letter-spacing:1.4px;text-transform:uppercase;text-decoration:none;padding:11px 16px;border-radius:6px;border:1px solid rgba(255,255,255,.3);color:#fff}}
  .b.g{{background:#B8962E;border-color:#B8962E;color:#122848}}
  main{{padding:40px 22px 70px}}
  main h2{{font-family:'Playfair Display',serif;font-size:26px;color:#122848;margin:0 0 6px}}
  .note{{font-size:14px;color:#5a5a5a;margin:0 0 20px}}
  main p{{margin:0 0 16px;font-size:17px}}
  .back{{margin-top:34px;padding-top:20px;border-top:1px solid #E0D5BE;font-size:15px}}
</style></head><body>
<div id="q-chrome-top"></div>
<header class="ph"><div class="in">
<div class="eb">Power Back Weekly &middot; {kind} &middot; {long} &middot; {mins} min</div>
<h1>{_x(e['title'])}</h1>
<p class="sum">{_x(e['summary'])}</p>
<audio controls preload="none" src="{_x(e['audio'])}"></audio>
<div class="row"><a class="b g" href="podcast.html">All episodes</a><a class="b" href="podcast.html#follow">Follow the show</a></div>
</div></header>
<main><div class="in">
<h2>Read the episode</h2>
<p class="note">{"The full script. Founder maveriQ B Jackson wrote it, and an AI voice reads it." if e.get("ai") else "The full script, read by founder maveriQ B Jackson in his own voice." if e["type"] == "thursday" else "The full transcript. The opening is founder maveriQ B Jackson in his own voice; the rest is read by an AI voice from our published data. Every fact is on the public record at theqcollective.org."}</p>
{_paras(e.get('script')) or '<p>The transcript for this episode is on its way.</p>'}
<p class="back"><a href="notes.html">&larr; All Q Notes</a> &middot; <a href="podcast.html">Power Back Weekly</a> &middot; <a href="hub.html">Look up your lawmakers</a></p>
</div></main>
<div id="q-chrome-footer"></div>
<script src="q-config.js"></script><script src="site-chrome.js"></script>
</body></html>
"""


def build_posts(d):
    """Writes a Q Notes post for every published episode and refreshes the podcast cards on notes.html."""
    eps = [e for e in d["episodes"] if os.path.exists(e["audio"])]
    os.makedirs(NOTES_DIR, exist_ok=True)
    for e in eps:
        with open(os.path.join(NOTES_DIR, f"pbw-{e['id']}.html"), "w") as f:
            f.write(post_html(e))
    try:
        with open(NOTES_INDEX) as f:
            idx = f.read()
    except FileNotFoundError:
        return 0
    cards = "\n".join(
        f'<li data-t="pod"><a class="nc" href="{NOTES_DIR}/pbw-{_x(e["id"])}.html"><span class="nc-meta">Power Back Weekly &middot; {_when(e)[0]}</span>'
        f'<span class="nc-title">{_x(e["title"])}</span><span class="nc-sum">{_x(e["summary"])}</span></a></li>'
        for e in sorted(eps, key=lambda e: (e["date"], e.get("published", "")), reverse=True))
    block = START + ("\n" + cards if cards else "") + "\n" + END
    if START in idx and END in idx:
        idx = idx[:idx.index(START)] + block + idx[idx.index(END) + len(END):]
    else:
        idx = idx.replace('<ul class="ng">', '<ul class="ng">\n' + block, 1)
    if 'data-t="pod"' not in idx.split('<ul class="ng">')[0]:
        idx = idx.replace('<button type="button" class="nf-chip" data-t="bills"', CHIP + '<button type="button" class="nf-chip" data-t="bills"', 1)
    if "(pod is written automatically)" not in idx:  # once only (it used to add the note again on every save)
        idx = idx.replace("data-t must be one of: bills, q, ai, ahead, about", "data-t must be one of: bills, q, ai, ahead, about (pod is written automatically)")
    with open(NOTES_INDEX, "w") as f:
        f.write(idx)
    return len(eps)


if __name__ == "__main__":
    n = build_feed(load())
    print(f"feed rebuilt: {n} episodes")


# --------------------------------------------------------------------------
# New-episode emails. People who signed up on the podcast page ("email me every new episode")
# get a short note each time one goes out. Needs SUPABASE_URL, SUPABASE_SERVICE_KEY, RESEND_API_KEY.
# only_episode_only=True (Sunday episodes): skip people who already get the Sunday Update, which
# has the same episode's Listen button in it.
# --------------------------------------------------------------------------
def email_new_episode(e, only_episode_only=False):
    import urllib.parse
    import urllib.request
    url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_KEY") or ""
    rk = os.environ.get("RESEND_API_KEY") or ""
    if not (url and key and rk):
        print("[episode-email] not set up (Supabase or Resend secret missing); skipped", flush=True)
        return 0
    q = "sunday_subscribers?confirmed=eq.true&unsubscribed=eq.false&episodes=eq.true&select=email,token"
    if only_episode_only:
        q += "&sunday=eq.false"
    req = urllib.request.Request(url + "/rest/v1/" + q, headers={"apikey": key, "Authorization": "Bearer " + key, "User-Agent": "QCollective-podcast/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            subs = json.loads(r.read())
    except Exception as ex:
        print(f"[episode-email] couldn't read the list: {ex}", flush=True)
        return 0
    if not subs:
        return 0
    kind = {"weekly": "Sunday recap", "thursday": "Thursday with Mav", "bonus": "Special Session", "guest": "On the Record", "trailer": "Trailer"}.get(e.get("type") or e.get("kind"), "New episode")
    link = f"{SITE}/podcast.html#{e['id']}"
    mins = max(1, round((e.get("seconds") or 0) / 60))
    sender = os.environ.get("SEND_FROM") or "The Q Collective <noreply@auth.theqcollective.org>"
    def one(s):
        off = f"{SITE}/podcast.html?do=episodes-off&token={urllib.parse.quote(s['token'])}"
        h = (f"<div style=\"background:#f4f1ea;padding:24px 12px;font-family:Georgia,serif\"><div style=\"max-width:560px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e6dfcf\">"
             f"<div style=\"background:#0b1a31;padding:22px 26px;color:#fff\"><div style=\"font:600 12px/1 monospace;letter-spacing:.18em;color:#D4AF50\">POWER BACK WEEKLY &middot; {html.escape(kind.upper())}</div>"
             f"<div style=\"font:700 26px/1.25 Georgia,serif;margin-top:10px\">{html.escape(e['title'])}</div></div>"
             f"<div style=\"padding:22px 26px;color:#222;font-size:16px;line-height:1.6\"><p style=\"margin:0 0 16px\">{html.escape(e.get('summary') or '')}</p>"
             f"<p style=\"margin:0 0 18px\"><a href=\"{link}\" style=\"display:inline-block;background:#D4AF50;color:#0b1a31;text-decoration:none;font:700 16px Arial,sans-serif;padding:12px 20px;border-radius:8px\">&#9654; Listen ({mins} min)</a></p>"
             f"<p style=\"margin:0;font-size:13px;color:#777;font-family:Arial,sans-serif\">You asked for an email every time Power Back Weekly has a new episode. <a href=\"{off}\" style=\"color:#777\">Stop these emails</a>.</p></div></div></div>")
        t = f"{kind}: {e['title']}\n\n{e.get('summary') or ''}\n\nListen ({mins} min): {link}\n\nStop these emails: {off}\n"
        return {"from": sender, "to": [s["email"]], "reply_to": "team@theqcollective.org", "subject": f"New on Power Back Weekly: {e['title']}", "html": h, "text": t,
                "headers": {"List-Unsubscribe": f"<{off}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}}
    sent = 0
    for i in range(0, len(subs), 100):
        batch = [one(s) for s in subs[i:i + 100]]
        r = urllib.request.Request("https://api.resend.com/emails/batch", method="POST", data=json.dumps(batch).encode(),
                                   headers={"Authorization": "Bearer " + rk, "Content-Type": "application/json", "User-Agent": "QCollective-podcast/1.0"})
        via = "The Q Collective (GitHub: new-episode email)"
        try:
            urllib.request.urlopen(r, timeout=60).read(); sent += len(batch)
            for m in batch:
                hq_outbox.record(m["to"], m["subject"], m["html"], m["from"], via=via)
        except Exception as ex:
            for m in batch:
                hq_outbox.record(m["to"], m["subject"], m["html"], m["from"], ok=False, error=str(ex), via=via)
            print(f"[episode-email] batch failed: {ex}", flush=True)
    print(f"[episode-email] {sent} sent for {e['id']}", flush=True)
    return sent
