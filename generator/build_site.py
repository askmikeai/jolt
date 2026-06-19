"""
Jolt -- static site renderer.

Turns the per-lesson JSON produced by generate_course.py into a
LinkedIn-Learning / Lynda-style site: one page per lesson with the video,
a synced clickable transcript, a chapter list, and the source links.

Can be called as a function (render_site) from generate_course, or run
standalone against an already-rendered build dir:

    python3 -m generator.build_site spec.json --out build/
"""

import argparse
import html
import json
import re
import subprocess
from pathlib import Path

import requests
from PIL import Image

# askmikeai.com palette: charcoal neutrals, pink->orange brand gradient, teal accent
_ACCENTS = ["#ec4899", "#f97316", "#2dd4bf", "#f43f5e", "#fb923c", "#14b8a6"]


def make_poster(video_path, dest, at=0.32):
    """Extract a representative frame as a poster image (best-effort)."""
    try:
        dur = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)], text=True).strip())
        subprocess.run(["ffmpeg", "-y", "-ss", f"{dur * at:.1f}", "-i", str(video_path),
                        "-frames:v", "1", "-q:v", "3", str(dest)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return dest.exists()
    except Exception:
        return False


def fmt_ts(s):
    return f"{int(s // 60)}:{int(s % 60):02d}"


def _meta(h, props):
    for p in props:
        for pat in (r'<meta[^>]+(?:property|name)=["\']' + p + r'["\'][^>]+content=["\']([^"\']+)["\']',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']' + p + r'["\']'):
            m = re.search(pat, h, re.I)
            if m:
                return html.unescape(m.group(1)).strip()
    return ""


_preview_cache = {}


def fetch_link_preview(url, dest_dir, tag):
    """Fetch og: metadata for a WhatsApp-style link preview. Downloads the
    preview image locally so it deploys with the site. Best-effort."""
    if url in _preview_cache:
        return _preview_cache[url]
    prev = {"image": "", "title": "", "desc": ""}
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        h = r.text
    except Exception:
        _preview_cache[url] = prev
        return prev
    prev["title"] = _meta(h, ["og:title", "twitter:title"]) or \
        ((re.search(r"<title[^>]*>([^<]+)", h, re.I) or [None, ""])[1] or "").strip()
    prev["desc"] = _meta(h, ["og:description", "twitter:description", "description"])
    img = _meta(h, ["og:image", "twitter:image", "og:image:url"])
    if img:
        if img.startswith("//"):
            img = "https:" + img
        if img.startswith("/"):
            img = re.match(r"https?://[^/]+", url).group(0) + img
        try:
            ir = requests.get(img, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            ir.raise_for_status()
            dest_dir.mkdir(parents=True, exist_ok=True)
            ext = ".png" if ir.headers.get("content-type", "").endswith("png") else ".jpg"
            f = dest_dir / f"preview_{tag}{ext}"
            f.write_bytes(ir.content)
            with Image.open(f) as im:  # reject tiny/placeholder thumbnails
                if im.width >= 240 and im.height >= 140:
                    prev["image"] = f"assets/previews/{f.name}"
                else:
                    f.unlink(missing_ok=True)
        except Exception:
            pass
    _preview_cache[url] = prev
    return prev


def _og(title, desc, page_url, image_url):
    """Open Graph + Twitter Card tags so shared links (WhatsApp, iMessage,
    Slack, X, Facebook) render a rich preview. image_url should be absolute."""
    t, d = html.escape(title), html.escape(desc or "")
    tags = [
        f'<meta property="og:title" content="{t}">',
        f'<meta property="og:description" content="{d}">',
        '<meta property="og:type" content="website">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{t}">',
        f'<meta name="twitter:description" content="{d}">',
    ]
    if page_url:
        tags.append(f'<meta property="og:url" content="{page_url}">')
    if image_url:
        tags += [
            f'<meta property="og:image" content="{image_url}">',
            '<meta property="og:image:width" content="1920">',
            '<meta property="og:image:height" content="1080">',
            f'<meta property="og:image:alt" content="{t}">',
            f'<meta name="twitter:image" content="{image_url}">',
        ]
    return "\n".join(tags)


def _abs(base, rel):
    return f"{base}/{rel}" if (base and rel) else (rel or "")


def _nav(lessons, active):
    out = []
    for l in lessons:
        cls = "rail-item active" if l["num"] == active else "rail-item"
        out.append(
            f'<a class="{cls}" href="lesson_{l["num"]}.html">'
            f'<span class="rail-num">{l["num"]}</span>'
            f'<span class="rail-text"><strong>{html.escape(l["title"])}</strong>'
            f'<em>{html.escape(l["subtitle"])}</em></span></a>')
    return "\n".join(out)


def _lesson_page(spec, lessons, data):
    n = data["num"]
    prev = (f'<a class="ghost" href="lesson_{n-1}.html">&larr; Previous</a>'
            if n > 1 else "<span></span>")
    nxt = (f'<a class="primary" href="lesson_{n+1}.html">Next lesson &rarr;</a>'
           if n < len(lessons) else '<a class="primary" href="index.html">Finish &rarr;</a>')
    base = spec.get("site_url", "").rstrip("/")
    og = _og(f"Lesson {n}: {data['title']} — {spec['course_title']}",
             data.get("subtitle", ""), _abs(base, f"lesson_{n}.html"),
             _abs(base, data.get("poster", "")))
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lesson {n}: {html.escape(data['title'])} &mdash; {html.escape(spec['course_title'])}</title>
{og}
<link rel="stylesheet" href="assets/style.css"></head>
<body>
<header class="topbar"><a class="brand" href="index.html">{html.escape(spec['course_title'])}</a>
<span class="topbar-meta">Lesson {n} of {len(lessons)}</span></header>
<div class="shell">
  <aside class="rail"><div class="rail-title">Course contents</div>{_nav(lessons, n)}</aside>
  <main class="main">
    <div class="player-wrap"><video id="player" controls preload="metadata" playsinline
       poster="{data.get('poster','')}" src="{data['video']}"></video></div>
    <h1 class="lesson-title">{n}. {html.escape(data['title'])}</h1>
    <p class="lesson-sub">{html.escape(data['subtitle'])}</p>
    <div class="tabs">
      <button class="tab active" data-tab="chapters">Chapters</button>
      <button class="tab" data-tab="sources">Sources</button></div>
    <section id="chapters" class="panel"></section>
    <section id="sources" class="panel hidden"></section>
    <nav class="lesson-nav">{prev}{nxt}</nav>
  </main>
  <aside class="transcript">
    <div class="transcript-head"><span>Transcript</span>
      <label class="follow"><input type="checkbox" id="follow" checked> Auto-scroll</label></div>
    <div id="segments" class="segments"></div>
  </aside>
</div>
<script>window.LESSON = {json.dumps(data)};</script>
<script src="assets/app.js"></script>
</body></html>
"""


def _index_page(spec, lessons, datas):
    cards = []
    for l, d in zip(lessons, datas):
        accent = d.get("accent", "#3b82f6")
        thumb = (f'<div class="lc-thumb" style="background-image:url({d["poster"]})">'
                 if d.get("poster") else '<div class="lc-thumb lc-thumb--plain">')
        terms = " &middot; ".join(html.escape(c["term"]) for c in d.get("chapters", [])[:3])
        cards.append(
            f'<a class="lcard" style="--ac:{accent}" href="lesson_{l["num"]}.html">'
            f'{thumb}'
            f'<span class="lc-num">{l["num"]}</span>'
            f'<span class="lc-dur">{fmt_ts(d["duration"])}</span>'
            f'<span class="lc-play">&#9654;</span></div>'
            f'<div class="lc-body"><h3>{html.escape(l["title"])}</h3>'
            f'<p>{html.escape(l["subtitle"])}</p>'
            f'<span class="lc-meta">{terms}</span></div></a>')
    total = sum(d["duration"] for d in datas)
    nsrc = len({s["url"] for d in datas for s in d.get("sources", [])})
    blurb = spec.get("course_blurb", "")
    tagline = spec.get("tagline", "Informative entertainment")
    base = spec.get("site_url", "").rstrip("/")
    cover = next((d.get("poster") for d in datas if d.get("poster")), "")
    og = _og(spec["course_title"], blurb, base, _abs(base, cover))
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(spec['course_title'])}</title>
{og}
<link rel="stylesheet" href="assets/style.css"></head>
<body class="home">
<div class="hero">
  <div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div>
  <div class="hero-inner">
    <div class="kicker">&#9889; {html.escape(tagline.upper())}</div>
    <h1 class="hero-title">{html.escape(spec['course_title'])}</h1>
    <p class="hero-lede">{html.escape(blurb)}</p>
    <div class="hero-stats">
      <span class="chip"><b>{len(lessons)}</b> lessons</span>
      <span class="chip"><b>{fmt_ts(total)}</b> watch time</span>
      <span class="chip"><b>{nsrc}</b> sources</span>
    </div>
    <a class="cta" href="lesson_1.html">&#9654;&nbsp; Start Lesson 1</a>
  </div>
</div>
<main class="landing">
  <div class="grid-head">Lessons</div>
  <div class="course-grid">{''.join(cards)}</div>
</main></body></html>
"""


STYLE = """
:root{--bg:#171717;--bg2:#1f1f1f;--panel:#262626;--line:#383838;--ink:#f4f4f5;
--muted:#a8a8b3;--accent:#2dd4bf;--accent2:#ec4899;--hot:#ec4899}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
a{color:inherit;text-decoration:none}
.topbar{display:flex;align-items:center;justify-content:space-between;padding:14px 22px;
background:linear-gradient(180deg,#1f1f1f,#171717);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:10}
.brand{font-weight:700}.topbar-meta{color:var(--muted);font-size:13px}
.shell{display:grid;grid-template-columns:280px minmax(0,1fr) 360px;min-height:calc(100vh - 53px)}
.rail{border-right:1px solid var(--line);padding:16px 12px;background:var(--bg2)}
.rail-title{font-size:12px;text-transform:uppercase;letter-spacing:.12em;color:var(--muted);padding:6px 10px 12px}
.rail-item{display:flex;gap:12px;align-items:center;padding:10px;border-radius:10px;margin-bottom:4px}
.rail-item:hover{background:#2a2a2a}.rail-item.active{background:#2e2e2e;outline:1px solid #3a3a3a}
.rail-num{width:26px;height:26px;flex:0 0 26px;border-radius:50%;background:#333333;color:#e7e7ea;
display:grid;place-items:center;font-weight:700;font-size:13px}
.rail-item.active .rail-num{background:var(--hot);color:#fff}
.rail-text{display:flex;flex-direction:column}.rail-text strong{font-size:13.5px}
.rail-text em{font-style:normal;color:var(--muted);font-size:11.5px}
.main{padding:22px 26px;min-width:0}
.player-wrap{background:#000;border:1px solid var(--line);border-radius:14px;overflow:hidden}
#player{display:block;width:100%;aspect-ratio:16/9;background:#000}
.lesson-title{margin:18px 0 2px;font-size:24px}.lesson-sub{margin:0 0 14px;color:var(--muted)}
.tabs{display:flex;gap:8px;border-bottom:1px solid var(--line);margin-bottom:12px}
.tab{background:none;border:0;color:var(--muted);padding:9px 12px;font-size:14px;cursor:pointer;border-bottom:2px solid transparent}
.tab.active{color:var(--ink);border-bottom-color:var(--accent)}.panel.hidden{display:none}
.chapter{display:flex;gap:12px;align-items:flex-start;padding:11px 12px;border-radius:10px;cursor:pointer}
.chapter:hover{background:#2a2a2a}
.chapter .ts{color:var(--accent);font-variant-numeric:tabular-nums;font-weight:600;min-width:46px}
.chapter .ch-term{font-weight:600}.chapter .ch-cap{color:var(--muted);font-size:13px}
.source-card{display:flex;gap:14px;padding:12px;border:1px solid var(--line);border-radius:12px;
margin-bottom:10px;background:var(--panel)}
.source-card:hover{border-color:#4a4a4a;background:#2a2a2a}
.sp-thumb{width:160px;height:96px;flex:0 0 160px;border-radius:8px;object-fit:cover;background:#0e0e0e}
.sp-noimg{width:160px;height:96px;flex:0 0 160px;border-radius:8px;display:grid;place-items:center;
background:#2a2a2a;color:var(--accent2);font-weight:700;font-size:13px;text-align:center;padding:6px}
.sp-body{min-width:0}
.sp-host{color:var(--accent2);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.sp-title{font-weight:600;margin:3px 0;color:#f4f4f5}
.sp-desc{color:var(--muted);font-size:13px;display:-webkit-box;-webkit-line-clamp:2;
-webkit-box-orient:vertical;overflow:hidden}
.sp-url{color:#8a8a93;font-size:11px;margin-top:4px;word-break:break-all}
.source-empty{color:var(--muted);padding:11px 12px}
.lesson-nav{display:flex;justify-content:space-between;align-items:center;margin-top:22px;
padding-top:18px;border-top:1px solid var(--line)}
.ghost{color:var(--muted)}.primary{background:var(--hot);color:#fff;padding:9px 16px;border-radius:9px;font-weight:600}
.transcript{border-left:1px solid var(--line);background:var(--bg2);display:flex;flex-direction:column;
max-height:calc(100vh - 53px);position:sticky;top:53px}
.transcript-head{display:flex;justify-content:space-between;align-items:center;padding:14px 16px;
border-bottom:1px solid var(--line);font-weight:700}
.follow{font-weight:400;color:var(--muted);font-size:12px;display:flex;gap:6px;align-items:center}
.segments{overflow-y:auto;padding:6px 8px;position:relative}
.seg{display:flex;gap:10px;padding:8px 10px;border-radius:8px;cursor:pointer;color:#d4d4d8}
.seg:hover{background:#2a2a2a}
.seg .seg-ts{color:#8a8a93;font-variant-numeric:tabular-nums;font-size:12px;min-width:40px;padding-top:1px}
.seg.active{background:#30302f}.seg.active .seg-text{color:#fff}.seg.active .seg-ts{color:var(--accent)}
@media(max-width:1100px){.shell{grid-template-columns:1fr}.rail{display:none}
.transcript{position:static;max-height:420px}}

/* ---------- energetic landing ---------- */
.home{background:radial-gradient(1200px 600px at 50% -10%,#2a1622 0%,#171717 55%)}
.hero{position:relative;overflow:hidden;padding:84px 24px 64px;text-align:center}
.hero-inner{position:relative;z-index:2;max-width:880px;margin:0 auto}
.kicker{display:inline-block;font-weight:800;letter-spacing:.16em;font-size:12px;color:#fff;
background:linear-gradient(90deg,#ec4899,#f97316);padding:7px 14px;border-radius:999px;margin-bottom:20px}
.hero-title{font-size:clamp(34px,6vw,68px);line-height:1.03;margin:0 0 16px;font-weight:900;letter-spacing:-.02em;
background:linear-gradient(92deg,#fff 6%,#f9a8d4 38%,#fb7185 62%,#fdba74 88%);-webkit-background-clip:text;
background-clip:text;color:transparent}
.hero-lede{color:#cfcfd6;font-size:clamp(15px,2vw,19px);max-width:680px;margin:0 auto 26px}
.hero-stats{display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-bottom:28px}
.chip{background:rgba(255,255,255,.06);border:1px solid var(--line);border-radius:999px;padding:9px 16px;
font-size:14px;color:#e7e7ea}.chip b{color:#fff}
.cta{display:inline-block;font-weight:800;font-size:17px;color:#fff;padding:15px 30px;border-radius:14px;
background:linear-gradient(92deg,#ec4899,#f97316);box-shadow:0 10px 30px rgba(236,72,153,.45);
transition:transform .15s ease,box-shadow .15s ease}
.cta:hover{transform:translateY(-2px) scale(1.03);box-shadow:0 16px 40px rgba(236,72,153,.6)}
.blob{position:absolute;border-radius:50%;filter:blur(70px);opacity:.5;z-index:1;animation:float 14s ease-in-out infinite}
.b1{width:420px;height:420px;background:#ec4899;top:-120px;left:-60px}
.b2{width:360px;height:360px;background:#f97316;top:-40px;right:-80px;animation-delay:-4s}
.b3{width:300px;height:300px;background:#2dd4bf;bottom:-160px;left:40%;animation-delay:-8s}
@keyframes float{0%,100%{transform:translate(0,0) scale(1)}33%{transform:translate(30px,-24px) scale(1.08)}
66%{transform:translate(-24px,18px) scale(.95)}}
.landing{max-width:1180px;margin:0 auto;padding:8px 24px 60px}
.grid-head{font-size:13px;text-transform:uppercase;letter-spacing:.14em;color:var(--muted);margin:8px 4px 16px}
.course-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:18px}
.lcard{display:block;background:var(--panel);border:1px solid var(--line);border-radius:16px;overflow:hidden;
transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease}
.lcard:hover{transform:translateY(-6px);border-color:var(--ac);box-shadow:0 18px 40px rgba(0,0,0,.45)}
.lc-thumb{position:relative;aspect-ratio:16/9;background-size:cover;background-position:center;
background-color:#0e0e0e;border-bottom:3px solid var(--ac)}
.lc-thumb--plain{background:linear-gradient(135deg,var(--ac),#0e0e0e)}
.lc-thumb::after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(11,16,32,0),rgba(11,16,32,.55))}
.lc-num{position:absolute;top:10px;left:10px;z-index:2;width:34px;height:34px;border-radius:10px;
background:var(--ac);color:#fff;font-weight:800;display:grid;place-items:center;box-shadow:0 4px 12px rgba(0,0,0,.4)}
.lc-dur{position:absolute;bottom:10px;right:10px;z-index:2;background:rgba(0,0,0,.7);color:#fff;
font-size:12px;font-weight:700;padding:4px 9px;border-radius:7px;font-variant-numeric:tabular-nums}
.lc-play{position:absolute;inset:0;z-index:2;display:grid;place-items:center;font-size:30px;color:#fff;
opacity:0;transition:opacity .18s ease,transform .18s ease;text-shadow:0 4px 16px rgba(0,0,0,.6)}
.lcard:hover .lc-play{opacity:1;transform:scale(1.18)}
.lc-body{padding:15px 16px 18px}.lc-body h3{margin:0 0 5px;font-size:17px}
.lc-body p{margin:0 0 10px;color:var(--muted);font-size:13.5px}
.lc-meta{color:var(--ac);font-size:11.5px;font-weight:600;letter-spacing:.02em}
@media(prefers-reduced-motion:reduce){.blob{animation:none}.lcard,.cta{transition:none}}
"""

APP = """
(function(){
  const L=window.LESSON,player=document.getElementById('player'),
    segWrap=document.getElementById('segments'),follow=document.getElementById('follow');
  const ch=document.getElementById('chapters');
  ch.innerHTML=L.chapters.map(c=>`<div class="chapter" data-t="${c.t}"><span class="ts">${ts(c.t)}</span>`+
    `<span><span class="ch-term">${esc(c.term)}</span><br><span class="ch-cap">${esc(c.caption)}</span></span></div>`).join('');
  ch.querySelectorAll('.chapter').forEach(el=>el.onclick=()=>seek(+el.dataset.t));
  const src=document.getElementById('sources');
  src.innerHTML=L.sources.length?L.sources.map(s=>{
    const thumb=s.image?`<img class="sp-thumb" src="${s.image}" alt="" loading="lazy">`
      :`<div class="sp-noimg">${esc(s.host)}</div>`;
    return `<a class="source-card" href="${s.url}" target="_blank" rel="noopener">${thumb}`+
      `<div class="sp-body"><div class="sp-host">${esc(s.host)}</div>`+
      `<div class="sp-title">${esc(s.title||s.term)}</div>`+
      (s.desc?`<div class="sp-desc">${esc(s.desc)}</div>`:'')+
      `<div class="sp-url">${esc(s.url)}</div></div></a>`;
  }).join(''):'<div class="source-empty">No external sources for this lesson.</div>';
  segWrap.innerHTML=L.segments.map((s,i)=>`<div class="seg" id="seg${i}" data-t="${s.t}">`+
    `<span class="seg-ts">${ts(s.t)}</span><span class="seg-text">${esc(s.text)}</span></div>`).join('');
  const segs=[...segWrap.querySelectorAll('.seg')];
  segs.forEach(el=>el.onclick=()=>seek(+el.dataset.t));
  let cur=-1;
  player.addEventListener('timeupdate',()=>{
    const t=player.currentTime;let idx=-1;
    for(let i=0;i<L.segments.length;i++){if(L.segments[i].t<=t+0.05)idx=i;else break;}
    if(idx!==cur){if(cur>=0)segs[cur].classList.remove('active');
      if(idx>=0){const el=segs[idx];el.classList.add('active');
        if(follow.checked){
          // scroll only the transcript container, never the page
          const top=el.offsetTop-segWrap.clientHeight/2+el.offsetHeight/2;
          segWrap.scrollTo({top:Math.max(0,top),behavior:'smooth'});}}cur=idx;}});
  document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
    document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));t.classList.add('active');
    document.getElementById('chapters').classList.toggle('hidden',t.dataset.tab!=='chapters');
    document.getElementById('sources').classList.toggle('hidden',t.dataset.tab!=='sources');});
  function seek(t){player.currentTime=t;player.play().catch(()=>{});}
  function ts(s){return Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');}
  function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
})();
"""


def render_site(spec, out):
    out = Path(out)
    for i, l in enumerate(spec["lessons"], 1):
        l.setdefault("num", i)
    lessons = spec["lessons"]
    datas = [json.loads((out / "data" / f"lesson_{l['num']}.json").read_text()) for l in lessons]
    # Enrich each source with a WhatsApp-style link preview (image + title).
    prevdir = out / "assets" / "previews"
    postdir = out / "assets" / "posters"
    postdir.mkdir(parents=True, exist_ok=True)
    seen = {}
    for d in datas:
        for s in d.get("sources", []):
            tag = re.sub(r"[^a-z0-9]+", "-", s["url"].lower())[:48]
            if s["url"] not in seen:
                seen[s["url"]] = fetch_link_preview(s["url"], prevdir, tag)
            s.update(seen[s["url"]])
        # poster thumbnail for the landing cards + the player
        poster = postdir / f"lesson_{d['num']}.jpg"
        vid = out / d["video"]
        d["poster"] = f"assets/posters/lesson_{d['num']}.jpg" if (vid.exists() and make_poster(vid, poster)) else ""
        d["accent"] = _ACCENTS[(d["num"] - 1) % len(_ACCENTS)]
        (out / "data" / f"lesson_{d['num']}.json").write_text(json.dumps(d, indent=2))
    (out / "assets").mkdir(parents=True, exist_ok=True)
    (out / "assets" / "style.css").write_text(STYLE)
    (out / "assets" / "app.js").write_text(APP)
    for l, d in zip(lessons, datas):
        (out / f"lesson_{l['num']}.html").write_text(_lesson_page(spec, lessons, d))
    (out / "index.html").write_text(_index_page(spec, lessons, datas))


def main():
    ap = argparse.ArgumentParser(description="Render the static site from a build dir.")
    ap.add_argument("spec")
    ap.add_argument("--out", default="build")
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text())
    render_site(spec, Path(args.out))
    print(f"site written to {args.out}/")


if __name__ == "__main__":
    main()
