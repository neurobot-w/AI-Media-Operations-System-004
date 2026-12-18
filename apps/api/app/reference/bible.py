# ruff: noqa: E501
"""The NEURO DOCUMENTARY EDITING STYLE BIBLE: several references, two layers.

Layer 1 (``global_style``) holds the rules that every documentary follows: values the
references agree on. Layer 2 (``documentary_direction``) holds what is decided for
each documentary: values on which the references differ (a range, not a rule), and
choices that come from the script (subject, palette accent, motifs, music moods).

Every value keeps its basis apart: ``measured`` (computed from decoded frames or
audio), ``inferred`` (a judgement from measurements), ``default`` (not observable in
any reference; the house value) and ``human_edited``. Nothing is promoted from one
basis to another.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

from app.reference.profile import HOUSE_DEFAULTS, PROFILE_SCHEMA, _flatten

BASIS = {"observed": "measured", "inferred": "inferred", "edited": "human_edited"}
PER_DOCUMENTARY = [  # noqa: E501
    {"choice": "subject and thesis", "decided_by": "the approved script"},
    {"choice": "palette accent and recurring motif", "decided_by": "creative brief from the script"},
    {"choice": "music mood per chapter, including silence", "decided_by": "music plan from the script"},
    {"choice": "which shots are archive, footage, 2D graphics or 3D", "decided_by": "section storyboard"},
    {"choice": "narration voice", "decided_by": "the production's voice setting"},
    {"choice": "every asset shown", "decided_by": "visual research under the rights policy"},
]  # fmt: skip


def _get(tree: dict[str, Any], path: str) -> Any:
    node: Any = tree
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _set(tree: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    node = tree
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def _mean(values: list[Any], weights: list[float]) -> Any:
    total = sum(weights) or 1.0
    first = values[0]
    if isinstance(first, bool):
        return sum(w for v, w in zip(values, weights, strict=True) if v) / total >= 0.5
    if isinstance(first, int | float):
        mean = sum(float(v) * w for v, w in zip(values, weights, strict=True)) / total
        return int(round(mean)) if all(isinstance(v, int) for v in values) else round(mean, 4)
    if isinstance(first, dict):
        keys = [k for k in first if all(isinstance(v, dict) and k in v for v in values)]
        return {k: _mean([v[k] for v in values], weights) for k in keys}
    if (
        isinstance(first, list)
        and all(isinstance(v, list) and len(v) == len(first) for v in values)
        and all(isinstance(x, int | float) for v in values for x in v)
    ):
        return [_mean([v[i] for v in values], weights) for i in range(len(first))]
    return copy.deepcopy(first)


def _agree(values: list[Any]) -> bool:
    first = values[0]
    if isinstance(first, (bool, str)):
        return all(v == first for v in values)
    if isinstance(first, int | float):
        low, high = min(map(float, values)), max(map(float, values))
        return high - low <= max(0.35 * max(abs(high), abs(low)), 0.08)
    if isinstance(first, dict):
        return all(_agree([v.get(k, 0) for v in values]) for k in first)
    return all(v == first for v in values)


def _merge_observed(blocks: list[dict[str, Any]], weights: list[float]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in blocks[0].items():
        rest = [b.get(key) for b in blocks]
        if any(r is None for r in rest):
            continue
        if isinstance(value, dict):
            if all(isinstance(r, dict) for r in rest):
                out[key] = _merge_observed(rest, weights)
        elif isinstance(value, bool):
            out[key] = all(rest)
        elif isinstance(value, int | float) and all(isinstance(r, int | float) for r in rest):
            out[key] = round(sum(float(r) * w for r, w in zip(rest, weights, strict=True))
                             / (sum(weights) or 1.0), 4)  # fmt: skip
        elif isinstance(value, list):
            merged: list[Any] = []
            for r in rest:
                merged += [x for x in r if x not in merged]
            out[key] = merged[:12]
        else:
            out[key] = value
    return out


def combine(references: list[dict[str, Any]], *, name: str, version: int = 1) -> dict[str, Any]:
    """One bible from several analysed references.

    ``references`` are ``{"title", "profile", "profile_id", "missing_analyses"}``; each
    profile is the output of ``profile.build_profile`` (possibly human-edited).
    """
    if not references:
        raise ValueError("A style bible needs at least one analysed reference.")
    profiles = [r["profile"] for r in references]
    weights = [float((p.get("observed") or {}).get("interval_seconds") or 1.0) for p in profiles]
    params: dict[str, Any] = copy.deepcopy(HOUSE_DEFAULTS)
    provenance: dict[str, str] = {}
    rules: list[dict[str, Any]] = []
    varies: list[dict[str, Any]] = []
    for key in _flatten(HOUSE_DEFAULTS):
        seen = [
            {
                "reference": r["title"],
                "value": _get(p, key),
                "basis": BASIS.get((p.get("provenance") or {}).get(key, "default"), "default"),
                "weight": w,
            }
            for r, p, w in zip(references, profiles, weights, strict=True)
            if _get(p, key) is not None
        ]
        if not seen:
            provenance[key] = "default"
            continue
        for basis in ("human_edited", "measured", "inferred", "default"):
            chosen = [s for s in seen if s["basis"] == basis]
            if chosen:
                break
        if basis == "human_edited":
            value = copy.deepcopy(chosen[-1]["value"])
        elif basis == "default":
            value = copy.deepcopy(_get(HOUSE_DEFAULTS, key))
        else:
            value = _mean([s["value"] for s in chosen], [s["weight"] for s in chosen])
        consistent = basis in {"default", "human_edited"} or _agree([s["value"] for s in chosen])
        _set(params, key, value)
        provenance[key] = {"measured": "observed", "human_edited": "edited"}.get(basis, basis)
        row = {
            "rule": key,
            "value": value,
            "basis": basis,
            "references_supporting": len(chosen) if basis != "default" else 0,
            "references_total": len(references),
            "consistent_across_references": consistent,
            "per_reference": [
                {"reference": s["reference"], "value": s["value"], "basis": s["basis"]}
                for s in seen
            ],
        }
        (rules if consistent else varies).append(row)
    missing = [
        {"reference": r["title"], "missing": list(r.get("missing_analyses") or [])}
        for r in references
    ]
    observed = _merge_observed([p.get("observed") or {} for p in profiles], weights)
    observed["interval_seconds"] = round(sum(weights), 3)
    observed["limitations"] = [
        f"{r['title']}: {x}"
        for r, p in zip(references, profiles, strict=True)
        for x in (p.get("observed") or {}).get("limitations") or []
    ]
    return {
        "schema": PROFILE_SCHEMA,
        "kind": "style_bible",
        "name": name,
        "version": version,
        "generated_at": datetime.now(UTC).isoformat(),
        "source": {
            "input_kind": "combined_references",
            "references": [
                {
                    "title": r["title"],
                    "profile_id": r.get("profile_id"),
                    "sha256": (p.get("source") or {}).get("sha256"),
                    "interval_seconds": (p.get("observed") or {}).get("interval_seconds"),
                    "frames_measured": (p.get("observed") or {}).get("frames_measured"),
                    "shots": ((p.get("observed") or {}).get("shots") or {}).get("count"),
                }
                for r, p in zip(references, profiles, strict=True)
            ],
        },
        "observed": observed,
        **params,
        "provenance": provenance,
        "layers": {
            "global_style": {
                "description": "Rules every documentary follows. Measured rules are averages "
                "weighted by analysed duration; a rule is global only where the references "
                "agree.",
                "rules": rules,
            },
            "documentary_direction": {
                "description": "Decided for each documentary. Where the references differ, "
                "the renderer uses the weighted value as a starting point and a production "
                "may choose within the observed range.",
                "varies_between_references": varies,
                "decided_per_documentary": PER_DOCUMENTARY,
            },
        },
        "missing_analyses": missing,
        "notes": [
            "Values with basis 'default' were not observable in any reference and are the "
            "house values; they are not claims about the references.",
            "The references are used for analysis only; none of their footage, voice or "
            "music is reused.",
        ],
    }


def _show(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{k} {_show(v)}" for k, v in value.items())
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def markdown(bible: dict[str, Any]) -> str:
    layers = bible["layers"]
    lines = [
        f"# NEURO DOCUMENTARY EDITING STYLE BIBLE — {bible['name']} (v{bible['version']})",
        "",
        "Basis of every value: **measured** (computed from the decoded video and audio), "
        "**inferred** (a judgement from measurements), **default** (not observable; house "
        "value), **human_edited**.",
        "",
        "## References studied",
        "",
        "| Reference | Analysed | Frames measured | Shots |",
        "|---|---|---|---|",
    ]
    for ref in bible["source"]["references"]:
        lines.append(
            f"| {ref['title']} | {ref['interval_seconds'] or 0:.0f} s | "
            f"{ref['frames_measured'] or 'not recorded'} | {ref['shots'] or 'not recorded'} |"
        )
    lines += ["", "## Layer 1 — global style rules", "", layers["global_style"]["description"], "",
              "| Rule | Value | Basis | Supported by | Per reference |", "|---|---|---|---|---|"]  # fmt: skip
    for row in layers["global_style"]["rules"]:
        per = "; ".join(
            f"{p['reference']}: {_show(p['value'])} ({p['basis']})" for p in row["per_reference"]
        )  # noqa: E501
        lines.append(
            f"| `{row['rule']}` | {_show(row['value'])} | {row['basis']} | "
            f"{row['references_supporting']}/{row['references_total']} | {per} |"
        )
    direction = layers["documentary_direction"]
    lines += ["", "## Layer 2 — creative direction per documentary", "",
              direction["description"], "", "### Where the references differ", ""]  # fmt: skip
    if direction["varies_between_references"]:
        lines += ["| Parameter | Starting value | Basis | Per reference |", "|---|---|---|---|"]
        for row in direction["varies_between_references"]:
            per = "; ".join(f"{p['reference']}: {_show(p['value'])}" for p in row["per_reference"])
            lines.append(f"| `{row['rule']}` | {_show(row['value'])} | {row['basis']} | {per} |")
    else:
        lines.append("The references agree on every measured parameter.")
    lines += ["", "### Decided from each script", ""]
    lines += [
        f"- **{c['choice']}** — {c['decided_by']}" for c in direction["decided_per_documentary"]
    ]
    lines += ["", "## Analyses that could not be run", ""]
    gaps = [m for m in bible["missing_analyses"] if m["missing"]]
    if gaps:
        for gap in gaps:
            lines += [f"- **{gap['reference']}**"] + [f"  - {_show(x)}" for x in gap["missing"]]
    else:
        lines.append("None recorded.")
    lines += ["", "## Limitations", ""]
    lines += [f"- {x}" for x in bible["observed"].get("limitations") or ["None recorded."]]
    return "\n".join(lines) + "\n"
