from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ScoringDimensionName = Literal[
    "audience_demand",
    "niche_relevance",
    "competitive_opportunity",
    "timeliness",
    "evergreen_value",
    "originality",
    "feasibility",
]
AssessmentBasis = Literal["observed", "estimated", "unknown"]
ConfidenceLevel = Literal["low", "medium", "high"]

DEFAULT_SCORING_WEIGHTS: dict[ScoringDimensionName, float] = {
    "audience_demand": 20.0,
    "niche_relevance": 20.0,
    "competitive_opportunity": 20.0,
    "timeliness": 10.0,
    "evergreen_value": 10.0,
    "originality": 10.0,
    "feasibility": 10.0,
}


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[ScoringDimensionName, float] = Field(
        default_factory=lambda: DEFAULT_SCORING_WEIGHTS.copy()
    )

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, value: dict[str, float]) -> dict[str, float]:
        expected = set(DEFAULT_SCORING_WEIGHTS)
        if set(value) != expected:
            raise ValueError("All seven scoring dimensions must be supplied exactly once.")
        if any(weight < 0 or weight > 100 for weight in value.values()):
            raise ValueError("Scoring weights must be between 0 and 100.")
        if abs(sum(value.values()) - 100.0) > 0.001:
            raise ValueError("Scoring weights must sum to 100.")
        return value


class DimensionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: float | None = Field(default=None, ge=0, le=100)
    basis: AssessmentBasis = "unknown"
    reason: str = Field(min_length=1, max_length=1200)
    evidence_ids: list[str] = Field(default_factory=list, max_length=30)
    data_points: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def keep_unknown_explicit(self) -> DimensionAssessment:
        if self.basis == "unknown" and self.value is not None:
            raise ValueError("Unknown dimension values must be null, not an invented zero.")
        if self.basis != "unknown" and self.value is None:
            raise ValueError("Observed or estimated dimensions require a value.")
        return self


@dataclass(frozen=True, slots=True)
class ScoreResult:
    total_score: float | None
    data_completeness: float
    confidence: ConfidenceLevel
    ranking_eligible: bool
    dimensions: dict[str, dict[str, object]]
    missing_data: tuple[str, ...]
    methodology_version: str


def calculate_opportunity_score(
    assessments: dict[str, DimensionAssessment],
    weights: dict[str, float],
    *,
    min_data_completeness: float,
    evidence_source_count: int,
    distinct_source_types: int,
    methodology_version: str = "phase2-v1",
) -> ScoreResult:
    validated = ScoringWeights(weights=weights).weights
    if not 0 <= min_data_completeness <= 1:
        raise ValueError("min_data_completeness must be between 0 and 1.")
    unknown_keys = set(assessments) - set(DEFAULT_SCORING_WEIGHTS)
    if unknown_keys:
        raise ValueError(f"Unexpected scoring dimensions: {', '.join(sorted(unknown_keys))}.")

    dimension_payload: dict[str, dict[str, object]] = {}
    known_weight = 0.0
    weighted_total = 0.0
    missing: list[str] = []
    for name, weight in validated.items():
        assessment = assessments.get(name) or DimensionAssessment(
            value=None,
            basis="unknown",
            reason="Evidence is not available for this scoring dimension.",
        )
        dimension_payload[name] = {
            "weight": weight,
            "value": assessment.value,
            "basis": assessment.basis,
            "reason": assessment.reason,
            "evidence_ids": assessment.evidence_ids,
            "data_points": assessment.data_points,
        }
        if assessment.basis == "unknown" or assessment.value is None:
            missing.append(name)
            continue
        known_weight += weight
        weighted_total += assessment.value * weight

    completeness = known_weight / 100.0
    total_score = round(weighted_total / known_weight, 2) if known_weight else None
    if completeness >= 0.8 and evidence_source_count >= 3 and distinct_source_types >= 2:
        confidence: ConfidenceLevel = "high"
    elif completeness >= 0.6 and evidence_source_count >= 2:
        confidence = "medium"
    else:
        confidence = "low"
    ranking_eligible = (
        total_score is not None
        and completeness >= min_data_completeness
        and evidence_source_count > 0
    )
    return ScoreResult(
        total_score=total_score,
        data_completeness=round(completeness, 4),
        confidence=confidence,
        ranking_eligible=ranking_eligible,
        dimensions=dimension_payload,
        missing_data=tuple(missing),
        methodology_version=methodology_version,
    )
