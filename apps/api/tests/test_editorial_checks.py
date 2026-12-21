"""The editorial standard from the Trevizo script review, checked by rule."""

from __future__ import annotations

from app.core.youtube_craft import SCRIPT_RULES, script_craft_warnings
from app.storytelling import editorial_checks as ed
from app.storytelling.agents import auto_chapter_count

CH1 = (
    "In July 2026 the state's highest court ruled that her hospital-room statements could "
    "not be used. On March 28, 2023 the autopsy found air in the newborn's lungs and "
    "prosecutors said the baby was born alive."
)
CH2 = (
    "The autopsy on March 28, 2023 found air in the newborn's lungs, so prosecutors said "
    "the baby was born alive. Court records show she was arrested in May 2023. Official "
    "documents reveal the charges. What did the Supreme Court decide?"
)


def test_the_standard_reaches_every_script_writer() -> None:
    assert "Say each fact once" in SCRIPT_RULES
    assert "'statements' not 'confessions'" in SCRIPT_RULES


def test_a_fact_told_twice_is_found_and_trimmed() -> None:
    found = ed.restatements([("c1", CH1), ("c2", CH2)])
    assert found and found[0].block_key == "c2" and "autopsy" in found[0].sentence
    trimmed = ed.drop_restatements(CH2, CH1)
    assert "autopsy" not in trimmed and "arrested in May 2023" in trimmed


def test_court_database_voice_and_flat_questions_are_flagged() -> None:
    assert len(ed.record_formulas(CH2)) == 2
    assert ed.weak_questions(CH2) == ["What did the Supreme Court decide?"]
    assert ed.weak_questions("Why would a court throw out what she said?") == []
    notes = script_craft_warnings(CH2)
    assert any("reads the record aloud" in n for n in notes)
    assert any("question without a conflict" in n for n in notes)


def test_going_back_in_time_after_the_opening_is_flagged() -> None:
    opening = "In 2026 the court ruled. It started in 2023."
    body = "In 2023 she went to hospital. In 2026 the court ruled again. Back in 2023, police came."
    jumps = ed.chronology_jumps([opening, body])
    assert jumps == ["Back in 2023, police came."]


def test_loaded_words_need_a_source() -> None:
    narration = "Her confession changed the case."
    assert ed.loaded_terms(narration, "She made statements to officers.") == ["confession"]
    assert ed.loaded_terms(narration, "The confession was ruled inadmissible.") == []


def test_short_films_are_one_continuous_story() -> None:
    assert auto_chapter_count({"target_runtime_minutes": 2}) == 2
    assert auto_chapter_count({"target_runtime_minutes": 15}) >= 3
