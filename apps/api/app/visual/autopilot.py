"""Visual autopilot: configure every scene of an approved script in one step.

The autopilot never approves anything on the reviewer's behalf except the style bible
when none exists yet (recorded as an autopilot decision the reviewer can revise). For
each scene it queues an animated title card rendered locally from the scene title and
its narration, and optionally pulls one openly licensed still from Wikimedia Commons.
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
    VisualStyleVersion,
)
from app.schemas.visual import AssetReviewIn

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
        for scene, chapter in rows:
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
) -> uuid.UUID | None:
    candidates = await service.wikimedia.search(query, limit=6)
    usable = [
        c
        for c in candidates
        if c.rights_status in ARCHIVAL_RIGHTS
        and c.file_url
        and (c.media_type or "image/").startswith("image/")
        and "svg" not in (c.media_type or "")
    ]
    usable.sort(key=lambda c: service._candidate_score(c, query), reverse=True)
    for candidate in usable[:3]:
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
                        "note": "License read from the Wikimedia Commons file page.",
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
            return asset.id
    return None


async def auto_produce(
    service: VisualProductionService,
    project_id: uuid.UUID,
    *,
    include_archival: bool = True,
) -> dict[str, Any]:
    style_auto_approved = await _ensure_style(service, project_id)
    scenes = await _scene_rows(service, project_id)
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        project_title = project.title
    subject = _keywords(project_title, limit=4)
    queued: list[str] = []
    stills: list[str] = []
    notes: list[str] = []
    for scene in scenes:
        if not scene["has_card"]:
            subtitle = _first_sentence(scene["narration"]) or scene["chapter_title"]
            # The editor shows the card for its first 4 s and loops it; a short card also
            # keeps 1280x720 GIF previews inside the renderer's pixel-memory budget.
            duration = CARD_SECONDS
            job = await service.enqueue_2d_animation(
                project_id=project_id,
                scene_id=scene["id"],
                payload={
                    "title": (scene["title"] or scene["chapter_title"] or project_title)[:160],
                    "subtitle": subtitle[:240],
                    "kicker": (scene["chapter_title"] or project_title or "")[:120],
                    "width": 1280,
                    "height": 720,
                    "frame_rate": 12,
                    "duration_seconds": duration,
                },
                template="title_card",
                idempotency_key=None,
            )
            queued.append(str(job.id))
        if include_archival and not scene["has_still"]:
            scene_terms = _keywords(scene["title"], scene["visual_intention"], limit=3)
            for query in [q for q in (f"{subject} {scene_terms}".strip(), subject) if q]:
                try:
                    asset_id = await _download_still(service, project_id, scene, query)
                except Exception as exc:  # archival search is a bonus, never a blocker
                    notes.append(f"{scene['title']}: archive search failed ({type(exc).__name__})")
                    break
                if asset_id:
                    stills.append(str(asset_id))
                    break
            else:
                notes.append(
                    f"{scene['title']}: no openly licensed archive photo found; "
                    "the animated card covers this scene. Add a still by hand if you want one."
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
                    f"Autopilot queued {len(queued)} animated card(s) and pulled "
                    f"{len(stills)} openly licensed still(s) for {len(scenes)} scene(s)."
                ),
            )
        )
        await session.commit()
    return {
        "project_id": str(project_id),
        "scene_count": len(scenes),
        "render_jobs_queued": len(queued),
        "archival_stills_added": len(stills),
        "style_auto_approved": style_auto_approved,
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
