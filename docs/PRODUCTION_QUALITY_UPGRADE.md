# Production quality upgrade: audit, gaps and what changed

The target was the production profile of the reference channel (cold-open hook, 3 to 5
second beats, source-driven visuals, intentional music and sound effects, dark grade).
The reference videos could not be watched from the build machine, so the work follows the
written profile, not a frame-by-frame study.

## Why a 12 minute script made a 6 minute video

| Cause | Fix |
| --- | --- |
| Chapter word allocations were never scaled to runtime x words per minute | `normalise_allocations` scales them to the target (`storytelling/agents.py`) |
| A chapter that came back short was accepted | Up to two continuation passes until a chapter reaches 90% of its words (`storytelling/workflow.py`) |
| Output token budget cut long chapters off | Budgets now scale with the allocation |
| The user fixed the chapter count | `preferred_chapter_count = 0` means the system chooses from runtime and material |

## Picture

| Gap | Now |
| --- | --- |
| 720p, few beat types, static holds | 1080p at 30 fps (`ORIGINS_RENDER_HEIGHT`), every beat moves with eased camera |
| No documents | Document beat: blurred page, highlighter sweep on the verified quote |
| No evidence cards | Source card from the real record (title, publisher, date) |
| No maps | World map with glowing route between places named in the narration |
| Crossfades | Whip-pans, zoom cuts, light leaks, hard cuts; chapter cards on a bass hit |
| Flat look | Dark grade, vignette, grain, layered 2.5D parallax |

Nothing shown on screen is invented: text comes from the narration and the research
dossier. There is no free keyless AI video generator, so the 3D look is layered 2.5D
built in code.

## Sound

| Gap | Now |
| --- | --- |
| No sound effects | Each visual event emits a cue; one synthesized stem carries whooshes, paper, marker, keys, hits (`audio/sfx.py`) |
| Music only when supplied | Built-in dark bed per scene mood when the project has no music |
| Music ran flat | Swell before a chapter reveal, then silence on the card |
| Weak ducking | Sidechain 8:1, 20 ms attack, 450 ms release |
| Thin voice | High-pass, low warmth, presence lift, de-harsh, gentle compression |
| -15 LUFS | -14 LUFS integrated with true-peak limiting |

## After the edit

- Three long-video thumbnails, three shorts covers, title options, description and
  shorts captions, built from the approved script and frames of the final render.
- Captions are burned into the long video (`VIDEO_BURN_SUBTITLES`).
- Approving the final video creates its Shorts project. Shorts have four caption styles
  (bold pop, highlight, boxed, minimal) and an automatic pick per clip.

## Images

Gemini (or OpenAI) first, then Pollinations, then AI Horde. Both fallbacks are free and
need no key (`VISUAL_FREE_IMAGE_FALLBACK`).

## Posting and scheduling

Postiz is removed. The publish queue in Publishing schedules each post per platform and,
when it is due, hands over the video, thumbnail and caption next to the platform's upload
page. Fully automatic upload still needs the platform's own free sign-in (the existing
direct connections); no platform accepts uploads with no account authorisation at all.
Browser-cookie upload bots were left out: they break the platforms' terms and risk the
account.
