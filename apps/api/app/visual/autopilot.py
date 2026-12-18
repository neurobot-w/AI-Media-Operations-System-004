"""Visual autopilot: configure every scene of an approved script in one step.

The autopilot never approves anything on the reviewer's behalf except the style bible
when none exists yet (recorded as an autopilot decision the reviewer can revise). For
each scene it finds a free picture (Wikimedia Commons, Smithsonian Open Access, NASA,
Openverse public domain), asks Gemini for one when none fits, and queues a scene film in
the house style: typed quotes, numbers, timelines and framed black-and-white pictures.
Everything lands as a draft for the reviewer to approve in bulk or one by one.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import select

from app.core.spoken_text import spoken_text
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
from app.visual import footage, relevance
from app.visual.direction import CreativeBrief, build_brief
from app.visual.look import Look
from app.visual.origins import MAX_SCENE_SECONDS, _sentences, music_mood, plan_beats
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


def _model_cache(service: VisualProductionService) -> str:
    """Model weights live on the container's disk, not the small asset volume."""
    return relevance.cache_root()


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
                narration = spoken_text(" ".join(block.text for block in blocks))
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
                narration = spoken_text(" ".join(block.text for block in blocks[:2]))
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
                        {
                            "id": str(a.id),
                            "key": a.storage_key,
                            "title": a.title,
                            "sha": a.file_sha256 or a.storage_key,
                        }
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


_LABEL_NOISE = re.compile(
    r"\d{3,}|[_/\\#@]|\.(?:jpe?g|png|webp|tiff?|gif|svg)\b|https?:|\b(?:img|dsc|pixabay|"
    r"unsplash|pexels|flickr|illustration|generated|render|stock|photo by)\b",
    re.IGNORECASE,
)


def screen_label(title: str, provider: str = "") -> str:
    """An archive title as an on-screen caption, or nothing.

    Only a title a person wrote as a caption is shown. File names, catalogue numbers,
    tag lists from stock sites and anything from a generator would put clutter on the
    picture, so they are left off: a picture needs no label to be in the film.
    """
    if provider.casefold() in {"pixabay", "pexels", "ai_generated"}:
        return ""
    text = re.sub(r"^File:|\.\w{3,4}$|\(\d+\)", "", title or "")
    text = re.sub(r"\s+", " ", text).strip(" ,-")
    words = text.split()
    if not 2 <= len(words) <= 8 or len(text) > 44 or "," in text or _LABEL_NOISE.search(text):
        return ""
    return text


def shares_subject(record: str, *texts: str) -> bool:
    """Whether an archive record names anything the narration or the subject does."""
    # Compared on the first five letters, so "mount" meets "mountain" and "climbs" "climbed".
    words = {w[:5] for w in re.findall(r"[a-z]{4,}", record.casefold()) if w not in _STOPWORDS}
    wanted = {
        w[:5]
        for text in texts
        for w in re.findall(r"[a-z]{4,}", (text or "").casefold())
        if w not in _STOPWORDS
    }
    return bool(words & wanted)


def pictures_wanted(narration: str, base: int = 3) -> int:
    """How many pictures a scene should look for: about one for every two sentences."""
    return min(max(base, (len(_sentences(narration)) + 1) // 2), 6)


async def _download_still(
    service: VisualProductionService,
    project_id: uuid.UUID,
    scene: dict[str, Any],
    query: str,
    unavailable_sources: set[str] | None = None,
    exclude: set[str] | None = None,
    stats: dict[str, Any] | None = None,
    keep: int = 1,
) -> list[dict[str, Any]]:
    """Up to ``keep`` pictures from the free archives that show what the scene says.

    ``exclude`` is the whole video's memory of files already looked at or used (by
    address and by content), so no picture is ever shown twice in one film.
    """
    usable, unavailable = await service.free_archive.search(query, limit=max(6, keep * 3))
    if unavailable_sources is not None:
        unavailable_sources.update(unavailable)
    checking = relevance.enabled()
    if not checking:
        # Without the picture check, a picture has to share a word with the search.
        words = {w.casefold() for w in query.split() if len(w) > 3}
        usable = [
            c for c in usable if not words or words & set(re.findall(r"[a-z]+", c.title.casefold()))
        ]
    usable.sort(key=lambda c: service._candidate_score(c, query), reverse=True)
    if exclude is not None:
        usable = [c for c in usable if str(c.file_url) not in exclude]
    fetched: list[tuple[Any, bytes, str]] = []
    for candidate in usable[: max(4, keep * 2)]:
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
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if exclude is not None:
            if digest in exclude:
                continue
            exclude.add(digest)
        fetched.append((candidate, data, content_type))
    if not fetched:
        return []
    # Look at the pictures: keep the one that best shows what the narration says.
    sentences = _sentences(scene.get("narration") or "") or [scene.get("visual_intention") or query]
    verdicts = await asyncio.to_thread(
        relevance.judge,
        [item[1] for item in fetched],
        [f"{item[0].title} {getattr(item[0], 'description', '') or ''}" for item in fetched],
        sentences,
        cache_dir=_model_cache(service),
    )
    ranked = sorted(
        (v | {"i": i} for i, v in enumerate(verdicts) if v["match"]),
        key=lambda v: v["score"],
        reverse=True,
    )
    if stats is not None:
        stats["checked"] = stats.get("checked", 0) + len(verdicts)
        stats["rejected"] = stats.get("rejected", 0) + len(verdicts) - len(ranked)
        stats["method"] = verdicts[0]["method"] if verdicts else stats.get("method")
    kept: list[dict[str, Any]] = []
    claimed: set[int] = set()
    for verdict in ranked:
        if len(kept) >= keep:
            break
        # One picture per sentence from a search: two of the same moment read as a repeat.
        if verdict["sentence"] in claimed and len(sentences) > 1:
            continue
        claimed.add(verdict["sentence"])
        candidate, data, content_type = fetched[verdict.pop("i")]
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
                    "relevance": {
                        **verdict,
                        "sentence_text": sentences[verdict["sentence"]][:300],
                    },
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
            kept.append(
                {
                    "id": str(asset.id),
                    "key": storage_key,
                    "title": screen_label(candidate.title, candidate.provider),
                    "sentence": verdict["sentence"],
                    "score": verdict["score"],
                }
            )
    return kept


FOOTAGE_TIMEOUT_SECONDS = 75.0


async def _scene_footage(
    search: footage.FootageSearch,
    scene: dict[str, Any],
    query: str,
    taken: set[str],
    cache_dir: str,
    subject: str = "",
) -> tuple[dict[str, Any] | None, list[str], int]:
    """The archive film that best shows one of this scene's sentences, if any does."""
    candidates, down = await search.search(query, limit=3)
    # A clip has to be about this story: its record must name something the narration
    # or the subject names. A good-looking frame from an unrelated film is not a match.
    about = (scene.get("narration") or "", scene.get("visual_intention") or "", subject, query)
    candidates = [
        c
        for c in candidates
        if c.external_id not in taken
        and c.thumb_url
        and shares_subject(f"{c.title} {c.description}", *about)
    ]
    if not candidates:
        return None, down, 0
    thumbs: list[bytes] = []
    kept: list[footage.ClipCandidate] = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12),
        follow_redirects=True,
        headers={"User-Agent": footage.USER_AGENT},
    ) as client:
        for candidate in candidates[:6]:
            try:
                response = await client.get(candidate.thumb_url)
                response.raise_for_status()
            except httpx.HTTPError:
                continue
            if response.content and len(response.content) < 8_000_000:
                thumbs.append(response.content)
                kept.append(candidate)
    if not kept:
        return None, down, 0
    sentences = _sentences(scene.get("narration") or "") or [query]
    verdicts = await asyncio.to_thread(
        relevance.judge,
        thumbs,
        [f"{c.title} {c.description}" for c in kept],
        sentences,
        cache_dir=cache_dir,
    )
    best = max(
        (i for i, v in enumerate(verdicts) if v["match"]),
        key=lambda i: verdicts[i]["score"],
        default=None,
    )
    if best is None:
        return None, down, len(kept)
    clip, verdict = kept[best], verdicts[best]
    taken.add(clip.external_id)
    start = min(clip.duration * 0.25, 30.0) if clip.duration else 4.0
    return (
        {
            "url": clip.video_url,
            "start": round(start, 2),
            "sentence": verdict["sentence"],
            "credit": f"{clip.credit} \u00b7 {clip.license_name}"[:90],
            "provider": clip.provider,
            "external_id": clip.external_id,
            "source_url": clip.source_url,
            "license_name": clip.license_name,
            "rights_status": clip.rights_status,
            "title": clip.title,
            "reason": verdict["reason"],
        },
        down,
        len(kept) - 1,
    )


async def _find_footage(
    service: VisualProductionService, scenes: list[dict[str, Any]], subject: str
) -> tuple[dict[Any, dict[str, Any]], list[str], int]:
    """Real film for as many scenes as the free archives can honestly cover.

    Searches run side by side under one time limit, so a slow archive never holds up
    the scene films; a scene without a matching clip simply uses pictures and graphics.
    """
    search = getattr(service, "footage_search", None)
    if search is None:
        return {}, [], 0
    wanted = [scene for scene in scenes if not scene["has_film"]]
    taken: set[str] = set()
    down: set[str] = set()
    found: dict[Any, dict[str, Any]] = {}
    rejected = 0
    gate = asyncio.Semaphore(3)
    cache_dir = _model_cache(service)

    async def one(scene: dict[str, Any]) -> None:
        nonlocal rejected
        terms = _keywords(scene["visual_intention"], scene["title"], limit=3) or subject
        async with gate:
            try:
                clip, failed, misses = await _scene_footage(
                    search, scene, terms, taken, cache_dir, subject
                )
            except Exception as exc:  # noqa: BLE001 - footage is a bonus, never a blocker
                down.add(type(exc).__name__)
                return
        down.update(failed)
        rejected += misses
        if clip:
            found[scene["id"]] = clip

    tasks = [asyncio.create_task(one(scene)) for scene in wanted]
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=FOOTAGE_TIMEOUT_SECONDS)
        for task in pending:
            task.cancel()
    return found, sorted(down), rejected


def _image_prompt(
    project_title: str, scene: dict[str, Any], brief: CreativeBrief | None = None
) -> str:
    """A prompt for the house look: one plain object or place, never a real person's face.

    With a creative brief the picture follows this video's direction instead: 2D or 3D
    people, environments or objects in the brief's style, so each video's illustrations
    look like that video and not like every other one.
    """
    subject = _keywords(scene["title"], scene["visual_intention"], limit=6) or project_title
    # A generated face must never stand in for a real person. When the scene is about
    # someone by name, the picture is of the place and the objects, with no one in it.
    named = _names_people(f"{project_title}. {scene.get('narration') or ''}")
    if named:
        for name in named:
            subject = re.sub(re.escape(name), "", subject, flags=re.IGNORECASE)
            for part in name.split():
                subject = re.sub(rf"\b{re.escape(part)}\b", "", subject, flags=re.IGNORECASE)
        subject = re.sub(r"\s+", " ", subject).strip() or "the setting of the story"
        people = (
            "No people and no faces at all: show only the place, the landscape, the "
            "building or the objects of the moment"
        )
        about = "a documentary"
    else:
        people = "Anonymous figures only, seen from behind or far away, no recognisable real people"
        about = f"a documentary about {project_title}"
    if brief is not None:
        return brief.ai_prompt(
            f"Documentary illustration for {about}: {subject}. "
            f"{people}, no letters, no captions, no logos, no watermarks"
        )
    return (
        f"A single photorealistic 3D render for {about}: "
        f"{subject}. One clear object or place on a dark matte table or in a dark room, "
        "black background, soft single light from the side, shallow depth of field, "
        f"monochrome with a faint warm highlight. {people}. No text, no letters, no "
        "logos, no watermarks, no recognisable real people."
    )


_PERSON = re.compile(r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+){1,2})\b")
_NOT_PEOPLE = {
    "The", "This", "That", "These", "Those", "When", "After", "Before", "Mount", "Lake",
    "River", "New", "North", "South", "East", "West", "United", "Republic", "Union", "Great",
    "World", "Independence", "National", "Royal", "Saint", "San", "Los", "Las", "Cape", "Port",
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December", "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday", "In", "On", "At", "By", "For", "But", "And", "Who",
    "What", "Why", "How", "Where", "It", "He", "She", "They", "We", "His", "Her",
}  # fmt: skip


def _names_people(text: str) -> list[str]:
    """Likely personal names in the text (two or three capitalised words in a row)."""
    return list(
        dict.fromkeys(
            name for name in _PERSON.findall(text or "") if not set(name.split()) & _NOT_PEOPLE
        )
    )


def _without_watermark(content: bytes, content_type: str, provider: str) -> tuple[bytes, str]:
    """Free generators stamp their name in the bottom corner: trim that strip off."""
    if provider not in {"pollinations", "ai_horde"}:
        return content, content_type
    import io

    from PIL import Image

    try:
        with Image.open(io.BytesIO(content)) as image:
            image = image.convert("RGB")
            width, height = image.size
            cut = int(height * 0.08)
            side = int(cut * 16 / 9 / 2)
            image = image.crop((side, 0, width - side, height - cut))
            out = io.BytesIO()
            image.save(out, "PNG")
    except (OSError, ValueError):
        return content, content_type
    return out.getvalue(), "image/png"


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
    content, content_type = _without_watermark(
        generated.content, generated.content_type, generated.provider
    )
    generated = replace(generated, content=content, content_type=content_type)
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
    # No label: a generated picture is never captioned as if it were a record.
    return {"id": str(asset_id), "key": storage_key, "title": ""}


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
    checks: dict[str, Any] = {}
    clips: dict[Any, dict[str, Any]] = {}
    clip_misses = 0
    if include_archival:
        clips, clip_down, clip_misses = await _find_footage(service, scenes, subject)
        if clip_down:
            notes.append("Film archives that did not answer: " + ", ".join(clip_down) + ".")
    # The whole video's memory: files already used, and cards already shown.
    seen_files: set[str] = set()
    shown: dict[str, int] = {}
    used_keys: set[str] = set()
    for scene in scenes:
        pictures = []
        for picture in scene["stills"]:
            mark = "sha256:" + str(picture.get("sha") or picture["key"])
            if picture["key"] in used_keys or mark in seen_files:
                continue
            seen_files.add(mark)
            pictures.append(picture | {"title": screen_label(str(picture.get("title") or ""))})
        target = pictures_wanted(scene["narration"], brief.pictures_per_scene)
        if include_archival and len(pictures) < target:
            scene_terms = _keywords(scene["title"], scene["visual_intention"], limit=3)
            intention = _keywords(scene["visual_intention"], limit=4)
            short = " ".join(intention.split()[:2])
            wanted = (intention, short, f"{subject} {scene_terms}".strip(), subject)
            for query in [q for q in dict.fromkeys(wanted) if q]:
                if len(pictures) >= target:
                    break
                try:
                    found = await _download_still(
                        service,
                        project_id,
                        scene,
                        query,
                        down,
                        exclude=seen_files,
                        stats=checks,
                        keep=min(3, target - len(pictures)),
                    )
                except Exception as exc:  # archive search is a bonus, never a blocker
                    notes.append(f"{scene['title']}: archive search failed ({type(exc).__name__})")
                    break
                pictures.extend(found)
                stills.extend(item["id"] for item in found)
        # Real pictures and film come first. A generated picture is made only where the
        # archives had too little for the scene, and motion graphics cover the rest.
        real = len(pictures) + (1 if scene["id"] in clips else 0)
        if (
            brief.ai_per_scene
            and real < 2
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
        used_keys.update(p["key"] for p in pictures)
        if not pictures and scene["id"] not in clips:
            bare += 1
        # Pictures follow the narration: each one goes where the sentence it shows is said.
        pictures.sort(key=lambda p: int(p.get("sentence", 99)))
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
                clips=[clips[scene["id"]]] if scene["id"] in clips else None,
                shown=shown,
            )
            job = await service.enqueue_origins_scene(
                project_id=project_id,
                scene_id=scene["id"],
                beats=beats,
                # The corner mark is the film's title, never a chapter heading: chapters
                # organise the script and are not shown to the viewer.
                tag=(project_title or "")[:40],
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
    if checks.get("checked"):
        how = (
            "looked at each picture against the narration"
            if checks.get("method") == "clip"
            else "compared each archive record's words with the narration (no picture model)"
        )
        notes.append(
            f"Picture check {how}: kept the best matches per search, turned down "
            f"{checks.get('rejected', 0)} of {checks['checked']} that did not fit."
        )
    if bare:
        notes.append(f"{bare} scene(s) have no picture or film, so they use motion graphics only.")
    async with service.database.session_factory() as session:
        project = await service._project(session, project_id)
        project.status = "in_production"
        session.add(
            VisualApprovalEvent(
                visual_project_id=project.id,
                checkpoint="autopilot",
                action="generated",
                note=(
                    f"Autopilot queued {len(queued)} scene film(s), cut in {len(clips)} archive "
                    f"film clip(s), pulled {len(stills)} free "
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
        "archive_clips_added": len(clips),
        "archive_clips_rejected": clip_misses,
        "pictures_checked": int(checks.get("checked", 0)),
        "pictures_rejected": int(checks.get("rejected", 0)),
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
