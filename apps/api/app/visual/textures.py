"""Free PBR textures for the Blender shots, from Poly Haven and ambientCG.

Both libraries publish their textures under CC0 (no attribution required, commercial
use allowed) and offer keyless download endpoints. A texture set is a colour map, a
normal map and a roughness map at 1K, which is plenty for shots rendered at half
size on a CPU. Sets are cached on disk, so each one is downloaded once per server.
When a download fails the shot keeps its plain procedural material; a missing
texture never stops a render.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import zipfile
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "NeuroDocumentary/1.0 (+texture cache; CC0 assets)"
POLY_HAVEN_FILES = "https://api.polyhaven.com/files/{asset}"
AMBIENTCG_JSON = "https://ambientcg.com/api/v2/full_json?id={asset}&include=downloadData"
LICENCE = "CC0 1.0"

# Surface -> candidate sets, tried in order. Poly Haven first, ambientCG as the second
# free library, so one site being down does not leave the shots untextured.
SURFACES: dict[str, list[tuple[str, str]]] = {
    "stone": [("polyhaven", "castle_wall_slates"), ("ambientcg", "Rock030")],
    "rock": [("polyhaven", "rock_wall_08"), ("ambientcg", "Rock030")],
    "concrete": [("polyhaven", "concrete_floor_02"), ("ambientcg", "Concrete034")],
    "plaster": [("polyhaven", "plastered_wall"), ("ambientcg", "Concrete034")],
    "asphalt": [("polyhaven", "asphalt_02"), ("ambientcg", "Asphalt012")],
    "metal": [("polyhaven", "painted_metal_shutter"), ("ambientcg", "MetalPlates006")],
    "rusty_metal": [("polyhaven", "rusty_metal_02"), ("ambientcg", "Metal032")],
    "corrugated": [("polyhaven", "corrugated_iron_02"), ("ambientcg", "MetalPlates006")],
    "brick": [("polyhaven", "red_brick_03")],
    "wood": [("polyhaven", "worn_planks"), ("ambientcg", "Wood049")],
    "ground": [("polyhaven", "aerial_grass_rock"), ("ambientcg", "Ground037")],
}

# Which surfaces each Blender template dresses. Network and globe stay graphic: a
# texture there would fight the diagram.
TEMPLATE_SURFACES: dict[str, tuple[str, ...]] = {
    "institution": ("plaster", "concrete", "asphalt"),
    "archive": ("metal", "rusty_metal", "concrete"),
    "city": ("concrete", "asphalt"),
    "factory": ("brick", "corrugated", "asphalt"),
    "crowd": ("concrete",),
    "historical_environment": ("stone", "rock"),
}

ROLES = ("color", "normal", "roughness")


def cache_root() -> Path:
    configured = os.environ.get("TEXTURE_CACHE_DIR", "").strip()
    if configured:
        return Path(configured)
    from app.core.config import get_settings

    return Path(get_settings().visual_storage_root) / "textures"


def _role(name: str) -> str | None:
    lowered = name.lower()
    if re.search(r"(diff|diffuse|color|albedo|basecolor)", lowered):
        return "color"
    if re.search(r"(nor_gl|normalgl)", lowered):
        return "normal"
    if re.search(r"rough", lowered):
        return "roughness"
    return None


def _poly_haven(client: httpx.Client, asset: str, folder: Path) -> dict[str, str]:
    files = client.get(POLY_HAVEN_FILES.format(asset=asset)).raise_for_status().json()
    wanted = {"color": "Diffuse", "normal": "nor_gl", "roughness": "Rough"}
    out: dict[str, str] = {}
    for role, key in wanted.items():
        url = (((files.get(key) or {}).get("1k") or {}).get("jpg") or {}).get("url")
        if not url:
            continue
        target = folder / f"{role}.jpg"
        target.write_bytes(client.get(url).raise_for_status().content)
        out[role] = str(target)
    return out


def _ambientcg(client: httpx.Client, asset: str, folder: Path) -> dict[str, str]:
    data = client.get(AMBIENTCG_JSON.format(asset=asset)).raise_for_status().json()
    found = data.get("foundAssets") or []
    link = None
    for item in found[:1]:
        for group in (item.get("downloadFolders") or {}).values():
            for category in (group.get("downloadFiletypeCategories") or {}).values():
                for download in category.get("downloads") or []:
                    if download.get("attribute") == "1K-JPG":
                        link = download.get("downloadLink")
    if not link:
        return {}
    archive = zipfile.ZipFile(io.BytesIO(client.get(link).raise_for_status().content))
    out: dict[str, str] = {}
    for name in archive.namelist():
        role = _role(Path(name).stem)
        if role and role not in out and name.lower().endswith((".jpg", ".png")):
            target = folder / f"{role}{Path(name).suffix.lower()}"
            target.write_bytes(archive.read(name))
            out[role] = str(target)
    return out


FETCHERS = {"polyhaven": _poly_haven, "ambientcg": _ambientcg}


def fetch(surface: str, *, root: Path | None = None, client: httpx.Client | None = None) -> dict[str, Any] | None:  # noqa: E501
    """Return ``{"color", "normal", "roughness", "source", "asset", "licence"}`` or None."""
    root = root or cache_root()
    own = client is None
    client = client or httpx.Client(
        timeout=60.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    )
    try:
        for source, asset in SURFACES.get(surface, []):
            folder = root / source / asset
            record = folder / "texture.json"
            if record.is_file():
                try:
                    cached = json.loads(record.read_text())
                    if Path(cached.get("color", "")).is_file():
                        return cached
                except (ValueError, KeyError):
                    pass
            folder.mkdir(parents=True, exist_ok=True)
            try:
                maps = FETCHERS[source](client, asset, folder)
            except (httpx.HTTPError, zipfile.BadZipFile, ValueError, OSError) as exc:
                logger.warning("texture_fetch_failed", extra={"source": source, "asset": asset, "error": str(exc)[:200]})  # noqa: E501
                continue
            if "color" not in maps:
                continue
            entry = {**maps, "source": source, "asset": asset, "licence": LICENCE}
            record.write_text(json.dumps(entry))
            return entry
        return None
    finally:
        if own:
            client.close()


def for_template(template: str, *, root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Texture sets for every surface the template uses; surfaces that failed are left out."""
    out: dict[str, dict[str, Any]] = {}
    for surface in TEMPLATE_SURFACES.get(template, ()):
        entry = fetch(surface, root=root)
        if entry:
            out[surface] = entry
    return out


def credits(textures: dict[str, dict[str, Any]]) -> list[str]:
    names = {"polyhaven": "Poly Haven", "ambientcg": "ambientCG"}
    return sorted(
        {f"{names.get(t['source'], t['source'])}: {t['asset']} ({LICENCE})" for t in textures.values()}  # noqa: E501
    )
