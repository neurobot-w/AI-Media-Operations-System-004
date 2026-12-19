"""Research that leaves a script something to cite, and scripts that fit their film."""

from __future__ import annotations

import httpx
import pytest
from app.connectors.research import WikipediaResearchConnector, wikipedia_passages
from app.intelligence.research_agents import rule_findings, split_source_sentences
from app.sections.script import length_check

TOPIC = "D.B. Cooper parachute and skydiving logbook in the hijacking investigation"


def test_rules_lift_exact_fact_sentences_and_skip_noise() -> None:
    sources = [
        (
            "s1",
            "Parachute",
            "Subscribe for more! In September 2023 Gryder and Richard McCoy III delivered the "
            "parachute, a harness, and a skydiving logbook to FBI agents in Richmond, Virginia. "
            "What does this mean for the case? Click here to read more...",
        ),
        (
            "s2",
            "Money",
            "In 1980, an eight-year-old boy digging along the Columbia River discovered $5,800 "
            "of Cooper's ransom money. The hijacker jumped on the night of Nov. 24, 1971.",
        ),
    ]
    findings = rule_findings(sources, TOPIC)
    texts = [item.claim_text for item in findings]
    assert any(text.startswith("In September 2023 Gryder") for text in texts)
    assert all("?" not in text and "Click" not in text for text in texts)
    # The quote is the claim, word for word, so it can be traced to its source.
    assert all(item.quote == item.claim_text for item in findings)
    assert {item.source_id for item in findings} <= {"s1", "s2"}


def test_sentences_do_not_split_on_initials() -> None:
    parts = split_source_sentences("D. B. Cooper hijacked a plane. He jumped.")
    assert parts[0] == "D. B. Cooper hijacked a plane."


def test_wikipedia_passages_keep_the_lead_and_matching_sections() -> None:
    text = (
        "D. B. Cooper is the media epithet for an unidentified man who hijacked a Boeing 727 "
        "in November 1971 and jumped with a parachute over the Pacific Northwest.\n"
        "== Hijacking ==\n" + "The hijacker asked for four parachutes and money. " * 4 + "\n"
        "== In popular culture ==\n" + "Songs and films about the parachute jump. " * 5 + "\n"
        "== Unrelated ==\n" + "Nothing about the subject appears in this section at all. " * 4
    )
    passages = wikipedia_passages(text, ["parachute", "cooper"], {"in popular culture"})
    names = [name for name, _ in passages]
    assert names[0] == "" and "Hijacking" in names
    assert "In popular culture" not in names and "Unrelated" not in names


@pytest.mark.asyncio
async def test_wikipedia_connector_returns_quotable_passages() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("list") == "search":
            return httpx.Response(200, json={"query": {"search": [{"title": "D. B. Cooper"}]}})
        extract = (
            "D. B. Cooper hijacked Northwest Orient Airlines Flight 305 on November 24, 1971, "
            "and jumped from the plane with a parachute and $200,000 in ransom money."
        )
        return httpx.Response(
            200,
            json={
                "query": {
                    "pages": {
                        "1": {
                            "extract": extract,
                            "fullurl": "https://en.wikipedia.org/wiki/D._B._Cooper",
                        }
                    }
                }
            },
        )

    connector = WikipediaResearchConnector(
        timeout_seconds=5, max_results=5, transport=httpx.MockTransport(respond)
    )
    documents = await connector.search("D.B. Cooper parachute", max_results=5)
    assert documents and documents[0].publisher == "Wikipedia"
    assert documents[0].license_name == "CC BY-SA 4.0"
    assert "November 24, 1971" in documents[0].excerpt
    await connector.close()


def test_a_32_word_script_is_too_short_for_a_five_minute_film() -> None:
    sentences = [{"text": " ".join(["word"] * 11)} for _ in range(3)]
    check = length_check(sentences, 5)
    assert check["short"] and "33 words" in check["reason"]
    long_enough = [{"text": " ".join(["word"] * 20)} for _ in range(30)]
    assert not length_check(long_enough, 5)["short"]
    assert not length_check(sentences, None)["short"]


def test_wikipedia_skips_namesakes() -> None:
    from app.connectors.research import _query_words, wikipedia_relevant

    words = _query_words("D. B. Cooper: The Hijacker Who Vanished")
    assert wikipedia_relevant("D. B. Cooper", "In 1971 a man hijacked a Boeing 727.", words)
    assert not wikipedia_relevant(
        "Jilly Cooper", "Dame Jilly Cooper was an English author and journalist.", words
    )
