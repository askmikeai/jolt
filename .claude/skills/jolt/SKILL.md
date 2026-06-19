---
name: jolt
description: >-
  Turn any boring or dense topic into a binge-worthy mini video course. Generates
  narrated MP4 lessons (ElevenLabs voiceover, a fresh visual card every ~15-20s,
  a multi-groove lo-fi music bed) PLUS a LinkedIn-Learning / Lynda-style website
  with synced clickable transcripts, chapter lists, and WhatsApp-style source link
  previews. Use when the user wants to teach or explain something as engaging short
  videos, build an explainer course, or "make this less boring / more engaging."
---

# Jolt — boring → informative entertainment

Jolt turns a topic into a short, fast-paced video course built for short attention
spans, then wraps it in a deployable static site. You (the agent) write the course
*spec*; the Python pipeline renders everything from it.

## Prerequisites

- `ELEVENLABS_API_KEY` in the environment or a `.env` file in the working dir.
- `ffmpeg` + `ffprobe` on PATH.
- `pip install -r requirements.txt` (numpy, scipy, Pillow, requests).

## Workflow

1. **Scope it.** If the topic/audience is vague, ask 1-2 quick questions
   (audience level, how many lessons, tone). Default: beginner-friendly,
   4-6 lessons, fast and punchy.

2. **Author a course spec** as JSON (see `schema/course_spec.schema.json` and
   `examples/diffusion-talking-head.spec.json`). Shape:
   ```json
   {
     "course_title": "...",
     "tagline": "Informative entertainment",
     "course_blurb": "one engaging paragraph for the landing page",
     "voice_id": "21m00Tcm4TlvDq8ikWAM",
     "tempo": 1.16,
     "lessons": [
       { "title": "...", "subtitle": "...",
         "beats": [
           { "term": "short on-screen key term",
             "caption": "one-line thesis (the cyan caption)",
             "narration": "what the narrator says for this beat — plain English",
             "url": "https://a real source to show + cite",
             "query": "image-search cue for this beat" }
         ] }
     ]
   }
   ```

3. **Write narration like a great explainer** (this is what makes it not boring):
   - Short, punchy sentences. Plain English. Concrete examples.
   - A quick recap every few beats; end each lesson with **3 takeaways + 1 question**.
   - 6-10 beats per lesson. ~120-160 spoken words per beat. The renderer splits
     each beat into multiple on-screen cards automatically (~one every 15-20s).
   - Put a real, reputable `url` on most beats — they become on-screen citations
     and rich link previews on the site.

4. **Render**:
   ```bash
   python3 -m generator.generate_course path/to/spec.json --out build/
   # one lesson while iterating:  --only 1
   ```
   Output in `build/`: `videos/lesson_N.mp4`, `data/lesson_N.json`, and the full
   static site (`index.html`, `lesson_N.html`, `assets/`). Narration is cached by
   text, so re-rendering for visual/music tweaks does NOT re-bill ElevenLabs.

5. **Preview / deploy**:
   ```bash
   open build/index.html              # local preview
   cd build && vercel --prod --yes    # deploy the static site
   ```
   For rich link previews when the URL is shared (WhatsApp, iMessage, Slack, X),
   set `"site_url"` in the spec to the deployed base URL and re-render — the pages
   get Open Graph / Twitter Card tags with an absolute poster image.

## Notes

- **Cost:** ElevenLabs bills per character of narration. ~6 lessons ≈ a few
  minutes of audio each. Warn the user before large runs.
- **Visuals:** each beat's `url` is scraped for a real diagram (og:image); when
  none is usable, a clean generated motif card is drawn instead. Cards rotate
  motifs so consecutive frames always look different.
- **Music:** a lo-fi bed is synthesized (no external/copyright audio) and cycles
  3-4 distinct grooves per video to hold attention.
- **Color:** the site theme matches the askmikeai.com palette (charcoal +
  pink→orange brand gradient + teal accent).
