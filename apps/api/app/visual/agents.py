from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from PIL import Image, ImageStat


class VisualDirectorAgent:
    """Produces a deterministic, versionable style bible; it does not imitate a creator."""

    version = "phase5-style-v1"

    def generate_style_bible(
        self,
        *,
        title: str,
        subject: str,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        preferences = preferences or {}
        palette = preferences.get("palette") or {
            "ink": "#101A22",
            "paper": "#F1E9D8",
            "copper": "#C78452",
            "sea": "#5C8490",
            "accent": "#D8B35F",
        }
        if not isinstance(palette, dict) or not all(
            isinstance(key, str)
            and isinstance(value, str)
            and len(value) == 7
            and value.startswith("#")
            and all(character in "0123456789abcdefABCDEF" for character in value[1:])
            for key, value in palette.items()
        ):
            raise ValueError("The visual palette must map names to six-digit hexadecimal colors.")
        niche_context = " ".join(str(preferences.get("niche_context", "")).split())[:600]
        default_concept = (
            "A restrained atlas of evidence: warm archival paper, precise cartographic lines, "
            "and measured cinematic depth."
        )
        if niche_context:
            default_concept = f"{default_concept} Calibrated for {niche_context}."
        visual_concept = str(preferences.get("visual_concept", default_concept))[:1200]
        return {
            "title": title[:500],
            "subject": subject[:1000],
            "visual_identity": "NEURO Documentary — evidence-led editorial atlas",
            "originality_note": (
                "Use an original composition and project-specific visual language; do not copy "
                "recognizable creator branding, characters, compositions, or sequences."
            ),
            "visual_concept": visual_concept,
            "audience_context": niche_context,
            "palette": palette,
            "typography": {
                "display": "DejaVu Sans",
                "body": "DejaVu Sans",
                "rules": [
                    "Use a clear hierarchy and high contrast.",
                    "Avoid distressed lettering for long text.",
                    "Keep titles inside a 7 percent landscape safe area.",
                ],
            },
            "character_design_rules": [
                "Use stylized, non-photorealistic reconstruction when identity is uncertain.",
                "Do not imply a specific face, clothing detail, or quotation without evidence.",
            ],
            "environment_design_rules": [
                "Prefer period-specific details only when supported by reviewed research.",
                "Keep unknown details abstract instead of inventing specificity.",
            ],
            "lighting_rules": ["Directional, restrained light; protect legibility over drama."],
            "camera_rules": [
                "Prefer slow, purposeful pans and restrained push-ins.",
                "Keep maps and evidence labels stable while the camera moves.",
            ],
            "material_rules": ["Matte paper, muted metal, and low-gloss surfaces by default."],
            "animation_rules": [
                "Animate only to clarify sequence, geography, scale, or change.",
                "Use eased transitions; avoid decorative motion without narrative purpose.",
            ],
            "map_style": {
                "projection": (
                    "equirectangular for small previews; declare projection in production"
                ),
                "boundary_policy": "date-aware source required; disputed status must be explicit",
                "labels": "source-backed, compact, and inside safe areas",
            },
            "diagram_style": "Fine copper rules, restrained labels, and explicit provenance notes.",
            "text_layout_rules": {
                "aspect_ratio": "16:9",
                "safe_area_fraction": 0.07,
                "minimum_contrast_ratio_target": 4.5,
            },
            "background_treatments": ["subtle paper grain", "deep ink field", "muted map grid"],
            "aspect_ratios": ["16:9", "9:16 safe-reframe"],
            "continuity_references": [],
            "preferences": preferences,
            "agent_version": self.version,
        }


class SceneToAssetPlanningAgent:
    """Selects a scene treatment with rules, evidence boundaries, and dependency records."""

    version = "phase5-scene-planner-v1"

    def plan(self, scene: dict[str, Any], *, style_version_id: str | None = None) -> dict[str, Any]:
        searchable = " ".join(
            str(scene.get(key, ""))
            for key in ("title", "purpose", "visual_intention", "visual_category")
        ).lower()
        category = str(scene.get("visual_category", "")).lower()
        if any(word in searchable for word in ("border", "territor", "route", "geograph", "map")):
            method, reason = (
                "animated_map",
                "Geography or territorial change is central; use date-aware sourced geometry.",
            )
            dependencies = [
                "dated_geographic_dataset",
                "labels_and_provenance",
                "camera_and_layers",
            ]
        elif any(
            word in searchable for word in ("statistic", "population", "trade", "economic", "chart")
        ):
            method, reason = (
                "data_visualization",
                "A traceable quantitative comparison explains the scene better than "
                "a generic image.",
            )
            dependencies = ["reviewed_numeric_values", "source_reference", "chart_template"]
        elif any(word in searchable for word in ("archive", "photograph", "document", "letter")):
            method, reason = (
                "licensed_archival",
                "A source-specific archival item may add evidence; file-level rights "
                "must be checked.",
            )
            dependencies = ["archival_candidate", "item_level_rights_review", "attribution_record"]
        elif any(
            word in searchable for word in ("building", "architecture", "ship", "city", "terrain")
        ):
            method, reason = (
                "blender_3d",
                "Spatial structure or a physical object benefits from a controlled "
                "3D reconstruction.",
            )
            dependencies = ["reconstruction_basis", "uncertainty_notes", "camera_and_lighting"]
        elif any(
            word in searchable for word in ("diagram", "institution", "relationship", "process")
        ):
            method, reason = (
                "2d_motion_graphics",
                "A labelled diagram or sequence is clearer and cheaper than a 3D scene.",
            )
            dependencies = ["reviewed_labels", "layout", "motion_timing"]
        else:
            method, reason = (
                "original_illustration",
                "Use a single original illustration only when it carries a scene-specific idea; "
                "otherwise prefer a restrained text/diagram treatment.",
            )
            dependencies = ["scene_specific_visual_brief", "approved_style_reference"]

        duration = scene.get("estimated_duration_seconds", 8)
        if not isinstance(duration, int | float) or not math.isfinite(float(duration)):
            duration = 8
        claim_ids = [str(value) for value in scene.get("claim_ids", []) if value]
        return {
            "scene_id": str(scene.get("id", "")),
            "scene_key": str(scene.get("scene_key", "")),
            "asset_key": f"{scene.get('scene_key', 'scene')}:primary:{method}",
            "asset_type": "video"
            if method in {"animated_map", "data_visualization", "2d_motion_graphics"}
            else "image",
            "production_method": method,
            "reason": reason,
            "visual_subject": str(scene.get("visual_intention") or scene.get("title") or "")[:1500],
            "visual_purpose": str(scene.get("purpose") or "")[:1500],
            "duration_seconds": max(1, min(180, int(duration))),
            "aspect_ratio": "16:9",
            "style_version_id": style_version_id,
            "claim_ids": claim_ids,
            "historical_constraints": [
                str(value)[:1000] for value in scene.get("factual_constraints", []) if value
            ],
            "source_requirements": (
                (
                    "Record relevant file-level licence, creator, retrieval date, source URL, "
                    "and edits."
                )
                if method == "licensed_archival"
                else (
                    "Use only linked reviewed claims and source-backed inputs; do not invent "
                    "detail."
                )
            ),
            "licensing_requirements": (
                "Human rights review required before production approval."
                if method == "licensed_archival"
                else "Record the asset origin and applicable provider terms."
            ),
            "dependencies": dependencies,
            "expected_output": "scene-level asset; final documentary assembly is out of scope",
            "planner_version": self.version,
            "category_hint": category,
        }


class ArchivalAssetResearchAgent:
    """Applies file-level licensing policy to source records; unknown rights remain blocked."""

    @staticmethod
    def classify_license(name: str | None, url: str | None, rights_text: str = "") -> str:
        combined = " ".join((name or "", url or "", rights_text)).casefold()
        if any(word in combined for word in ("all rights reserved", "copyrighted", "restricted")):
            return "restricted"
        if "public domain" in combined or "pd-old" in combined or "pd-us" in combined:
            return "public_domain"
        if "cc0" in combined or "creativecommons.org/publicdomain/zero" in combined:
            return "cc0"
        if "by-sa" in combined:
            return "cc_by_sa"
        if (
            "by/" in combined
            or "by-4.0" in combined
            or "creativecommons.org/licenses/by" in combined
        ):
            return "cc_by"
        if name or url:
            return "review_required"
        return "unknown"

    @staticmethod
    def can_enter_commercial_package(rights_status: str) -> bool:
        return rights_status in {
            "public_domain",
            "cc0",
            "cc_by",
            "cc_by_sa",
            "licensed_permission",
            "original_work",
            "provider_terms_reviewed",
        }


class GeoDataVisualizationAgent:
    """Validates sourced map/quantitative inputs before any pixels are rendered."""

    @staticmethod
    def validate_map_payload(payload: dict[str, Any]) -> list[tuple[float, float]]:
        source = str(payload.get("source_reference", "")).strip()
        date_context = str(payload.get("date_context", "")).strip()
        boundary_status = str(payload.get("boundary_status", "")).strip()
        points_raw = payload.get("points")
        if not source:
            raise ValueError("Map inputs require a source reference.")
        if not date_context:
            raise ValueError("Map inputs require an explicit date context.")
        if not boundary_status:
            raise ValueError("Map inputs require a boundary or sovereignty status note.")
        if not isinstance(points_raw, list) or not 2 <= len(points_raw) <= 500:
            raise ValueError(
                "Map inputs require between 2 and 500 sourced longitude/latitude points."
            )
        points: list[tuple[float, float]] = []
        for point in points_raw:
            if not isinstance(point, dict):
                raise ValueError("Each map coordinate must be an object.")
            lon, lat = point.get("longitude"), point.get("latitude")
            if not isinstance(lon, int | float) or not isinstance(lat, int | float):
                raise ValueError("Map coordinates must be numeric longitude and latitude values.")
            if not math.isfinite(float(lon)) or not math.isfinite(float(lat)):
                raise ValueError("Map coordinates must be finite numbers.")
            if not -180 <= float(lon) <= 180 or not -90 <= float(lat) <= 90:
                raise ValueError("Map coordinates are outside valid longitude/latitude ranges.")
            points.append((float(lon), float(lat)))
        return points

    @staticmethod
    def validate_chart_payload(payload: dict[str, Any]) -> list[tuple[str, float]]:
        source = str(payload.get("source_reference", "")).strip()
        date_context = str(payload.get("date_context", "")).strip()
        raw_values = payload.get("values")
        if not source:
            raise ValueError("Every chart requires a traceable source reference.")
        if not date_context:
            raise ValueError("Every chart requires an explicit data period or date context.")
        if not isinstance(raw_values, list) or not 2 <= len(raw_values) <= 100:
            raise ValueError("Charts require between 2 and 100 sourced values.")
        values: list[tuple[str, float]] = []
        for item in raw_values:
            if not isinstance(item, dict):
                raise ValueError("Chart values must be objects with labels and numeric values.")
            label, value = item.get("label"), item.get("value")
            if not isinstance(label, str) or not label.strip() or len(label) > 120:
                raise ValueError("Chart labels must be non-empty and at most 120 characters.")
            if not isinstance(value, int | float) or not math.isfinite(float(value)):
                raise ValueError("Chart values must be finite numbers from the cited source.")
            values.append((label.strip(), float(value)))
        return values


class ImageGenerationAgent:
    """Compiles a bounded scene-specific prompt; never sends a complete script."""

    version = "phase5-image-prompt-v1"

    def compile_prompt(
        self,
        *,
        asset_brief: dict[str, Any],
        style_bible: dict[str, Any],
        factual_context: list[str] | None = None,
        user_direction: str = "",
    ) -> str:
        facts = [str(item)[:500] for item in (factual_context or [])[:8]]
        palette = style_bible.get("palette", {})
        prompt = {
            "purpose": str(asset_brief.get("visual_purpose", ""))[:600],
            "subject": str(asset_brief.get("visual_subject", ""))[:800],
            "historical_constraints": asset_brief.get("historical_constraints", [])[:12],
            "reviewed_facts": facts,
            "camera": style_bible.get("camera_rules", []),
            "lighting": style_bible.get("lighting_rules", []),
            "materials": style_bible.get("material_rules", []),
            "palette": palette,
            "aspect_ratio": asset_brief.get("aspect_ratio", "16:9"),
            "user_direction": user_direction[:800],
            "must_not": [
                "Do not present generated reconstructions as archival photographs.",
                "Do not fabricate documentary text, legible quotations, labels, or flags.",
                "Do not add unsupported people, insignia, borders, or historical details.",
                "Do not imitate another creator's recognizable style or composition.",
            ],
        }
        canonical = json.dumps(prompt, sort_keys=True, ensure_ascii=True)
        return f"Create one original documentary illustration from this bounded brief: {canonical}"

    @staticmethod
    def prompt_hash(prompt: str) -> str:
        return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


class MotionGraphicsAgent:
    """Returns a constrained render specification consumed by project-owned templates."""

    supported_templates = {"timeline", "chart", "route_map", "diagram", "title_card"}

    def build_render_spec(self, payload: dict[str, Any]) -> dict[str, Any]:
        template = str(payload.get("template", "timeline"))
        if template not in self.supported_templates:
            raise ValueError("The requested 2D template is not supported.")
        width, height = payload.get("width", 1280), payload.get("height", 720)
        fps, duration = payload.get("frame_rate", 12), payload.get("duration_seconds", 4)
        if not isinstance(width, int) or not 320 <= width <= 1920:
            raise ValueError("2D preview width must be between 320 and 1920 pixels.")
        if not isinstance(height, int) or not 180 <= height <= 1080:
            raise ValueError("2D preview height must be between 180 and 1080 pixels.")
        if not isinstance(fps, int) or not 1 <= fps <= 30:
            raise ValueError("Preview frame rate must be between 1 and 30 FPS.")
        if not isinstance(duration, int) or not 1 <= duration <= 30:
            raise ValueError("Preview duration must be between 1 and 30 seconds.")
        return {
            "template": template,
            "width": width,
            "height": height,
            "frame_rate": fps,
            "duration_seconds": duration,
            "title": str(payload.get("title", ""))[:160],
            "subtitle": str(payload.get("subtitle", ""))[:240],
            "kicker": str(payload.get("kicker", ""))[:120],
            "source_reference": str(payload.get("source_reference", ""))[:600],
            "date_context": str(payload.get("date_context", ""))[:160],
            "boundary_status": str(payload.get("boundary_status", ""))[:240],
            "points": payload.get("points", [])[:500],
            "values": payload.get("values", [])[:100],
            "events": payload.get("events", [])[:20],
            "style": payload.get("style", {}),
        }


class BlenderProductionAgent:
    """Builds validated, allowlisted scene specs; client-provided Python is never executed."""

    allowed_presets = {"blockout_city", "artifact_turntable", "terrain_flyover", "camera_pan"}
    allowed_objects = {"cube", "cylinder", "sphere", "plane"}

    def validate_scene_spec(self, payload: dict[str, Any]) -> dict[str, Any]:
        preset = str(payload.get("preset", "blockout_city"))
        if preset not in self.allowed_presets:
            raise ValueError("The requested Blender scene preset is not supported.")
        duration = payload.get("duration_seconds", 4)
        fps = payload.get("frame_rate", 12)
        width, height = payload.get("width", 640), payload.get("height", 360)
        if not isinstance(duration, int) or not 1 <= duration <= 30:
            raise ValueError("Blender preview duration must be between 1 and 30 seconds.")
        if not isinstance(fps, int) or not 1 <= fps <= 30:
            raise ValueError("Blender preview frame rate must be between 1 and 30 FPS.")
        if not isinstance(width, int) or not 320 <= width <= 1920:
            raise ValueError("Blender preview width must be between 320 and 1920 pixels.")
        if not isinstance(height, int) or not 180 <= height <= 1080:
            raise ValueError("Blender preview height must be between 180 and 1080 pixels.")
        raw_objects = payload.get("objects", [])
        if not isinstance(raw_objects, list) or len(raw_objects) > 80:
            raise ValueError("Blender previews support at most 80 typed primitive objects.")
        objects: list[dict[str, Any]] = []
        for item in raw_objects:
            if not isinstance(item, dict) or item.get("kind") not in self.allowed_objects:
                raise ValueError("Blender objects must use an allowlisted primitive kind.")
            position = item.get("position", [0, 0, 0])
            scale = item.get("scale", [1, 1, 1])
            if not isinstance(position, list) or len(position) != 3:
                raise ValueError("Object positions must be three numeric coordinates.")
            if not isinstance(scale, list) or len(scale) != 3:
                raise ValueError("Object scales must be three numeric values.")
            coordinates = [*position, *scale]
            if any(
                not isinstance(value, int | float)
                or not math.isfinite(float(value))
                or abs(float(value)) > 100
                for value in coordinates
            ):
                raise ValueError("Blender transforms must be finite and within safe bounds.")
            color = item.get("color", [0.35, 0.45, 0.5, 1.0])
            if (
                not isinstance(color, list)
                or len(color) != 4
                or any(
                    not isinstance(value, int | float)
                    or not math.isfinite(float(value))
                    or not 0 <= float(value) <= 1
                    for value in color
                )
            ):
                raise ValueError("Object colors must use four normalized RGBA channels.")
            objects.append(
                {
                    "kind": item["kind"],
                    "position": [float(value) for value in position],
                    "scale": [float(value) for value in scale],
                    "color": [float(value) for value in color],
                }
            )
        return {
            "preset": preset,
            "duration_seconds": duration,
            "frame_rate": fps,
            "width": width,
            "height": height,
            "objects": objects,
        }


class VisualQualityAgent:
    """Technical QA for file integrity; aesthetic and factual approval stays human."""

    @staticmethod
    def inspect_image(
        path: str, *, expected_width: int | None = None, expected_height: int | None = None
    ) -> dict[str, Any]:
        findings: list[dict[str, str]] = []
        checks: dict[str, Any] = {}
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                frame_count = int(getattr(image, "n_frames", 1))
                width, height = image.size
                checks.update(
                    {
                        "valid_image": True,
                        "format": image.format,
                        "width": width,
                        "height": height,
                        "frame_count": frame_count,
                        "animated": bool(getattr(image, "is_animated", False)),
                    }
                )
                if expected_width and width != expected_width:
                    findings.append({"severity": "major", "code": "width_mismatch"})
                if expected_height and height != expected_height:
                    findings.append({"severity": "major", "code": "height_mismatch"})
                if frame_count < 1:
                    findings.append({"severity": "critical", "code": "no_frames"})
                image.seek(0)
                stddev = ImageStat.Stat(image.convert("RGB")).stddev
                checks["first_frame_stddev"] = [round(value, 2) for value in stddev]
                if max(stddev, default=0.0) < 1.0:
                    findings.append({"severity": "critical", "code": "blank_first_frame"})
                checks["all_frames_decodable"] = True
                for frame_index in range(frame_count):
                    image.seek(frame_index)
                    image.load()
        except (OSError, ValueError, EOFError) as exc:
            checks["valid_image"] = False
            findings.append({"severity": "critical", "code": "invalid_or_corrupt_image"})
            checks["error_type"] = type(exc).__name__

        critical = any(item["severity"] == "critical" for item in findings)
        status = "needs_correction" if critical else "requires_human_review"
        return {
            "status": status,
            "score": None,
            "checks": checks,
            "findings": findings,
            "reviewer_type": "automated_technical",
            "limitation": (
                "Automated technical validation is not aesthetic or historical fact-checking."
            ),
        }

    @staticmethod
    def inspect_continuity(
        *,
        scenes: list[dict[str, Any]],
        assets: list[dict[str, Any]],
        active_style_version_id: str | None,
        rights_eligible: set[str],
    ) -> dict[str, Any]:
        """Check persisted provenance; humans still review appearance and facts."""
        scene_by_id = {str(scene.get("id")): scene for scene in scenes}
        approved_assets = [
            asset
            for asset in assets
            if asset.get("approval_status") == "approved" and asset.get("status") == "approved"
        ]
        findings: list[dict[str, Any]] = []
        for asset in approved_assets:
            asset_id = str(asset.get("id", ""))
            scene_id = str(asset.get("script_scene_id", ""))
            scene = scene_by_id.get(scene_id)
            if scene is None:
                findings.append(
                    {
                        "severity": "critical",
                        "code": "approved_asset_without_script_scene",
                        "asset_id": asset_id,
                    }
                )
                continue
            if not active_style_version_id or str(asset.get("style_version_id")) != str(
                active_style_version_id
            ):
                findings.append(
                    {
                        "severity": "critical",
                        "code": "approved_asset_style_version_mismatch",
                        "asset_id": asset_id,
                        "scene_id": scene_id,
                    }
                )
            scene_claims = {str(value) for value in scene.get("claim_ids", []) if value}
            asset_claims = {str(value) for value in asset.get("claim_ids", []) if value}
            if scene_claims - asset_claims:
                findings.append(
                    {
                        "severity": "critical",
                        "code": "approved_asset_missing_scene_claim_links",
                        "asset_id": asset_id,
                        "scene_id": scene_id,
                        "missing_claim_ids": sorted(scene_claims - asset_claims),
                    }
                )
            method = str(asset.get("production_method", ""))
            metadata = asset.get("asset_metadata", {})
            metadata = metadata if isinstance(metadata, dict) else {}
            if method in {"animated_map", "data_visualization", "blender_3d"}:
                source_record = metadata.get("source_record")
                if not isinstance(source_record, dict) or not source_record.get("citation_id"):
                    findings.append(
                        {
                            "severity": "critical",
                            "code": "approved_dated_visual_missing_phase3_citation",
                            "asset_id": asset_id,
                            "scene_id": scene_id,
                        }
                    )
                elif (
                    source_record.get("claim_id")
                    and str(source_record["claim_id"]) not in asset_claims
                ):
                    findings.append(
                        {
                            "severity": "critical",
                            "code": "approved_dated_visual_citation_claim_mismatch",
                            "asset_id": asset_id,
                            "scene_id": scene_id,
                        }
                    )
            if str(asset.get("rights_status", "unknown")) not in rights_eligible:
                findings.append(
                    {
                        "severity": "critical",
                        "code": "approved_asset_rights_not_eligible",
                        "asset_id": asset_id,
                    }
                )
            qa = metadata.get("technical_qa", {})
            qa = qa if isinstance(qa, dict) else {}
            if qa.get("status") == "needs_correction":
                findings.append(
                    {
                        "severity": "critical",
                        "code": "approved_asset_has_critical_technical_qa",
                        "asset_id": asset_id,
                    }
                )

        critical_count = sum(item["severity"] == "critical" for item in findings)
        return {
            "status": "blocked" if critical_count else "clear_for_final_human_review",
            "critical_finding_count": critical_count,
            "findings": findings,
            "approved_asset_count": len(approved_assets),
            "agent_version": "phase5-visual-continuity-v1",
            "reviewer_type": "automated_metadata_and_provenance",
            "limitations": [
                "This check compares persisted style, scene, claim, rights, and citation links.",
                "It does not verify image aesthetics, historical truth, or source accuracy.",
                "A human visual review remains mandatory before final package approval.",
            ],
        }
