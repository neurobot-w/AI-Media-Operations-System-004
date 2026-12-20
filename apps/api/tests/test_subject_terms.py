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
