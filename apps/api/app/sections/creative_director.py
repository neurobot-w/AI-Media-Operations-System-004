"""The creative director with a strong model behind it: Claude, or a paid Gemini.

The rules director (``app.sections.director``) always plans every shot first. When a
director model is configured, it reads each section's sentences, what the rules chose and
the reference profile, and returns its own plan: the camera move and easing for each
sentence, the cut into it, where a riser builds, the music mood, and the lines for the
thumbnails. Only values our renderer can draw are accepted (the schema below lists them),
so a model can change how the film moves but never ask for something we cannot render.

Nothing changes until a key is added:

* ``ANTHROPIC_API_KEY`` set: Claude directs (``CREATIVE_DIRECTOR_PROVIDER=auto``).
* ``GEMINI_DIRECTOR_MODEL`` set to a paid model: Gemini directs with that model.
* neither: ``choose`` returns nothing and the rules plan stands, as today.

A model that fails, times out or answers out of schema is logged and ignored; the
render never waits on it or fails because of it.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.reference import style_library
from app.services.llm.base import LLMMessage, LLMProvider, LLMRequest
from app.visual import cinema

logger = logging.getLogger(__name__)

CameraMove = Literal[cinema.CAMERA_MOVES]  # type: ignore[valid-type]
Easing = Literal[cinema.EASINGS]  # type: ignore[valid-type]
Transition = Literal[
    "cut", "dissolve", "dip_black", "dip_white", "push_up", "push_down", "wipe", "iris",
    "whip_left", "whip_right", "zoom", "leak",
]  # fmt: skip
Mood = Literal["tension", "warm", "solemn", "pulse", "reveal", "ambient"]
# Shots whose kind animates its own camera (pictures, maps, documents) keep it.
OWN_CAMERA = {
    "still", "photo", "parallax", "annotated", "footage", "map", "globe", "terrain",
    "document", "chapter", "crowd", "blocks", "redacted",
}  # fmt: skip

STYLE = (
    "You are the director of a premium YouTube documentary channel in the style of the "
    "reference films: calm authority, motion with purpose, never decoration. Every camera "
    "move must follow what the sentence is doing: push in when a fact lands, pull out "
    "when the picture widens, hold still for comparisons and for grief, pan to follow "
    "time or travel. Ease every move (ease_in_out for drift, expo_out for a hit, settle "
    "for a landing). Hard cuts on blunt lines; dissolves between pictures of one subject; "
    "dip_black only at a new chapter; at most one whip, zoom or leak in six cuts. Put a "
    "riser on the shot before a reveal. Choose one music mood for the section."
)


def system_prompt() -> str:
    """The director's brief: the camera rules above, then the house style guide written
    from the reference films (the rules every film keeps, and the choices each film
    makes for itself, so no two films are cut to one template)."""
    guide = style_library.house_style()
    return f"{STYLE}\n\n{guide}" if guide else STYLE


class ShotDirection(BaseModel):
    sentence: int = Field(ge=0, le=500, description="Index of the sentence in this section.")
    camera: CameraMove
    easing: Easing
    transition: Transition
    emphasis: float = Field(ge=0, le=1)
    riser: bool
    reason: str = Field(max_length=200)


class SectionDirection(BaseModel):
    music: Mood
    shots: list[ShotDirection] = Field(max_length=200)


class ThumbnailLines(BaseModel):
    lines: list[str] = Field(min_length=1, max_length=4)


def choose(settings: Settings) -> tuple[str, LLMProvider] | None:
    """The configured director model, or None when the rules alone direct."""
    wanted = settings.creative_director_provider
    if wanted == "none":
        return None
    timeout = settings.creative_director_timeout_seconds
    has_claude = bool(settings.anthropic_api_key.get_secret_value().strip())
    paid_gemini = bool(
        settings.gemini_director_model.strip() and settings.gemini_api_key.get_secret_value()
    )
    if wanted == "anthropic" or (wanted == "auto" and has_claude):
        from app.services.llm.anthropic_provider import AnthropicProvider

        provider: LLMProvider = AnthropicProvider(
            api_key=settings.anthropic_api_key, model=settings.anthropic_model,
            timeout_seconds=timeout, base_url=settings.anthropic_base_url,
        )  # fmt: skip
    elif wanted == "gemini" or (wanted == "auto" and paid_gemini):
        from app.services.llm.gemini_provider import GeminiProvider

        provider = GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_director_model or settings.gemini_model,
            timeout_seconds=timeout, base_url=settings.gemini_base_url,
        )  # fmt: skip
    elif wanted == "ollama" or (
        wanted == "auto" and settings.ollama_base_url.strip() and settings.ollama_model.strip()
    ):
        # The free local model (Qwen through Ollama) when no paid model is configured.
        from app.services.llm.ollama_provider import OllamaProvider

        provider = OllamaProvider(
            base_url=settings.ollama_base_url, model=settings.ollama_model,
            api_key=settings.ollama_api_key, timeout_seconds=max(timeout, 300.0),
        )  # fmt: skip
    elif wanted == "openai":
        from app.services.llm.openai_provider import OpenAIProvider

        provider = OpenAIProvider(
            api_key=settings.openai_api_key, model=settings.openai_model,
            timeout_seconds=timeout, base_url=settings.openai_base_url,
        )  # fmt: skip
    else:
        return None
    return (provider.name, provider) if provider.configured else None


async def _ask(
    provider: LLMProvider, schema: type[BaseModel], purpose: str, task: dict[str, Any]
) -> BaseModel | None:
    request = LLMRequest(
        messages=(
            LLMMessage(role="system", content=system_prompt()),
            LLMMessage(role="user", content=json.dumps(task, ensure_ascii=False)),
        ),
        purpose=purpose,
        max_output_tokens=4000,
        response_schema=schema,
    )
    try:
        answer = await provider.generate(request)
        return schema.model_validate_json(answer.content)
    except (ValidationError, ValueError) as exc:
        logger.warning(
            "creative_director_off_schema", extra={"purpose": purpose, "error": str(exc)[:300]}
        )
    except Exception as exc:  # noqa: BLE001 - the rules plan stands whatever goes wrong
        logger.warning(
            "creative_director_failed", extra={"purpose": purpose, "error": type(exc).__name__}
        )
    finally:
        await provider.close()
    return None  # fmt: skip


async def direct_section(
    settings: Settings,
    *,
    title: str,
    sentences: list[str],
    chapters: list[str],
    reference: str = "",
    chosen: tuple[str, LLMProvider] | None = None,
) -> dict[str, Any] | None:
    """The director model's plan for one section, or None (rules stand)."""
    chosen = chosen or choose(settings)
    if chosen is None or not sentences:
        return None
    name, provider = chosen
    task = {
        "task": "Direct this section of the film: one shot direction per sentence.",
        "film_title": title,
        "reference_profile": reference[:1500],
        "sentences": [
            {"index": i, "chapter": chapters[i] if i < len(chapters) else "", "text": text[:400]}
            for i, text in enumerate(sentences[:200])
        ],
    }
    plan = await _ask(provider, SectionDirection, "creative_director_section", task)
    if not isinstance(plan, SectionDirection):
        return None
    return {"provider": name, "model": provider.model_name} | plan.model_dump(mode="json")


def apply(beats: list[dict[str, Any]], decisions: list[dict[str, Any]], plan: dict[str, Any],
          *, cuts_only: bool = False) -> int:  # fmt: skip
    """Lay the model's plan over the rules plan, in place. Returns the beats changed.

    ``beats[i]["_segment"]`` is the sentence a beat illustrates. A sentence shown in
    several beats keeps its camera across them; only its first beat takes the cut.
    """
    by_sentence = {int(s["sentence"]): s for s in plan.get("shots") or []}
    label = f"{plan.get('provider', 'model')} director"
    changed = 0
    seen: set[int] = set()
    for number, beat in enumerate(beats):
        segment = int(beat.get("_segment", -1))
        shot = by_sentence.get(segment)
        if shot is None:
            continue
        decision = decisions[number] if number < len(decisions) else {}
        if str(beat.get("kind")) not in OWN_CAMERA:
            beat["camera"] = cinema.camera_plan(
                shot["camera"], amount=0.06 + 0.1 * float(shot["emphasis"]),
                easing=shot["easing"],
            )  # fmt: skip
            decision.update(camera=shot["camera"], camera_easing=shot["easing"],
                            camera_reason=f"{label}: {shot['reason']}")  # fmt: skip
        if segment not in seen and number and not cuts_only:
            beat["transition"] = shot["transition"]
            if shot["transition"] in {"dissolve", "dip_black", "dip_white"}:
                beat["transition_seconds"] = 0.6 if shot["transition"] != "dissolve" else 0.5
            else:
                beat.pop("transition_seconds", None)
            decision.update(transition=shot["transition"], transition_reason=label)
        if shot["riser"] and number:
            beats[number - 1]["riser"] = True
        decision["emphasis"] = float(shot["emphasis"])
        decision["basis"] = label
        seen.add(segment)
        changed += 1
    return changed


def with_music(directives: dict[str, Any], plan: dict[str, Any] | None) -> dict[str, Any]:
    """The section's directives with the model's music mood, unless a person set one."""
    if not plan or directives.get("music"):
        return directives
    return directives | {"music": plan.get("music")}


async def thumbnail_lines(settings: Settings, *, title: str, script: str) -> list[str]:
    """Two to four thumbnail lines (two to four words each) from the director model."""
    chosen = choose(settings)
    if chosen is None:
        return []
    task = {
        "task": "Write 3 thumbnail text lines for this film, 2 to 4 words each, in capitals. "
        "Each must create a question the title answers, use only facts in the script, and "
        "never repeat the title's words.",
        "film_title": title,
        "script": script[:6000],
    }
    plan = await _ask(chosen[1], ThumbnailLines, "creative_director_thumbnails", task)
    if not isinstance(plan, ThumbnailLines):
        return []
    return [
        " ".join(line.split()[:4]).upper()
        for line in plan.lines
        if 2 <= len(line.split()) <= 5 and len(line) <= 40
    ][:3]
