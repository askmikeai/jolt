"""
Jolt -- spec-driven course generator.

Reads a course spec (JSON) and renders, for each lesson:
  - ElevenLabs stock-narrator narration (sped up to a brisk pace)
  - a fresh on-screen card every ~15-20s (sub-cards split from each beat)
  - a multi-groove lo-fi music bed (3-4 distinct beats per video) at 16%
  - a final 1920x1080 MP4
and writes a per-lesson transcript/chapters/sources JSON for the website.

The whole pipeline is data-driven: all lesson content comes from the spec,
so it works for ANY topic, not just the one it was first built for.

Usage:
    python3 -m generator.generate_course spec.json --out build/

Env:
    ELEVENLABS_API_KEY   required (also read from ./.env)
"""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont
from scipy.io import wavfile
from scipy.signal import butter, lfilter

WIDTH, HEIGHT = 1920, 1080
FPS = 30
SR = 44100
DEFAULT_VOICE = "21m00Tcm4TlvDq8ikWAM"  # Rachel - clear stock narrator
DEFAULT_TEMPO = 1.16
MUSIC_VOLUME = 0.16
CARD_SECONDS = 18.0  # aim for a new card roughly this often


# --------------------------------------------------------------------------- #
# Setup
# --------------------------------------------------------------------------- #

def load_env(path):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def font(size, bold=False):
    candidates = [
        f"/System/Library/Fonts/Supplemental/Arial{' Bold' if bold else ''}.ttf",
        f"/System/Library/Fonts/Supplemental/Helvetica{' Bold' if bold else ''}.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            return ImageFont.truetype(c, size)
    return ImageFont.load_default()


TITLE = font(60, True)
SUB = font(44, True)
BODY = font(34)
CAPTION = font(34, True)
TERM = font(40, True)
SMALL = font(24)
TAG = font(26, True)


def run(cmd):
    subprocess.run(cmd, check=True)


def duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True).strip()
    return float(out)


# --------------------------------------------------------------------------- #
# Visuals
# --------------------------------------------------------------------------- #

_PALETTE = ["#2563eb", "#14b8a6", "#f59e0b", "#ef4444", "#7c3aed", "#0ea5e9"]


def wrap(draw, text, fnt, max_width):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            test = f"{cur} {word}".strip()
            if draw.textbbox((0, 0), test, font=fnt)[2] <= max_width:
                cur = test
            else:
                if cur:
                    lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
    return lines


def scrape_image_url(page_url):
    try:
        r = requests.get(page_url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
    except Exception:
        return None
    for pat in [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
    ]:
        m = re.search(pat, r.text, re.I)
        if m:
            return m.group(1).replace("&amp;", "&")
    return None


_image_cache = {}


def download_image(url, tag, workdir):
    if not url:
        return None
    if url in _image_cache:
        return _image_cache[url]
    img_url = scrape_image_url(url)
    result = None
    if img_url:
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if img_url.startswith("/"):
            img_url = re.match(r"https?://[^/]+", url).group(0) + img_url
        dest = workdir / f"src_{tag}.jpg"
        try:
            r = requests.get(img_url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            dest.write_bytes(r.content)
            with Image.open(dest) as im:
                if im.width >= 240 and im.height >= 160:
                    result = dest
        except Exception:
            result = None
    _image_cache[url] = result
    return result


def _panel(w, h):
    img = Image.new("RGB", (w, h), "#0f172a")
    d = ImageDraw.Draw(img)
    for y in range(h):
        bl = y / h
        d.line((0, y, w, y), fill=(int(15 + bl * 12), int(23 + bl * 20), int(42 + bl * 30)))
    return img, d


def _header(d, term, accent, w):
    d.rounded_rectangle((70, 60, w - 70, 178), radius=26, fill="#111827", outline=accent, width=4)
    lines = wrap(d, term, TERM, w - 200)
    ty = 96 if len(lines) == 1 else 72
    for line in lines[:2]:
        tw = d.textbbox((0, 0), line, font=TERM)[2]
        d.text(((w - tw) // 2, ty), line, font=TERM, fill="#f8fafc")
        ty += 50


def _foot(d, caption, w, h):
    cy = h - 150
    for line in wrap(d, caption, BODY, w - 120)[:3]:
        tw = d.textbbox((0, 0), line, font=BODY)[2]
        d.text(((w - tw) // 2, cy), line, font=BODY, fill="#cbd5e1")
        cy += 44


def fallback_visual(term, caption, seed):
    W, H = 1100, 660
    img, d = _panel(W, H)
    accent = _PALETTE[seed % len(_PALETTE)]
    _header(d, term, accent, W)
    motif = seed % 5
    y0 = 230
    if motif == 0:
        for i, lab in enumerate(["input", "model", "output"]):
            x = [180, 500, 820][i]
            d.rounded_rectangle((x - 90, y0, x + 90, y0 + 130), radius=22, fill=_PALETTE[(seed + i) % 6])
            tw = d.textbbox((0, 0), lab, font=BODY)[2]
            d.text((x - tw // 2, y0 + 48), lab, font=BODY, fill="white")
            if i < 2:
                nx = [180, 500, 820][i + 1]
                d.line((x + 90, y0 + 65, nx - 90, y0 + 65), fill="#94a3b8", width=8)
                d.polygon([(nx - 90, y0 + 50), (nx - 90, y0 + 80), (nx - 60, y0 + 65)], fill="#94a3b8")
    elif motif == 1:
        for i, name in enumerate(["layer 1", "layer 2", "layer 3", "layer 4"]):
            y = y0 + i * 78
            d.rounded_rectangle((220, y, 880, y + 62), radius=16, fill=_PALETTE[(seed + i) % 6])
            d.text((250, y + 16), name, font=BODY, fill="white")
    elif motif == 2:
        d.rounded_rectangle((120, y0, 470, y0 + 200), radius=22, fill=_PALETTE[seed % 6])
        d.rounded_rectangle((630, y0, 980, y0 + 200), radius=22, fill=_PALETTE[(seed + 2) % 6])
        d.text((525, y0 + 80), "vs", font=SUB, fill="#f8fafc")
        for cx in (235, 745):
            d.ellipse((cx, y0 + 60, cx + 70, y0 + 130), fill="#0b1020")
    elif motif == 3:
        cx, cy, rad = 550, y0 + 110, 110
        d.arc((cx - rad, cy - rad, cx + rad, cy + rad), 30, 320, fill=accent, width=12)
        d.polygon([(cx + rad - 18, cy - 70), (cx + rad + 18, cy - 70), (cx + rad, cy - 36)], fill=accent)
        for i in range(5):
            s = 70 + i * 34
            d.rectangle((300 + i * 90, cy + 150, 360 + i * 90, cy + 210), fill=(s, s, s + 20))
    else:
        gx, gy, cell = 360, y0, 56
        for r in range(5):
            for c in range(5):
                s = 40 + ((r * c * 37) % 160)
                d.rectangle((gx + c * cell, gy + r * cell, gx + c * cell + cell - 6, gy + r * cell + cell - 6),
                            fill=(s // 2, s, 120 + s // 2))
    _foot(d, caption, W, H)
    return img


def render_card(course_title, lesson, card, index, seed, image_path, workdir):
    canvas = Image.new("RGB", (WIDTH, HEIGHT), "#0b1020")
    d = ImageDraw.Draw(canvas)
    for y in range(HEIGHT):
        bl = y / HEIGHT
        d.line((0, y, WIDTH, y), fill=(int(11 + bl * 10), int(16 + bl * 35), int(32 + bl * 25)))

    box = (90, 230, 1120, 910)
    visual = None
    if image_path:
        try:
            visual = Image.open(image_path).convert("RGB")
        except Exception:
            visual = None
    if visual is None:
        visual = fallback_visual(card["term"], card["caption"], seed)
    bw, bh = box[2] - box[0], box[3] - box[1]
    visual = visual.copy()
    visual.thumbnail((bw, bh))
    framed = Image.new("RGB", (bw, bh), "#0b1020")
    framed.paste(visual, ((bw - visual.width) // 2, (bh - visual.height) // 2))
    canvas.paste(framed, (box[0], box[1]))
    d.rounded_rectangle(box, radius=22, outline="#334155", width=4)

    d.rounded_rectangle((90, 70, 470, 140), radius=18, fill=_PALETTE[(lesson["num"] - 1) % 6])
    d.text((116, 88), f"LESSON {lesson['num']}", font=TAG, fill="white")
    d.text((500, 78), lesson["title"], font=TITLE, fill="#f8fafc")
    d.text((502, 150), lesson["subtitle"], font=SMALL, fill="#7dd3fc")

    rx = 1190
    d.text((rx, 250), card["term"], font=SUB, fill="#facc15")
    cy = 330
    for line in wrap(d, card["caption"], CAPTION, 620):
        d.text((rx, cy), line, font=CAPTION, fill="#67e8f9")
        cy += 46
    gloss = card.get("text") or card["caption"]
    by = cy + 36
    for line in wrap(d, gloss, BODY, 640)[:12]:
        d.text((rx, by), line, font=BODY, fill="#dbeafe")
        by += 40

    if card.get("url"):
        d.text((90, 945), f"Learn: {card['url']}", font=SMALL, fill="#cbd5e1")
    if card.get("query"):
        d.text((90, 985), f"Image cue: {card['query']}", font=SMALL, fill="#94a3b8")
    dest = workdir / f"card_L{lesson['num']}_{index:03d}.png"
    canvas.save(dest)
    return dest


# --------------------------------------------------------------------------- #
# Audio: ElevenLabs narration + multi-groove lo-fi
# --------------------------------------------------------------------------- #

def elevenlabs_tts(text, dest, voice_id):
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY missing (set it or put it in ./.env)")
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        json={"text": text, "model_id": "eleven_multilingual_v2",
              "voice_settings": {"stability": 0.40, "similarity_boost": 0.72,
                                 "style": 0.30, "use_speaker_boost": True}},
        timeout=300,
    )
    if r.status_code != 200:
        raise RuntimeError(f"ElevenLabs {r.status_code}: {r.text[:300]}")
    dest.write_bytes(r.content)
    return dest


GROOVES = [
    {"name": "dusk", "bpm": 78, "swing": 0.14, "kicks": (0.0, 2.5),
     "chords": [[146.83, 174.61, 220.00, 261.63], [196.00, 246.94, 293.66, 349.23],
                [130.81, 164.81, 196.00, 246.94], [110.00, 164.81, 196.00, 261.63]],
     "bass": [73.42, 98.00, 65.41, 55.00]},
    {"name": "rainy", "bpm": 72, "swing": 0.16, "kicks": (0.0, 1.5),
     "chords": [[110.00, 130.81, 164.81, 196.00], [146.83, 174.61, 220.00, 261.63],
                [196.00, 246.94, 293.66, 349.23], [130.81, 164.81, 196.00, 246.94]],
     "bass": [55.00, 73.42, 98.00, 65.41]},
    {"name": "tape", "bpm": 82, "swing": 0.11, "kicks": (0.0, 2.0),
     "chords": [[174.61, 220.00, 261.63, 329.63], [164.81, 196.00, 246.94, 293.66],
                [146.83, 174.61, 220.00, 261.63], [196.00, 246.94, 293.66, 349.23]],
     "bass": [87.31, 82.41, 73.42, 98.00]},
    {"name": "midnight", "bpm": 75, "swing": 0.15, "kicks": (0.0, 2.5),
     "chords": [[155.56, 185.00, 233.08, 277.18], [174.61, 207.65, 261.63, 311.13],
                [116.54, 146.83, 185.00, 233.08], [155.56, 196.00, 233.08, 311.13]],
     "bass": [77.78, 87.31, 58.27, 77.78]},
    {"name": "sunrise", "bpm": 85, "swing": 0.10, "kicks": (0.0, 2.0),
     "chords": [[130.81, 164.81, 196.00, 246.94], [164.81, 196.00, 246.94, 293.66],
                [174.61, 220.00, 261.63, 329.63], [196.00, 246.94, 293.66, 349.23]],
     "bass": [65.41, 82.41, 87.31, 98.00]},
    {"name": "lowtide", "bpm": 70, "swing": 0.17, "kicks": (0.0, 1.5, 2.5),
     "chords": [[164.81, 196.00, 246.94, 293.66], [110.00, 130.81, 164.81, 196.00],
                [146.83, 174.61, 220.00, 261.63], [196.00, 246.94, 293.66, 349.23]],
     "bass": [82.41, 55.00, 73.42, 98.00]},
]


def _adsr(n, a, d, s_level, r):
    env = np.full(n, s_level, dtype=np.float64)
    ai, di, ri = int(a * SR), int(d * SR), int(r * SR)
    ai = min(ai, n)
    if ai:
        env[:ai] = np.linspace(0, 1, ai, endpoint=False)
    de = min(ai + di, n)
    if de > ai:
        env[ai:de] = np.linspace(1, s_level, de - ai)
    if 0 < ri < n:
        env[n - ri:] = np.linspace(s_level, 0, ri)
    return env


def render_groove(groove, length, rng):
    out = np.zeros(length, dtype=np.float64)
    beat = 60.0 / groove["bpm"]
    bar = 4 * beat
    chords, bass, swing = groove["chords"], groove["bass"], groove["swing"]

    def place(buf, start):
        i = int(start * SR)
        if i >= length:
            return
        e = min(i + len(buf), length)
        out[i:e] += buf[: e - i]

    for b in range(int(np.ceil((length / SR) / bar))):
        start = b * bar
        si = int(start * SR)
        if si >= length:
            break
        ei = min(int((start + bar) * SR), length)
        lt = np.arange(ei - si) / SR
        env = _adsr(ei - si, 0.09, 0.12, 0.82, 0.30)
        trem = 0.9 + 0.1 * np.sin(2 * np.pi * 4.5 * lt)
        pad = np.zeros(ei - si)
        for f in chords[b % 4]:
            det = 1.0 + rng.uniform(-0.0025, 0.0025)
            pad += np.sin(2 * np.pi * f * det * lt) + 0.28 * np.sin(2 * np.pi * 2 * f * det * lt)
        out[si:ei] += 0.5 * pad * env * trem / (len(chords[b % 4]) * 1.3)
        for bd in (0, 2):
            bt = np.arange(int(beat * 0.95 * SR)) / SR
            place(0.42 * np.sin(2 * np.pi * bass[b % 4] * bt) * np.exp(-bt * 3.2), start + bd * beat)
        for kpos in groove["kicks"]:
            kt = np.arange(int(0.32 * SR)) / SR
            kf = 90 * np.exp(-kt * 28) + 46
            place(0.85 * np.sin(np.cumsum(2 * np.pi * kf / SR)) * np.exp(-kt * 7.5), start + kpos * beat)
        for spos in (1.0, 3.0):
            st = np.arange(int(0.2 * SR)) / SR
            snare = (0.7 * rng.standard_normal(len(st)) + 0.3 * np.sin(2 * np.pi * 180 * st)) * np.exp(-st * 17)
            place(0.32 * snare, start + spos * beat)
        for e8 in range(8):
            pos = e8 * (beat / 2) + (beat * 0.5 * swing if e8 % 2 else 0)
            ht = np.arange(int(0.05 * SR)) / SR
            vel = 0.11 if e8 % 2 == 0 else 0.075
            place(vel * rng.standard_normal(len(ht)) * np.exp(-ht * 60), start + pos)
    return out


def generate_lofi(total, path, seed):
    n = int(total * SR)
    rng = np.random.default_rng(seed)
    nseg = int(rng.integers(3, 5))
    order = list(rng.permutation(len(GROOVES))[:nseg])
    names = [GROOVES[i]["name"] for i in order]
    bounds = np.linspace(0, n, nseg + 1).astype(np.int64)
    for i in range(1, nseg):
        bounds[i] += int(rng.uniform(-8, 8) * SR)
    bounds[0], bounds[-1] = 0, n
    bounds = np.maximum.accumulate(bounds)
    out = np.zeros(n, dtype=np.float64)
    overlap = int(2.0 * SR)
    for i in range(nseg):
        s, e = int(bounds[i]), int(bounds[i + 1])
        L = min((e - s) + (overlap if i < nseg - 1 else 0), n - s)
        seg = render_groove(GROOVES[order[i]], L, rng)
        if i > 0:
            f = min(overlap, L)
            seg[:f] *= np.linspace(0, 1, f)
        if i < nseg - 1:
            f = min(overlap, L)
            seg[-f:] *= np.linspace(1, 0, f)
        out[s:s + L] += seg
    out += rng.standard_normal(n) * 0.006
    pops = rng.integers(0, n, int(total * 45))
    out[pops] += rng.uniform(-1, 1, len(pops)) * 0.05
    bhp, ahp = butter(2, 45 / (SR / 2), btype="high")
    blp, alp = butter(2, 3000 / (SR / 2), btype="low")
    out = lfilter(blp, alp, lfilter(bhp, ahp, out))
    out = np.tanh(out * 1.2)
    out = out / (np.max(np.abs(out)) or 1.0) * 0.72
    fi, fo = int(1.5 * SR), int(2.5 * SR)
    out[:fi] *= np.linspace(0, 1, fi)
    out[-fo:] *= np.linspace(1, 0, fo)
    delay = int(0.012 * SR)
    right = np.concatenate([np.zeros(delay), out[:-delay]])
    wavfile.write(str(path), SR, (np.stack([out, right], axis=1) * 32767).astype(np.int16))
    return names


def music_bed(total, n, workdir, voice_seed):
    wav = workdir / f"lofi_L{n}.wav"
    names = generate_lofi(total, wav, seed=11 * n + 3 + voice_seed)
    bed = workdir / f"music_L{n}.m4a"
    run(["ffmpeg", "-y", "-i", str(wav), "-c:a", "aac", "-b:a", "192k", str(bed)])
    return bed, names


# --------------------------------------------------------------------------- #
# Transcript / chapters / sources (for the website)
# --------------------------------------------------------------------------- #

def sentences(text):
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]


def chunk_narration(narration, target_words):
    sents = sentences(narration)
    chunks, cur, cw = [], [], 0
    for s in sents:
        w = len(s.split())
        if cur and cw + w > target_words:
            chunks.append(" ".join(cur))
            cur, cw = [s], w
        else:
            cur.append(s)
            cw += w
    if cur:
        if chunks and cw < target_words * 0.45:
            chunks[-1] += " " + " ".join(cur)
        else:
            chunks.append(" ".join(cur))
    return chunks or [narration.strip()]


def domain_label(url):
    m = re.match(r"https?://([^/]+)", url or "")
    return (m.group(1) if m else url or "").replace("www.", "")


def transcript_data(lesson, narration_len, video_len):
    beats = lesson["beats"]
    weights = [max(len(b["narration"].split()), 1) for b in beats]
    wsum = sum(weights)
    segments, chapters, t = [], [], 0.0
    for beat, w in zip(beats, weights):
        bdur = narration_len * w / wsum
        chapters.append({"t": round(t, 2), "term": beat["term"],
                         "caption": beat["caption"], "url": beat.get("url", "")})
        sents = sentences(beat["narration"])
        sw = [max(len(s.split()), 1) for s in sents]
        sws = sum(sw)
        bt = t
        for s, swi in zip(sents, sw):
            segments.append({"t": round(bt, 2), "text": s})
            bt += bdur * swi / sws
        t += bdur
    sources, seen = [], set()
    for beat in beats:
        u = beat.get("url")
        if u and u not in seen:
            seen.add(u)
            sources.append({"term": beat["term"], "url": u, "host": domain_label(u)})
    return {"num": lesson["num"], "title": lesson["title"], "subtitle": lesson["subtitle"],
            "video": f"videos/lesson_{lesson['num']}.mp4", "duration": round(video_len, 2),
            "chapters": chapters, "segments": segments, "sources": sources}


# --------------------------------------------------------------------------- #
# Build one lesson
# --------------------------------------------------------------------------- #

def build_lesson(spec, lesson, out, work):
    n = lesson["num"]
    voice_id = spec.get("voice_id", DEFAULT_VOICE)
    tempo = spec.get("tempo", DEFAULT_TEMPO)
    print(f"\n=== Lesson {n}: {lesson['title']} ===")
    beats = lesson["beats"]

    # 1) Narration (cached so visual/music re-runs don't re-charge ElevenLabs).
    narration_text = " ".join(b["narration"] for b in beats)
    raw = work / f"voice_L{n}.mp3"
    sig = work / f"voice_L{n}.txt"
    if raw.exists() and sig.exists() and sig.read_text() == narration_text:
        print("  voice: cached")
    else:
        elevenlabs_tts(narration_text, raw, voice_id)
        sig.write_text(narration_text)
    fast = work / f"voice_L{n}_fast.m4a"
    run(["ffmpeg", "-y", "-i", str(raw), "-filter:a", f"atempo={tempo}",
         "-c:a", "aac", "-b:a", "192k", str(fast)])
    voice_len = duration(fast)
    total = voice_len + 1.2
    print(f"  voice: {voice_len:.1f}s")

    # 2) Expand beats into ~CARD_SECONDS sub-cards.
    total_words = sum(len(b["narration"].split()) for b in beats)
    spw = voice_len / max(total_words, 1)
    target_words = int(max(40, min(95, round(CARD_SECONDS / spw))))
    subcards = []
    for bi, beat in enumerate(beats):
        for ci, chunk in enumerate(chunk_narration(beat["narration"], target_words)):
            sc = dict(beat)
            sc.update(text=chunk, weight=max(len(chunk.split()), 1),
                      is_first=ci == 0, beat_index=bi)
            subcards.append(sc)

    cards, weights = [], []
    for idx, sc in enumerate(subcards):
        img = download_image(sc.get("url"), f"L{n}_{sc['beat_index']:02d}", work) if sc["is_first"] else None
        cards.append(render_card(spec["course_title"], lesson, sc, idx, idx * 3 + 1, img, work))
        weights.append(sc["weight"])
    print(f"  cards: {len(cards)} (~{total / len(cards):.0f}s each)")

    # 3) Slideshow video.
    concat = work / f"cards_L{n}.txt"
    wsum = sum(weights)
    with concat.open("w") as f:
        for card, w in zip(cards, weights):
            f.write(f"file '{card}'\n")
            f.write(f"duration {total * w / wsum:.3f}\n")
        f.write(f"file '{cards[-1]}'\n")
    silent = work / f"silent_L{n}.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat),
         "-vf", f"fps={FPS},format=yuv420p", "-c:v", "libx264", "-preset", "medium",
         "-crf", "19", str(silent)])

    # 4) Music + mix.
    bed, names = music_bed(total, n, work, hash(spec["course_title"]) % 97)
    (out / "videos").mkdir(parents=True, exist_ok=True)
    final = out / "videos" / f"lesson_{n}.mp4"
    run(["ffmpeg", "-y", "-t", f"{total:.3f}", "-i", str(silent), "-i", str(fast), "-i", str(bed),
         "-filter_complex",
         f"[1:a]volume=1.0[a1];[2:a]volume={MUSIC_VOLUME}[a2];"
         f"[a1][a2]amix=inputs=2:duration=first:dropout_transition=0[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(final)])
    print(f"  music: [{' -> '.join(names)}]")

    data = transcript_data(lesson, voice_len, duration(final))
    (out / "data").mkdir(parents=True, exist_ok=True)
    (out / "data" / f"lesson_{n}.json").write_text(json.dumps(data, indent=2))
    print(f"  done -> videos/lesson_{n}.mp4 ({data['duration'] / 60:.1f} min)")
    return data


def main():
    ap = argparse.ArgumentParser(description="Render a course from a spec JSON.")
    ap.add_argument("spec")
    ap.add_argument("--out", default="build")
    ap.add_argument("--only", type=int, nargs="*", help="only these lesson numbers")
    args = ap.parse_args()

    load_env(Path(".env"))
    spec = json.loads(Path(args.spec).read_text())
    for i, l in enumerate(spec["lessons"], 1):
        l.setdefault("num", i)
    out = Path(args.out)
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)

    lessons = [l for l in spec["lessons"] if not args.only or l["num"] in args.only]
    data = [build_lesson(spec, l, out, work) for l in lessons]
    print(f"\n=== {len(data)} lesson(s) rendered to {out}/ ===")
    # site rendering lives in build_site.py
    from generator.build_site import render_site
    render_site(spec, out)
    print(f"=== site written to {out}/ (open index.html or deploy) ===")


if __name__ == "__main__":
    main()
