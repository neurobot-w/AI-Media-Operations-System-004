# ruff: noqa: E501
"""A script that should pass, and its research."""
def claim(i, text, kind="fact", n=2, status="resolved", material=True):
    return {"id": f"c{i}", "text": text, "claim_type": kind, "review_status": status, "is_material": material,
            "evidence": [{"source_id": f"s{i}{j}", "source_title": f"Source {i}{j}", "publisher": "Archive",
                          "source_url": f"https://example.org/{i}/{j}", "quote": text, "quote_verified": True,
                          "relationship": "supports", "independence_group": f"g{i}{j}", "date_basis": "event_date"} for j in range(n)]}
CLAIMS = [
 claim(1, "On August 27, 1883 the volcano Krakatoa exploded and the sound was heard 4,800 kilometres away on Rodrigues island."),
 claim(2, "The eruption and its tsunamis killed 36,417 people according to the Dutch colonial authorities."),
 claim(3, "Waves reached 37 metres and destroyed the town of Anyer and the port of Merak."),
 claim(4, "In May 1883 Captain Ferzenaar surveyed the island and reported vents on its north side."),
 claim(5, "In 1884 global temperatures fell by about 1.2 degrees after ash circled the planet."),
 claim(6, "In 1927 a new island, Anak Krakatau, rose from the caldera, and in 2018 its collapse caused a tsunami that killed 437 people."),
]
CHAPTERS = [
 {"chapter_key": "opening", "blocks": [
  {"block_key": "b1", "text": "On August 27, 1883, a police chief on Rodrigues island wrote down that he heard heavy guns firing to the east. But there were no guns. The sound had crossed 4,800 kilometres of ocean, and it came from an island that no longer existed.", "claim_ids": ["c1"]},
  {"block_key": "b2", "text": "The island was Krakatoa. Why did nobody leave when it had been warning them for three months?", "claim_ids": []}]},
 {"chapter_key": "warning", "blocks": [
  {"block_key": "b3", "text": "The warning started in May 1883. Captain Ferzenaar rowed out to survey the island and counted vents steaming on its north side. Yet ships kept sailing past, and tourists paid to watch the smoke.", "claim_ids": ["c4"]},
  {"block_key": "b4", "text": "Then the sea itself moved. Waves 37 metres high rolled over the town of Anyer and erased the port of Merak before anyone could climb to higher ground.", "claim_ids": ["c3"]}]},
 {"chapter_key": "cost", "blocks": [
  {"block_key": "b5", "text": "The Dutch colonial authorities counted 36,417 dead. Almost none of them were killed by fire or ash; the water took them.", "claim_ids": ["c2"]},
  {"block_key": "b6", "text": "The ash did not stay in the strait. It circled the planet, and in 1884 global temperatures fell by about 1.2 degrees, while sunsets turned red over cities that had never heard the island's name.", "claim_ids": ["c5"]}]},
 {"chapter_key": "return", "blocks": [
  {"block_key": "b7", "text": "The island that vanished did not stay gone. In 1927 a new cone, Anak Krakatau, broke the surface inside the old caldera. In 2018 part of it collapsed, and the tsunami that followed killed 437 people. So the question from Rodrigues still stands today: the guns nobody could find are still loaded.", "claim_ids": ["c6"]}]},
]

ARCHITECTURE = {
    "premise": "An island warned for three months and nobody left.",
    "central_question": "Why did nobody leave Krakatoa?",
}


def block(key, text, claims=()):
    return {"block_key": key, "text": text, "claim_ids": list(claims)}


# ---- Trevizo: the failures the editor's review listed, reproduced.
TREVIZO_CLAIMS = [
    claim(1, "The autopsy found the newborn died of asphyxia and ruled the death a homicide."),
    claim(2, "Police arrested Alexee Trevizo in May 2023 and prosecutors charged her with first-degree murder and tampering with evidence.", kind="allegation"),
    claim(3, "A district judge ruled that statements Trevizo made to hospital staff were protected by privilege and could not be used at trial."),
    claim(4, "In July 2025 the New Mexico Supreme Court reversed part of the privilege ruling and allowed some statements to be used."),
    claim(5, "In November 2025 the defence filed a motion asking the court to dismiss the charges.", kind="allegation"),
    claim(6, "Trevizo gave birth in a bathroom at Artesia General Hospital on January 27, 2023."),
]
TREVIZO_CHAPTERS = [
    {"chapter_key": "c1", "blocks": [
        block("t1", "Court records show that on January 27, 2023, Alexee Trevizo gave birth in a bathroom at Artesia General Hospital. Court records show the autopsy found the newborn died of asphyxia and ruled the death a homicide.", ["c6", "c1"]),
        block("t2", "According to reports, police arrested Alexee Trevizo in May 2023, and prosecutors charged her with first-degree murder and tampering with evidence.", ["c2"]),
    ]},
    {"chapter_key": "c2", "blocks": [
        block("t3", "Official records show the autopsy found the newborn died of asphyxia, and the death was ruled a homicide. Police arrested Alexee Trevizo in May 2023 and prosecutors charged her with first-degree murder and tampering with evidence.", ["c1", "c2"]),
        block("t4", "Court documents reveal a district judge ruled that statements Trevizo made to hospital staff were protected by privilege and could not be used at trial.", ["c3"]),
    ]},
    {"chapter_key": "c3", "blocks": [
        block("t5", "In November 2025 the charges were dismissed after the Supreme Court decision. The files indicate a district judge ruled that the statements Trevizo made to hospital staff were protected by privilege and could not be used at trial.", ["c5", "c3"]),
        block("t6", "Court records show that in July 2025 the New Mexico Supreme Court reversed part of the privilege ruling. Alexee Trevizo murdered her baby, and the evidence suggests she knew it.", ["c4"]),
        block("t7", "On January 27, 2023, Alexee Trevizo gave birth in a bathroom at Artesia General Hospital. Only time will tell what happens next?", ["c6"]),
    ]},
]

# ---- Epstein Files: the failures listed for that script, reproduced.
EPSTEIN_CLAIMS = [
    claim(1, "In July 2025 the Department of Justice released a memo saying it found no client list and would release no further files."),
    claim(2, "The FBI paid agents $851,344 in overtime to review the files in March 2025."),
    claim(3, "Matthew Menchel was a federal prosecutor who drafted an early plea proposal in 2007."),
    claim(4, "Darren Indyke and Richard Kahn were co-executors of the Epstein estate."),
    claim(5, "A bill called the Epstein Files Transparency Act was introduced in the House in July 2025.", status="open"),
    claim(6, "In November 2025 the Epstein Files Transparency Act was signed into law and the department began releasing records in December 2025."),
]
EPSTEIN_CHAPTERS = [
    {"chapter_key": "e1", "blocks": [
        block("e1", "Have you ever wondered what is inside the files? In July 2025 the Department of Justice released a memo saying it found no client list and would release no further files.", ["c1"]),
        block("e2", "The FBI paid agents $851,344 in overtime to review the files in March 2025. claim_id 7f3c2a10-9b1d-4e2f-8a6b-1c2d3e4f5a6b [source: DOJ memo] confidence: 0.82", ["c2"]),
    ]},
    {"chapter_key": "e2", "blocks": [
        block("e3", "In July 2025 the Department of Justice released a memo that said it found no client list and that it would release no further files. Matthew Menchel was a federal prosecutor who drafted an early plea proposal in 2007. A bill called the Epstein Files Transparency Act was introduced in the House in July 2025.", ["c1", "c3", "c5"]),
        block("e4", "Darren Indyke and Richard Kahn were co-executors of the Epstein estate.The overtime bill came to $851,344 for the FBI agents who reviewed the files the the files in March 2025.", ["c4", "c2"]),
    ]},
    {"chapter_key": "e3", "blocks": [
        block("e5", "Matthew Menchel, a federal prosecutor, drafted an early plea proposal in 2007. Darren Indyke and Richard Kahn, the co-executors of the Epstein estate, appeared in the files, which proves they were involved in the scheme.", ["c3", "c4"]),
        block("e6", "The Epstein Files Transparency Act was introduced in the House in July 2025. A bill called the Epstein Files Transparency Act was introduced in the House in July 2025, and that is where the story ends.", ["c5"]),
    ]},
]
