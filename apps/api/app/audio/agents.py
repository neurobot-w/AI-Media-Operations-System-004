from __future__ import annotations

import hashlib
import re
from typing import Any, cast

COMMON_AUDITION_TEXT = (
    "History is not a straight line. On 28 June 1914, one carefully documented decision "
    "changed the course of an already fragile diplomatic crisis. Across the Indian Ocean, "
    "communities, institutions, and ordinary people experienced that change in different ways. "
    "This account distinguishes what the record shows from what remains uncertain."
)

_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_SMALL_NUMBERS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = [
    "zero",
    "ten",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
]
_ORDINALS = [
    "zeroth",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
]
_ORDINAL_TENS = [
    "zeroth",
    "tenth",
    "twentieth",
    "thirtieth",
    "fortieth",
    "fiftieth",
    "sixtieth",
    "seventieth",
    "eightieth",
    "ninetieth",
]
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _under_thousand(value: int) -> str:
    if value < 20:
        return _SMALL_NUMBERS[value]
    if value < 100:
        tens, remainder = divmod(value, 10)
        return (
            _TENS[tens * 10 // 10]
            if not remainder
            else f"{_TENS[tens]}-{_SMALL_NUMBERS[remainder]}"
        )
    hundreds, remainder = divmod(value, 100)
    result = f"{_SMALL_NUMBERS[hundreds]} hundred"
    return result if remainder == 0 else f"{result} {_under_thousand(remainder)}"


def number_words(value: int) -> str:
    """Speak integers from 0 to 999,999 without changing their numeric value."""
    if value < 0 or value > 999_999:
        raise ValueError("Number-to-speech conversion supports integers through 999,999.")
    if value < 1000:
        return _under_thousand(value)
    thousands, remainder = divmod(value, 1000)
    prefix = f"{_under_thousand(thousands)} thousand"
    return prefix if not remainder else f"{prefix} {_under_thousand(remainder)}"


def ordinal_words(value: int) -> str:
    if not 1 <= value <= 31:
        raise ValueError("Date ordinals must be in the range 1 through 31.")
    if value < 20:
        return _ORDINALS[value]
    tens, remainder = divmod(value, 10)
    return _ORDINAL_TENS[tens] if not remainder else f"{_TENS[tens]}-{_ORDINALS[remainder]}"


def spoken_year(value: int) -> str:
    if value < 1000 or value > 2099:
        return number_words(value)
    if value == 2000:
        return "two thousand"
    if value < 2000:
        first, last = divmod(value, 100)
        if last == 0:
            return f"{number_words(first)} hundred"
        if last < 10:
            return f"{number_words(first)} oh {_SMALL_NUMBERS[last]}"
        return f"{number_words(first)} {number_words(last)}"
    if value < 2010:
        return f"two thousand {number_words(value - 2000)}"
    return f"twenty {number_words(value - 2000)}"


class AudioDirectorAgent:
    """Deterministic original sonic-identity planner; it never imitates named creators."""

    version = "phase6-audio-director-v1"

    def generate_style_bible(
        self,
        *,
        title: str,
        subject: str,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        preferences = preferences or {}
        niche_context = " ".join(str(preferences.get("niche_context", "")).split())[:600]
        default_identity = "Measured documentary clarity with a subtle sonic signature."
        if niche_context:
            default_identity = f"{default_identity} Tuned for {niche_context}."
        identity = str(preferences.get("identity", default_identity))[:500]
        narration = str(
            preferences.get(
                "narration_character",
                "Intimate, composed, intelligible, and evidence-led; allow silence "
                "around consequential facts.",
            )
        )[:900]
        music = str(
            preferences.get(
                "music_direction",
                "Original, instrumental textures described by tempo, mood, "
                "arrangement, and function; "
                "avoid melody or arrangement references to named artists or scores.",
            )
        )[:1200]
        sound = str(
            preferences.get(
                "sound_design_direction",
                "Sparse, plausible, source-aware sound design; label reconstructions "
                "as illustrative and "
                "never present generated effects as archival recordings.",
            )
        )[:1000]
        return {
            "title": title[:500],
            "subject": subject[:1200],
            "audience_context": niche_context,
            "identity": identity,
            "narration": {
                "character": narration,
                "delivery": (
                    "Measured pace, clean sentence endings, restrained emphasis, no impersonation."
                ),
                "target_words_per_minute": int(preferences.get("target_words_per_minute", 132)),
                "consistency_rule": (
                    "One approved voice profile and model for the complete project."
                ),
            },
            "music": {
                "direction": music,
                "instrumental_only_by_default": True,
                "silence_is_a_valid_choice": True,
                "originality_rule": (
                    "Do not imitate named artists, composers, recordings, or soundtracks."
                ),
            },
            "sound_effects": {
                "direction": sound,
                "intensity": (
                    "Restrained; use only when it clarifies place, material, or transition."
                ),
                "historical_integrity": (
                    "Generated effects are cinematic reconstruction, not archival evidence."
                ),
            },
            "ambience": {
                "philosophy": (
                    "Use an ambience bed only when it adds location or continuity; "
                    "avoid constant noise."
                ),
                "looping": "Crossfade loop boundaries and retain an unprocessed source.",
            },
            "transitions": (
                "Use quiet edits, short designed fades, or silence; avoid repetitive "
                "risers and impacts."
            ),
            "mixing": {
                "presentation": "stereo",
                "dialogue_priority": (
                    "Narration is the intelligibility anchor; music ducks only when needed."
                ),
                "dynamic_range": (
                    "Preserve contrast; do not apply aggressive loudness processing to stems."
                ),
                "mastering": (
                    "Configurable measured loudness and true-peak pass on the completed "
                    "programme mix."
                ),
            },
            "dynamic_progression": [
                "Open with a distinct but restrained cue.",
                "Leave space for source details and complex names.",
                "Build only where the approved narrative supports a change in intensity.",
                "Resolve with space rather than a forced musical button.",
            ],
            "reference_parameters": {
                "default_sample_rate_hz": 48000,
                "default_master_bit_depth": 24,
                "default_channels": 2,
                "preferred_narration_processing": (
                    "high-pass and gentle compression; preserve the source"
                ),
            },
            "export_configuration": {
                "master": "PCM WAV, 48 kHz, 24-bit stereo by default; user-configurable",
                "preview": "MP3 preview only when the installed FFmpeg encoder supports it",
                "stems": ["narration", "music", "sound_effects", "ambience"],
            },
            "originality_note": (
                "Create an original NEURO DOCUMENTARY sonic identity. Do not copy "
                "a production company, "
                "composer, artist, recognizable score, or signature sound."
            ),
            "agent_version": self.version,
        }


class VoiceCastingAndDirectionAgent:
    """Ranks only declared provider metadata and makes uncertainty explicit."""

    version = "phase6-voice-casting-v1"

    @staticmethod
    def evaluate_voice(
        candidate: dict[str, Any], *, language: str = "en", accent: str = "unspecified"
    ) -> dict[str, Any]:
        labels = candidate.get("labels")
        labels = labels if isinstance(labels, dict) else {}
        candidate_language = str(candidate.get("language", labels.get("language", ""))).casefold()
        candidate_accent = str(candidate.get("accent", labels.get("accent", ""))).casefold()
        score = 0.0
        reasons: list[str] = []
        if candidate_language and candidate_language == language.casefold():
            score += 0.5
            reasons.append("Provider metadata matches the requested language.")
        elif candidate_language:
            reasons.append("Provider metadata does not match the requested language.")
        else:
            reasons.append("Language suitability is unverified by provider metadata.")
        if accent != "unspecified" and candidate_accent:
            if accent.casefold() in candidate_accent:
                score += 0.25
                reasons.append("Provider metadata matches the requested accent.")
            else:
                reasons.append("Provider metadata does not match the requested accent.")
        elif accent != "unspecified":
            reasons.append("Accent suitability is unverified by provider metadata.")
        # No acoustic assessment is claimed until an actual audition has been heard.
        return {
            "voice_id": str(candidate.get("voice_id", candidate.get("id", ""))),
            "fit_score": round(score, 2),
            "metadata_reasons": reasons,
            "acoustic_quality": "not_assessed_listen_to_audition",
            "human_audition_required": True,
            "agent_version": VoiceCastingAndDirectionAgent.version,
        }


class PronunciationAndNarrationPreparationAgent:
    """Prepares speakable text while retaining source wording and stable Phase 4 IDs."""

    version = "phase6-pronunciation-prep-v1"
    _iso_date = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})-(0?[1-9]|1[0-2])-(0?[1-9]|[12][0-9]|3[01])\b")
    _month_first = re.compile(
        r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),?\s+(1[0-9]{3}|20[0-9]{2})\b",
        re.IGNORECASE,
    )
    _day_first = re.compile(
        r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(1[0-9]{3}|20[0-9]{2})\b",
        re.IGNORECASE,
    )
    _bare_date_year = re.compile(
        r"\b(in|by|during|since|from|year)\s+(1[0-9]{3}|20[0-9]{2})\b", re.I
    )
    _sentence_split = re.compile(r"(?<=[.!?])\s+(?=[\"'“‘(\[]*[A-Z0-9])")

    @classmethod
    def prepare_text(
        cls, original_text: str, pronunciations: list[dict[str, Any]]
    ) -> tuple[str, list[dict[str, str]]]:
        text = original_text.strip()
        transformations: list[dict[str, str]] = []

        def replace_date(match: re.Match[str], *, day_first: bool) -> str:
            if day_first:
                day, month, year = int(match.group(1)), match.group(2), int(match.group(3))
                spoken = f"the {ordinal_words(day)} of {month}, {spoken_year(year)}"
            else:
                month, day, year = match.group(1), int(match.group(2)), int(match.group(3))
                spoken = f"{month} {ordinal_words(day)}, {spoken_year(year)}"
            transformations.append(
                {"source": match.group(0), "spoken": spoken, "rule": "calendar_date"}
            )
            return spoken

        def replace_iso(match: re.Match[str]) -> str:
            year, month, day = (int(value) for value in match.groups())
            if not 1 <= day <= 31:
                return match.group(0)
            month_name = _MONTHS[month - 1]
            spoken = f"the {ordinal_words(day)} of {month_name}, {spoken_year(year)}"
            transformations.append(
                {"source": match.group(0), "spoken": spoken, "rule": "iso_calendar_date"}
            )
            return spoken

        text = cls._iso_date.sub(replace_iso, text)
        text = cls._month_first.sub(lambda match: replace_date(match, day_first=False), text)
        text = cls._day_first.sub(lambda match: replace_date(match, day_first=True), text)

        def replace_year(match: re.Match[str]) -> str:
            spoken = f"{match.group(1)} {spoken_year(int(match.group(2)))}"
            transformations.append(
                {"source": match.group(0), "spoken": spoken, "rule": "contextual_year"}
            )
            return spoken

        text = cls._bare_date_year.sub(replace_year, text)
        for item in sorted(
            pronunciations, key=lambda row: len(str(row.get("term", ""))), reverse=True
        ):
            if item.get("status") != "approved":
                continue
            term = str(item.get("term", "")).strip()
            spoken = str(item.get("spoken_form", "")).strip()
            if not term or not spoken:
                continue
            pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
            replacement = spoken.replace("\\", "\\\\")
            text, count = pattern.subn(replacement, text)
            if count:
                transformations.append(
                    {"source": term, "spoken": spoken, "rule": "approved_lexicon"}
                )
        return text, transformations

    @classmethod
    def segment_text(cls, text: str, max_characters: int) -> list[str]:
        if max_characters < 50:
            raise ValueError("Speech chunk limit must be at least 50 characters.")
        sentences = [
            part.strip() for part in cls._sentence_split.split(text.strip()) if part.strip()
        ]
        chunks: list[str] = []
        current = ""
        for sentence in sentences or [text.strip()]:
            if len(sentence) <= max_characters:
                candidate = f"{current} {sentence}".strip()
                if current and len(candidate) > max_characters:
                    chunks.append(current)
                    current = sentence
                else:
                    current = candidate
                continue
            if current:
                chunks.append(current)
                current = ""
            words = sentence.split()
            partial = ""
            for word in words:
                candidate = f"{partial} {word}".strip()
                if partial and len(candidate) > max_characters:
                    chunks.append(partial)
                    partial = word
                else:
                    partial = candidate
            if partial:
                current = partial
        if current:
            chunks.append(current)
        return chunks

    @classmethod
    def suggest_pronunciations(cls, text: str, *, language: str = "en") -> list[dict[str, str]]:
        candidates: dict[str, str] = {}
        sentence_start = True
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            tokens = re.findall(
                r"\b[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]*(?:\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]*){0,2}\b", sentence
            )
            for token in tokens:
                if sentence_start and token == sentence.split(maxsplit=1)[0].strip("\"'“‘(["):
                    continue
                normalized = re.sub(r"\s+", " ", token).strip()
                if len(normalized) < 3 or normalized.casefold() in {
                    "the",
                    "this",
                    "that",
                    "when",
                    "what",
                }:
                    continue
                candidates.setdefault(normalized.casefold(), normalized)
            sentence_start = False
        return [
            {
                "term": term,
                "term_normalized": normalized,
                "spoken_form": "",
                "phonetic": "",
                "ipa": "",
                "language": language,
                "context": (
                    "Detected as a capitalized name or place; pronunciation needs human validation."
                ),
                "validation_note": "No pronunciation has been inferred from spelling.",
                "status": "needs_review",
            }
            for normalized, term in sorted(candidates.items())
        ]


# What a chapter's words ask of the music: (words to look for, mood, search words,
# instruments, intensity, tempo range). ``None`` as the mood means no music at all.
_MoodRow = tuple[tuple[str, ...], str | None, str, tuple[str, ...], float, int, int]
MUSIC_MOODS: tuple[_MoodRow, ...] = (
    (
        ("death", "died", "dies", "funeral", "grief", "mourn", "massacre", "buried", "burial",
         "killed", "executed", "tragedy", "famine"),
        None, "", (), 0.0, 0, 0,
    ),
    (
        ("conflict", "war", "fight", "arrest", "danger", "threat", "crisis", "betray", "tension",
         "turning point", "uprising", "rebellion", "emergency", "prison", "detain", "collapse"),
        "restrained tension", "tense suspense underscore",
        ("low strings", "muted pulse", "distant percussion"), 0.42, 66, 96,
    ),
    (
        ("victory", "independence", "freedom", "celebrat", "triumph", "summit", "flag", "won ",
         "champion", "record", "first to", "breakthrough", "liberat"),
        "quiet triumph", "uplifting inspiring orchestral",
        ("warm strings", "soft brass", "light percussion"), 0.46, 76, 104,
    ),
    (
        ("mystery", "secret", "question", "investigat", "evidence", "unknown", "reveal",
         "rumour", "hidden", "puzzle"),
        "quiet curiosity", "mysterious minimal underscore",
        ("plucked strings", "soft piano", "analog texture"), 0.3, 60, 84,
    ),
    (
        ("discover", "mountain", "journey", "climb", "explor", "expedition", "ocean", "space",
         "voyage", "landscape", "frontier"),
        "open wonder", "ambient atmospheric cinematic",
        ("airy pads", "slow strings", "soft bells"), 0.34, 58, 80,
    ),
    (
        ("legacy", "remember", "memory", "later years", "childhood", "born", "family", "home",
         "village", "school", "retire", "resolution", "diplomacy", "today"),
        "warm reflection", "calm piano reflective",
        ("felt piano", "soft strings", "gentle guitar"), 0.26, 56, 78,
    ),
)  # fmt: skip
_MOOD_ORDER = [row[1] for row in MUSIC_MOODS if row[1]]


def music_plan(text: str, *, index: int, count: int, previous: str | None) -> dict[str, Any] | None:
    """The music one chapter asks for, or ``None`` when it should play without any.

    The chapter's own words choose the mood. A chapter about loss plays in silence, a
    plain middle chapter with nothing to underline lets the narration breathe, and no
    two neighbouring chapters carry the same mood.
    """
    lowered = f" {text.casefold()} "
    scored = [
        (sum(lowered.count(word) for word in row[0]), -position, row)
        for position, row in enumerate(MUSIC_MOODS)
    ]
    hits, _, row = max(scored)
    edge = index == 0 or index == count - 1
    if hits == 0:
        if not edge and index % 2 == 0:
            return None
        row = next(
            r
            for r in MUSIC_MOODS
            if r[1]
            == ("quiet curiosity" if index == 0 else "warm reflection" if edge else "open wonder")
        )
    if row[1] is None:
        return None
    if row[1] == previous:
        # Same mood twice running: take the next strongest, or the next in the list.
        others = [s for s in sorted(scored, reverse=True) if s[2][1] not in {None, previous}]
        if others and others[0][0] > 0:
            row = others[0][2]
        else:
            at = (_MOOD_ORDER.index(previous) + 1 + index) % len(_MOOD_ORDER)
            name = _MOOD_ORDER[at] if _MOOD_ORDER[at] != previous else _MOOD_ORDER[at - 1]
            row = next(r for r in MUSIC_MOODS if r[1] == name)
    _, mood, query, instruments, intensity, tempo_min, tempo_max = row
    return {
        "mood": mood,
        "query": query,
        "instrumentation": list(instruments),
        "intensity": intensity,
        "tempo_min": tempo_min,
        "tempo_max": tempo_max,
    }


class MusicCompositionAndLibraryAgent:
    """Creates restrained original cue briefs; it never requests artist or score imitation.

    Music is a decision per chapter, not a blanket: each chapter gets the mood its own
    words ask for, some chapters get none, and neighbours never share a mood.
    """

    version = "phase6-music-cue-planner-v2"

    def plan(
        self, chapters: list[dict[str, Any]], scenes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        scene_by_chapter: dict[str, list[dict[str, Any]]] = {}
        for scene in scenes:
            scene_by_chapter.setdefault(str(scene.get("chapter_id", "")), []).append(scene)
        cues: list[dict[str, Any]] = []
        cursor = 0.0
        previous: str | None = None
        for index, chapter in enumerate(chapters):
            duration = max(0.0, float(chapter.get("estimated_duration_seconds", 0)))
            chapter_scenes = scene_by_chapter.get(str(chapter.get("id", "")), [])
            text = " ".join(
                [str(chapter.get("title", "")), str(chapter.get("purpose", ""))]
                + [
                    f"{scene.get('title', '')} {scene.get('purpose', '')} "
                    f"{scene.get('visual_intention', '')}"
                    for scene in chapter_scenes
                ]
            )
            choice = (
                music_plan(text, index=index, count=len(chapters), previous=previous)
                if duration > 0
                else None
            )
            if choice is None:
                previous = None
                cursor += duration
                continue
            mood = previous = str(choice["mood"])
            instruments = ", ".join(choice["instrumentation"])
            cue_key = f"chapter-{chapter.get('order_index', index):02d}-music"
            cues.append(
                {
                    "cue_key": cue_key,
                    "chapter_id": str(chapter["id"]),
                    "scene_id": str(chapter_scenes[0]["id"]) if chapter_scenes else None,
                    "order_index": index,
                    "cue_type": "music",
                    "purpose": (
                        f"Original, optional cue for {chapter.get('title', 'chapter')}; "
                        "leave room for narration and source detail. "
                        f"[mood: {mood}; search: {choice['query']}]"
                    ),
                    "mood": mood,
                    "intensity": choice["intensity"],
                    "tempo_min": choice["tempo_min"],
                    "tempo_max": choice["tempo_max"],
                    "instrumentation": choice["instrumentation"],
                    "generation_prompt": (
                        f"Create original instrumental documentary underscore for {mood}. "
                        f"{instruments.capitalize()}; slow evolving arrangement, no lyrics, "
                        "no famous melodies, no imitation of named artists or existing "
                        "scores, leave dynamic space for clear spoken narration."
                    ),
                    "start_seconds": cursor,
                    "end_seconds": cursor + duration,
                }
            )
            cursor += duration
        return cues


class SoundEffectsAndAmbienceAgent:
    """Plans source-aware ambience/effects with explicit reconstruction labels."""

    version = "phase6-sound-design-v1"

    def plan(self, scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cues: list[dict[str, Any]] = []
        for index, scene in enumerate(scenes):
            searchable = " ".join(
                str(scene.get(key, ""))
                for key in ("title", "purpose", "visual_intention", "visual_category")
            ).casefold()
            category = str(scene.get("visual_category", "")).casefold()
            if any(word in searchable for word in ("archive", "letter", "record", "document")):
                cue_type = "sfx"
                mood = "quiet paper handling; illustrative, not an original archive recording"
                text = (
                    "A soft, close paper movement and single page turn, restrained "
                    "documentary Foley, no voices."
                )
            elif any(word in searchable for word in ("sea", "ocean", "coast", "harbour", "river")):
                cue_type = "ambience"
                mood = "low, continuous water ambience"
                text = (
                    "A low, steady coastal water ambience designed to loop cleanly, "
                    "no identifiable voices or music."
                )
            elif any(word in searchable for word in ("city", "street", "crowd", "market")):
                cue_type = "ambience"
                mood = "subtle distant public-space texture"
                text = (
                    "Subtle distant public-space ambience with indistinct crowd "
                    "texture, no intelligible speech."
                )
            elif category in {"map", "chart", "data", "timeline"}:
                cue_type = "sfx"
                mood = "soft transition texture"
                text = (
                    "A very restrained short tonal transition, no impact, no claim "
                    "of historical authenticity."
                )
            else:
                continue
            cues.append(
                {
                    "cue_key": f"scene-{index + 1:03d}-{cue_type}",
                    "chapter_id": str(scene.get("chapter_id", "")) or None,
                    "scene_id": str(scene["id"]),
                    "order_index": index,
                    "cue_type": cue_type,
                    "purpose": (
                        f"Optional, low-intensity support for {scene.get('title', 'scene')}; "
                        "silence remains acceptable."
                    ),
                    "mood": mood,
                    "intensity": 0.16,
                    "tempo_min": None,
                    "tempo_max": None,
                    "instrumentation": [],
                    "generation_prompt": text,
                    "start_seconds": 0.0,
                    "end_seconds": float(scene.get("estimated_duration_seconds", 0) or 0),
                }
            )
        return cues


class NarrationGenerationAgent:
    """Provider-neutral orchestration for a prepared narration block."""

    version = "phase6-narration-generation-v1"

    async def generate(
        self, provider: Any, *, text: str, profile: dict[str, Any], performance_notes: str
    ) -> Any:
        if not text.strip():
            raise ValueError("Narration text is empty.")
        return await provider.synthesize(
            text=text,
            voice_id=str(profile["voice_id"]),
            model_id=str(profile["model_id"]),
            language=str(profile.get("language", "en")),
            parameters=dict(profile.get("provider_parameters", {})),
            instructions=performance_notes or str(profile.get("performance_direction", "")),
            include_timestamps=bool(profile.get("request_timestamps", True)),
        )


class AudioEngineeringAndMixingAgent:
    """Runs deterministic FFmpeg processing; it does not substitute prose for a mix."""

    version = "phase6-audio-engineering-v1"

    def __init__(self, processor: Any) -> None:
        self.processor = processor

    def process_narration(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return cast(dict[str, Any], self.processor.process_narration(*args, **kwargs))

    def mix_project(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return cast(dict[str, Any], self.processor.mix_project(*args, **kwargs))


class AudioQualityAndRightsAgent:
    """Validates file measurements and rights metadata while requiring human listening review."""

    version = "phase6-audio-qa-v1"

    @staticmethod
    def inspect_wave(path: str, *, expected_sample_rate: int | None = None) -> dict[str, Any]:
        from app.audio.processing import inspect_pcm_wave

        report = inspect_pcm_wave(path, expected_sample_rate=expected_sample_rate)
        critical = any(item.get("severity") == "critical" for item in report["findings"])
        report.update(
            {
                "status": "needs_correction" if critical else "requires_human_review",
                "reviewer_type": "automated_pcm_signal_checks",
                "limitations": [
                    "Signal measurements cannot assess pronunciation, historical "
                    "interpretation, emotion, or mix aesthetics.",
                    "Transcript comparison requires provider timestamps or a "
                    "configured speech-alignment service.",
                    "Human listening approval remains required before the package can be approved.",
                ],
                "agent_version": AudioQualityAndRightsAgent.version,
            }
        )
        return report

    @staticmethod
    def rights_findings(assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        for asset in assets:
            if asset.get("rights_status") not in {"approved", "licensed", "public_domain"}:
                findings.append(
                    {
                        "severity": "critical",
                        "code": "audio_asset_rights_not_approved",
                        "asset_id": str(asset.get("id", "")),
                        "rights_status": str(asset.get("rights_status", "unknown")),
                    }
                )
            rights = asset.get("rights_record")
            rights = rights if isinstance(rights, dict) else {}
            if (
                rights.get("commercial_use") is not True
                and rights.get("commercial_use_allowed") is not True
            ):
                findings.append(
                    {
                        "severity": "critical",
                        "code": "audio_asset_commercial_rights_unverified",
                        "asset_id": str(asset.get("id", "")),
                    }
                )
        return findings


def stable_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
