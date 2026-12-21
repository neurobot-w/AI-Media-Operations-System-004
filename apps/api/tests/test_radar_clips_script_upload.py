"""Approving in the radar, queued discoveries, clipping from one call, uploaded scripts."""

from __future__ import annotations

import asyncio
import base64
import io
import subprocess
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pytest
from app.core.config import get_settings
from app.models import (
    CandidateSource,
    DiscoveryRun,
    DiscoverySignal,
    DocumentaryProposal,
    OpportunityScore,
    ResearchQuery,
    ScriptVersion,
    SourceRegistry,
    TopicCandidate,
    TopicCluster,
)
from app.storytelling import imported
from sqlalchemy import select

from tests.test_short_form_production import _seed_platform_profiles
from tests.test_storytelling import seed_ready_research_input

# ------------------------------------------------------------------ the radar


async def _seed_opportunity(
    app: Any, *, triggered_by: str, title: str, eligible: bool, own: bool | None = None
) -> str:
    own = triggered_by == "manual" if own is None else own
    run_id, cluster_id, candidate_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with app.state.database.session_factory() as session:
        session.add(
            DiscoveryRun(
                id=run_id,
                status="completed",
                triggered_by=triggered_by,
                request_data={"manual_topics": [{"title": title}]} if own else {},
                config_snapshot={},
                stage_status={},
                state_json={},
                error_summary={},
            )
        )
        session.add(
            TopicCluster(
                id=cluster_id,
                normalized_key=f"radar-topic-{candidate_id}",
                label=title,
                related_subjects=["history"],
            )
        )
        await session.flush()
        session.add(
            TopicCandidate(
                id=candidate_id,
                run_id=run_id,
                cluster_id=cluster_id,
                normalized_key=f"radar-candidate-{candidate_id}",
                working_title=title,
                related_subjects=["history"],
                trend_types=["evergreen"],
                trend_metrics={},
            )
        )
        await session.flush()
        session.add(
            OpportunityScore(
                candidate_id=candidate_id,
                scoring_version="1",
                dimensions={},
                total_score=71.0 if eligible else None,
                data_completeness=0.8 if eligible else 0.2,
                confidence="medium" if eligible else "low",
                ranking_eligible=eligible,
                missing_data=[],
            )
        )
        # What the run found: the user's own lead, or something the run turned up itself.
        source_id, query_id = uuid.uuid4(), uuid.uuid4()
        session.add(
            SourceRegistry(
                id=source_id,
                title=title,
                publisher="User-provided lead" if own else "Example News",
                source_type="manual_lead" if own else "reputable_news",
                platform="manual" if own else "web_search",
                provider="manual" if own else "tavily",
                is_manual=own,
            )
        )
        session.add(
            ResearchQuery(
                id=query_id,
                run_id=run_id,
                query=title if own else "unsolved mysteries latest developments",
                provider="manual" if own else "tavily",
                status="succeeded",
            )
        )
        await session.flush()
        session.add(
            DiscoverySignal(
                run_id=run_id,
                source_id=source_id,
                query_id=query_id,
                topic_text=title,
                normalized_key=f"radar-signal-{candidate_id}",
                signal_kind="manual_lead" if own else "web_search_result",
                signal_data={},
            )
        )
        session.add(CandidateSource(candidate_id=candidate_id, source_id=source_id))
        await session.commit()
    return str(candidate_id)


@pytest.mark.asyncio
async def test_queued_discoveries_are_listed_and_approved_in_the_radar(
    client: Any, admin_headers: dict[str, str], app: Any
) -> None:
    auto = await _seed_opportunity(
        app, triggered_by="schedule", title="The lighthouse keepers of Eilean Mor", eligible=True
    )
    queued = await _seed_opportunity(
        app, triggered_by="manual", title="The Dyatlov Pass incident", eligible=False
    )

    # A queued run also looks around; what it turned up by itself is not the user's topic.
    byproduct = await _seed_opportunity(
        app,
        triggered_by="manual",
        title="A headline the run happened to find",
        eligible=True,
        own=False,
    )

    everything = await client.get("/api/v1/intelligence/opportunities", headers=admin_headers)
    assert everything.status_code == 200, everything.text
    origins = {item["id"]: item["origin"] for item in everything.json()["items"]}
    assert origins == {auto: "auto", queued: "queued", byproduct: "auto"}

    radar = await client.get(
        "/api/v1/intelligence/opportunities?origin=discovered", headers=admin_headers
    )
    assert radar.status_code == 200, radar.text
    assert {item["id"] for item in radar.json()["items"]} == {auto, byproduct}
    assert radar.json()["count"] == 2

    mine = await client.get(
        "/api/v1/intelligence/opportunities?origin=queued", headers=admin_headers
    )
    assert mine.status_code == 200, mine.text
    assert [item["id"] for item in mine.json()["items"]] == [queued]
    assert mine.json()["items"][0]["decision"] == "undecided"

    # A queued result can be approved even when the ranking did not have enough data.
    approved = await client.post(
        f"/api/v1/intelligence/opportunities/{queued}/decision",
        headers={**admin_headers, "Idempotency-Key": "radar-approve-queued"},
        json={"decision": "approved"},
    )
    assert approved.status_code == 200, approved.text
    proposal_id = approved.json()["id"]
    assert approved.json()["status"] == "approved"

    after = await client.get(
        "/api/v1/intelligence/opportunities?origin=queued", headers=admin_headers
    )
    item = after.json()["items"][0]
    assert item["decision"] == "approved"
    assert item["proposal_id"] == proposal_id

    # The approved idea is what the Research Studio starts from.
    ready = await client.get(
        "/api/v1/intelligence/proposals?status=approved", headers=admin_headers
    )
    assert [row["id"] for row in ready.json()["items"]] == [proposal_id]

    rejected = await client.post(
        f"/api/v1/intelligence/opportunities/{auto}/decision",
        headers={**admin_headers, "Idempotency-Key": "radar-reject-auto"},
        json={"decision": "rejected"},
    )
    assert rejected.status_code == 200, rejected.text
    async with app.state.database.session_factory() as session:
        rows = (await session.scalars(select(DocumentaryProposal))).all()
    assert sorted(row.status for row in rows) == ["approved", "rejected"]

    missing = await client.post(
        f"/api/v1/intelligence/opportunities/{uuid.uuid4()}/decision",
        headers={**admin_headers, "Idempotency-Key": "radar-missing"},
        json={"decision": "approved"},
    )
    assert missing.status_code == 404


# ------------------------------------------------------------- uploaded scripts

SCRIPT = """# The record

The reviewed test record contains a bounded source assertion. Nobody expected it to matter,
and for years it sat in a drawer where nobody looked at it or asked what it meant.

The reviewed test record holds supporting detail number 2, and the same record holds
supporting detail number 3. Together they change how the first assertion reads.

# What it means

Here the author adds a thought of their own that no source in the research repeats, about
the weather on the morning the drawer was finally opened by a curious young clerk.

The reviewed test record holds supporting detail number 4. That is where the story ends,
with a question that the record itself never answers and perhaps never could answer at all.
"""


def test_an_uploaded_script_keeps_its_chapters_and_matches_research() -> None:
    chapters = imported.parse_script(SCRIPT)
    assert [chapter["title"] for chapter in chapters] == ["The record", "What it means"]
    assert [len(chapter["paragraphs"]) for chapter in chapters] == [2, 2]
    claims = [
        ("c1", "The reviewed test record contains a bounded source assertion."),
        ("c2", "The reviewed test record holds supporting detail number 2."),
        ("c9", "A volcano erupted on a distant island in the spring."),
    ]
    package = imported.build_package("A test", chapters, claims, words_per_minute=150)
    first, second = package["chapters"]
    assert first["blocks"][0]["claim_ids"][0] == "c1"
    used = {cid for ch in package["chapters"] for b in ch["blocks"] for cid in b["claim_ids"]}
    assert "c9" not in used
    assert second["blocks"][0]["claim_ids"] == []
    assert first["blocks"][0]["text"].startswith("The reviewed test record contains")
    assert package["blocks"] == 4

    # No headings: the text is still cut into at least two parts.
    plain = "\n\n".join(p for ch in chapters for p in ch["paragraphs"])
    assert len(imported.parse_script(plain)) >= 2
    with pytest.raises(imported.ScriptImportError):
        imported.parse_script("Too short.")


def test_a_docx_script_is_read_with_its_headings() -> None:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = (
        f'<w:document xmlns:w="{ns}"><w:body>'
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Opening</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>First </w:t></w:r><w:r><w:t>paragraph.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", body)
    assert imported.text_from_upload("My Script.docx", buffer.getvalue()) == (
        "# Opening\n\nFirst paragraph."
    )
    with pytest.raises(imported.ScriptImportError):
        imported.text_from_upload("script.pdf", b"%PDF")
    with pytest.raises(imported.ScriptImportError):
        imported.text_from_upload("script.docx", b"not a zip")


@pytest.mark.asyncio
async def test_an_uploaded_script_is_reviewed_and_approved_like_a_written_one(
    client: Any, admin_headers: dict[str, str], app: Any
) -> None:
    from app.intelligence.worker import IntelligenceWorker

    proposal_id, dossier_id, _claim = await seed_ready_research_input(app)
    taken = await client.post(
        "/api/v1/scripts/projects/import",
        headers={**admin_headers, "Idempotency-Key": "script-import-1"},
        json={
            "proposal_id": str(proposal_id),
            "research_dossier_id": str(dossier_id),
            "filename": "script.md",
            "file_base64": base64.b64encode(SCRIPT.encode()).decode(),
        },
    )
    assert taken.status_code == 202, taken.text
    project_id = taken.json()["project"]["id"]
    assert taken.json()["project"]["status"] == "queued"
    assert "3 of 4 paragraphs match the research" in taken.json()["message"]

    worker = IntelligenceWorker(app.state.intelligence_service, worker_id="script-import-worker")
    assert await worker.run_once() is True

    detail = (
        await client.get(f"/api/v1/scripts/projects/{project_id}", headers=admin_headers)
    ).json()
    assert detail["project"]["status"] == "requires_correction", detail["project"]
    version = detail["active_version"]
    assert [item["title"] for item in version["chapters"]] == ["The record", "What it means"]
    spoken = [block["text"] for item in version["chapters"] for block in item["narration_blocks"]]
    # The author's words are kept; the review reports, it does not rewrite.
    assert spoken[2].startswith("Here the author adds a thought of their own")
    assert len(spoken) == 4

    integrity = (
        await client.get(f"/api/v1/scripts/projects/{project_id}/integrity", headers=admin_headers)
    ).json()
    report = integrity["report"]
    unmatched = [
        issue for issue in report["issues"] if issue["issue_id"].startswith("unmatched-block-")
    ]
    assert len(unmatched) == 1 and unmatched[0]["severity"] == "minor"

    approved = await client.post(
        f"/api/v1/scripts/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "script-import-approve"},
        json={
            "note": "My own script.",
            "override": True,
            "override_reason": "My own script, approved as written.",
        },
    )
    assert approved.status_code == 202, approved.text
    assert approved.json()["project"]["status"] == "approved"
    async with app.state.database.session_factory() as session:
        row = await session.get(ScriptVersion, uuid.UUID(version["id"]))
        assert row is not None and row.status == "approved"

    short = await client.post(
        "/api/v1/scripts/projects/import",
        headers={**admin_headers, "Idempotency-Key": "script-import-short"},
        json={
            "proposal_id": str(proposal_id),
            "research_dossier_id": str(dossier_id),
            "script_text": "Only one line.",
        },
    )
    assert short.status_code == 409, short.text
    assert "too short" in short.json()["error"]["message"]


# ---------------------------------------------------------- clipping an upload


def _spoken_words(seconds: float) -> list[dict[str, Any]]:
    lines = [
        "Nobody believed the lighthouse was empty.",
        "But the lamp had been cold for three nights.",
        "The log book stopped in the middle of a sentence.",
        "Why would three keepers leave a meal on the table?",
        "The answer was hidden in the storm records.",
        "A wave taller than the tower had struck the rock.",
        "It tore the iron railings out of the stone.",
        "And it changed how every lighthouse was built.",
    ]
    words: list[dict[str, Any]] = []
    step = seconds / (len(lines) * 3)
    clock = 0.2
    for round_number in range(3):
        for line in lines:
            parts = line.split()
            each = (step - 0.2) / len(parts)
            for part in parts:
                words.append({"word": part, "start": clock, "end": clock + each * 0.9})
                clock += each
            clock += 0.2
        del round_number
    return words


@pytest.mark.asyncio
async def test_an_uploaded_video_is_clipped_from_one_call(
    client: Any,
    admin_headers: dict[str, str],
    app: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.shorts import sources

    settings = get_settings()
    film = tmp_path / "talk.mp4"
    made = subprocess.run(  # noqa: S603, ASYNC221 - fixed arguments
        [
            settings.video_ffmpeg_executable,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=72",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:duration=72",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(film),
        ],
        capture_output=True,
        check=False,
    )
    assert made.returncode == 0, made.stderr.decode()[-400:]
    monkeypatch.setattr(
        sources, "transcribe", lambda path, ffmpeg: sources.sentences_from_words(_spoken_words(70))
    )
    await _seed_platform_profiles(app)

    refused = await client.post(
        "/api/v1/shorts/sources/upload",
        headers={**admin_headers, "X-Shorts-Filename": "notes.txt"},
        content=b"hello",
    )
    assert refused.status_code == 400, refused.text

    uploaded = await client.post(
        "/api/v1/shorts/sources/upload",
        headers={
            **admin_headers,
            "X-Shorts-Filename": "talk.mp4",
            "X-Shorts-Title": "The%20empty%20lighthouse",
            "Idempotency-Key": "clip-upload-1",
        },
        content=film.read_bytes(),  # noqa: ASYNC240
    )
    assert uploaded.status_code == 201, uploaded.text
    source = uploaded.json()["data"]
    assert source["title"] == "The empty lighthouse"
    assert source["origin"] == "upload"
    video_id = source["video_project_id"]

    for _ in range(120):
        listed = (await client.get("/api/v1/shorts/sources", headers=admin_headers)).json()["data"]
        row = next(item for item in listed if item["video_project_id"] == video_id)
        if row["status"] != "preparing":
            break
        await asyncio.sleep(0.25)
    assert row["status"] == "ready", row
    assert round(row["duration_seconds"]) == 72

    started = await client.post(
        "/api/v1/shorts/clip",
        headers={**admin_headers, "Idempotency-Key": "clip-order-1"},
        json={
            "video_project_id": video_id,
            "clip_count": 2,
            "caption_style": "bold_pop",
            "min_seconds": 5,
            "max_seconds": 30,
            "platform": "youtube_shorts",
        },
    )
    assert started.status_code == 202, started.text
    order = started.json()["data"]
    for _ in range(900):
        run = (
            await client.get(f"/api/v1/shorts/runs/{order['run_id']}", headers=admin_headers)
        ).json()["data"]
        if run["status"] in {"completed", "failed", "cancelled"}:
            break
        await asyncio.sleep(0.5)
    assert run["status"] == "completed", run
    assert run["progress"] == {"done": 8, "total": 8, "stage": "Done"}

    results = (
        await client.get(
            f"/api/v1/shorts/projects/{order['project_id']}/results", headers=admin_headers
        )
    ).json()["data"]
    assert results["config"]["clip_count"] == 2
    assert results["config"]["caption_style"] == "bold_pop"
    clips = results["clips"]
    assert len(clips) == 2, clips
    assert len({clip["label"] for clip in clips}) == 2
    for clip in clips:
        assert clip["hook"]
        played = await client.get(clip["video_url"], headers=admin_headers)
        assert played.status_code in (200, 206), played.text[:200]
        assert len(played.content) > 20_000

    listed = (await client.get("/api/v1/shorts/sources", headers=admin_headers)).json()["data"]
    row = next(item for item in listed if item["video_project_id"] == video_id)
    assert row["short_project_id"] == order["project_id"]

    # The clips were edited from the film's lines, not cut as one block, and framed upright.
    from app.models.shorts import ShortClip, ShortRenderJob

    async with app.state.database.session_factory() as session:
        jobs = list(
            (
                await session.execute(
                    select(ShortRenderJob).where(
                        ShortRenderJob.short_project_id == uuid.UUID(order["project_id"])
                    )
                )
            ).scalars()
        )
    edits = [job.result.get("edit") for job in jobs if (job.result or {}).get("edit")]
    assert edits, [job.result for job in jobs]
    for edit in edits:
        assert {piece["framing"] for piece in edit} <= {"fill", "tight", "split", "framed"}
        assert all(piece["source_end"] > piece["source_start"] for piece in edit)
        output = Path(
            next(job.result["video_path"] for job in jobs if job.result.get("edit") == edit)
        )
        probe = subprocess.run(  # noqa: S603, ASYNC221 - fixed arguments
            [
                settings.video_ffprobe_executable,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                str(output),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert probe.stdout.strip() == "1080,1920"
        assert (output.parent / "captions.ass").is_file()

    # A finished clip can be deleted to free space; its files go with it.
    first = clips[0]
    folder = output.parent.parent
    gone = await client.delete(f"/api/v1/shorts/clips/{first['clip_id']}", headers=admin_headers)
    assert gone.status_code == 200, gone.text
    assert gone.json()["data"]["deleted"] == first["clip_id"]
    after = (
        await client.get(
            f"/api/v1/shorts/projects/{order['project_id']}/results", headers=admin_headers
        )
    ).json()["data"]["clips"]
    assert first["clip_id"] not in {clip["clip_id"] for clip in after}
    assert len(after) == 1
    async with app.state.database.session_factory() as session:
        assert await session.get(ShortClip, uuid.UUID(first["clip_id"])) is None
    del folder
    missing = await client.delete(f"/api/v1/shorts/clips/{uuid.uuid4()}", headers=admin_headers)
    assert missing.status_code == 404
    bad = await client.delete("/api/v1/shorts/clips/not-an-id", headers=admin_headers)
    assert bad.status_code == 404

    nothing = await client.post(
        "/api/v1/shorts/clip",
        headers={**admin_headers, "Idempotency-Key": "clip-order-missing"},
        json={"video_project_id": str(uuid.uuid4())},
    )
    assert nothing.status_code in (404, 409), nothing.text

    # The uploaded video itself can be deleted, with its file and every clip cut from it.
    from app.models.video import VideoProject

    stored = Path(settings.video_storage_root) / video_id
    assert stored.is_dir()
    removed = await client.delete(f"/api/v1/shorts/sources/{video_id}", headers=admin_headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["data"]["short_projects"] == 1
    listed = (await client.get("/api/v1/shorts/sources", headers=admin_headers)).json()["data"]
    assert video_id not in {item["video_project_id"] for item in listed}
    assert not stored.exists()
    async with app.state.database.session_factory() as session:
        assert await session.get(VideoProject, uuid.UUID(video_id)) is None
        assert await session.get(ShortClip, uuid.UUID(clips[1]["clip_id"])) is None
    again = await client.delete(f"/api/v1/shorts/sources/{video_id}", headers=admin_headers)
    assert again.status_code == 404


# ------------------------------------------------------------- pasted script


def test_a_pasted_script_without_blank_lines_is_split_into_blocks() -> None:
    sentences = [
        "You know how much money I spent on security in Sauti Sol?",
        "This last year it was nine million.",
        "That's Bien from Sauti Sol, and he spent nine million shillings on one festival.",
        "One VIP ticket to Sol Fest 2026 costs 25,026 shillings.",
        "Mr. Polycarp says it was never a breakup, it's a hiatus.",
        "The four of them still run six to seven companies together.",
        "Running Sol Fest costs between 50 and 70 million shillings every edition.",
        "So where does that money come from? And how much of it comes back?",
    ]
    text = " ".join(sentences * 4)
    split = imported.split_long(text)
    assert len(split) >= 3
    assert all(len(part.split()) <= 140 for part in split)
    assert " ".join(split).split() == text.split()
    # A title such as "Mr." does not end a block.
    assert not any(part.rstrip().endswith("Mr.") for part in split)

    chapters = imported.parse_script(text)
    blocks = [block for chapter in chapters for block in chapter["paragraphs"]]
    assert len(blocks) >= 3
    assert " ".join(blocks).split() == text.split()

    # A short single paragraph that is long enough still gives two blocks.
    one = imported.parse_script(" ".join(sentences * 2))
    assert sum(len(chapter["paragraphs"]) for chapter in one) == 2

    with pytest.raises(imported.ScriptImportError, match="has 9 words and needs at least 120"):
        imported.parse_script("Only nine words here, which is far too short.")
