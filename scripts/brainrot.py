#!/usr/bin/env python3
"""brainrot: turn Claude's last response into a narrated, captioned video over gameplay footage.

  brainrot.py render [--previous] [--text-file F] [--transcript F] [--no-play]
  brainrot.py auto on|off|status
  brainrot.py hook            (Stop hook: reads hook JSON on stdin, renders in background if auto is on)
"""
import json, os, random, re, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from urllib.parse import urlencode

HOME = Path.home()
CFG_PATH = Path(os.environ.get("BRAINROT_CONFIG", HOME / ".config/claude-brainrot/config.json"))
DEFAULTS = {
    "auto": False,
    "background_dir": str(HOME / ".config/claude-brainrot/backgrounds"),  # drop gameplay .mp4s here
    "output_dir": str(HOME / "Videos/claude-brainrot"),
    "tts": "auto",          # auto | edge-tts | piper | espeak-ng | espeak | say
    "voice": "",            # edge-tts voice (en-US-GuyNeural), piper .onnx path, or espeak voice
    "player": "",           # e.g. "mpv --really-quiet"; empty = xdg-open / open
    "size": "720x1280",
    "max_chars": 2500,
    "min_chars": 40,
    "keep": 20,             # how many old videos to keep in output_dir
    "cut_every": 4,         # seconds per background cut (fast cuts hold attention)
    # Pexels: active when PEXELS_API_KEY is set (env, "pexels_api_key" here, or .env in plugin root / config dir)
    "pexels_api_key": "",
    "pexels_cache_dir": str(HOME / ".cache/claude-brainrot/pexels"),
    "pexels_cache_max": 30,  # rotating pool; each render downloads 1 fresh clip, oldest is dropped
    "pexels_queries": ["parkour", "skateboarding", "kinetic sand", "slime", "satisfying", "drone racing",
                       "roller coaster", "snowboarding", "surfing", "car drifting", "motocross", "dominoes",
                       "paint mixing", "soap cutting", "bmx", "wingsuit", "go kart", "skiing"],
}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov"}
INSTALL_HINT = "install: sudo apt install ffmpeg espeak-ng   (nicer voice: pipx install edge-tts)"


def cfg():
    try:
        return {**DEFAULTS, **json.loads(CFG_PATH.read_text())}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_cfg(c):
    CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CFG_PATH.write_text(json.dumps(c, indent=2) + "\n")


# ---------- transcript ----------

def find_transcript(cwd):
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve()))
    files = sorted((HOME / ".claude/projects" / slug).glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def turns(path):
    """[(prompt_text, final_response_text)] -- final response = assistant text after the turn's last tool call."""
    out = []
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        c = (e.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else [b for b in c or [] if isinstance(b, dict)]
        if e.get("type") == "user" and not e.get("isMeta") and not any(b.get("type") == "tool_result" for b in blocks):
            out.append([" ".join(b.get("text", "") for b in blocks), []])
        elif e.get("type") == "assistant" and out:
            for b in blocks:
                if b.get("type") == "tool_use":
                    out[-1][1] = []
                elif b.get("type") == "text" and b.get("text", "").strip():
                    out[-1][1].append(b["text"])
    return [(p, "\n\n".join(t)) for p, t in out]


def previous_response(path):
    """Newest non-empty response before the current (in-progress) turn."""
    for _, resp in reversed(turns(path)[:-1]):
        if resp.strip():
            return resp
    return ""


# ---------- text -> speech ----------

PATH_RE = re.compile(r"(?<![\w/])(?:~|\.{1,2})?/?[\w.@+-]+(?:/[\w.@+-]+)+/?")


def speak_path(m):
    """/home/me/Videos/brainrot-20261210-134116.mp4 -> 'brainrot mp4'; leaves on/off, and/or alone."""
    p = m[0]
    is_dir, parts = p.endswith("/"), [x for x in p.split("/") if x not in ("", "~", ".", "..")]
    if not parts or not (p[0] in "/~." or is_dir or len(parts) > 2 or "." in parts[-1]):
        return p
    name = re.sub(r"[-_.]?\d{5,}", "", parts[-1])          # timestamps / ids in filenames
    name = re.sub(r"\.(\w+)$", r" \1", name)               # report.md -> report md
    name = re.sub(r"[-_.]+", " ", name).strip() or parts[-1]
    return name + (" folder" if is_dir else "")


def clean(md, limit):
    t = re.sub(r"```.*?```", " (code block skipped.) ", md, flags=re.S)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)          # links/images -> label
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "an ID", t, flags=re.I)
    t = re.sub(r"(\.\w+):(\d+)\b", r"\1 line \2", t)          # file.py:42 -> line 42
    t = PATH_RE.sub(speak_path, t)
    t = re.sub(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", "", t)  # git hashes
    t = re.sub(r"\b\d{7,}\b", "a long number", t)
    t = re.sub(r"(?<=\w)/(?=[\s).,;:]|$)", "", t)               # trailing slash: fonts/ -> fonts
    for unit, word in (("px", "pixels"), ("ms", "milliseconds"), ("KB", "kilobytes"), ("MB", "megabytes"), ("GB", "gigabytes")):
        t = re.sub(rf"(\d)\s?{unit}\b", rf"\1 {word}", t)
    t = re.sub(r"^\s*([-*+]|\d+\.)\s+", "", t, flags=re.M)     # bullets
    t = re.sub(r"^\s*\|?[-:| ]+\|[-:| ]*$", "", t, flags=re.M)  # table separator rows
    t = re.sub(r"[*~]+", "", t)                                  # emphasis
    t = re.sub(r"[#_>|]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        cut = t[:limit]
        t = cut[: cut.rfind(". ") + 1 or limit] + " ...and the rest is in the text."
    return t


def tts(text, out_base, c):
    """Returns path of the generated audio file, or raises RuntimeError."""
    voice, txt = c["voice"], out_base.with_suffix(".txt")
    txt.write_text(text)
    engines = {
        "edge-tts": lambda: (["edge-tts", "--voice", voice or "en-US-GuyNeural", "-f", str(txt),
                              "--write-media", str(out_base) + ".mp3", "--write-subtitles", str(out_base) + ".srt"],
                             str(out_base) + ".mp3", None),  # .srt = sentence timings, used to sync captions
        "piper": lambda: (["piper", "--model", voice, "--output_file", str(out_base) + ".wav"],
                          str(out_base) + ".wav", text) if voice.endswith(".onnx") else None,
        "espeak-ng": lambda: (["espeak-ng", "-s", "175", *(["-v", voice] if voice else []), "-f", str(txt),
                               "-w", str(out_base) + ".wav"], str(out_base) + ".wav", None),
        "espeak": lambda: (["espeak", "-s", "175", *(["-v", voice] if voice else []), "-f", str(txt),
                            "-w", str(out_base) + ".wav"], str(out_base) + ".wav", None),
        "say": lambda: (["say", *(["-v", voice] if voice else []), "-f", str(txt), "-o", str(out_base) + ".aiff"],
                        str(out_base) + ".aiff", None),
    }
    order = [c["tts"]] if c["tts"] != "auto" else list(engines)
    errors = []
    for name in order:
        spec = engines.get(name, lambda: None)()
        if not spec or not shutil.which(spec[0][0]):
            continue
        cmd, out, stdin = spec
        r = subprocess.run(cmd, input=stdin, text=True, capture_output=True)
        if r.returncode == 0 and Path(out).exists() and Path(out).stat().st_size > 0:
            return out
        errors.append(f"{name}: {r.stderr.strip()[-200:]}")  # e.g. edge-tts offline -> fall through
    raise RuntimeError("no working TTS engine. " + ("; ".join(errors) or INSTALL_HINT))


# ---------- video ----------

def duration(path):
    err = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
CAPTION_COLORS = ["&H00FFFFFF", "&H0000F0FF", "&H0066FF33"]  # ASS BGR: white, yellow, green


def read_srt(path):
    """Sentence cues [(start, end, text)] from an edge-tts .srt, or [] if missing."""
    try:
        raw = Path(path).read_text()
    except OSError:
        return []
    sec = lambda h, m, s_, ms: int(h) * 3600 + int(m) * 60 + int(s_) + int(ms) / 1000
    pat = r"(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)\s*\n(.+?)(?:\n\s*\n|\Z)"
    return [(sec(*m[0:4]), sec(*m[4:8]), " ".join(m[8].split())) for m in re.findall(pat, raw, re.S)]


def chunks(text, max_words=3, max_chars=14):
    """Short punchy caption chunks: 1-3 words, break early after punctuation."""
    out, cur = [], []
    for wd in text.split():
        if cur and (len(cur) >= max_words or len(" ".join(cur + [wd])) > max_chars):
            out.append(" ".join(cur))
            cur = []
        cur.append(wd)
        if wd[-1] in ".,!?;:":
            out.append(" ".join(cur))
            cur = []
    return out + ([" ".join(cur)] if cur else [])


def ass_time(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def write_ass(text, total, path, w, h, sentences=()):
    """Short-form style captions: big uppercase pop-in words. Timing per sentence (edge-tts) or whole clip,
    split across chunks by character count."""
    # ponytail: within a sentence, words are timed by character share; real word boundaries need the edge_tts library
    spans = list(sentences) or [(0.0, total, text)]
    font = "Anton" if (FONT_DIR / "Anton-Regular.ttf").exists() else "DejaVu Sans"
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,{font},{h * 0.095:.0f},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,{h * 0.006:.0f},{h * 0.004:.0f},5,{w * 0.06:.0f},{w * 0.06:.0f},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines, n = [], 0
    for start, end, sent in spans:
        parts = chunks(sent)
        chars = sum(len(q) + 2 for q in parts) or 1
        t = start
        for q in parts:
            d = (end - start) * (len(q) + 2) / chars
            pop = (r"{\fscx55\fscy55\t(0,80,\fscx112\fscy112)\t(80,150,\fscx100\fscy100)"
                   rf"\frz{random.uniform(-3, 3):.1f}\c{CAPTION_COLORS[n % 3]}&}}")
            lines.append(f"Dialogue: 0,{ass_time(t)},{ass_time(t + d)},Pop,,0,0,0,,{pop}{q.upper()}")
            t, n = t + d, n + 1
    Path(path).write_text(head + "\n".join(lines) + "\n")


def pexels_key(c):
    key = os.environ.get("PEXELS_API_KEY") or c["pexels_api_key"]
    for env in (Path(__file__).resolve().parent.parent / ".env", CFG_PATH.parent / ".env"):
        if key:
            break
        try:
            m = re.search(r"^\s*PEXELS_API_KEY\s*=\s*['\"]?([^'\"\s]+)", env.read_text(), re.M)
            key = m[1] if m else ""
        except OSError:
            pass
    return key


def http(url, key=None, timeout=30):
    headers = {"User-Agent": "claude-brainrot/0.1", **({"Authorization": key} if key else {})}
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)


def pexels_refresh(c):
    """Download fresh portrait clips into the rotating cache. Failures (offline, bad key) are ignored."""
    key, cache = pexels_key(c), Path(c["pexels_cache_dir"]).expanduser()
    if not key:
        return
    cache.mkdir(parents=True, exist_ok=True)
    have = {p.stem for p in cache.glob("*.mp4")}
    want = 3 if len(have) < 3 else 1
    for _ in range(want * 3):
        if want == 0:
            break
        q = {"query": random.choice(c["pexels_queries"]), "orientation": "portrait",
             "per_page": 15, "page": random.randint(1, 5)}
        try:
            vids = json.load(http("https://api.pexels.com/videos/search?" + urlencode(q), key))["videos"]
        except (OSError, ValueError, KeyError) as e:
            print(f"brainrot: pexels unavailable ({e}), using cached clips", file=sys.stderr)
            break
        vids = [v for v in vids if v.get("duration", 0) >= 5 and f"pexels-{v['id']}" not in have]
        if not vids:
            continue
        v = random.choice(vids)
        files = sorted((f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("height")),
                       key=lambda f: f["height"])
        f = next((f for f in files if f["height"] >= 1280), files[-1] if files else None)  # smallest >= 720p
        if not f:
            continue
        dest = cache / f"pexels-{v['id']}.mp4"
        part = dest.with_suffix(f".{os.getpid()}.part")
        try:
            with http(f["link"], timeout=60) as r, open(part, "wb") as out:
                shutil.copyfileobj(r, out)
            part.rename(dest)
        except OSError:
            part.unlink(missing_ok=True)
            continue
        have.add(dest.stem)
        want -= 1
    for old in sorted(cache.glob("*.mp4"), key=lambda p: p.stat().st_mtime)[: -int(c["pexels_cache_max"])]:
        old.unlink(missing_ok=True)


def background(c, need, w, h):
    """-> (ffmpeg input args, filter_complex chain ending in [bg]). Fast random cuts across the clip pool."""
    pexels_refresh(c)
    pool = [p for d in (c["background_dir"], c["pexels_cache_dir"]) for p in Path(d).expanduser().glob("*")
            if p.suffix.lower() in VIDEO_EXT]
    fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30"
    if not pool:  # no footage at all: procedural "game of life" background
        return (["-f", "lavfi", "-t", f"{need:.2f}", "-i", f"life=s={w // 8}x{h // 8}:mold=10:r=30:ratio=0.1:"
                 f"death_color=#101030:life_color=#00e5ff"], f"[0:v]scale={w}:{h}:flags=neighbor,setsar=1[bg]")
    durs, args, total, last = {}, [], 0.0, None
    seg = float(c["cut_every"])
    while total < need + 0.5:
        p = random.choice([x for x in pool if x != last] or pool)
        last, d = p, durs.setdefault(p, duration(str(p)))
        if d < 1:
            pool.remove(p)  # unreadable clip
            if not pool:
                return background({**c, "background_dir": "/nonexistent", "pexels_cache_dir": "/nonexistent"}, need, w, h)
            continue
        length = min(seg, d)
        args += ["-ss", f"{random.uniform(0, d - length):.2f}", "-t", f"{length:.2f}", "-i", str(p)]
        total += length
    n = len(args) // 6
    chain = ";".join(f"[{i}:v]{fit}[v{i}]" for i in range(n))
    return args, chain + ";" + "".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[bg]"


def play(path, c):
    cmd = c["player"].split() if c["player"] else (["open"] if sys.platform == "darwin" else ["xdg-open"])
    subprocess.Popen([*cmd, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def render(text, c, do_play=True):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found. " + INSTALL_HINT)
    spoken = clean(text, int(c["max_chars"]))
    if len(spoken) < 3:
        raise RuntimeError("nothing to narrate")
    out_dir = Path(c["output_dir"]).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / time.strftime("brainrot-%Y%m%d-%H%M%S.mp4")
    w, h = (int(x) for x in c["size"].split("x"))
    with tempfile.TemporaryDirectory() as tmp:
        audio = tts(spoken, Path(tmp) / "voice", c)
        dur = duration(audio) or 1.0
        write_ass(spoken, dur, Path(tmp) / "subs.ass", w, h, read_srt(Path(tmp) / "voice.srt"))
        bg_in, bg_chain = background(c, dur, w, h)
        n_in = bg_in.count("-i")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *bg_in, "-i", audio, "-filter_complex",
               f"{bg_chain};[bg]subtitles=subs.ass:fontsdir='{FONT_DIR}'[v]", "-map", "[v]", "-map", f"{n_in}:a",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-t", f"{dur:.2f}", "-shortest", str(out)]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True)  # cwd=tmp: no path escaping in subtitles=
        if r.returncode:
            raise RuntimeError("ffmpeg failed: " + r.stderr.strip()[-500:])
    for old in sorted(out_dir.glob("brainrot-*.mp4"))[: -int(c["keep"])]:
        old.unlink(missing_ok=True)
    if do_play:
        play(str(out), c)
    return out


# ---------- entry points ----------

def main(argv):
    c, cmd = cfg(), (argv[1] if len(argv) > 1 else "render")
    if cmd == "auto":
        arg = argv[2].lower() if len(argv) > 2 else "status"
        if arg in ("on", "off"):
            c["auto"] = arg == "on"
            save_cfg(c)
        print(f"brainrot auto={'on' if c['auto'] else 'off'}  config={CFG_PATH}  backgrounds={c['background_dir']}")
        return 0

    if cmd == "hook":
        try:
            data = json.load(sys.stdin)
        except ValueError:
            return 0
        if not c["auto"] or data.get("stop_hook_active"):
            return 0
        tr = data.get("transcript_path")
        ts = turns(tr) if tr and Path(tr).exists() else []
        if ts and "brainrot:" in ts[-1][0]:  # don't narrate the /brainrot:* command's own reply
            return 0
        text = data.get("last_assistant_message") or (ts[-1][1] if ts else "")
        if len(text.strip()) < int(c["min_chars"]):
            return 0
        f = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        f.write(text)
        f.close()
        log = open(Path(tempfile.gettempdir()) / "claude-brainrot.log", "a")
        subprocess.Popen([sys.executable, __file__, "render", "--text-file", f.name, "--rm-text"],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        return 0  # never block Claude; rendering continues detached

    if cmd == "render":
        args = argv[2:]
        opt = lambda k: args[args.index(k) + 1] if k in args and args.index(k) + 1 < len(args) else None
        if opt("--text-file"):
            text = Path(opt("--text-file")).read_text()
            if "--rm-text" in args:
                os.unlink(opt("--text-file"))
        else:
            tr = opt("--transcript") or find_transcript(os.getcwd())
            if not tr:
                print("brainrot: no transcript found for this directory")
                return 1
            text = previous_response(tr) if "--previous" in args else (turns(tr) or [("", "")])[-1][1]
        try:
            print(f"brainrot: {render(text, c, '--no-play' not in args)}")
            return 0
        except RuntimeError as e:
            print(f"brainrot: {e}")
            return 1

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
