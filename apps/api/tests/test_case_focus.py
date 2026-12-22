"""One film, one case; a second source found by reading; drafts held to the research."""

from __future__ import annotations

from app.connectors.search.tavily import page_passage
from app.intelligence.case_focus import (
    FocusSource,
    case_focus,
    corroborations,
    follow_up_queries,
    is_single_case,
    proper_names,
)
from app.storytelling import editorial_engine
from app.storytelling.agents import (
    established_facts,
    evidence_capacity_words,
    fit_runtime_to_evidence,
)
from app.storytelling.editorial_checks import ground

SOURCES = [
    FocusSource("1", "Worker shot at Manhattan tower site",
                "Police said Marco Ruiz, 34, was shot four times at a West 59th Street tower "
                "built by Sorbara Construction on March 3, 2023.", "nypost.com"),
    FocusSource("2", "Sorbara Construction worker killed",
                "Marco Ruiz was shot four times on the job at the West 59th Street site, "
                "prosecutors said. Sorbara Construction declined to comment.", "nytimes.com"),
    FocusSource("3", "Suspect charged in tower shooting",
                "A former coworker was charged with murder in the death of Marco Ruiz, 34, "
                "days after he was fired by Sorbara Construction.", "gothamist.com"),
    FocusSource("4", "Seattle construction site shooting",
                "A man was shot dead at a Rainier Beach construction site in Seattle, said "
                "Seattle Police.", "seattletimes.com"),
    FocusSource("5", "Brooklyn 2019 case",
                "In 2019 a Brooklyn contractor, Daniel Hart, was killed after an employment "
                "dispute.", "brooklynpaper.com"),
    FocusSource("6", "Rainier Beach killing",
                "Seattle Police arrested a suspect in the Rainier Beach job site murder.",
                "king5.com"),
]  # fmt: skip
RESEARCH = " ".join(s.excerpt for s in SOURCES[:3])


def test_single_case_titles_are_told_from_lists_and_broad_subjects() -> None:
    assert is_single_case("Murder on the Job Site")
    assert not is_single_case("9 Murder Mystery Books From 2026")
    assert not is_single_case("The History of Rome")


def test_names_drop_sentence_openers_and_generic_bodies() -> None:
    names = proper_names(
        "The Police said Marco Ruiz of New York was at West 59th Street. According To "
        "Reports, Sorbara Construction's site was closed."
    )
    assert names == ["marco ruiz", "west 59th street", "sorbara construction"]


def test_sources_about_other_cases_are_set_aside() -> None:
    focus = case_focus(["Murder on the Job Site", "Who killed a construction worker?"], SOURCES)
    assert focus.names[0] == "marco ruiz"
    assert focus.on_case == {"1", "2", "3"}
    assert focus.off_case == {"4", "5", "6"}
    assert all('"marco ruiz"' in q for q in follow_up_queries(focus, ["murder", "job"]))


def test_a_broad_dossier_keeps_every_source() -> None:
    broad = [FocusSource(str(i), f"Topic {i}", f"Person{i} Name{i} did a thing in 19{i}0.", f"s{i}")
             for i in range(6)]  # fmt: skip
    assert not case_focus(["Murder on the Job Site"], broad).found


def test_a_second_publisher_stating_the_same_fact_corroborates() -> None:
    found = corroborations([("c1", SOURCES[0].excerpt, {"nypost.com"})], SOURCES)
    assert [(m.claim_id, m.source_id) for m in found] == [("c1", "2")]
    assert found[0].quote in SOURCES[1].excerpt
    # the publisher that already carries the claim is not a second source
    assert not corroborations([("c1", SOURCES[0].excerpt, {"nypost.com", "nytimes.com"})],
                              SOURCES[:2])  # fmt: skip


def test_sentences_outside_the_research_are_removed() -> None:
    text = (
        "Marco Ruiz was 34. He was shot four times on the 37th floor at 9:15 that morning. "
        "Three intermediate firms stood between the developer and the worker. Sorbara "
        "Construction built the tower on West 59th Street. Detective John Malloy led the "
        "case. Nobody on the site heard a thing."
    )
    kept, removed = ground(text, RESEARCH)
    assert kept == (
        "Marco Ruiz was 34. Sorbara Construction built the tower on West 59th Street. "
        "Nobody on the site heard a thing."
    )
    assert len(removed) == 3
    assert ground(text, "") == (text, [])


def test_runtime_is_fitted_to_what_the_research_can_fill() -> None:
    claims = [{"text": f"Fact number {i}: a distinct documented event about subject {i} in the record."}
              for i in range(12)]  # fmt: skip
    config = fit_runtime_to_evidence({"target_runtime_minutes": 12, "words_per_minute": 170}, claims)
    assert config["requested_runtime_minutes"] == 12
    assert 3 <= config["target_runtime_minutes"] < 12
    assert "12 minutes were asked for" in config["runtime_note"]
    # fitting again starts from what was asked, not from the fitted figure
    again = fit_runtime_to_evidence(config, claims * 1)
    assert again["target_runtime_minutes"] == config["target_runtime_minutes"]
    plenty = [{"text": f"Claim {i} " + " ".join(f"word{i}x{j}" for j in range(30))} for i in range(40)]
    assert fit_runtime_to_evidence(config, plenty)["target_runtime_minutes"] == 12
    # the same fact from two sources is support, not more story
    assert evidence_capacity_words(claims[:1] * 5) == evidence_capacity_words(claims[:1])
    time = editorial_engine.runtime(
        [{"chapter_key": "a", "blocks": [{"block_key": "a:1", "text": "word " * 700}]}], config
    )
    assert time["fitted_to_evidence"] and time["asked_minutes"] == 12


def test_writer_is_told_what_is_already_established() -> None:
    facts = established_facts(
        "Marco Ruiz was shot on March 3, 2023. Marco Ruiz had worked for Sorbara Construction."
    )
    assert facts[0] == "marco ruiz"
    assert "march 3 2023" in facts


def test_page_text_is_cleaned_and_starts_at_the_matched_passage() -> None:
    page = "\n".join(
        ["Subscribe to our newsletter", "[Home](https://x.test) | [News](https://x.test/n)"]
        + ["An unrelated opening paragraph about the weather across the whole city today." for _ in range(30)]
        + ["Marco Ruiz was shot four times at the tower site, police said on Friday morning."]
        + ["The investigation continued for several months before anyone was charged at all." for _ in range(40)]
    )
    text = page_passage(page, "Marco Ruiz was shot four times at the tower", limit=1200)
    assert "Subscribe" not in text and "https://" not in text
    assert "Marco Ruiz was shot four times" in text
    assert len(text) <= 1200
