from app.core.subject_terms import mentions, search_queries, subject_share, subject_terms
from app.sections import script as scripts

HEISTS = "World's 100 Greatest Heists, Cons, and Capers"
TITLE = "Inside the World's Most Complex Heists"


def test_subject_terms_drop_generic_title_words():
    assert subject_terms(HEISTS, TITLE) == ["heist", "con", "caper"]
    assert subject_terms("D. B. Cooper", "The Hijacker Who Vanished")[:2] == ["cooper", "hijacker"]


def test_search_queries_are_short_and_name_the_subject():
    queries = search_queries(
        HEISTS,
        TITLE,
        ["How did real-world criminals execute the most intricate heists, and what remains?"],
        limit=8,
    )
    assert queries[0] == HEISTS
    assert all(len(q.split()) <= 9 for q in queries)
    assert all("heist" in q.casefold() for q in queries)


def test_computer_security_is_not_about_heists():
    lead = "Computer security is the protection of computer systems and networks from threats."
    terms = subject_terms(HEISTS, TITLE)
    assert mentions(lead, terms) == 0
    assert subject_share([lead, "The Antwerp diamond heist of 2003"], terms) == 0.5


def test_script_that_never_names_its_subject_is_refused():
    sentences = [{"text": "Thirty percent of security incidents involve insiders."}] * 12
    check = scripts.subject_check(TITLE, sentences)
    assert check["off_subject"] and "heist" in check["reason"]
    sentences += [{"text": "The heist took two years to plan."}] * 2
    assert not scripts.subject_check(TITLE, sentences)["off_subject"]


def test_list_titles_keep_their_genre_and_year_in_searches():
    title = "9 Murder Mystery Books From 2026"
    queries = search_queries(
        title,
        title,
        ["What forces shaped the 9 gripping murder mystery, thriller and true crime books?"],
        limit=8,
    )
    assert "murder mystery books 2026" in queries
    assert all("2026" in query for query in queries)
    assert not any("gripping" in query for query in queries)
    assert "gripping" not in subject_terms("gripping murder thriller", title)


def test_script_context_shrinks_instead_of_failing_on_long_rule_quotes():
    from types import SimpleNamespace

    from app.storytelling.service import DocumentaryScriptService

    quote = "A long verbatim sentence lifted from a search snippet about the books. " * 14
    claims = [
        {
            "id": f"c{i}",
            "text": quote[:800],
            "scope_note": "Verbatim source assertion.",
            "evidence": [
                {
                    "source_id": f"s{i}-{j}",
                    "source_title": "Title " * 50,
                    "source_url": "https://www.example.com/search?q=" + "x" * 900,
                    "quote": quote[:900],
                    "locator": "L" * 300,
                    "rationale": "R" * 500,
                }
                for j in range(4)
            ],
        }
        for i in range(40)
    ]
    sources = [
        {"id": f"s{i}-{j}", "title": "T", "url": "u", "excerpt": "E" * 700}
        for i in range(40)
        for j in range(4)
    ]
    context = {
        "proposal": {"working_title": "9 Murder Mystery Books From 2026"},
        "dossier": {"gaps": [{"text": "G" * 500}] * 50, "readiness": {"gates": [{}] * 20}},
        "claims": claims,
        "sources": sources,
        "chronology": [],
    }
    fake = SimpleNamespace(settings=SimpleNamespace(script_max_context_chars=50000))
    bounded = DocumentaryScriptService._bound_context(fake, context)
    assert len(bounded["claims"]) >= 6
    import json

    assert len(json.dumps(bounded, separators=(",", ":"))) <= 50000
