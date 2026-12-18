from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from app.reference import captions, pipeline
from app.reference import profile as profiles
from app.reference.service import ReferenceService, utc_now
from app.reference.worker import ReferenceWorker
from app.visual import origins
from app.visual.look import Look
from httpx import AsyncClient
from PIL import Image

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
BUNDLED = Path(__file__).parents[1] / "app" / "reference" / "data" / "originsdocus-reference.yaml"


def _clip(path: Path) -> Path:
    """6 s at 30 fps: hard cuts at exactly 2.0 s and 4.0 s, a tone with a gap after 4 s."""
    graph = (
        "color=c=0x202020:s=320x180:d=2:r=30[a];"
        "color=c=0xe0e0e0:s=320x180:d=2:r=30[b];"
        "testsrc=s=320x180:d=2:r=30[c];"
        "[a][b][c]concat=n=3:v=1:a=0[v];"
        "sine=f=440:d=4,apad=whole_dur=6[t]"
    )
    subprocess.run(  # noqa: S603
        [
            FFMPEG,
            "-y",
            "-loglevel",
            "error",
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-map",
            "[t]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],  # fmt: skip
        check=True,
    )
    return path


@needs_ffmpeg
def test_video_analysis_finds_every_frame_and_the_exact_cuts(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    out = tmp_path / "out"
    manifest = pipeline.analyse_video(
        clip, out, start=0, end=6, run_ocr=False, run_transcript=False
    )
    assert manifest["frames_decoded"] == 180
    assert manifest["frames_accounted"] is True
    cuts = [t for t in json.loads((out / "transitions.json").read_text()) if t["type"] == "cut"]
    assert [round(c["t"], 2) for c in cuts] == [2.0, 4.0]
    shots = json.loads((out / "shots.json").read_text())
    assert len(shots) == 3
    assert shots[1]["ground"] == "light" and shots[0]["ground"] == "dark"
    rows = (out / "frame_observations.jsonl").read_text().splitlines()
    assert len(rows) == 180
    first, second = json.loads(rows[0]), json.loads(rows[1])
    assert abs((second["t"] - first["t"]) - 1 / 30) < 1e-3
    for name in (
        "reference_manifest.json",
        "shots.csv",
        "screen_text.jsonl",
        "audio_events.jsonl",
        "av_synchronization.json",
        "transcript_words.json",
        "timeline.png",
    ):
        assert (out / name).is_file(), name
    events = [json.loads(x) for x in (out / "audio_events.jsonl").read_text().splitlines() if x]
    assert any(e["type"] == "silence" and e["start"] >= 3.9 for e in events)


def test_contact_sheet_stills_report_their_limits(tmp_path: Path) -> None:
    stills = []
    for second in range(12):
        tone = 30 if second < 6 else 220
        image = Image.new("RGB", (192, 108), (tone, tone, tone))
        stills.append((float(second), image))
    manifest = pipeline.analyse_stills(stills, tmp_path, label="synthetic")
    assert manifest["input_kind"] == "contact_sheets"
    assert manifest["shots"] == 2
    assert any("one frame per second" in x.lower() for x in manifest["limitations"])
    built = profiles.build_profile(pipeline.load_artifacts(tmp_path), name="t")
    assert built["provenance"]["audio.loudness_target_lufs"] == "default"
    assert built["observed"]["audio"]["observed"] is False


def test_profile_from_the_reference_run_is_monochrome_with_short_captions() -> None:
    data = yaml.safe_load(BUNDLED.read_text())
    assert data["render"]["grade"]["saturation"] == 0.0
    assert data["provenance"]["render.grade.saturation"] == "observed"
    assert data["captions"]["burn_in"] is True and data["captions"]["max_words"] <= 4
    assert 0.85 <= data["captions"]["position_y"] <= 0.95
    assert profiles.compare(data, data["observed"])["overall"] == 100


def test_look_drives_plan_and_frames() -> None:
    look = Look.from_profile(yaml.safe_load(BUNDLED.read_text()))
    assert Look.from_dict(look.to_dict()) == look
    beats = origins.plan_beats(
        narration=(
            "In 1883 the volcano at Krakatoa exploded. The sound reached London and Tokyo "
            "within hours. Ships near Jakarta reported ash falling like snow."
        ),
        title="Krakatoa",
        seconds=20,
        look=look,
    )
    kinds = [b["kind"] for b in beats]
    assert "dateflip" in kinds or "globe" in kinds
    assert all(b["transition"] == "cut" for b in beats)  # the profile's mix is all cuts
    house = origins.plan_beats(narration="In 1883 it exploded.", title="K", seconds=6)
    assert "dateflip" not in [b["kind"] for b in house]
    scene = origins._Scene("TEST")
    frame = origins.render_frame(scene, beats[0], 1.0, beats[0]["seconds"], look=look)
    r, g, b = frame.resize((32, 18)).split()
    assert (
        max(abs(x - y) for x, y in zip(r.get_flattened_data(), b.get_flattened_data(), strict=True))
        <= 3
    )


def test_captions_follow_the_profile() -> None:
    srt = (
        "1\n00:00:01,000 --> 00:00:05,000\n"
        "The sound of the eruption was heard four thousand kilometres away.\n"
    )
    chunked = captions.rechunk_srt(srt, 4)
    lines = [x for x in chunked.splitlines() if x and "-->" not in x and not x.isdigit()]
    assert all(len(x.split()) <= 5 for x in lines) and len(lines) >= 3
    assert chunked.splitlines()[1].startswith("00:00:01,000")
    style = captions.force_style(
        {"layout": "bottom", "position_y": 0.9, "size": 0.046, "weight": "regular", "box": "none"}
    )
    assert "Bold=0" in style and "MarginV=29" in style
    house = captions.force_style(None)
    # The house caption sits low in the frame; the middle is only on request.
    assert "Alignment=2" in house and "FontSize=9" in house
    assert "Alignment=10" in captions.force_style({"layout": "center"})


def test_burned_captions_are_one_sentence_at_a_time() -> None:
    srt = (
        "1\n00:00:01,000 --> 00:00:06,000\n"
        "On 27 August 1883 the island tore itself apart. Ships\n\n"
        "2\n00:00:06,000 --> 00:00:12,000\n"
        "far out at sea heard it. The sound of the eruption, the loudest in recorded "
        "history, was heard four thousand kilometres away in Perth.\n"
    )
    lines = [
        x
        for x in captions.sentence_srt(srt).splitlines()
        if x and "-->" not in x and not x.isdigit()
    ]
    assert lines[0] == "On 27 August 1883 the island tore itself apart."
    assert lines[1] == "Ships far out at sea heard it."
    assert all(4 <= len(x.split()) <= 16 for x in lines)
    assert len(lines) == 4  # the 20-word sentence is split at its comma


async def _service(app: Any, tmp_path: Path) -> ReferenceService:
    service: ReferenceService = app.state.reference_service
    service.root = tmp_path / "reference"
    return service


@needs_ffmpeg
async def test_reference_api_upload_analyse_profile_and_assign(
    client: AsyncClient, admin_headers: dict[str, str], app: Any, tmp_path: Path
) -> None:
    service = await _service(app, tmp_path)
    clip = _clip(tmp_path / "clip.mp4")
    created = await client.post(
        "/api/v1/reference/videos",
        content=clip.read_bytes(),
        headers={**admin_headers, "X-Reference-Filename": "ref.mp4", "X-Reference-Title": "Ref"},
    )
    assert created.status_code == 201, created.text
    video = created.json()
    assert video["probe"]["video"]["width"] == 320
    job = (
        await client.post(
            f"/api/v1/reference/videos/{video['id']}/analyses",
            json={"start_seconds": 0, "end_seconds": 6, "ocr": False, "transcript": False},
            headers=admin_headers,
        )
    ).json()
    assert job["status"] == "queued"
    assert await ReferenceWorker(service).run_once() is True
    done = (
        await client.get(f"/api/v1/reference/analyses/{job['id']}", headers=admin_headers)
    ).json()
    assert done["status"] == "succeeded", done
    assert done["summary"]["frames_decoded"] == 180
    shots = (
        await client.get(f"/api/v1/reference/analyses/{job['id']}/shots", headers=admin_headers)
    ).json()
    assert len(shots["items"]) == 3
    frames = (
        await client.get(
            f"/api/v1/reference/analyses/{job['id']}/frames?offset=30&limit=10",
            headers=admin_headers,
        )
    ).json()
    assert frames["total"] == 180 and len(frames["items"]) == 10
    sheet = await client.get(
        f"/api/v1/reference/analyses/{job['id']}/files/timeline.png", headers=admin_headers
    )
    assert sheet.status_code == 200 and sheet.content[:4] == b"\x89PNG"
    bad = await client.get(
        f"/api/v1/reference/analyses/{job['id']}/files/..%2F..%2Fsecret", headers=admin_headers
    )
    assert bad.status_code == 404
    profile_id = done["summary"]["profile_id"]
    from tests.test_video_editing import seed_video_fixture

    missing = await client.put(
        f"/api/v1/reference/projects/{uuid.uuid4()}/profile",
        json={"style_profile_id": profile_id},
        headers=admin_headers,
    )
    assert missing.status_code == 404
    project = (await seed_video_fixture(app, scene_count=1))["visual_project_id"]
    refused = await client.put(
        f"/api/v1/reference/projects/{project}/profile",
        json={"style_profile_id": profile_id},
        headers=admin_headers,
    )
    assert refused.status_code == 409  # drafts never drive production
    revised = (
        await client.post(
            f"/api/v1/reference/profiles/{profile_id}/revisions",
            json={"changes": {"captions": {"max_words": 3}}},
            headers=admin_headers,
        )
    ).json()
    assert (
        revised["version"] == 2
        and revised["profile"]["provenance"]["captions.max_words"] == "edited"
    )
    await client.post(f"/api/v1/reference/profiles/{revised['id']}/approve", headers=admin_headers)
    assert (await service.resolve(project)) is None
    await client.post(f"/api/v1/reference/profiles/{revised['id']}/default", headers=admin_headers)
    assert (await service.resolve(project))["captions"]["max_words"] == 3
    await client.put(
        f"/api/v1/reference/projects/{project}/profile",
        json={"style_profile_id": revised["id"], "overrides": {"captions": {"max_words": 5}}},
        headers=admin_headers,
    )
    assert (await service.resolve(project))["captions"]["max_words"] == 5
    diff = (
        await client.get(
            f"/api/v1/reference/profiles/compare?a={profile_id}&b={revised['id']}",
            headers=admin_headers,
        )
    ).json()
    assert any(c["path"] == "captions.max_words" for c in diff["changed"])


@needs_ffmpeg
async def test_worker_cancel_and_lease_recovery(
    client: AsyncClient, admin_headers: dict[str, str], app: Any, tmp_path: Path
) -> None:
    service = await _service(app, tmp_path)
    clip = _clip(tmp_path / "clip.mp4")
    video = (
        await client.post(
            "/api/v1/reference/videos",
            content=clip.read_bytes(),
            headers={**admin_headers, "X-Reference-Filename": "ref.mp4"},
        )
    ).json()
    queued = await service.enqueue_analysis(uuid.UUID(video["id"]), start=0, end=6)
    cancelled = await client.post(
        f"/api/v1/reference/analyses/{queued['id']}/cancel", headers=admin_headers
    )
    assert cancelled.json()["status"] == "cancelled"
    assert await ReferenceWorker(service).run_once() is False

    second = await service.enqueue_analysis(
        uuid.UUID(video["id"]), start=0, end=6, options={"ocr": False, "transcript": False}
    )
    claimed = await service.claim("crashed-worker")
    assert claimed is not None and claimed.attempt_count == 1
    from app.models import ReferenceAnalysisJob

    async with service.database.session_factory() as session:
        row = await session.get(ReferenceAnalysisJob, uuid.UUID(second["id"]))
        row.lease_until = utc_now() - timedelta(seconds=5)
        await session.commit()
    assert await ReferenceWorker(service).run_once() is True
    finished = await service.get_job(uuid.UUID(second["id"]))
    assert finished["status"] == "succeeded" and finished["attempt_count"] == 2


async def test_bundled_profile_seeds_once(app: Any, tmp_path: Path) -> None:
    service = await _service(app, tmp_path)
    first = await service.seed_bundled()
    assert [p["name"] for p in first] == ["originsdocus-reference"]
    assert first[0]["status"] == "draft"
    assert await service.seed_bundled() == []


def test_progress_is_weighted_by_real_stage_work() -> None:
    from app.reference.service import STAGES, overall_progress

    seen = [overall_progress(stage, 1.0)[1] for stage, *_ in STAGES]
    assert seen == sorted(seen) and seen[-1] <= 1.0
    label, half = overall_progress(STAGES[1][0], 0.5)
    assert label and 0.0 < half < seen[1]


@needs_ffmpeg
async def test_queue_reports_waiting_for_worker_then_recovers(
    client: AsyncClient, admin_headers: dict[str, str], app: Any, tmp_path: Path
) -> None:
    service = await _service(app, tmp_path)
    clip = _clip(tmp_path / "clip.mp4")
    video = (
        await client.post(
            "/api/v1/reference/videos",
            content=clip.read_bytes(),
            headers={**admin_headers, "X-Reference-Filename": "ref.mp4"},
        )
    ).json()
    options = {"ocr": False, "transcript": False}
    first = await service.enqueue_analysis(uuid.UUID(video["id"]), options=options)
    # A double click returns the job that is already waiting, not a second one.
    again = await service.enqueue_analysis(uuid.UUID(video["id"]), options=options)
    assert again["id"] == first["id"] and first["state"] == "analysis_queued"

    report = (await client.get("/api/v1/reference/diagnostics", headers=admin_headers)).json()
    assert report["worker"]["online"] is False
    assert report["queue"]["queued"] == 1 and report["queue"]["waiting_for_worker"] is True
    assert report["tools"]["ffprobe"]["available"] is True

    await service.worker_beat("w-1")
    report = await service.diagnostics()
    assert report["worker"]["online"] is True and report["queue"]["waiting_for_worker"] is False

    # A failure is retried with a growing delay, and stops after the attempt limit.
    claimed = await service.claim("w-1")
    assert claimed is not None
    await service.fail(claimed.id, category="analysis", message="boom", retryable=True)
    waiting = await service.get_job(claimed.id)
    assert waiting["state"] == "retry_pending" and waiting["next_attempt_at"]
    assert await service.claim("w-1") is None  # not before the delay has passed
    from app.models import ReferenceAnalysisJob

    async with service.database.session_factory() as session:
        row = await session.get(ReferenceAnalysisJob, claimed.id)
        row.available_at = utc_now() - timedelta(seconds=1)
        row.attempt_count = row.max_attempts - 1
        await session.commit()
    last = await service.claim("w-1")
    assert last is not None and last.attempt_count == last.max_attempts
    await service.fail(last.id, category="analysis", message="boom", retryable=True)
    assert (await service.get_job(last.id))["state"] == "analysis_failed"
    retried = await client.post(
        f"/api/v1/reference/analyses/{last.id}/retry", headers=admin_headers
    )
    assert retried.status_code in (200, 201, 202), retried.text
    assert await ReferenceWorker(service).run_once() is True
    assert (await service.list_jobs())[0]["state"] == "completed"


def test_style_bible_keeps_agreed_rules_apart_from_per_film_choices() -> None:
    import copy

    from app.reference import bible

    first = yaml.safe_load(BUNDLED.read_text())
    second = copy.deepcopy(first)
    second["captions"]["max_words"] = first["captions"]["max_words"]
    second["provenance"]["captions.max_words"] = "edited"

    def reference(title: str, profile: dict[str, Any]) -> dict[str, Any]:
        return {"title": title, "profile": profile, "profile_id": title, "missing_analyses": []}

    built = bible.combine([reference("A", first), reference("B", second)], name="house")
    rules = built["layers"]["global_style"]["rules"]
    assert rules, "values the references agree on become global rules"
    # A house default stays labelled as one, with no reference counted as supporting it.
    assert all(r["references_supporting"] == 0 for r in rules if r["basis"] == "default")
    assert any(r["basis"] == "measured" and r["references_supporting"] == 2 for r in rules)
    assert any(r["basis"] == "human_edited" for r in rules)
    assert built["provenance"]["render.grade.saturation"] == "observed"
    assert built["provenance"]["audio.loudness_target_lufs"] == "default"  # never promoted
    assert "decided_per_documentary" in built["layers"]["documentary_direction"]
    assert "STYLE BIBLE" in bible.markdown(built).upper()

    third = copy.deepcopy(first)
    third["render"]["grade"]["saturation"] = 1.0  # a colour film against a monochrome one
    apart = bible.combine([reference("A", first), reference("C", third)], name="house")
    varies = apart["layers"]["documentary_direction"]["varies_between_references"]
    assert any(row["rule"] == "render.grade.saturation" for row in varies)
    agreed = {rule["rule"] for rule in apart["layers"]["global_style"]["rules"]}
    assert "render.grade.saturation" not in agreed
