"""Agent 8 — Quality & Integrity (LangGraph `quality_integrity`).

Deterministic acceptance checks across five dimensions: story completeness,
factual/claim integrity, visual+audio QC, rights, and platform validation.
This agent can REJECT — blocking factual or rights findings produce a
``rejected`` verdict; nothing here ever grants final approval (that stays a
human decision in the review step).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.shorts.captions import CaptionUnit
from app.shorts.platforms import ValidationIssue
from app.shorts.story import Story
from app.shorts.transcript import Transcript

VERDICT_PASS = "pass"
VERDICT_NEEDS_CORRECTION = "needs_correction"
VERDICT_HUMAN_REVIEW = "human_review"
VERDICT_REJECTED = "rejected"

_INTEGRITY_CODES = {
    "claim_unresolved",
    "claim_rejected",
    "rights_unlicensed",
    "hook_unverified_quote",
    "caption_invented_timing",
}
_RENDER_CODES = {
    "output_validation_failed",
    "render_missing",
    "cover_missing",
    "caption_timing",
}


@dataclass(frozen=True)
class QaFinding:
    code: str
    severity: str  # "info" | "warning" | "blocking"
    detail: str
    dimension: str  # story | integrity | visual_audio | rights | platform

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "detail": self.detail,
            "dimension": self.dimension,
        }


@dataclass
class QaResult:
    verdict: str
    findings: list[QaFinding] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def blocking(self) -> list[QaFinding]:
        return [f for f in self.findings if f.severity == "blocking"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "findings": [f.as_dict() for f in self.findings],
            "checks": self.checks,
            "blocking": len(self.blocking),
        }


def assess(
    *,
    story: Story,
    transcript: Transcript,
    caption_units: list[CaptionUnit],
    platform_issues: list[ValidationIssue],
    output_probe: dict[str, Any] | None,
    output_decode: dict[str, Any] | None,
    rights_status: str,
    rights_note: str = "",
    mode: str = "clip",
) -> QaResult:
    findings: list[QaFinding] = []

    # ------------------------------------------------------ story completeness
    beat_keys = {beat.key for beat in story.beats}
    missing = [
        key
        for key in ("hook", "context", "development", "payoff", "ending")
        if key not in beat_keys
    ]
    if missing:
        findings.append(
            QaFinding(
                "story_incomplete", "blocking", f"missing beats: {', '.join(missing)}", "story"
            )
        )
    low, high = story.duration_band
    if not (low <= story.duration_seconds <= high):
        findings.append(
            QaFinding(
                "story_duration_band",
                "blocking",
                f"{story.duration_seconds:.1f}s outside {low:g}-{high:g}s",
                "story",
            )
        )
    if len(story.hook_alternatives) < 5:
        findings.append(
            QaFinding(
                "story_hooks_missing",
                "blocking",
                f"only {len(story.hook_alternatives)} hook alternatives (need >=5)",
                "story",
            )
        )
    unverified = [h.source for h in story.hook_alternatives if not h.quote_verified]
    if unverified:
        findings.append(
            QaFinding(
                "hook_unverified_quote",
                "blocking",
                f"hooks not verbatim in transcript: {', '.join(unverified)}",
                "integrity",
            )
        )
    if not story.narration_units:
        findings.append(QaFinding("story_no_narration", "blocking", "no narration units", "story"))

    # ----------------------------------------------------- claim integrity
    known = {claim["id"]: claim for claim in transcript.claims}
    unresolved = [cid for cid in story.claim_ids if cid not in known]
    if unresolved:
        findings.append(
            QaFinding(
                "claim_unresolved",
                "blocking",
                f"unresolved claim ids: {', '.join(unresolved)}",
                "integrity",
            )
        )
    rejected = [
        cid
        for cid in story.claim_ids
        if cid in known and known[cid].get("review_status") in {"rejected", "disputed"}
    ]
    if rejected:
        findings.append(
            QaFinding(
                "claim_rejected", "blocking", f"rejected claims: {', '.join(rejected)}", "integrity"
            )
        )
    for note in story.integrity_notes:
        if "no claim references" in note:
            findings.append(QaFinding("claim_absent", "warning", note, "integrity"))
        elif "unresolved" not in note:
            findings.append(QaFinding("story_note", "info", note, "integrity"))

    # ----------------------------------------------------------- captions
    if not caption_units:
        findings.append(
            QaFinding("captions_missing", "blocking", "no caption units", "visual_audio")
        )
    for unit in caption_units:
        if unit.end_frame <= unit.start_frame:
            findings.append(
                QaFinding(
                    "caption_invented_timing",
                    "blocking",
                    f"sentence {unit.source_sentence_index} has non-positive duration",
                    "visual_audio",
                )
            )

    # ------------------------------------------------------------- output
    if output_probe is None:
        findings.append(
            QaFinding("render_missing", "blocking", "no rendered output", "visual_audio")
        )
    else:
        video = output_probe.get("video") or {}
        if (video.get("width"), video.get("height")) != (1080, 1920):
            findings.append(
                QaFinding(
                    "visual_resolution",
                    "blocking",
                    f"output {video.get('width')}x{video.get('height')} != 1080x1920",
                    "visual_audio",
                )
            )
        if not (output_probe.get("audio") or {}).get("codec"):
            findings.append(
                QaFinding("audio_missing", "blocking", "no audio stream", "visual_audio")
            )
        if output_decode and output_decode.get("errors"):
            findings.append(
                QaFinding(
                    "decode_errors",
                    "blocking",
                    f"decode reported {len(output_decode['errors'])} error(s)",
                    "visual_audio",
                )
            )

    # ------------------------------------------------------------- rights
    if rights_status in {"infringing", "unknown"}:
        findings.append(
            QaFinding(
                "rights_unlicensed",
                "blocking",
                rights_note or f"rights status {rights_status!r} blocks publication",
                "rights",
            )
        )
    elif rights_status in {"licensed", "public_domain", "owned"}:
        findings.append(QaFinding("rights_ok", "info", f"rights status {rights_status}", "rights"))
    else:
        findings.append(
            QaFinding(
                "rights_review",
                "warning",
                f"rights status {rights_status!r} needs review",
                "rights",
            )
        )

    # ------------------------------------------------------------ platform
    for issue in platform_issues:
        findings.append(
            QaFinding(
                issue.code,
                "blocking" if issue.severity == "blocking" else "warning",
                issue.detail,
                "platform",
            )
        )

    # ------------------------------------------------------------- verdict
    blocking = [f for f in findings if f.severity == "blocking"]
    warnings = [f for f in findings if f.severity == "warning"]
    if any(f.code in _INTEGRITY_CODES for f in blocking):
        verdict = VERDICT_REJECTED
    elif any(f.code in _RENDER_CODES for f in blocking) or blocking:
        verdict = VERDICT_NEEDS_CORRECTION
    elif warnings:
        verdict = VERDICT_HUMAN_REVIEW
    else:
        verdict = VERDICT_PASS

    checks = {
        "beats": sorted(beat_keys),
        "hooks": len(story.hook_alternatives),
        "claims_total": len(story.claim_ids),
        "claims_resolved": len(story.claim_ids) - len(unresolved),
        "caption_units": len(caption_units),
        "platform_issues": len(platform_issues),
        "mode": mode,
        "output_present": output_probe is not None,
    }
    return QaResult(verdict=verdict, findings=findings, checks=checks)
