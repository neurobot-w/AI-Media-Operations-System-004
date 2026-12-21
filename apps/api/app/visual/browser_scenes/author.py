"""A director model writes the motion graphic for one sentence, and it is checked
before a frame of film is rendered.

With Claude or a paid Gemini configured (``creative_director.choose``), the model is
given the sentence, the house look and two finished house scenes as examples, and
answers with a scene: HTML, CSS and a script that animates it on the paused timeline.
The scene is then put through three gates:

1. a static read (no script tags, frames, links or imports);
2. test frames in the real renderer: script errors, lettering outside the frame or in
   the caption band, too little motion, a blank frame, or a number on screen that the
   sentence never says, each fail it;
3. the model is shown two of those frames and asked, as an art director, whether the
   shot is at the reference standard.

A failing scene goes back to the model with what was wrong, for at most
``authored_scene_rounds`` rounds. If it still fails, or anything goes wrong at all, None
is returned and the caller draws the house scene instead. Nothing here runs without a
key.
"""

# ruff: noqa: E501, ASYNC240
from __future__ import annotations

import io
import json
import logging
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.services.llm.base import LLMMessage, LLMProvider, LLMRequest
from app.visual.browser_scenes import browser, house

logger = logging.getLogger(__name__)

FORBIDDEN = re.compile(
    r"<\s*(script|iframe|object|embed|link|meta|video|audio|form)\b|https?:|//\w|@import|"
    r"\bfetch\s*\(|XMLHttpRequest|WebSocket|\bimport\s*\(|\beval\s*\(|localStorage|document\.cookie",
    re.I,
)
EXAMPLES = Path(__file__).with_name("examples")

CONTRACT = f"""You write one motion-graphic shot for a premium YouTube documentary.

THE LOOK (the reference films): a near-black ground with a soft vignette, or a pale paper
ground for documents. One idea per frame. Generous empty space. Small uppercase mono
labels (JetBrains Mono, letter-spaced) in the accent colour var(--accent). Body type in
Inter, light on dark, 38-72px; one huge number or word when the sentence is about it.
Thin 1px rules and connector lines that draw on. Diagrams made of small bordered boxes
joined by lines. Nothing decorative: every element explains the sentence.

MOTION: everything animates on the timeline `tl` (GSAP, paused; you never call play).
Elements arrive in the order the sentence says them, each eased (power2/power3 out,
back.out for a landing, power3.inOut for lines), 0.3-0.9s each. Earlier items dim when a
new one takes focus. One slow camera move on `stage` over the whole shot (a push in or
pull out of 5-8% scale, or a drift of 20-50px), eased with sine.inOut. The last element
lands before 85% of DURATION and the frame then holds. No flashing, no spinning.

THE CONTRACT:
- You return JSON with "html", "css" and "js". The html goes inside <div id="stage">,
  which is exactly {browser.WIDTH}x{browser.HEIGHT}px with overflow hidden. Position
  elements absolutely in pixels.
- In js you may use: tl, gsap, DURATION (seconds), stage, ASSETS (name -> image file),
  document. No network, no external files, no <script>, no timers, no CSS animations or
  transitions (they are disabled): only `tl` moves things.
- Fonts available: 'Inter', 'JetBrains Mono', 'Fraunces'. The house CSS classes are
  already loaded: .vignette, .paper-ground, .ghost, .label, .rule, .foot, .dim, .w.
- Keep all lettering inside x 100-1820 and y 60-{house.SAFE_BOTTOM}: captions are burned
  in below that line.
- Words and numbers on screen must come from the sentence. Never add a fact, a date, a
  name or a number the sentence does not say. Never draw a real person's face.
"""


class WrittenScene(BaseModel):
    html: str = Field(min_length=20, max_length=20000)
    css: str = Field(max_length=20000)
    js: str = Field(min_length=20, max_length=20000)


class ArtReview(BaseModel):
    acceptable: bool
    fixes: list[str] = Field(default_factory=list, max_length=6)


def _examples() -> str:
    shown = []
    for path in sorted(EXAMPLES.glob("*.json"))[:1]:
        data = json.loads(path.read_text(encoding="utf-8"))
        shown.append({k: data[k] for k in ("brief", "seconds", "html", "css", "js")})
    sample = house.build(
        "figure",
        {"text": "The department spent $851,344 on overtime in a single month.",
         "number": house.split_figure("$851,344") or {}},
        label="Chapter two", number=3,
    )  # fmt: skip
    shown.append({"brief": "A sentence about one sum of money.", "seconds": 6,
                  "html": sample["html"], "css": "(house CSS) " + sample["css"][-900:],
                  "js": sample["js"]})  # fmt: skip
    return json.dumps(shown, ensure_ascii=False)


def static_problems(scene: dict[str, Any]) -> list[str]:
    found = FORBIDDEN.search(" ".join(str(scene.get(k) or "") for k in ("html", "css", "js")))
    return (
        [f"Forbidden in a scene: “{found.group(0)}”. No scripts, frames, links or network."]
        if found
        else []
    )


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def frame_problems(result: dict[str, Any], *, sentence: str, label: str = "") -> list[str]:
    """What the test frames show to be wrong, in words the model can act on."""
    from PIL import Image, ImageChops, ImageStat

    problems: list[str] = []
    reports = result.get("reports") or []
    last = reports[-1] if reports else {}
    for error in (last.get("errors") or [])[:3]:
        problems.append(f"The script raised an error: {str(error)[:200]}")
    if int(last.get("tweens") or 0) < 4:
        problems.append("Almost nothing animates: put the elements on `tl`, one after another.")
    texts = last.get("texts") or []
    if not texts:
        problems.append("No lettering is visible on the final frame.")
    allowed = _numbers(sentence) | _numbers(label)
    for item in texts:
        words = str(item.get("text") or "")
        bottom = float(item.get("y") or 0) + float(item.get("h") or 0)
        if item.get("outside"):
            problems.append(f"“{words[:40]}” runs outside the frame.")
        elif bottom > house.SAFE_BOTTOM + 12:
            problems.append(
                f"“{words[:40]}” sits in the caption band (below y={house.SAFE_BOTTOM})."
            )
        if 0 < float(item.get("size") or 99) < 13:
            problems.append(f"“{words[:40]}” is too small to read ({item.get('size')}px).")
        # The ghost numeral and the label carry the shot number, not a fact.
        extra = {n for n in _numbers(words) if len(n) > 2} - allowed
        if extra:
            problems.append(
                f"The number {sorted(extra)[0]} is on screen but the sentence never says it."
            )
    frames = [Image.open(io.BytesIO(Path(p).read_bytes())).convert("L") for p in result["frames"]]
    if frames:
        if ImageStat.Stat(frames[-1]).stddev[0] < 3.0:
            problems.append("The final frame is almost blank.")
        if len(frames) > 1:
            change = ImageStat.Stat(ImageChops.difference(frames[0], frames[-1])).mean[0]
            if change < 0.35:
                problems.append("The first and last test frames are the same: nothing moves.")
    return list(dict.fromkeys(problems))[:8]


async def _ask(provider: LLMProvider, schema: type[BaseModel], purpose: str, system: str,
               task: dict[str, Any], images: tuple[bytes, ...] = ()) -> BaseModel | None:  # fmt: skip
    request = LLMRequest(
        messages=(
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=json.dumps(task, ensure_ascii=False)),
        ),
        purpose=purpose, max_output_tokens=8000, response_schema=schema, images=images,
    )  # fmt: skip
    try:
        answer = await provider.generate(request)
        return schema.model_validate_json(answer.content)
    except (ValidationError, ValueError) as exc:
        logger.warning(
            "scene_author_off_schema", extra={"purpose": purpose, "error": str(exc)[:300]}
        )
    except Exception as exc:  # noqa: BLE001 - the house scene stands whatever goes wrong
        logger.warning(
            "scene_author_failed", extra={"purpose": purpose, "error": type(exc).__name__}
        )
    return None


async def write(provider: LLMProvider, *, sentence: str, label: str, seconds: float,
                accent: Any, folder: Path, context: str = "", rounds: int = 2,
                suggestion: str = "") -> dict[str, Any] | None:  # fmt: skip
    """A checked scene written by the model for this sentence, or None."""
    task: dict[str, Any] = {
        "task": "Write the scene for this sentence.",
        "sentence": sentence[:600],
        "label": label,
        "seconds": round(seconds, 2),
        "film_context": context[:400],
        "house_scene_that_would_be_used_otherwise": suggestion,
        "examples": _examples(),
    }
    history: list[dict[str, Any]] = []
    for attempt in range(max(1, rounds) + 1):
        written = await _ask(provider, WrittenScene, "scene_author", CONTRACT, task)
        if not isinstance(written, WrittenScene):
            return None
        scene = {
            "kind": "written", "camera": "model",
            "html": written.html, "js": written.js,
            "css": f"#stage{{--accent:{house._accent(accent)}}}" + house.HOUSE_CSS + written.css,
        }  # fmt: skip
        problems = static_problems(scene)
        review: ArtReview | None = None
        if not problems:
            try:
                result = await browser.stills(
                    scene, seconds=seconds, folder=folder / f"try-{attempt}", moments=(0.4, 0.97)
                )
            except browser.BrowserUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                problems = [f"The scene did not load: {str(exc)[:200]}"]
            else:
                problems = frame_problems(result, sentence=sentence, label=label)
                if not problems and getattr(provider, "name", "") == "ollama":
                    # A local text model cannot see frames; the checks above stand alone.
                    return {**scene, "author": {"model": getattr(provider, "model_name", "ollama"),
                                                "rounds": attempt + 1, "art_review": "no vision"}}
                if not problems:
                    shots = tuple(Path(p).read_bytes() for p in result["frames"])
                    answer = await _ask(
                        provider, ArtReview, "scene_art_review",
                        "You are the art director. These are two frames (40% and the end) of "
                        "a shot written to the brief below. Accept it only if it is at the "
                        "standard of the reference look: clear hierarchy, nothing overlapping "
                        "or cramped, generous space, legible type, one idea. Otherwise list "
                        "the exact fixes.\n\n" + CONTRACT,
                        {"sentence": sentence[:600], "label": label}, shots,
                    )  # fmt: skip
                    review = answer if isinstance(answer, ArtReview) else None
                    if review is None or review.acceptable:
                        scene["author"] = {
                            "provider": provider.name, "model": provider.model_name,
                            "rounds": attempt + 1, "history": history,
                            "art_review": "accepted" if review else "not available",
                        }  # fmt: skip
                        return scene
                    problems = [str(fix)[:240] for fix in review.fixes] or ["Not at the standard."]
        history.append({"round": attempt + 1, "problems": problems})
        task = task | {
            "task": "Your scene failed its checks. Return the corrected scene in full.",
            "your_last_scene": written.model_dump(),
            "problems_to_fix": problems,
        }
    logger.info("scene_author_gave_up", extra={"sentence": sentence[:80], "rounds": len(history)})
    return None
