# What a finished video must look and sound like

These rules are enforced in code. They came from reviewing a rendered film against
the standard we want; each rule names the module that keeps it.

## Words
- Only narration is spoken and captioned. Editor notes, B-roll and sound directions
  (`Editor note: …`, `[B-roll: …]`, `SFX: …`) are removed when a script is saved and
  again wherever narration is read. `app/core/spoken_text.py`
- Chapters organise the script. They are not shown as cards, and the corner mark is
  the film's title. `plan_beats(chapter_cards=False)` in `app/visual/origins.py`

## Pictures
- Order of preference: real pictures and film from the free archives, then a
  generated picture only where a scene has fewer than two real ones, then motion
  graphics. `app/visual/autopilot.py`
- A scene looks for about one picture per two sentences (3 to 6).
- No picture is shown twice in a video (matched by address and by content), and no
  date card, name card or signature graphic comes round again.
- Pictures fill the frame with a slow camera move; a sentence with nothing new to
  show stays on the picture already up (to 9 s) instead of being typed on black.
- Labels appear only when an archive wrote a real caption. File names, stock tag
  lists and generated pictures get none.
- A generated picture never shows a person the story names: the prompt asks for the
  place and objects only. The free generators' corner watermark is trimmed off.
- A film clip is used only if its archive record names something the narration or
  subject names, and it carries only a small licence credit.

## Captions
- Short phrases: at most 5 words and 34 characters, broken at punctuation, timed by
  word alignment when there is one. `app/video/subtitles.py`, `app/reference/captions.py`
- Low in the frame (bottom edge at 90% of the height). `layout: center` and
  `mode: sentence` remain available to a production profile.

## Sound
- Music is decided per chapter from its words: tension, quiet triumph, curiosity,
  wonder or reflection, never the same mood twice running, and none at all for a
  chapter about loss or a plain middle chapter. `app/audio/agents.py`
- Each cue searches for its own mood and takes a different match per video and per
  chapter, so one recording is not reused everywhere. `app/audio/autopilot.py`
- The built-in bed has six moods in five keys, rests for a scene about loss or a long
  quotation, and rests on the third scene in a row with the same mood. Effects come
  in five takes at varying level, and a loud effect never repeats within 1.5 s.
  `app/audio/sfx.py`

## Quality check
A render is marked failed, not passed, when more than 6% of it is black screen, when an
editor note is found in the captions, or when captions average more than 8 words.
`app/video/qa.py`

## Subject, text, black and sources (quality-engine)

- **One subject everywhere.** `app/core/subject_terms.py` turns the title into its subject words. Research queries are built from them, off-subject documents are skipped, a dossier cannot be approved unless at least half its sources and a quarter of its claims name the subject, and a production refuses a script whose sentences do not match its title. This check cannot be overridden.
- **Black is not a defect when something moves on it.** The final check counts black only where frame-to-frame motion is absent; dark graphics with motion are reported as `dark_with_motion_seconds`.
- **Text is at most a tenth of the film.** Text cards may fill 10 % of a section, none in a section right after one that had text, and the final check fails a film above 10 % or warns when every section has text. Each section needs at least 40 % real pictures; a graphic held more than 8 s is flagged.
- **Composed picture scenes.** A long still in a section with more pictures becomes an evidence board (prints dropping onto a lit cork board, red string pin to pin, push-in) or a torn-paper collage, one per section, alternating through the film.
- **Colour follows the sources.** A colour picture keeps its colour under one colour grade; black and white or tinted pictures become the graded duotone print. The section's grade is decided by the majority of the film's pictures so far, so it does not flip back and forth.
- **Web sources are credited, not licensed.** Pinterest, Google Images (Custom Search) and YouTube are searched as well. Their assets carry `rights_status = credited_web`, a small "Source: …" credit on screen while shown, and a "Sources and credits" block in the description. YouTube clips are at most 5 s and two per video. Credit does not grant rights, and no clip length is guaranteed free of Content ID claims.
- **Music.** Each music mood gets one Openverse track (CC0 or CC BY only) per production, credited in the description; the built-in bed plays when the library is unreachable. Music ducks deeper under the voice (32 %) so the mix has more range.
- **Thumbnails.** The heavy word is never a filler word of the title ("WORLD'S" becomes "HEISTS"). A torn-paper design joins spotlight, board, monument and versus.
