import asyncio
import json

import httpx
from app.core.config import Settings
from app.sections import creative_director
from app.services.llm.anthropic_provider import AnthropicProvider
from app.services.llm.base import LLMMessage, LLMRequest
from pydantic import SecretStr

PLAN = {
    "music": "tension",
    "shots": [
        {"sentence": 0, "camera": "push_in", "easing": "ease_in_out", "transition": "cut",
         "emphasis": 0.4, "riser": False, "reason": "the case opens"},
        {"sentence": 1, "camera": "push_to_point", "easing": "expo_out",
         "transition": "whip_left", "emphasis": 0.9, "riser": True, "reason": "the ruling lands"},
    ],
}  # fmt: skip


def _settings(**values: object) -> Settings:
    base = {
        "environment": "test",
        "llm_primary_provider": "gemini",
        "llm_fallback_provider": "none",
    }
    return Settings(**(base | values))  # type: ignore[arg-type]


def test_nothing_changes_without_a_key() -> None:
    settings = _settings()
    assert creative_director.choose(settings) is None
    assert settings.llm_primary_provider == "gemini"
    assert asyncio.run(creative_director.thumbnail_lines(settings, title="t", script="s")) == []


def test_a_claude_key_switches_claude_on_for_scripts_and_direction() -> None:
    settings = _settings(anthropic_api_key=SecretStr("sk-test"))
    assert settings.llm_primary_provider == "anthropic"
    assert settings.llm_secondary_provider == "gemini"
    chosen = creative_director.choose(settings)
    assert chosen is not None and chosen[0] == "anthropic"
    kept = _settings(anthropic_api_key=SecretStr("sk-test"), llm_prefer_anthropic=False)
    assert kept.llm_primary_provider == "gemini"


def test_a_paid_gemini_model_directs_when_there_is_no_claude_key() -> None:
    settings = _settings(
        gemini_api_key=SecretStr("g"), gemini_director_model="gemini-3-pro-preview"
    )
    chosen = creative_director.choose(settings)
    assert chosen is not None and chosen[0] == "gemini"
    assert chosen[1].model_name == "gemini-3-pro-preview"
    assert creative_director.choose(_settings(gemini_api_key=SecretStr("g"))) is None


def test_the_anthropic_adapter_speaks_the_messages_api() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-9"}]})
        body = json.loads(request.content)
        if body["model"] == "retired":
            return httpx.Response(404, json={"error": {"type": "not_found_error"}})
        text = "```json\n" + json.dumps(PLAN) + "\n```"
        usage = {"input_tokens": 5, "output_tokens": 7}
        return httpx.Response(
            200, json={"content": [{"type": "text", "text": text}], "usage": usage}
        )

    async def run() -> object:
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            provider = AnthropicProvider(
                api_key=SecretStr("sk"), model="retired", timeout_seconds=5, client=client
            )
            return await provider.generate(LLMRequest(
                messages=(LLMMessage("system", "direct"), LLMMessage("user", "go")),
                response_schema=creative_director.SectionDirection,
            ))  # fmt: skip

    response = asyncio.run(run())
    assert response.model == "claude-sonnet-9"
    assert (
        creative_director.SectionDirection.model_validate_json(response.content).music == "tension"
    )
    sent = json.loads(seen[-1].content)
    assert seen[-1].headers["anthropic-version"] and "JSON Schema" in sent["system"]
    assert sent["messages"] == [{"role": "user", "content": "go"}]


def test_the_model_plan_moves_the_camera_and_cuts_but_pictures_keep_their_own() -> None:
    beats = [
        {"kind": "statement", "_segment": 0, "transition": "cut", "camera": {"move": "static"}},
        {"kind": "number", "_segment": 1, "transition": "dissolve"},
        {"kind": "still", "_segment": 1, "transition": "cut"},
    ]
    decisions = [{} for _ in beats]
    plan = PLAN | {"provider": "anthropic"}
    assert creative_director.apply(beats, decisions, plan) == 3
    assert beats[0]["camera"]["move"] == "push_in" and beats[0]["transition"] == "cut"
    assert beats[1]["camera"]["move"] == "push_to_point" and beats[1]["transition"] == "whip_left"
    assert beats[0]["riser"] is True  # the shot before the ruling builds
    assert "camera" not in beats[2] and beats[2]["transition"] == "cut"
    assert decisions[1]["basis"] == "anthropic director"
    assert creative_director.with_music({}, plan) == {"music": "tension"}
    assert creative_director.with_music({"music": "warm"}, plan) == {"music": "warm"}


def test_a_failing_model_leaves_the_rules_plan() -> None:
    class Broken:
        name, model_name, configured = "anthropic", "x", True

        async def generate(self, request: LLMRequest) -> object:
            raise RuntimeError("down")

        async def close(self) -> None:
            return None

    plan = asyncio.run(creative_director.direct_section(
        _settings(), title="t", sentences=["a"], chapters=["c"], chosen=("anthropic", Broken()),
    ))  # fmt: skip
    assert plan is None


def test_the_director_reads_the_house_style_written_from_the_reference_films() -> None:
    from app.reference import style_library

    seen: list[LLMRequest] = []

    class Recorder:
        name, model_name, configured = "anthropic", "x", True

        async def generate(self, request: LLMRequest) -> object:
            seen.append(request)
            return type("Answer", (), {"content": json.dumps(PLAN)})()

        async def close(self) -> None:
            return None

    plan = asyncio.run(creative_director.direct_section(
        _settings(), title="t", sentences=["a", "b"], chapters=["c", "c"],
        chosen=("anthropic", Recorder()),
    ))  # fmt: skip
    assert plan is not None
    system = seen[0].messages[0].content
    assert system.startswith(creative_director.STYLE)
    # Both layers reach the model: the rules every film keeps, and the choices each
    # film makes for itself, so films are not cut to one template.
    assert "The handwriting: the same in every film" in system
    assert "The choices: made again for each film" in system
    assert "Light is soft" in system
    films = style_library.dissections()
    assert {"originsdocus-secret-list", "originsdocus-canada-europe"} <= set(films)
    assert all(path.read_text(encoding="utf-8").strip() for path in films.values())
