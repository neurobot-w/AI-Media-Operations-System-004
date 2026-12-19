"""Scripts are shaped per film (genre, hook, arc, ending) and never carry stock lines."""

from __future__ import annotations

from types import SimpleNamespace

from app.sections import audio as sound
from app.sections import script as scripts
from app.storytelling.agents import _fallback_chapter, scrub_narration
from app.storytelling.story_shape import (
    GENRES,
    HOOKS,
    choose_shape,
    detect_genre,
    genre_look,
    role,
    stock_phrase,
)

CRIME = "A young woman spent the night: What the Evidence Really"
CRIME_TEXT = (
    "Investigators ruled Emily Hauze's death an accident. Her body was found in a trash "
    "compactor. Police closed the case; no suspect was named."
)


def test_genre_follows_the_subject() -> None:
    assert detect_genre(CRIME, CRIME_TEXT) == "true_crime"
    assert detect_genre("The Suez Canal", "The canal was built in 1869 by the khedive.") == (
        "history"
    )
    assert detect_genre("How CRISPR edits cells", "Scientists cut DNA inside cells.") == "science"
    assert detect_genre("Untitled", "") == "general"


def test_shapes_differ_between_films_and_avoid_recent_hooks() -> None:
    titles = [f"Case {n}: the night of the murder" for n in range(12)]
    shapes = [choose_shape(t, CRIME_TEXT) for t in titles]
    assert len({s["hook"] for s in shapes}) >= 3
    assert len({(s["hook"], s["arc"], s["outro"]) for s in shapes}) >= 5
    # The same title gets the same shape on a rerun.
    assert choose_shape(titles[0], CRIME_TEXT) == shapes[0]
    recent = [{"hook": h} for h in GENRES["true_crime"].hooks[:-1]]
    fresh = choose_shape(titles[0], CRIME_TEXT, recent=recent)
    assert fresh["hook"] == GENRES["true_crime"].hooks[-1]
    assert all(s["hook"] in HOOKS for s in shapes)


def test_roles_put_hook_body_and_ending_where_they_belong() -> None:
    shape = choose_shape(CRIME, CRIME_TEXT)
    opening, middle, closing = role(shape, 0, 3), role(shape, 1, 3), role(shape, 2, 3)
    assert shape["hook_instruction"] in opening
    assert shape["outro_instruction"] in closing
    assert "BODY" in middle and "never restate" in middle
    assert "Let's open the case" not in opening + middle + closing


def test_genre_directs_the_look_and_music() -> None:
    look = genre_look(choose_shape(CRIME, CRIME_TEXT))
    assert look["motif"] != "technical" and look["accent_name"] == "red"
    assert look["allow_3d"] is False and "empty of people" in look["ai_style"]
    script = [{"text": "It was a quiet evening.", "chapter_index": 0} for _ in range(12)]
    plain = {c["mood"] for c in sound.plan_music(script)}
    crime = {c["mood"] for c in sound.plan_music(script, palette=GENRES["true_crime"].music)}
    assert plain <= {"ambient", "reveal"}
    assert "tension" in crime


def test_stock_lines_and_meta_text_are_recognised() -> None:
    for line in (
        "Let's open the case.",
        "Here is what we know.",
        "By the end of this, you'll know what the record shows.",
        "What the record still can't settle: This brief preserves Phase 3 claim IDs.",
        "A documented choice, consequence or interpretive tension; omit artificial suspense?",
    ):
        assert stock_phrase(line), line
    assert stock_phrase("On March 17th, 2003, police close the file.") is None
    assert scrub_narration("Police close the file. Here is what we know. It rains.") == (
        "Police close the file. It rains."
    )


def _finding(claim: str, text: str) -> SimpleNamespace:
    return SimpleNamespace(claim_id=claim, narrative_summary=text)


def _chapter(key: str) -> SimpleNamespace:
    return SimpleNamespace(
        chapter_key=key,
        title=key,
        essential_claim_ids=[],
        event_summaries=[],
        main_question="",
        transition_to_next="Transition to the investigation.",
    )


def test_rules_draft_has_no_stock_lines_and_never_repeats_a_finding() -> None:
    brief = SimpleNamespace(
        central_question=f"How did {CRIME} develop, and which documented forces shaped it?",
        evidence_findings=[
            _finding("c1", "Investigators ruled the death an accident in March 2003"),
            _finding("c2", "The body was found in a trash compactor, not at the chute's foot"),
            _finding("c3", "No fingerprints were recovered from the interior handle"),
            _finding("c4", "Fourteen years later a podcast revisited the case"),
        ],
        limitations=["This brief preserves Phase 3 claim IDs; it does not certify truth."],
    )
    retention = SimpleNamespace(chapter_plans=[])
    shape = choose_shape(CRIME, CRIME_TEXT)
    used: set[str] = set()
    chapters = [
        _fallback_chapter(_chapter(f"ch{n}"), brief, retention, position=(n, 3), shape=shape,
                          used_claim_ids=used)
        for n in range(3)
    ]  # fmt: skip
    spoken = [block.text for chapter in chapters for block in chapter.narration]
    assert len(spoken) == len(set(spoken)), spoken
    assert not any(stock_phrase(line) for line in spoken)
    assert not any("How did" in line or "Phase 3" in line for line in spoken)
    assert all(chapter.chapter_ending == "" for chapter in chapters)
    assert used == {"c1", "c2", "c3", "c4"}


def test_production_script_lint_drops_template_lines_title_splices_and_repeats() -> None:
    text = (
        "Investigators ruled Emily Hauze's death an accident, but offered no theory.\n\n"
        "And that raises a question that still has no simple answer.\n\n"
        "How did A young woman spent the night with a student and was later found dead.\n\n"
        "Let's open the case.\n\n"
        "The way the body was laying in the compactor, it appears that it was staged.\n\n"
        'As noted in reports, "The way the body was laying in the compactor, it appears that '
        'it was staged."\n\n'
        "Only three hundred feet separate the apartment from the bin."
    )
    kept, removed = scripts.lint(scripts.from_text(text, CRIME), CRIME)
    assert [s["text"][:20] for s in kept] == [
        "Investigators ruled ",
        "The way the body was",
        "Only three hundred f",
    ]
    assert [s["index"] for s in kept] == [0, 1, 2]
    reasons = " ".join(r["reason"] for r in removed)
    assert "stock or template line" in reasons
    assert "reads the title aloud" in reasons
    assert "repeats an earlier sentence" in reasons
