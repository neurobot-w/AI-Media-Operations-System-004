# ruff: noqa: E501
"""The editorial engine: the fifteen required checks, the approval rules, the revision
loop, and the two scripts that were sent to production when they should not have been."""

from __future__ import annotations

import asyncio
import copy

from app.storytelling import editorial_engine as engine

from tests.fixtures.editorial_scripts import (
    ARCHITECTURE,
    CHAPTERS,
    CLAIMS,
    EPSTEIN_CHAPTERS,
    EPSTEIN_CLAIMS,
    TREVIZO_CHAPTERS,
    TREVIZO_CLAIMS,
    block,
    claim,
)

CONFIG = {"words_per_minute": 150}


def judge(chapters, claims=CLAIMS, **more):
    return engine.assess(
        chapters, claims=claims, architecture=ARCHITECTURE, config={**CONFIG, **more}
    )


def codes(assessment) -> set[str]:
    return {f["code"] for f in assessment["findings"]}


def changed(key: str, text: str, claims: list[str] | None = None):
    chapters = copy.deepcopy(CHAPTERS)
    for chapter in chapters:
        for item in chapter["blocks"]:
            if item["block_key"] == key:
                item["text"] = text
                if claims is not None:
                    item["claim_ids"] = claims
    return chapters


def score(assessment, key: str) -> int:
    return next(c["score"] for c in assessment["categories"] if c["key"] == key)


def test_a_good_script_is_approved() -> None:
    result = judge(CHAPTERS)
    assert result["approved"] and result["status"] == engine.APPROVED
    assert result["total"] >= 85 and not result["critical_issues"]
    assert sum(c["weight"] for c in result["categories"]) == 100
    assert all(item["status"] in {"PASS", "WARNING", "FAIL"} for item in result["checklist"])


def test_1_exact_repeated_paragraph() -> None:
    chapters = copy.deepcopy(CHAPTERS)
    chapters[2]["blocks"].append({**chapters[1]["blocks"][1], "block_key": "copy"})
    result = judge(chapters)
    assert "repeated_paragraph" in codes(result) and not result["approved"]
    assert result["repetition"]["exact_repeats"][0] == {
        "block_key": "copy", "earlier": "b4",
        "sentence": result["repetition"]["exact_repeats"][0]["sentence"],
    }  # fmt: skip


def test_2_semantic_repetition_across_chapters() -> None:
    chapters = changed(
        "b6",
        "Waves that were 37 metres high rolled across the town of Anyer and then erased the "
        "port of Merak before anyone there could climb to higher ground. The ash circled the "
        "planet, and in 1884 global temperatures fell by about 1.2 degrees.",
    )
    result = judge(chapters)
    assert {"restated_fact", "fact_explained_twice"} & codes(result)
    where = [r["block_key"] for r in result["repetition"]["restated_sentences"]]
    assert "b6" in where
    assert not result["approved"]


def test_3_unsupported_material_claim() -> None:
    chapters = changed(
        "b5", "The governor secretly sold 9,250 rifles to pirates on March 3, 1881 for $40,000.", []
    )
    result = judge(chapters)
    assert "unsupported_material_claim" in codes(result)
    assert not result["approved"] and result["critical_issues"]
    assert any(b["block_key"] == "b5" for b in result["sources"]["unsupported_blocks"])


def test_4_incorrect_chronology() -> None:
    chapters = copy.deepcopy(CHAPTERS)
    chapters.append({"chapter_key": "late", "blocks": [block(
        "b8", "Back in 1883, before any of that, the island was still whole and green.")]})
    chapters[3], chapters[1] = chapters[1], chapters[3]
    result = judge(chapters)
    assert any(f["category"] == "chronology" for f in result["findings"])
    assert score(result, "chronology") < 10


def test_5_conflicting_ages_and_dates() -> None:
    chapters = changed(
        "b3",
        "The warning started in May 1883. Captain Ferzenaar, 41, rowed out to survey the "
        "island and counted vents on its north side. Yet Ferzenaar, 29 years old, kept sailing.",
    )
    assert "conflicting_ages" in codes(judge(chapters))
    fine = changed(
        "b3",
        "The warning started in May 1883, when Ferzenaar, 41, surveyed the north side vents. "
        "Yet by 1893 Ferzenaar, 51, was still sailing past.",
    )
    assert "conflicting_ages" not in codes(judge(fine))


def test_6_metadata_leakage() -> None:
    chapters = changed(
        "b5",
        "The Dutch colonial authorities counted 36,417 dead. [source: colonial report] "
        "claim_id 3f2b8c1e-1a2b-4c3d-9e8f-0a1b2c3d4e5f",
    )
    result = judge(chapters)
    assert "metadata_in_narration" in codes(result) and not result["approved"]
    fixed, done = engine.revise(chapters, result)
    text = next(b["text"] for c in fixed for b in c["blocks"] if b["block_key"] == "b5")
    assert "claim_id" not in text and "[source" not in text and done


def test_7_broken_or_concatenated_narration() -> None:
    chapters = changed(
        "b5",
        "The Dutch colonial authorities counted 36,417 dead.Almost none of them were killed "
        "by by fire or ash; the water took them.",
    )
    result = judge(chapters)
    assert "malformed_sentence" in codes(result)
    fixed, _ = engine.revise(chapters, result)
    text = next(b["text"] for c in fixed for b in c["blocks"] if b["block_key"] == "b5")
    assert "dead. Almost" in text and "by by" not in text


def test_8_incorrect_runtime() -> None:
    result = judge(CHAPTERS, target_runtime_minutes=10)
    assert "runtime_mismatch" in codes(result) and not result["runtime"]["within_range"]
    assert result["runtime"]["target_words"] == 1500
    words = result["runtime"]["narration_words"]
    assert judge(CHAPTERS, target_runtime_minutes=words / 150)["runtime"]["within_range"]


def test_9_unattributed_allegation() -> None:
    claims = [*CLAIMS, claim(7, "Prosecutors alleged that Captain Ferzenaar took bribes to hide his survey.", kind="allegation", n=1)]
    chapters = changed(
        "b3",
        "The warning started in May 1883. Captain Ferzenaar took bribes to hide what he found "
        "on the north side of the island.",
        ["c4", "c7"],
    )
    result = judge(chapters, claims)
    assert {"allegation_as_fact", "classification_upgraded"} & codes(result)
    assert not result["approved"] and score(result, "factual") < 9
    attributed = changed(
        "b3",
        "The warning started in May 1883, when Captain Ferzenaar surveyed the vents on the "
        "north side. Prosecutors later alleged that Captain Ferzenaar took bribes to hide his "
        "survey, yet no court ever ruled on it.",
        ["c4", "c7"],
    )
    assert not {"allegation_as_fact", "classification_upgraded"} & codes(judge(attributed, claims))


def test_10_missing_source_references() -> None:
    claims = copy.deepcopy(CLAIMS)
    for item in claims[:3]:
        item["evidence"] = []
    result = judge(CHAPTERS, claims)
    assert "claims_without_source" in codes(result)
    assert score(result, "research") < 9 and not result["approved"]
    assert len(result["sources"]["claims_lacking_evidence"]) == 3


def test_11_weak_hook() -> None:
    chapters = changed(
        "b1",
        "Have you ever wondered what a volcano sounds like? In this video, let's take a closer "
        "look at a very interesting eruption that happened a long time ago.",
        [],
    )
    result = judge(chapters)
    assert "weak_hook" in codes(result) and score(result, "hook") < 8
    assert not result["approved"]
    assert result["narrative"]["hook"]["other_openings_considered"]


def test_12_incomplete_ending() -> None:
    chapters = changed("b7", "The island that vanished did not stay gone. In 1927 a new cone", ["c6"])
    result = judge(chapters)
    assert "incomplete_ending" in codes(result) and not result["approved"]


def test_13_chapter_that_does_not_advance() -> None:
    chapters = copy.deepcopy(CHAPTERS)
    chapters.insert(3, {"chapter_key": "again", "blocks": [block(
        "r1",
        "So the sound crossed the ocean and the island no longer existed. The waves rolled over "
        "the town and the water took them, and the ash circled the planet over the cities.",
    )]})
    result = judge(chapters)
    assert "chapter_does_not_advance" in codes(result)
    assert "again" in result["narrative"]["weak_sections"]


def test_14_good_average_but_a_critical_category_fails() -> None:
    chapters = changed(
        "b5",
        "The Dutch colonial authorities counted 36,417 dead. Captain Ferzenaar murdered the "
        "harbour master to keep the survey quiet.",
    )
    result = judge(chapters)
    assert result["total"] >= 85, result["total"]
    assert not result["approved"] and result["status"] == engine.NOT_APPROVED
    assert any(c["key"] == "factual" and not c["passed"] for c in result["categories"])


def test_15_fails_after_three_revision_cycles() -> None:
    chapters = changed(
        "b5",
        "The Dutch colonial authorities counted 36,417 dead. Captain Ferzenaar murdered the "
        "harbour master to keep the survey quiet.",
    )
    calls: list[str] = []

    async def ask(schema, purpose, instructions, payload):
        calls.append(purpose)
        if schema is engine.RevisionDraft:  # a reviser that changes words but fixes nothing
            return engine.RevisionDraft(blocks=[engine.BlockRewrite(
                block_key=b["block_key"], text=b["text"] + " Truly." * calls.count(purpose))
                for b in payload["blocks"]])  # fmt: skip
        return None

    result = asyncio.run(engine.review_and_revise(
        chapters, claims=CLAIMS, architecture=ARCHITECTURE, config=CONFIG, ask=ask))  # fmt: skip
    assessment = result["assessment"]
    assert assessment["status"] == engine.NOT_APPROVED
    assert assessment["revision_cycles"] == engine.MAX_REVISION_CYCLES == 3
    assert len(assessment["history"]) == 3
    assert calls.count("script_editorial_revision") == 3
    assert any("3 automatic revision cycles" in reason for reason in assessment["reasons"])


def test_revision_repairs_what_rules_can_repair() -> None:
    chapters = copy.deepcopy(CHAPTERS)
    chapters[2]["blocks"].append({**chapters[1]["blocks"][1], "block_key": "copy"})
    chapters[2]["blocks"][0]["text"] += " [source: colonial report]"
    result = asyncio.run(engine.review_and_revise(
        chapters, claims=CLAIMS, architecture=ARCHITECTURE, config=CONFIG))  # fmt: skip
    assessment = result["assessment"]
    assert assessment["approved"], assessment["reasons"]
    assert assessment["revision_cycles"] == 1
    assert assessment["history"][0]["new_score"] > assessment["history"][0]["previous_score"]
    assert "copy" not in {b["block_key"] for c in result["chapters"] for b in c["blocks"]}


def test_the_independent_editor_can_lower_a_score_but_not_raise_one() -> None:
    harsh = engine.IndependentReview(
        verdict="revise", summary="The middle sags.",
        scores=[engine.ReviewerScore(category="retention", score=5, explanation="Sags."),
                engine.ReviewerScore(category="hook", score=10, explanation="Fine.")],
        findings=[engine.ReviewerFinding(category="retention", severity="major", block_key="b4",
                                         problem="Nothing is at stake here.", fix="Raise it.")],
    )  # fmt: skip
    plain = judge(CHAPTERS)
    result = engine.assess(CHAPTERS, claims=CLAIMS, architecture=ARCHITECTURE, config=CONFIG,
                           review=harsh)  # fmt: skip
    assert score(result, "retention") == 5 and not result["approved"]
    assert score(result, "hook") == score(plain, "hook")
    assert any(f["code"] == "editor_note" and f["location"] == "b4" for f in result["findings"])


def test_a_rewrite_may_not_bring_in_new_facts() -> None:
    research = "The eruption killed 36,417 people. Captain Ferzenaar surveyed the island."
    original = "The authorities counted 36,417 dead."
    assert engine.safe_rewrite(original, "In all, 36,417 people were counted dead.", research)
    assert not engine.safe_rewrite(original, "In all, 52,000 people were counted dead.", research)
    assert not engine.safe_rewrite(original, "Governor Pieter Vos counted 36,417 dead.", research)
    assert engine.safe_rewrite(original, "Captain Ferzenaar counted 36,417 dead.", research)


def test_an_uploaded_script_is_assessed_but_not_rewritten() -> None:
    chapters = copy.deepcopy(CHAPTERS)
    chapters[2]["blocks"].append({**chapters[1]["blocks"][1], "block_key": "copy"})
    result = asyncio.run(engine.review_and_revise(
        chapters, claims=CLAIMS, architecture=ARCHITECTURE,
        config={**CONFIG, "script_source": "upload"}))  # fmt: skip
    assert result["chapters"] == chapters
    assert result["assessment"]["status"] == engine.NOT_APPROVED
    assert result["assessment"]["revision_cycles"] == 0


def test_the_dossier_classifies_claims_and_narration_cannot_upgrade_them() -> None:
    record = engine.dossier(TREVIZO_CLAIMS)
    kinds = {e["claim_id"]: e["classification"] for e in record["claims"]}
    assert kinds["c1"] == "verified_fact"
    assert kinds["c2"] in {"official_allegation", "prosecutorial_position"}
    assert kinds["c5"] == "defence_position"
    assert set(kinds.values()) <= set(engine.CLASSIFICATIONS)
    assert len(engine.CLASSIFICATIONS) == 10


def test_regression_trevizo() -> None:
    result = engine.assess(TREVIZO_CHAPTERS, claims=TREVIZO_CLAIMS, config=CONFIG)
    found = codes(result)
    assert result["status"] == engine.NOT_APPROVED
    repeated = {r["block_key"] for r in result["repetition"]["restated_sentences"]}
    assert "t3" in repeated  # the autopsy and the arrest and charges, told again
    assert "t5" in repeated  # the privilege ruling, told again
    assert "t7" in repeated or "chapter_reopens_story" in found  # the birth, told again
    assert "legal_overstatement" in found  # a defence motion to dismiss told as a dismissal
    assert "allegation_as_fact" in found  # "murdered", with a trial still pending
    assert "record_formula" in found  # court records show, official records show, ...
    assert {"incomplete_ending", "generic_ending"} & found
    assert score(result, "factual") < 9 and score(result, "narration") < 8
    fixed = asyncio.run(engine.review_and_revise(
        TREVIZO_CHAPTERS, claims=TREVIZO_CLAIMS, config=CONFIG))  # fmt: skip
    after = fixed["assessment"]
    assert after["total"] > result["total"]
    assert not after["repetition"]["exact_repeats"]
    # The rules cannot attribute an accusation by themselves: it stays blocked, honestly.
    assert after["status"] == engine.NOT_APPROVED and after["critical_issues"]


def test_regression_epstein_files() -> None:
    result = engine.assess(EPSTEIN_CHAPTERS, claims=EPSTEIN_CLAIMS, config=CONFIG)
    found = codes(result)
    assert result["status"] == engine.NOT_APPROVED
    facts = {r["fact"]: r for r in result["repetition"]["repeated_facts"]}
    assert "851344" in facts  # the overtime sum, explained twice
    repeated = {r["block_key"] for r in result["repetition"]["restated_sentences"]}
    assert "e3" in repeated  # the July 2025 memo
    assert "e5" in repeated  # Menchel, Indyke and Kahn, described again
    assert "e6" in repeated  # the Transparency Act history
    assert "metadata_in_narration" in found
    assert "malformed_sentence" in found
    assert "guilt_by_association" in found  # named in the files is not misconduct
    assert "weak_hook" in found
    assert "stale_ending" in found  # the research runs to the law being signed; the script does not
    fixed = asyncio.run(engine.review_and_revise(
        EPSTEIN_CHAPTERS, claims=EPSTEIN_CLAIMS, config=CONFIG))  # fmt: skip
    text = " ".join(b["text"] for c in fixed["chapters"] for b in c["blocks"])
    assert "claim_id" not in text and "confidence:" not in text and "the the" not in text
    assert text.count("$851,344") == 1
    # At the 70 pass mark the revised script passes once its repetition is cut; the
    # weak hook and the stale ending stay on its list of notes.
    assert fixed["assessment"]["total"] >= engine.PASS_TOTAL
