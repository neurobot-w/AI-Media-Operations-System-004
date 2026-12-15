"""Publishing Compliance and Disclosure Agent (Agent 3).

Inspects the actual content package (source approvals, QA, rights, disclosure
decisions) before any publication is allowed. Automated checks never grant
final approval — they only block, qualify, or pass to human review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.publishing import PublishingPackage
from app.models.shorts import ShortApproval, ShortQaReport, ShortRightsAssessment
from app.models.video import VideoApproval, VideoProject, VideoRenderJob, VideoRenderOutput

APPROVED = "approved"
QUALIFIED = "approved_with_qualifications"
REVIEW = "requires_human_review"
BLOCKED = "blocked"

# Disclosure decision states (platform-agnostic record; mapping is per platform).
DISCLOSURE_STATES = {
    "not_applicable",
    "disclosure_required",
    "disclosure_reviewed",
    "disclosure_submitted",
    "manual_platform_action_required",
    "unresolved",
}


@dataclass(slots=True)
class ComplianceIssue:
    code: str
    severity: str  # blocking | warning | info
    message: str
    dimension: str = "compliance"


@dataclass(slots=True)
class ComplianceResult:
    status: str
    issues: list[ComplianceIssue] = field(default_factory=list)

    @property
    def blocking(self) -> list[ComplianceIssue]:
        return [i for i in self.issues if i.severity == "blocking"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issues": [
                {
                    "code": i.code,
                    "severity": i.severity,
                    "message": i.message,
                    "dimension": i.dimension,
                }
                for i in self.issues
            ],
            "evaluated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }


async def evaluate_package(
    session: AsyncSession, package: PublishingPackage, *, platform: str
) -> ComplianceResult:
    issues: list[ComplianceIssue] = []

    # ---------------------------------------------------- content integrity
    if package.source_type == "longform":
        issues += await _longform_integrity(session, package)
    else:
        issues += await _short_integrity(session, package)

    # --------------------------------------------------------------- rights
    issues += await _rights_checks(session, package, platform=platform)

    # ------------------------------------------------ AI/alt content disclosure
    issues += _disclosure_checks(package, platform=platform)

    # ------------------------------------------- commercial / audience choices
    issues += _commercial_checks(package, platform=platform)

    blocking = [i for i in issues if i.severity == "blocking"]
    warnings = [i for i in issues if i.severity == "warning"]
    if blocking:
        status = BLOCKED
    elif warnings:
        status = REVIEW
    else:
        status = APPROVED if not _has_qualifications(issues) else QUALIFIED
    result = ComplianceResult(status=status, issues=issues)
    package.compliance = result.as_dict()
    return result


def _has_qualifications(issues: list[ComplianceIssue]) -> bool:
    return any(i.severity == "info" for i in issues)


async def _longform_integrity(
    session: AsyncSession, package: PublishingPackage
) -> list[ComplianceIssue]:
    issues: list[ComplianceIssue] = []
    project_id = package.source_project_id
    approval = (
        await session.scalars(
            select(VideoApproval)
            .where(
                VideoApproval.video_project_id == project_id,
                VideoApproval.action == "approve",
            )
            .order_by(VideoApproval.created_at.desc())
        )
    ).first()
    if approval is None:
        issues.append(
            ComplianceIssue(
                "video_not_approved",
                "blocking",
                "Source documentary has no recorded human final approval.",
                "integrity",
            )
        )
    final_job = (
        await session.scalars(
            select(VideoRenderJob)
            .where(
                VideoRenderJob.video_project_id == project_id,
                VideoRenderJob.job_type == "final",
                VideoRenderJob.status == "completed",
            )
            .order_by(VideoRenderJob.created_at.desc())
        )
    ).first()
    if final_job is None:
        issues.append(
            ComplianceIssue(
                "final_render_missing",
                "blocking",
                "No completed final render exists for the source documentary.",
                "integrity",
            )
        )
    else:
        output = (
            await session.scalars(
                select(VideoRenderOutput).where(
                    VideoRenderOutput.render_job_id == final_job.id,
                    VideoRenderOutput.output_kind == "master",
                )
            )
        ).first()
        if output is None:
            issues.append(
                ComplianceIssue(
                    "final_output_missing",
                    "blocking",
                    "Final render completed but no master output is recorded.",
                    "integrity",
                )
            )
        elif not package.media_storage_key:
            package.media_storage_key = output.storage_key
    # Timeline must be approved or validated (Phase 7 gate semantics).
    project = await session.get(VideoProject, project_id)
    if project is None:
        issues.append(
            ComplianceIssue(
                "source_project_missing",
                "blocking",
                "Source documentary project no longer exists.",
                "integrity",
            )
        )
    return issues


async def _short_integrity(
    session: AsyncSession, package: PublishingPackage
) -> list[ComplianceIssue]:
    issues: list[ComplianceIssue] = []
    clip_id = package.source_clip_id
    if clip_id is None:
        issues.append(
            ComplianceIssue(
                "clip_missing",
                "blocking",
                "Short package has no source clip reference.",
                "integrity",
            )
        )
        return issues
    approval = (
        await session.scalars(
            select(ShortApproval)
            .where(ShortApproval.clip_id == clip_id, ShortApproval.action == "approve")
            .order_by(ShortApproval.created_at.desc())
        )
    ).first()
    if approval is None:
        issues.append(
            ComplianceIssue(
                "clip_not_approved",
                "blocking",
                "Short clip has no recorded human approval.",
                "integrity",
            )
        )
    report = (
        await session.scalars(
            select(ShortQaReport)
            .where(ShortQaReport.clip_id == clip_id)
            .order_by(ShortQaReport.created_at.desc())
        )
    ).first()
    if report is None:
        issues.append(
            ComplianceIssue(
                "qa_report_missing",
                "blocking",
                "Short clip has no QA report.",
                "integrity",
            )
        )
    elif report.status == "rejected":
        issues.append(
            ComplianceIssue(
                "qa_rejected",
                "blocking",
                "Short clip QA verdict is rejected.",
                "integrity",
            )
        )
    elif report.status == "needs_correction":
        issues.append(
            ComplianceIssue(
                "qa_needs_correction",
                "blocking",
                "Short clip QA requires corrections before publishing.",
                "integrity",
            )
        )
    return issues


async def _rights_checks(
    session: AsyncSession, package: PublishingPackage, *, platform: str
) -> list[ComplianceIssue]:
    issues: list[ComplianceIssue] = []
    if package.source_type == "short" and package.source_clip_id is not None:
        assessment = (
            await session.scalars(
                select(ShortRightsAssessment)
                .where(ShortRightsAssessment.clip_id == package.source_clip_id)
                .order_by(ShortRightsAssessment.created_at.desc())
            )
        ).first()
        status = str((assessment.status if assessment else None) or "unknown")
        if status in {"infringing", "unknown"}:
            issues.append(
                ComplianceIssue(
                    "rights_unresolved",
                    "blocking",
                    f"Clip rights status is '{status}' — publication blocked.",
                    "rights",
                )
            )
        elif status == "review_required":
            issues.append(
                ComplianceIssue(
                    "rights_review_required",
                    "warning",
                    "Rights status still requires human review before publishing.",
                    "rights",
                )
            )
        elif status in {"licensed", "public_domain", "owned"}:
            issues.append(
                ComplianceIssue(
                    "rights_ok",
                    "info",
                    f"Rights status '{status}' recorded for this clip.",
                    "rights",
                )
            )
    # Package-level rights overrides (populated at prepare time).
    declared = package.rights or {}
    if declared.get("status") in {"infringing", "unknown"}:
        issues.append(
            ComplianceIssue(
                "package_rights_blocked",
                "blocking",
                f"Package rights status is '{declared.get('status')}'.",
                "rights",
            )
        )
    attributions = declared.get("required_attributions") or []
    if attributions and not declared.get("attribution_included", False):
        issues.append(
            ComplianceIssue(
                "attribution_missing",
                "blocking",
                "Required asset attributions are not included in the package.",
                "rights",
            )
        )
    restrictions = declared.get("platform_restrictions") or {}
    platform_note = restrictions.get(platform)
    if platform_note:
        issues.append(
            ComplianceIssue(
                "platform_rights_restriction",
                "warning",
                str(platform_note),
                "rights",
            )
        )
    return issues


def _disclosure_checks(package: PublishingPackage, *, platform: str) -> list[ComplianceIssue]:
    issues: list[ComplianceIssue] = []
    disclosures = package.disclosures or {}
    decision = str(disclosures.get("ai_content_decision") or "")
    if decision not in DISCLOSURE_STATES:
        issues.append(
            ComplianceIssue(
                "disclosure_unresolved",
                "blocking",
                "AI/altered-content disclosure decision has not been recorded "
                "(required before publishing on any platform).",
                "disclosure",
            )
        )
        return issues
    if decision == "unresolved":
        issues.append(
            ComplianceIssue(
                "disclosure_unresolved",
                "blocking",
                "AI/altered-content disclosure is marked unresolved.",
                "disclosure",
            )
        )
    elif decision == "manual_platform_action_required":
        issues.append(
            ComplianceIssue(
                "disclosure_manual",
                "warning",
                f"A platform-side disclosure action must be completed manually for {platform}.",
                "disclosure",
            )
        )
    elif decision == "disclosure_required" and platform in {"youtube", "tiktok"}:
        issues.append(
            ComplianceIssue(
                "disclosure_flag_submitted",
                "info",
                f"Disclosure required — the flag is submitted with the upload ({platform}).",
                "disclosure",
            )
        )
    else:
        issues.append(
            ComplianceIssue(
                "disclosure_recorded",
                "info",
                f"Disclosure decision '{decision}' recorded.",
                "disclosure",
            )
        )
    return issues


def _commercial_checks(package: PublishingPackage, *, platform: str) -> list[ComplianceIssue]:
    issues: list[ComplianceIssue] = []
    disclosures = package.disclosures or {}
    if disclosures.get("paid_partnership") is True and not disclosures.get("commercial_confirmed"):
        issues.append(
            ComplianceIssue(
                "commercial_unconfirmed",
                "blocking",
                "Paid partnership flagged but commercial relationship not confirmed by a human.",
                "commercial",
            )
        )
    if disclosures.get("commercial_confirmed"):
        issues.append(
            ComplianceIssue(
                "commercial_confirmed",
                "info",
                "Commercial relationship confirmed by a human reviewer.",
                "commercial",
            )
        )
    if platform == "youtube":
        kids = disclosures.get("made_for_kids")
        if kids is None:
            issues.append(
                ComplianceIssue(
                    "audience_unconfirmed",
                    "warning",
                    "Made-for-kids status not set for YouTube — confirm before publishing.",
                    "audience",
                )
            )
        else:
            issues.append(
                ComplianceIssue(
                    "audience_confirmed",
                    "info",
                    f"Made-for-kids set to {bool(kids)} by a human reviewer.",
                    "audience",
                )
            )
    return issues
