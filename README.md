# ⚡ Jolt

**Turn anything boring into informative entertainment.**

Jolt takes a topic and produces a short, fast-paced **video course** built for
short attention spans — narrated MP4 lessons with a fresh visual every ~15–20s and
a lo-fi beat — plus a **LinkedIn-Learning / Lynda-style website** with synced
clickable transcripts, chapters, and rich source link previews.

![Bored students vs an engaged class](assets/boring-vs-engaged.svg)

## What it makes

For each lesson:
- 🎙️ **ElevenLabs narration** at a brisk pace (cached, so re-renders don't re-bill).
- 🖼️ **A new on-screen card every ~15–20s** — key term, caption, the exact line
  being spoken, the on-screen citation URL, and a **per-beat visual** chosen by
  type: a relevance-QA'd **web photo**, a drawn **flow chart** (for processes &
  relationships), an **AI illustration** (for abstract ideas, professor-framed
  prompt), or a **person's portrait**. Visuals are fetched/generated in parallel;
  off-topic photos are rejected and fall back to AI art (drawn motif is last resort).
- 🎧 **A synthesized lo-fi bed** that cycles **3–4 distinct grooves per video**
  (no copyrighted audio) at 16% under the voice.
- 🌐 **A deployable static site**: video player + auto-scrolling transcript you can
  click to seek, a chapters tab, and a sources tab with WhatsApp-style link previews.

## Quick start

```bash
pip install -r requirements.txt          # numpy, scipy, Pillow, requests
# plus: ffmpeg + ffprobe on PATH, and an ELEVENLABS_API_KEY (env or ./.env)

python3 -m generator.generate_course examples/diffusion-talking-head.spec.json --out build/
open build/index.html                    # preview
cd build && vercel --prod --yes          # deploy
```

Render a single lesson while iterating: `--only 1`.

## How it works

You write a **course spec** (JSON) — see
[`schema/course_spec.schema.json`](schema/course_spec.schema.json) and the full
[`examples/diffusion-talking-head.spec.json`](examples/diffusion-talking-head.spec.json).
The pipeline renders everything from it:

- [`generator/generate_course.py`](generator/generate_course.py) — narration,
  cards, lo-fi, and the per-lesson MP4 + transcript JSON.
- [`generator/build_site.py`](generator/build_site.py) — the static site
  (link previews, poster thumbnails, the energetic landing page).

The easiest way to drive it is the bundled **Claude Code skill**
([`.claude/skills/jolt`](.claude/skills/jolt/SKILL.md)): give Claude a topic, it
authors the spec and runs the pipeline.

## Flagship example

The included spec is a 6-lesson course on the ML behind diffusion talking-head
video (InfiniteTalk, Wan 2.2, Ditto). Live demo:
**https://diffusion-lesson-course.vercel.app**

## Notes

- ElevenLabs bills per character of narration — warn before large runs.
- All music is generated; no external/copyrighted audio is downloaded.
- `ffmpeg`/`ffprobe` are required system dependencies (not pip-installable here).
