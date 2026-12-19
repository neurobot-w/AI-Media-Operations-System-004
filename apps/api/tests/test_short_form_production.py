"""Phase 8 short-form content production tests.

The end-to-end test renders REAL playable 1080x1920 vertical MP4s on top of
a completed Phase 7 documentary (ffprobe-validated) — no mock videos.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.shorts.discovery import (
    DiscoveryConfig,
    OpportunityCandidate,
    ScoringWeights,
    discover_opportunities,
)
from app.shorts.platforms import build_platform_copy, validate_clip
from app.shorts.story import build_story
from app.shorts.transcript import ChapterSpan, SentenceSpan, Transcript

from tests.test_video_editing import build_documentary_timeline, seed_video_fixture


def _transcript() -> Transcript:
    sentences = []
    for index in range(12):
        start = index * 45
        sentences.append(
            SentenceSpan(
                index=index,
                text=(
                    f"Why did the {1900 + index} expedition change everything? "
                    f"Researchers recorded {index + 3} major discoveries that year."
                ),
                start_frame=start,
                end_frame=start + 44,
                segment_id=uuid.uuid4(),
                chapter_id=uuid.uuid4(),
                chapter_title="chapter one",
                scene_id=uuid.uuid4(),
                scene_title="scene",
                claim_ids=("c-1",) if index % 3 == 0 else (),
                word_timings=(),
            )
        )
    return Transcript(
        video_project_id=uuid.uuid4(),
        timeline_version_id=uuid.uuid4(),
        timeline_commit_id="abc",
        fps_num=30,
        fps_den=1,
        width=1920,
        height=1080,
        duration_frames=12 * 45,
        sentences=tuple(sentences),
        chapters=(
            ChapterSpan(
                chapter_id=uuid.uuid4(),
                title="chapter one",
                order_index=0,
                start_frame=0,
                end_frame=12 * 45,
                sentence_indexes=tuple(range(12)),
            ),
        ),
        claims=(
            {
                "id": "c-1",
                "text": "Researchers recorded major discoveries that year.",
                "review_status": "approved",
                "claim_type": "source_assertion",
                "is_material": True,
            },
        ),
        narration_blocks=(),
        word_timings_available=False,
    )


def test_discovery_is_deterministic_and_explainable() -> None:
    transcript = _transcript()
    config = DiscoveryConfig(
        weights=ScoringWeights(),
        candidate_count=6,
        min_score=0.0,
        min_duration_seconds=1.0,
        max_duration_seconds=5.0,
        max_candidates_per_chapter=4,
    )
    first = discover_opportunities(transcript, config)
    second = discover_opportunities(transcript, config)
    assert first, "expected candidates"
    assert [c.label for c in first] == [c.label for c in second]
    assert [c.score for c in first] == [c.score for c in second]
    top = first[0]
    assert set(top.scores) == {
        "hook",
        "completeness",
        "educational",
        "significance",
        "visual",
        "clarity",
        "integrity",
    }
    assert top.rationale and all("[w=" in line for line in top.rationale)
    # no quota filling: scores are sorted descending
    scores = [c.score for c in first]
    assert scores == sorted(scores, reverse=True)


def test_story_has_five_traceable_hooks_and_verbatim_narration() -> None:
    transcript = _transcript()
    window = list(transcript.window(0, 180))
    candidate = OpportunityCandidate(
        label="opportunity-001",
        start_frame=0,
        end_frame=179,
        boundary="chapter",
        chapter_title="chapter one",
        scores={},
        score=0.8,
        rationale=(),
        sentence_indexes=tuple(s.index for s in window),
        claim_ids=("c-1",),
        hook_seeds=(),
    )
    story = build_story(transcript, candidate, duration_band=(1.0, 60.0), min_hooks=5)
    assert len(story.hook_alternatives) >= 5
    assert all(hook.quote_verified for hook in story.hook_alternatives)
    # narration is verbatim transcript text (traceable, never invented)
    corpus = " ".join(s.text for s in transcript.sentences)
    for unit in story.narration_units:
        assert unit.text in corpus
        assert unit.source == "transcript_sentence"
    assert {beat.key for beat in story.beats} == {
        "hook",
        "context",
        "development",
        "payoff",
        "ending",
    }
    assert "c-1" in story.claim_ids


def test_platform_validation_blocks_duration_and_bad_aspect() -> None:
    spec = {
        "aspect_ratios": ["9:16"],
        "min_duration_seconds": 15,
        "max_duration_seconds": 180,
        "fps": [30],
        "container": "mp4",
        "title_max_chars": 100,
        "caption_max_chars": 100,
        "hashtags_max": 3,
        "content_id_flag_over_seconds": 60,
        "content_id_rule": "blocked with active claim",
    }
    issues = validate_clip(
        "youtube_shorts",
        spec,
        duration_seconds=200.0,
        width=1920,
        height=1080,
        fps=30,
        container="mp4",
        file_bytes=None,
        title="x" * 120,
        caption="caption",
        hashtag_count=5,
        active_rights_claim=True,
    )
    codes = {i.code for i in issues}
    assert "duration_too_long" in codes
    assert "aspect_ratio" in codes
    assert "title_too_long" in codes
    assert "hashtags_too_many" in codes
    assert "content_id_block_risk" in codes
    blocking = [i for i in issues if i.severity == "blocking"]
    assert blocking

    ok = validate_clip(
        "youtube_shorts",
        spec,
        duration_seconds=45.0,
        width=1080,
        height=1920,
        fps=30,
        container="mp4",
        file_bytes=None,
        title="short title",
        caption="caption",
        hashtag_count=3,
        active_rights_claim=False,
    )
    assert [i for i in ok if i.severity == "blocking"] == []

    story = build_story(
        _transcript(),
        OpportunityCandidate(
            label="opportunity-001",
            start_frame=0,
            end_frame=179,
            boundary="chapter",
            chapter_title="chapter one",
            scores={},
            score=0.8,
            rationale=(),
            sentence_indexes=tuple(range(4)),
            claim_ids=("c-1",),
            hook_seeds=(),
        ),
        duration_band=(1.0, 60.0),
        min_hooks=5,
    )
    copy = build_platform_copy(
        "youtube_shorts", spec, story, hook_text=story.hook_alternatives[0].text
    )
    assert len(copy.title) <= 100
    assert copy.hashtags and all(tag.startswith("#") for tag in copy.hashtags)


async def _seed_platform_profiles(app: Any) -> None:
    """Tests bypass Alembic, so seed the built-in profiles (specs verified 2026-12-10)."""
    from datetime import date

    from app.models.shorts import ShortPlatformProfile

    async with app.state.database.session_factory() as session:
        for row in (
            (
                "youtube_shorts",
                "YouTube Shorts",
                "https://support.google.com/youtube/answer/15424877",
                {
                    "aspect_ratios": ["9:16", "1:1"],
                    "min_duration_seconds": 5,
                    "max_duration_seconds": 180,
                    "fps": [30],
                    "container": "mp4",
                    "title_max_chars": 100,
                    "caption_max_chars": 100,
                    "hashtags_max": 3,
                    "content_id_flag_over_seconds": 60,
                    "content_id_rule": "Shorts over 60s with an active claim are blocked.",
                },
            ),
            (
                "instagram_reels",
                "Instagram Reels",
                "https://help.instagram.com/1038071743007909/",
                {
                    "aspect_ratios": ["9:16"],
                    "min_duration_seconds": 3,
                    "max_duration_seconds": 180,
                    "fps": [30],
                    "container": "mp4",
                    "title_max_chars": 100,
                    "caption_max_chars": 2200,
                    "hashtags_max": 5,
                    "boost_max_seconds": 90,
                    "safe_zones": {"top_pct": 0.14, "bottom_pct": 0.35, "side_pct": 0.06},
                },
            ),
            (
                "tiktok",
                "TikTok",
                "https://developers.tiktok.com/docs/content-posting-api-media-transfer-guide",
                {
                    "aspect_ratios": ["9:16"],
                    "min_duration_seconds": 3,
                    "max_duration_seconds": 600,
                    "fps": [30],
                    "container": "mp4",
                    "title_max_chars": 2200,
                    "caption_max_chars": 2200,
                    "hashtags_max": 5,
                },
            ),
        ):
            key, name, doc, spec = row
            from sqlalchemy import select

            found = (
                await session.execute(
                    select(ShortPlatformProfile).where(ShortPlatformProfile.platform_key == key)
                )
            ).scalar_one_or_none()
            if found is None:
                session.add(
                    ShortPlatformProfile(
                        id=uuid.uuid4(),
                        platform_key=key,
                        name=name,
                        spec=spec,
                        documentation_url=doc,
                        last_verified=date(2026, 12, 10),
                        spec_version=1,
                        is_builtin=True,
                        warnings=[],
                    )
                )
        await session.commit()


async def test_end_to_end_renders_real_vertical_mp4(
    client: Any, admin_headers: dict, app: Any, tmp_path: Path
) -> None:
    """Completed Phase 7 documentary -> real 1080x1920 playable short."""
    from app.video.workflow import VideoEditingService

    ids = await seed_video_fixture(app)
    await _seed_platform_profiles(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Shorts source film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )
    subs = await client.post(
        f"/api/v1/video/projects/{project_id}/subtitles/generate",
        headers=admin_headers,
    )
    assert subs.status_code in (200, 201, 202), subs.text

    # Complete the Phase 7 documentary (real final render -> master output).
    enqueued = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    job_id = enqueued.json()["job"]["id"]
    settings = get_settings()
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=settings)
        try:
            claim = await service.claim_next_render_job("shorts-test-worker")
            assert claim is not None
            result = await service.execute_render_job(uuid.UUID(job_id))
        finally:
            await service.close()
    assert result["status"] == "completed", result

    # ---------------------------------------------------------- Phase 8 run
    short_created = await client.post(
        "/api/v1/shorts/projects",
        json={
            "video_project_id": project_id,
            "title": "Vertical cut",
            "target_platforms": ["youtube_shorts"],
            "duration_band_seconds": [5.0, 60.0],
        },
        headers=admin_headers,
    )
    assert short_created.status_code == 201, short_created.text
    short_id = short_created.json()["data"]["id"]

    readiness = await client.get(
        f"/api/v1/shorts/projects/{short_id}/readiness", headers=admin_headers
    )
    assert readiness.status_code == 200
    items = readiness.json()["data"]
    assert all(not item["blocking"] for item in items), items

    run = await client.post(
        f"/api/v1/shorts/projects/{short_id}/run",
        json={"mode": "clip"},
        headers=admin_headers,
    )
    # The run starts in the background and answers at once; poll it to the end.
    assert run.status_code == 202, run.text
    run_id = run.json()["data"]["run_id"]
    for _ in range(600):
        polled = (await client.get(f"/api/v1/shorts/runs/{run_id}", headers=admin_headers)).json()[
            "data"
        ]
        if polled["status"] in {"completed", "failed", "cancelled"}:
            break
        await asyncio.sleep(0.5)
    assert polled["status"] == "completed", polled
    payload = polled["result"]
    assert payload["candidates"], payload
    qa = payload["qa"]
    assert qa, payload
    verdict = next(iter(qa.values()))
    assert verdict["verdict"] in {"pass", "human_review"}, verdict
    assert verdict["blocking"] == 0, verdict

    renders = payload["renders"]
    assert len(renders) == 1, renders
    render = next(iter(renders.values()))
    probe = render["probe"]
    video = probe["video"]
    assert (video["width"], video["height"]) == (1080, 1920), video
    assert video["codec"] == "h264", video
    assert probe["audio"]["codec"], probe
    video_path = Path(render["video_path"])
    assert video_path.is_file(), video_path  # noqa: ASYNC240
    assert video_path.stat().st_size > 50_000, video_path.stat().st_size  # noqa: ASYNC240
    assert float(video["duration_seconds"]) >= 1.0, video

    # package + captions exist with real timings
    package = video_path.parent / "package.json"
    assert package.is_file(), package  # noqa: ASYNC240
    srt = video_path.parent / "captions" / "captions.srt"
    assert srt.is_file(), srt  # noqa: ASYNC240
    srt_text = srt.read_text(encoding="utf-8")
    assert "-->" in srt_text and srt_text.strip()

    # API surfaces: candidates + QA + approval flow
    candidates = await client.get(
        f"/api/v1/shorts/projects/{short_id}/candidates", headers=admin_headers
    )
    assert candidates.status_code == 200
    rows = candidates.json()["data"]
    assert rows and rows[0]["score"] >= 0.0
    assert rows[0]["rationale"], rows[0]

    clips = await client.get(f"/api/v1/video/projects/{project_id}/snapshot", headers=admin_headers)
    assert clips.status_code == 200
