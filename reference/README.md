# Reference Library — Finished Videos

Full, already-produced videos the system studies for style, tone, pacing and
training. Not b-roll.

## Layout
- `full-videos/`     — finished video files (local-only if > 100 MB; catalogued in MANIFEST.csv)
- `thumbnails/`      — poster frames / thumbnails
- `motion-graphics/` — sample motion graphics / lower-thirds / stingers

## Naming
`NN-<title-slug>-<source>.<ext>` per folder (01, 02, ...)
- lowercase a-z, 0-9, hyphens; no spaces; no <>:"/\|?*
- source = youtube | vimeo | self | commissioned | purchased | other

## Policy
- Only videos you have rights to use; log license + source URL in MANIFEST.csv
- GitHub hard-caps files at 100 MB — oversized videos stay local, listed in MANIFEST

## Written dissections
Frame-by-frame breakdowns of reference films, and the house style the director model
reads, live with the code at `apps/api/app/reference/library/` so the deployed api has
them. Start with its `README.md`.
