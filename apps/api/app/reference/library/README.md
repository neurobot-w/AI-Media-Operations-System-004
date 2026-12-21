# Reference library: films we study

Written dissections of finished documentaries we want our films to match in craft. The
creative director model reads `house_style.md` on every section it directs (see
`app/reference/library.py`). The dissections are the evidence behind it, and they are
what a person or a model reads to answer "how did they do that shot?".

| File | Film | What it covers |
| --- | --- | --- |
| `house_style.md` | both | The rules that stay the same in every film, the choices each film makes for itself, and how to pick them |
| `originsdocus-secret-list.md` | OriginsDocus, "The Secret List That Crashed Bitcoin" (11:25) | 3D built world. Camera measured frame by frame for 1:00–2:20, whole film shot by shot every ~5 s |
| `originsdocus-canada-europe.md` | OriginsDocus, "How Canada and Europe Are Quietly Building a new Superpower" (17:18) | 2D, led by news photographs. Whole film shot by shot every ~10 s |
| `measurements/secret-list-camera-60-140s.json` | Secret List | Per-second camera motion, brightness and cuts, 1:00–2:20 |

## How each value was found

* **measured**: computed from decoded frames. Camera motion comes from optical flow
  between consecutive frames (pan and tilt in pixels per second at 854×480, zoom in % per
  second, roll in degrees per second). Colours and positions come from pixels.
* **seen**: read off the frames by eye (shot content, layout, type).
* **not yet analysed**: written as such, never guessed.

## Coverage, and what is still missing

YouTube refused this machine full downloads on 21 December 2026 ("confirm you're not a
bot"), so the analysis used:

* Secret List: 80 s of picture at 30 fps (1:00–2:20), plus YouTube's storyboard (one
  frame every ~4.9 s for the whole film).
* Canada and Europe: YouTube's storyboard only (one frame every ~9.6 s).

**Audio is not analysed for either film**: no voice, music, sound effects or loudness.
Frame-level camera data exists only for 1:00–2:20 of Secret List. When the two video
files are added (with sound), run the same measurements over the whole of both films
and fill the sections marked *not yet analysed*.

No frames from these films are stored here. They are someone else's work; we keep
descriptions and numbers only.
