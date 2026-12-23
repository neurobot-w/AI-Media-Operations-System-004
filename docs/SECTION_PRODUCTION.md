# Section production

The documentary is produced one section at a time. A section is a fixed, frame-accurate window of
the film (20 seconds = 600 frames at 30 fps by default; 10, 15, 30 or a custom 5–120 seconds can be
chosen per production). Each section is researched, sourced, voiced, scored and rendered, then
waits for a person. Nothing after a section is made until that section is approved.

Code: `apps/api/app/sections/`, routes in `apps/api/app/api/routes/sections.py`, tables in
`apps/api/app/models/sections.py`, screen in `apps/web/components/section-production-studio.tsx`.

## Workflow

1. **Create a production** from an approved script version (or pasted narration), a section length
   and a narration voice. The whole-film music plan is made once, from the script.
2. **Section 001 is produced** by the section worker:

   | State | What happens |
   | --- | --- |
   | `planned` | waiting for a worker |
   | `researching` | narration for the sentences in this window is synthesised (whole sentences, so a sentence that crosses a section boundary is spoken once and continues in the next section) and word times are measured by speech recognition |
   | `sourcing_assets` | several queries per shot across the archive connectors; every candidate is ranked, rights-checked and identity-checked; the chosen files are downloaded and hashed |
   | `generating_assets` | Blender renders the 3D shot when the storyboard asked for one |
   | `generating_narration` | the section's narration stem is cut from the continuous narration |
   | `designing_audio` | music (by emotional purpose, including silence), effects on visual events, ambience; four separate stems plus a mix |
   | `composing` | the storyboard is built: one shot per beat with frames, word alignment, assets, camera, transitions, evidence and rights |
   | `rendering_preview` | picture rendered at exactly the section's frame count and joined to the mix |
   | `automated_quality_check` | frame count, black frames, levels, peaks, rights, identity, repeated assets, continuity with the previous section, style comparison |
   | `awaiting_human_review` | the section waits for **APPROVE SECTION** or **REQUEST REVISION** |
   | `approved` | locked; the next section row is created and starts |

   Failure states are `asset_failed`, `audio_failed`, `render_failed` and `cancelled`. A failure is
   retried up to three times with a growing delay (20 s, 40 s, … capped at 10 minutes); **Retry
   now** in the Studio skips the wait.
3. **Request revision** makes a new version; older versions are kept and can be compared side by
   side. Instructions are read for known directions ("no music", "replace the pictures", "slower",
   "no 3D", "add a 3D shot", …). Anything not understood is shown as *not applied* rather than
   silently ignored.
4. **Approving a version that has failing checks** requires ticking an explicit acknowledgement.
5. **Reopening an approved section** marks every later section `continuity_stale` and puts the
   production back to `in_production`.
6. When the last section is approved the film is **assembled**: section pictures are joined
   without re-encoding gaps, the section mixes are joined and mastered in one loudness pass, and
   the whole film is checked. It then waits for **APPROVE FINAL DOCUMENTARY**.

## Continuity

Each approved version stores a continuity snapshot: its last frames, palette and brightness, the
music cue and position on the film's clock, the tail of any effect still ringing, the assets
already shown, the last 3D template, and where the narration stopped. The next section opens from
that snapshot: the music bed continues on the same clock, a ringing effect finishes, an asset is
not shown twice, and the first shot is checked against the previous section's last frame.

## Visual research and rights

Connectors queried (no key needed): Wikimedia Commons, Openverse, Library of Congress, The Met,
Art Institute of Chicago, NASA Images, Internet Archive, Prelinger Archives (film). With a key:
Smithsonian Open Access (`SMITHSONIAN_API_KEY`), Pixabay (`PIXABAY_API_KEY`). YouTube is never
scraped. Freesound is not used: its API terms are non-commercial.

For every candidate the record keeps: provider, source page, file URL, creator, licence name and
URL, attribution text, commercial-use status, asset type (archival / contemporary / stock
photograph or footage, 3D generated), file hash, dimensions, download time, the query that found
it, and why it was or was not used.

Two separate checks:

- **Relevance** — does the source record (and, when the CLIP model is installed, the picture
  itself) match the sentence?
- **Identity** — does the *source record* name the person or place the narration names?
  Resemblance is never treated as evidence. Statuses: `identity_confirmed_by_source_record`,
  `identity_partially_confirmed`, `identity_unverified`, `generated_illustration_not_evidence`.

The rights gate refuses anything without a source page and a stated licence, and any licence
status the policy does not allow. Narration set before 1950 is not illustrated with present-day
footage. A real, verified picture of the subject beats a 3D illustration of it; the globe is kept
because it explains distance rather than standing in for a photograph. No likeness of a real
person is generated.

## 3D

A 3D scene is planned only when the sentence is set in that place ("inside the factory",
"across the desert"), when it links two far-apart places (globe), or when a reviewer asks
for one. A word on its own ("raised capital", "the agency said") never triggers it.

`app/visual/blender3d.py` drives a real Blender process (`blender -b -P blender_scene.py`) with six
procedural templates: globe (real coastline data), terrain, city, factory, crowd (anonymous
silhouettes) and historical environment. The render record (engine, Blender version, samples,
scale, frame step, timings) is stored on the asset. If Blender is not installed the shot is made
in 2D and the section's quality report says so (`blender_missing`); it is never skipped silently.

Rendering is CPU Cycles. Defaults (`SECTIONS_BLENDER_SAMPLES=12`, `SECTIONS_BLENDER_SCALE=0.5`,
`SECTIONS_BLENDER_FRAME_STEP=2`) took about five minutes for a 5.5-second shot on 8 shared CPUs.

## Audio

Stems per section: `narration.wav`, `music.wav`, `sfx.wav`, `ambience.wav`, and `mix.wav`.
The music is the application's own synthesised bed, chosen per cue by emotional purpose; a cue can
be silence. It is not a licensed music library. Mastering targets are unchanged.

The narration voice is the one selected for the production; the default is Pocket TTS `george`.
The Studio's **Audition** button plays a sample of any configured voice before a production starts.

## Files

Under `SECTIONS_STORAGE_ROOT` (default `.data/sections`, on the API volume):

```
<production>/narration/…            continuous narration takes
<production>/assets/…               downloaded source files (content-addressed)
<production>/sections/001/v1/…      picture.mp4, preview.mp4, stems, continuity frames
<production>/final/…                assembled film
<production>/exports/               section_storyboards.json, section_assets.json,
                                    section_audio_cues.json, section_continuity.json,
                                    section_quality_report.json, asset_rights_manifest.json
```

**Remove superseded versions** deletes the files of versions that are neither current nor
approved. Approved versions and the final film are never removed.

## Story, look and the quality gate

- **Story shape.** Every script gets one shape, chosen from its topic: a genre (true crime,
  mystery, disaster, war, history, biography, science, technology, business, nature or general),
  a hook pattern, an arc and an outro (`app/storytelling/story_shape.py`). The choice is seeded by
  the title and steered away from the last six scripts, so films do not open or close the same
  way. The writer gets the chapter's role in that shape (hook, body beat, turn, outro), everything
  already said, and a list of banned stock lines. The rules fallback narrates only findings and
  never reuses one. The ideas come from stickman-video-director and ViMax (MIT); no OpenMontage
  code is used (AGPL).
- **Script lint.** Before narration, `sections/script.lint` removes stock and template lines,
  writer's notes, questions that read the title aloud and near-repeats. The Studio shows how many
  lines were not narrated and why.
- **Genre look.** The genre sets the accent, motif, AI style, music palette (hook, body, turn,
  close) and whether 3D is allowed (not for true crime or biography). The approved reference
  profile still sets pacing, transitions, camera and captions.
- **Pictures.** A picture of a person must be identified as the person named; artworks are not
  used for stories after 1950; podcast, interview and trailer clips are refused unless the line
  is about one; weak text matches are refused, more strictly after "pictures do not match".
- **Text on screen.** Text cards fill at most 25 % of a section (8 % after "too much text"); the
  rest fold into the neighbouring picture. Cards sit on the softened nearby picture or a lifted
  ground, never on near-black, and no caption runs under a card.
- **Revisions.** "too much text", "pictures do not match", a quoted line and "show X" are
  understood; the asked picture is searched first, and a warning says when none was found.
- **Sources.** Connectors identify themselves with a contact URL, report the HTTP status, rest
  after 403/429/5xx (honouring Retry-After) and cache answers for an hour. When most are down and
  nothing was found, the section is retried later instead of rendered as text.
- **Sound.** Word timing uses faster-whisper (`base.en`, baked into the image). The final mix is
  measured, raised by the exact gain and limited to the true-peak ceiling, then measured again.
- **Gate.** Black picture, narration that speaks template text, missing rights and a wrong frame
  count cannot be approved, even when acknowledged. A second Start of the same script within ten
  minutes returns the production already made.

## Cinematic direction (Creative Director, scene plan, repair)

**Film subject.** `sections/subject.py` works out who and what the film is about from
the script (names the script repeats, places it names, the years it states). Every
picture search starts from those anchors; a record counts as "about the film" only if
it names a film person, organisation or place. Title words are never searched on their
own.

**Film brief.** `sections/director.film_brief` records how the film is directed, and the
basis of every setting:

| Basis | Meaning |
|---|---|
| OBSERVED | measured on the saved reference by Reference Intelligence |
| INFERRED | worked out from the script, or read from the reference's contact sheet |
| DEFAULT | a house value; not measured |
| EDITED | set by a person for this film |

The reference is the profile chosen for the production, else the default approved
profile, else the most recent approved one, else house defaults. It is read from the
database; nothing is uploaded or downloaded again.

**Per-shot direction.** `director.direct` gives each shot an intent, the reason for its
treatment, a camera move with keyframes and easing, and a transition with its reason.
It is rule-based: no model call, same plan on every render. The profile's share of
static shots and its mix of cuts are honoured; a flourish the reference does not use is
limited to about one cut in six.

**Scene plan.** Every shot is validated as a `SceneSpec` (Pydantic, `sections/scene_spec.py`):
whole frames, shots tile the section with no gap, a transition is shorter than its shot,
sound cues land inside their shot, a picture shot has an asset. An invalid plan fails
the section (`scene_spec_invalid`, cannot be acknowledged).

**Visual vocabulary.** Besides pictures, clips, maps, figures and 3D:

| Kind | Used when |
|---|---|
| `network` | a sentence connects two or more named people or bodies |
| `versions` | a sentence sets one account against another |
| `countdown` | a sentence states a span of time |
| `redacted` | a sentence is about a record; drawn page, labelled an illustration |
| `annotated` | a verified picture whose source record names what is in it |

A sentence with no picture of its own, in order: a diagram of what it says, a picture the
film already showed (a sentence about a person only gets that person's picture), the line
itself once per scene, or the previous shot held longer. Drawn rooms and corridors
(`atmosphere`) are never planned; the renderer remains for films already made. A section
with no picture at all carries the `no_picture_found` warning.

People are searched by the full names the film uses ("Uncle Denzel" is Denzel Washington);
when a sentence names two, a picture of each is looked for. A picture never stands under a
sentence about somebody else. Crops are placed on the face when one is found (`visual/faces.py`).

**Repair.** Before rendering, the plan is repaired at the shot at fault (a text card
over the limit, a device four times in a row) and the repair is listed in the Quality
tab. After rendering, a finding that has a known fix carries a **Repair** button that
re-makes only that section with the matching request. There is no unattended
re-render loop.

**QA states.** Each report has one state: `PASS`, `WARNING`, `NEEDS_REPAIR` (every
failure has a repair), `BLOCKED` (a failure without one), `HUMAN_REVIEW_REQUIRED`
(nothing fails, but identity or script facts need a person).

**Hard gate additions.** `too_much_text` (words on screen for more than 40 % of a
section), `scene_spec_invalid`, `text_dominates_film` (more than 40 % of the film's
shots are text). `one_device_dominates` (one treatment above 60 % of shots) fails but
can be acknowledged.

**Script gate.** A script version whose integrity check is blocked, or with no block
tied to research, is refused (HTTP 409). The studio then offers "Produce it anyway";
every section of such a film carries the `script_not_verified` warning.

**Sound.** Narration takes are compressed 3:1 before the mix so the loudness target can
be reached. New effects: `flip`, `pen`, `thud`, `riser`, `drone`, `stamp`. Music cues
carry a state (`opening`, `build`, `tension`, `turn`, `release`, `close`, `silence`).

**3D.** New Blender templates: `institution`, `archive`, `network`.

## Worker and diagnostics

The section worker runs inside the API process (`SECTIONS_WORKER_ENABLED`, on by default outside
tests) because the API service owns the only volume. Jobs are claimed with an atomic update, hold a
lease, and send heartbeats; a section whose worker died is reclaimed when the lease runs out.
`GET /api/v1/sections/diagnostics` (shown in the Studio) reports the worker, the queue, Blender,
the narration engines and which source connectors are active. When sections are queued and no
worker is alive the Studio says "Waiting for a worker".

## Limits to know about

- The reference-style comparison in the section quality report compares storyboard measurements
  (shot lengths, shot kinds, caption sizes) with the approved profile. It is not a frame-by-frame
  comparison of the render with the reference.
- One section renders at a time, inside the API process. Blender and FFmpeg compete with API
  requests for CPU. A dedicated worker service needs shared object storage first.
- Not built: connectors for NYPL, DVIDS, NARA, NOAA, USGS, NPS, Pexels and Unsplash.

## Sources, scenes, grade and music (quality-engine)

- Settings: `WEB_SOURCES_ENABLED` (default on), `YOUTUBE_COOKIES` (Netscape cookies.txt; YouTube downloads from server addresses need it), `GOOGLE_CSE_API_KEY` and `GOOGLE_CSE_ID` (Google Images), `MUSIC_LIBRARY_ENABLED` (default on). Pinterest needs no key.
- Scene kinds `evidence_board` and `collage` are drawn by `app/visual/scenes.py`; the storyboard picks them in `_compose_scene`.
- The grade palette (`colour`, `mono`, `auto`) travels in the render spec's look; section memory carries `colour_votes`, `text_last_section`, `composed_count` and `composed_pictures`.
- Music tracks are cached in `<production>/music/<mood>.f32` with a JSON credit beside each.

## Real clips heard with their own sound

A clip added under **Your own material** in which someone speaks (four or more recognised
words) is played with its own sound right after the sentence it matches. The narrator
finishes, 0.45 s of air, the clip cuts in full frame, its sound is levelled to the
narrator and faded 0.12 s at each end, the music ducks as it does under speech, the
clip's words are captioned, then 0.45 s and the narration continues. The passage is the
longest unbroken run of speech, at most 14 s, ended on a finished sentence where one fits.

- Write `mute` (or "silent", "no sound") in the description to keep a clip silent.
- Write `play the real audio` to hear the clip as it was cut (also one with no speech, a launch, a crowd), up to 14 s from its middle.
- A clip moves every later sentence, so this only happens in the newest section. A
  section that already has later sections keeps its timing and shows the clip silently.
- The mix has a fifth stem, `clip_sound`. Code: `materials.bite_span`, `materials.cut_bite`,
  `NarrationTrack.extend(bites=)`, `narration.retime_for_bites`, `storyboard.window_segments`.

## One design per film

When a production starts, `app/visual/film_design.py` chooses the film's world (`navy`,
`noir`, `paper`, `slate`, `ember`) and accent colour from the words of its own script and
steers away from what the three films before it used. The choice is stored in the
creative brief (`world`, `accent`, `ground`) and every section uses it: the story board,
the drawn scenes and the frame renderer's ground (maps, globes, counts) share one world.
`FILM_DESIGN_FROM_SCRIPT=false` returns to the genre's fixed look.

Sentences shaped like a correction, a comparison of two amounts, a count of things or a
list get a graphic of their own (`struck`, `compare`, `tally`, `checklist` in
`visual/browser_scenes/house.py`). The script writer is asked to write such sentences
(`WRITE_FOR_PICTURES` in `core/youtube_craft.py`) and no longer follows a fixed "house
order" for openings and chapters.
