"""Visual autopilot: configure every scene of an approved script in one step.

The autopilot never approves anything on the reviewer's behalf except the style bible
when none exists yet (recorded as an autopilot decision the reviewer can revise). For
each scene it finds a free picture (Wikimedia Commons, Smithsonian Open Access, NASA,
Openverse public domain), asks Gemini for one when none fits, and queues a scene film in
the house style: typed quotes, numbers, timelines and framed black-and-white pictures.
Everything lands as a draft for the reviewer to approve in bulk or one by one.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import select

from app.models import (
    NarrationBlock,
    ScriptChapter,
    ScriptScene,
    VisualApprovalEvent,
    VisualAsset,
    VisualAssetSource,
    VisualProject,
    VisualStyleVersion,
)
from app.reference.service import ReferenceService
from app.schemas.visual import AssetReviewIn
from app.visual.direction import CreativeBrief, build_brief
from app.visual.look import Look
from app.visual.origins import MAX_SCENE_SECONDS, music_mood, plan_beats
from app.visual.providers import ImageProviderError

if TYPE_CHECKING:
    from app.visual.service import VisualProductionService

ARCHIVAL_RIGHTS = {"public_domain", "cc0", "cc_by", "cc_by_sa"}
_ACTIVE_STATUSES = {"queued", "rendering", "running", "draft", "approved"}
CARD_SECONDS = 4
_MAX_ARCHIVAL_BYTES = 12_000_000
_STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "how", "what",
    "why", "who", "is", "are", "was", "were", "it", "its", "this", "that", "into", "from",
    "really", "nobody", "tells", "you", "about", "your", "their", "chapter", "scene",
}  # fmt: skip


def _keywords(*texts: str, limit: int = 5) -> str:
    words: list[str] = []
    for text in texts:
        for word in re.findall(r"[A-Za-z][A-Za-z'\-]{2,}", text or ""):
            lowered = word.casefold().strip("'-")
            if lowered in _STOPWORDS or lowered in (w.casefold() for w in words):
                continue
            words.append(word.strip("'-"))
            if len(words) >= limit:
                return " ".join(words)
    return " ".join(words)


def _first_sentence(text: str, max_chars: int = 140) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""
    match = re.match(r"(.+?[.!?])(\s|$)", text)
    sentence = match.group(1) if match else text
    return sentence if len(sentence) <= max_chars else sentence[: max_chars - 1].rstrip() + "…"


async def _ensure_style(service: VisualProductionService, project_id: uuid.UUID) -> bool:
    """Return True when the autopilot had to generate and approve a style bible."""
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        style = (
            await session.get(VisualStyleVersion, project.active_style_version_id)
            if project.active_style_version_id
            else None
        )
        if style is not None and style.status == "approved":
            return False
        has_style = style is not None
    if not has_style:
        await service.generate_style(project_id)
    await service.approve_style(
        project_id,
        "Approved by visual autopilot so scenes can render; revise the style any time.",
    )
    return True


async def _scene_sources(session: Any, claim_ids: list[Any]) -> list[dict[str, Any]]:
    """The real records behind a scene, for on-screen source cards and marked documents."""
    from app.models import ResearchCitation, ResearchClaimEvidence, ResearchSource

    ids: list[uuid.UUID] = []
    for value in claim_ids or []:
        try:
            ids.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    if not ids:
        return []
    rows = (
        await session.execute(
            select(ResearchSource, ResearchCitation)
            .join(ResearchClaimEvidence, ResearchClaimEvidence.source_id == ResearchSource.id)
            .join(ResearchCitation, ResearchCitation.id == ResearchClaimEvidence.citation_id)
            .where(ResearchClaimEvidence.claim_id.in_(ids))
            .limit(6)
        )
    ).all()
    output: list[dict[str, Any]] = []
    for source, citation in rows:
        if any(item["title"] == source.title for item in output):
            continue
        output.append(
            {
                "title": source.title,
                "publisher": "" if source.publisher == "Unknown" else source.publisher,
                "date": source.published_at.strftime("%B %-d, %Y") if source.published_at else "",
                "quote": citation.quote if citation.quote_verified else "",
            }
        )
    return output


async def _scene_rows(
    service: VisualProductionService, project_id: uuid.UUID
) -> list[dict[str, Any]]:
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        rows = list(
            (
                await session.execute(
                    select(ScriptScene, ScriptChapter)
                    .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                    .where(ScriptScene.version_id == project.script_version_id)
                    .order_by(ScriptChapter.order_index, ScriptScene.order_index)
                )
            ).all()
        )
        output: list[dict[str, Any]] = []
        chapters_seen: list[uuid.UUID] = []
        for scene, chapter in rows:
            opens_chapter = chapter.id not in chapters_seen
            if opens_chapter:
                chapters_seen.append(chapter.id)
            block_ids: list[uuid.UUID] = []
            for value in scene.narration_block_ids or []:
                try:
                    block_ids.append(uuid.UUID(str(value)))
                except ValueError:
                    continue
            narration = ""
            if block_ids:
                blocks = list(
                    (
                        await session.scalars(
                            select(NarrationBlock)
                            .where(NarrationBlock.id.in_(block_ids))
                            .order_by(NarrationBlock.order_index)
                        )
                    ).all()
                )
                narration = " ".join(block.text for block in blocks)
            if not narration:
                blocks = list(
                    (
                        await session.scalars(
                            select(NarrationBlock)
                            .where(NarrationBlock.chapter_id == chapter.id)
                            .order_by(NarrationBlock.order_index)
                        )
                    ).all()
                )
                narration = " ".join(block.text for block in blocks[:2])
            assets = list(
                (
                    await session.scalars(
                        select(VisualAsset).where(
                            VisualAsset.visual_project_id == project.id,
                            VisualAsset.script_scene_id == scene.id,
                        )
                    )
                ).all()
            )
            output.append(
                {
                    "id": scene.id,
                    "scene_key": scene.scene_key,
                    "title": scene.title,
                    "chapter_title": chapter.title,
                    "visual_intention": scene.visual_intention,
                    "duration": int(scene.estimated_duration_seconds or 0),
                    "narration": narration,
                    "sources": await _scene_sources(session, list(scene.claim_ids or [])),
                    "chapter_number": len(chapters_seen),
                    "opens_chapter": opens_chapter,
                    "has_film": any(
                        ((a.asset_metadata or {}).get("render_spec") or {}).get("template")
                        == "origins"
                        and a.status in _ACTIVE_STATUSES
                        for a in assets
                    ),
                    "stills": [
                        {"id": str(a.id), "key": a.storage_key, "title": a.title}
                        for a in assets
                        if a.asset_type == "image"
                        and a.storage_key
                        and (a.content_type or "").startswith("image/")
                        and a.content_type != "image/gif"
                        and a.status in _ACTIVE_STATUSES
                    ],
                    "has_card": any(
                        a.production_method == "2d_motion_graphics" and a.status in _ACTIVE_STATUSES
                        for a in assets
                    ),
                    "has_still": any(
                        a.production_method == "licensed_archival"
                        and a.storage_key
                        and a.status in _ACTIVE_STATUSES
                        for a in assets
                    ),
                }
            )
        return output


async def _download_still(
    service: VisualProductionService,
    project_id: uuid.UUID,
    scene: dict[str, Any],
    query: str,
    unavailable_sources: set[str] | None = None,
    exclude: set[str] | None = None,
) -> dict[str, Any] | None:
    usable, unavailable = await service.free_archive.search(query, limit=6)
    if unavailable_sources is not None:
        unavailable_sources.update(unavailable)
    # A picture has to share a word with the search, or it is decoration, not evidence.
    words = {w.casefold() for w in query.split() if len(w) > 3}
    usable = [
        c for c in usable if not words or words & set(re.findall(r"[a-z]+", c.title.casefold()))
    ]
    usable.sort(key=lambda c: service._candidate_score(c, query), reverse=True)
    if exclude is not None:
        usable = [c for c in usable if str(c.file_url) not in exclude]
    for candidate in usable[:3]:
        if exclude is not None:
            exclude.add(str(candidate.file_url))
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(20),
                follow_redirects=True,
                headers={"User-Agent": "NeuroDocumentaryAI/0.1 (visual autopilot)"},
            ) as client:
                response = await client.get(str(candidate.file_url))
                response.raise_for_status()
        except httpx.HTTPError:
            continue
        data = response.content
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        if not data or len(data) > _MAX_ARCHIVAL_BYTES or not content_type.startswith("image/"):
            continue
        extension = {"image/png": "png", "image/webp": "webp"}.get(content_type, "jpg")
        async with service.database.session_factory() as session:
            project = await service._project(session, project_id)
            asset_id = uuid.uuid4()
            storage_key = f"visual/{project.id}/{asset_id}/v1.{extension}"
            await service.storage.put(storage_key, data, content_type)
            digest = hashlib.sha256(data).hexdigest()
            asset = VisualAsset(
                id=asset_id,
                visual_project_id=project.id,
                script_scene_id=scene["id"],
                style_version_id=project.active_style_version_id,
                asset_key=f"{scene['scene_key']}:auto-still:{digest[:12]}"[:180],
                title=candidate.title[:500],
                asset_type="image",
                production_method="licensed_archival",
                source_type=candidate.provider,
                status="draft",
                rights_status=candidate.rights_status,
                qa_status="requires_human_review",
                approval_status="pending",
                width=candidate.width,
                height=candidate.height,
                source_url=candidate.source_url,
                storage_key=storage_key,
                content_type=content_type,
                file_sha256=digest,
                file_size_bytes=len(data),
                claim_ids=[],
                asset_metadata={
                    "autopilot": True,
                    "query": query,
                    "rights_review": {
                        "status": candidate.rights_status,
                        "license_name": candidate.license_name,
                        "license_url": candidate.license_url,
                        "attribution_text": candidate.attribution_text,
                        "note": f"Licence read from the {candidate.provider} record.",
                    },
                    "suggested_motion": "zoom_in",
                },
            )
            session.add(asset)
            await session.flush()
            session.add(
                VisualAssetSource(
                    asset_id=asset.id,
                    provider=candidate.provider,
                    external_id=candidate.external_id[:500] or None,
                    title=candidate.title[:1000],
                    creator=candidate.creator,
                    source_url=candidate.source_url,
                    file_url=candidate.file_url,
                    license_name=candidate.license_name,
                    license_url=candidate.license_url,
                    attribution_text=candidate.attribution_text[:2000],
                    rights_status=candidate.rights_status,
                    source_metadata={"autopilot": True, "query": query},
                )
            )
            await session.commit()
            label = re.sub(r"^File:|\.\w{3,4}$|\(\d+\)", "", candidate.title).strip(" ,-")
            return {"id": str(asset.id), "key": storage_key, "title": label[:44]}
    return None


def _image_prompt(
    project_title: str, scene: dict[str, Any], brief: CreativeBrief | None = None
) -> str:
    """A prompt for the house look: one plain object or place, never a real person's face.

    With a creative brief the picture follows this video's direction instead: 2D or 3D
    people, environments or objects in the brief's style, so each video's illustrations
    look like that video and not like every other one.
    """
    subject = _keywords(scene["title"], scene["visual_intention"], limit=6) or project_title
    if brief is not None:
        return brief.ai_prompt(
            f"Documentary illustration about {project_title}: {subject}. "
            "Anonymous figures only, no recognisable real people, no letters, no logos, "
            "no watermarks"
        )
    return (
        f"A single photorealistic 3D render for a documentary about {project_title}: "
        f"{subject}. One clear object or place on a dark matte table or in a dark room, "
        "black background, soft single light from the side, shallow depth of field, "
        "monochrome with a faint warm highlight. No text, no letters, no logos, no "
        "watermarks, no recognisable real people."
    )


async def _generate_still(
    service: VisualProductionService,
    project_id: uuid.UUID,
    scene: dict[str, Any],
    project_title: str,
    brief: CreativeBrief | None = None,
) -> dict[str, Any]:
    """Make a picture for the scene: Gemini, then the free generators."""
    prompt = _image_prompt(project_title, scene, brief)
    generated = await service.image_provider.generate(
        prompt=prompt, size="1280x720", quality="low", output_format="png"
    )
    width, height = service._validate_image_bytes(generated.content)
    extension = generated.content_type.split("/", 1)[-1]
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        asset_id = uuid.uuid4()
        storage_key = f"visual/{project.id}/{asset_id}/v1.{extension}"
        await service.storage.put(storage_key, generated.content, generated.content_type)
        digest = hashlib.sha256(generated.content).hexdigest()
        session.add(
            VisualAsset(
                id=asset_id,
                visual_project_id=project.id,
                script_scene_id=scene["id"],
                style_version_id=project.active_style_version_id,
                asset_key=f"{scene['scene_key']}:auto-render:{digest[:12]}"[:180],
                title=f"{scene['title']} — generated render"[:500],
                asset_type="image",
                production_method="ai_image_generation",
                source_type="ai_generated",
                status="draft",
                rights_status="provider_terms_reviewed",
                qa_status="requires_human_review",
                approval_status="pending",
                provider=generated.provider,
                model=generated.model,
                width=width,
                height=height,
                storage_key=storage_key,
                content_type=generated.content_type,
                file_sha256=digest,
                file_size_bytes=len(generated.content),
                claim_ids=[],
                asset_metadata={
                    "autopilot": True,
                    "prompt": prompt,
                    "ai_generated": True,
                    "rights_review": {
                        "status": "provider_terms_reviewed"
                        if generated.provider.startswith("gemini")
                        else "provider_terms_review_required",
                        "note": (
                            "Made with Gemini on the paid plan; output may be used "
                            "commercially under Google's terms."
                            if generated.provider.startswith("gemini")
                            else f"Made with the free generator {generated.provider}; check "
                            "its terms before monetising."
                        )
                        + " Shown as an illustration, never as a real photograph.",
                    },
                },
            )
        )
        await session.commit()
    return {"id": str(asset_id), "key": storage_key, "title": "Illustration"}


async def _creative_brief(
    service: VisualProductionService, project_id: uuid.UUID, scenes: list[dict[str, Any]]
) -> CreativeBrief:
    """This video's direction, kept on the project so a re-run keeps its look.

    A new brief reads the briefs of the last few projects and steers away from their
    accent, motif and lead graphic.
    """
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        config = dict(project.config or {})
        existing = CreativeBrief.from_dict(config.get("creative_brief"))
        if existing is not None:
            return existing
        rows = await session.execute(
            select(VisualProject.config)
            .where(VisualProject.id != project.id)
            .order_by(VisualProject.created_at.desc())
            .limit(3)
        )
        previous = [
            dict(c.get("creative_brief") or {})
            for c in rows.scalars()
            if isinstance(c, dict) and c.get("creative_brief")
        ][::-1]
        text = " ".join(str(s.get("narration") or "") for s in scenes)
        brief = build_brief(str(project.id), project.title or "", text, previous)
        config["creative_brief"] = brief.to_dict()
        project.config = config
        await session.commit()
    return brief


async def auto_produce(
    service: VisualProductionService,
    project_id: uuid.UUID,
    *,
    include_archival: bool = True,
) -> dict[str, Any]:
    style_auto_approved = await _ensure_style(service, project_id)
    scenes = await _scene_rows(service, project_id)
    # The approved production profile for this project (or the default one) directs
    # pacing, grade, transitions and motion graphics; with none, the house look.
    profile = await ReferenceService(service.database, service.settings).resolve(project_id)
    look = Look.from_profile(profile) if profile else None
    wpm = float(((profile or {}).get("audio") or {}).get("narration_wpm") or 150)
    brief = await _creative_brief(service, project_id, scenes)
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        project_title = project.title
    subject = _keywords(project_title, limit=4)
    queued: list[str] = []
    stills: list[str] = []
    generated: list[str] = []
    notes: list[str] = []
    down: set[str] = set()
    gemini_refusal: str | None = None
    bare = 0
    for scene in scenes:
        pictures = list(scene["stills"])
        seen_files: set[str] = set()
        if include_archival and len(pictures) < brief.pictures_per_scene:
            scene_terms = _keywords(scene["title"], scene["visual_intention"], limit=3)
            intention = _keywords(scene["visual_intention"], limit=4)
            short = " ".join(intention.split()[:2])
            wanted = (intention, short, f"{subject} {scene_terms}".strip(), subject)
            for query in [q for q in dict.fromkeys(wanted) if q]:
                if len(pictures) >= brief.pictures_per_scene:
                    break
                try:
                    found = await _download_still(
                        service, project_id, scene, query, down, exclude=seen_files
                    )
                except Exception as exc:  # archive search is a bonus, never a blocker
                    notes.append(f"{scene['title']}: archive search failed ({type(exc).__name__})")
                    break
                if found:
                    pictures.append(found)
                    stills.append(found["id"])
        # Every scene also gets an illustration in this video's own style (2D/3D people,
        # places or objects), so a scene is never only one archive photo and text.
        if (
            brief.ai_per_scene
            and len(pictures) < brief.pictures_per_scene + brief.ai_per_scene
            and service.image_provider.configured
            and gemini_refusal is None
        ):
            try:
                made = await _generate_still(service, project_id, scene, project_title, brief)
                pictures.append(made)
                generated.append(made["id"])
            except ImageProviderError as exc:
                gemini_refusal = str(exc)
            except Exception as exc:  # noqa: BLE001 - a failed picture never blocks the scene
                gemini_refusal = f"Gemini image generation failed ({type(exc).__name__})."
        if not pictures:
            bare += 1
        if not scene["has_film"]:
            # Length follows the words actually spoken, so the film fits its narration
            # without being stretched or left holding on its last frame.
            spoken = len(scene["narration"].split()) * 60 / max(wpm, 90)
            seconds = float(min(max(spoken or scene["duration"] or 12, 6), MAX_SCENE_SECONDS))
            beats = plan_beats(
                narration=scene["narration"],
                title=scene["title"] or scene["chapter_title"] or project_title,
                chapter_title=scene["chapter_title"] or "",
                chapter_number=scene["chapter_number"],
                opens_chapter=scene["opens_chapter"],
                images=[p["key"] for p in pictures],
                image_labels=[p["title"] for p in pictures],
                seconds=seconds,
                sources=scene.get("sources") or [],
                look=look,
                brief=brief.to_dict(),
            )
            job = await service.enqueue_origins_scene(
                project_id=project_id,
                scene_id=scene["id"],
                beats=beats,
                tag=(scene["chapter_title"] or project_title or "")[:40],
                source_asset_ids=[p["id"] for p in pictures],
                music_mood=music_mood(scene["narration"], opens_chapter=scene["opens_chapter"]),
                look=look.to_dict() if look else None,
                brief=brief.to_dict(),
            )
            queued.append(str(job.id))
    if down:
        notes.append("Did not answer this time: " + ", ".join(sorted(down)) + ".")
    if gemini_refusal:
        notes.append(gemini_refusal)
    if bare:
        notes.append(
            f"{bare} scene(s) have no free picture, so they use text, numbers and timelines only."
        )
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        project.status = "in_production"
        session.add(
            VisualApprovalEvent(
                visual_project_id=project.id,
                checkpoint="autopilot",
                action="generated",
                note=(
                    f"Autopilot queued {len(queued)} scene film(s), pulled {len(stills)} free "
                    f"archive picture(s) and made {len(generated)} with an image generator for "
                    f"{len(scenes)} scene(s)."
                ),
            )
        )
        await session.commit()
    return {
        "project_id": str(project_id),
        "scene_count": len(scenes),
        "render_jobs_queued": len(queued),
        "archival_stills_added": len(stills),
        "generated_images": len(generated),
        "style_auto_approved": style_auto_approved,
        "creative_brief": brief.to_dict(),
        "notes": notes[:10],
    }


async def approve_generated(
    service: VisualProductionService, project_id: uuid.UUID, note: str = ""
) -> dict[str, Any]:
    """Approve every rendered, rights-eligible draft in one reviewer action."""
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        drafts = list(
            (
                await session.scalars(
                    select(VisualAsset).where(
                        VisualAsset.visual_project_id == project.id,
                        VisualAsset.status == "draft",
                        VisualAsset.storage_key.is_not(None),
                    )
                )
            ).all()
        )
    approved: list[str] = []
    skipped: list[dict[str, str]] = []
    for asset in drafts:
        if asset.rights_status not in service.RIGHTS_ELIGIBLE:
            skipped.append({"id": str(asset.id), "reason": "rights not cleared"})
            continue
        if asset.qa_status in {"needs_correction", "not_run"}:
            skipped.append({"id": str(asset.id), "reason": f"technical QA {asset.qa_status}"})
            continue
        await service.review_asset(
            asset.id,
            AssetReviewIn(
                action="approve",
                note=(note.strip() or "Approved in bulk after reviewing the generated visuals."),
            ),
        )
        approved.append(str(asset.id))
    return {"approved": len(approved), "skipped": skipped}
