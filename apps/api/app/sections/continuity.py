"""What the next section needs to know about the one before it."""

from __future__ import annotations

from typing import Any

from PIL import Image


def palette(path: str, colours: int = 5) -> list[list[int]]:
    """The dominant colours of a frame, most common first."""
    try:
        with Image.open(path) as source:
            small = source.convert("RGB").resize((96, 54))
    except (OSError, ValueError):
        return []
    quantised = small.quantize(colours)
    table = quantised.getpalette() or []
    counts = sorted(quantised.getcolors() or [], reverse=True)
    return [list(table[index * 3 : index * 3 + 3]) for _, index in counts]


def brightness(path: str) -> float | None:
    try:
        with Image.open(path) as source:
            grey = source.convert("L").resize((96, 54))
    except (OSError, ValueError):
        return None
    data = grey.tobytes()
    return round(sum(data) / len(data) / 255, 4)


def snapshot(
    *,
    section_index: int,
    version: int,
    storyboard: dict[str, Any],
    frames: list[str],
    music: list[dict[str, Any]],
    sfx_tail_key: str | None,
    memory: dict[str, Any],
    look: dict[str, Any] | None,
    timeline_tail: dict[str, Any] | None,
    end_seconds: float,
    assets: list[dict[str, Any]],
) -> dict[str, Any]:
    """The continuity record saved when a section is rendered and locked on approval."""
    shots = storyboard["shots"]
    last = shots[-1]
    final_frame = frames[-1] if frames else None
    kinds = storyboard.get("kinds", {})
    cue = music[-1] if music else None
    sentence_open = bool(storyboard.get("continues_into_next"))
    return {
        "section": section_index + 1,
        "version": version,
        "ends_at_seconds": round(end_seconds, 4),
        "ends_at_frame": storyboard["end_frame"],
        "final_frames": frames,
        "final_shot": {
            "shot_id": last["shot_id"],
            "kind": last["kind"],
            "visual_concept": last["visual_concept"],
            "composition": last["composition"],
            "camera": last["camera"],
            "assets": last["assets"],
        },
        "last_visible_subject": (last["assets"][0]["title"] if last["assets"] else last["kind"]),
        "colour_palette": palette(final_frame) if final_frame else [],
        "lighting": {
            "final_frame_brightness": brightness(final_frame) if final_frame else None,
            "note": last["lighting"],
        },
        "camera_at_cut": last["camera"],
        "transition_out": last["transition_out"],
        "music": (
            {
                "cue_id": cue["cue_id"],
                "mood": cue["mood"],
                "continues_into_next_section": cue["continues_into_next_section"],
                "position_in_cue_seconds": cue.get("position_in_cue_at_section_end"),
            }
            if cue
            else {"cue_id": None, "mood": "none"}
        ),
        "ambience": "carried by shot type; none under typography",
        "sfx_tail": sfx_tail_key,
        "narration": {
            "ends_mid_sentence": sentence_open,
            "last_words": " ".join(w["word"] for w in last["word_alignment"][-8:]),
            "open_sentence_index": (timeline_tail or {}).get("index") if sentence_open else None,
            "tone": cue["mood"] if cue else "none",
        },
        "typography_and_grade": look or {"profile": "house"},
        "motifs_used": kinds,
        "shown": dict(memory.get("shown") or {}),
        "used_assets": sorted(set(memory.get("used_assets") or [])),
        "last_3d_template": memory.get("last_3d_template"),
        "shown_titles": list(dict.fromkeys(memory.get("shown_titles") or []))[-400:],
        "shown_hashes": list(dict.fromkeys(memory.get("shown_hashes") or []))[-400:],
        "device_counts": dict(memory.get("device_counts") or {}),
        "shot_count": int(memory.get("shot_count") or 0),
        "last_chapter": memory.get("last_chapter"),
        "text_last_section": bool(memory.get("text_last_section")),
        "colour_votes": list(memory.get("colour_votes") or [0, 0]),
        "composed_count": int(memory.get("composed_count") or 0),
        "composed_pictures": list(memory.get("composed_pictures") or [])[-200:],
        "film_pictures": list(memory.get("film_pictures") or []),
        "assets_in_section": [a["asset_id"] for a in assets if a.get("selected")],
        "unresolved": (
            ["A sentence is in progress: the next section opens on a straight cut."]
            if sentence_open
            else []
        ),
        "setup_for_next": (
            "Continue the sentence in progress on a related picture."
            if sentence_open
            else "Open on a new picture with a dissolve from the final frame."
        ),
    }


def opening_check(previous: dict[str, Any] | None, storyboard: dict[str, Any]) -> dict[str, Any]:
    """How this section picks up from the snapshot before it."""
    if not previous:
        return {"applied": False, "note": "First section: nothing to continue from."}
    first = storyboard["shots"][0]
    repeats = [
        a["asset_id"]
        for shot in storyboard["shots"]
        for a in shot["assets"]
        if a["asset_id"] in set(previous.get("used_assets") or [])
        and not a.get("reused_from_film")  # brought back on purpose, never a mistake
    ]
    return {
        "applied": True,
        "from_section": previous.get("section"),
        "from_version": previous.get("version"),
        "previous_final_shot": previous.get("final_shot", {}).get("shot_id"),
        "opening_transition": first["transition_in"],
        "sentence_carried_over": bool(previous.get("narration", {}).get("ends_mid_sentence")),
        "music_carried_over": bool(previous.get("music", {}).get("continues_into_next_section")),
        "outgoing_frame_used_for_transition": bool(previous.get("final_frames")),
        "repeated_assets": repeats,
    }
