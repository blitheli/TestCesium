"""Walk a 3D Tiles tileset and yield GLB content with accumulated transforms."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

import numpy as np

from lunar_coords import mat4_from_column_major, mat4_identity


def _content_uri(tile: dict[str, Any]) -> str | None:
    content = tile.get("content") or tile.get("contents", [None])[0]
    if not content:
        return None
    return content.get("uri") or content.get("url")


def _resolve_uri(base: Path, uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme in {"http", "https"}:
        raise ValueError(f"remote content is not supported: {uri}")
    return (base / unquote(parsed.path)).resolve()


def walk_tileset(tileset_path: Path) -> Iterator[tuple[Path, np.ndarray, dict[str, Any]]]:
    tileset_path = Path(tileset_path).resolve()
    root_dir = tileset_path.parent

    def walk_file(path: Path, parent_transform: np.ndarray) -> Iterator[tuple[Path, np.ndarray, dict[str, Any]]]:
        doc = json.loads(path.read_text(encoding="utf-8"))
        root = doc["root"] if "root" in doc else doc
        yield from walk_tile(root, path.parent, parent_transform)

    def walk_tile(tile: dict[str, Any], base: Path, parent_transform: np.ndarray) -> Iterator[tuple[Path, np.ndarray, dict[str, Any]]]:
        local = mat4_from_column_major(tile["transform"]) if "transform" in tile else mat4_identity()
        world = parent_transform @ local
        uri = _content_uri(tile)
        if uri:
            content_path = _resolve_uri(base, uri)
            suffix = content_path.suffix.lower()
            if suffix == ".json":
                yield from walk_file(content_path, world)
            elif suffix in {".glb", ".gltf"}:
                yield content_path, world, tile
            elif suffix == ".b3dm":
                raise ValueError(f"b3dm content is not supported: {content_path}")
        for child in tile.get("children", []):
            yield from walk_tile(child, base, world)

    yield from walk_file(tileset_path, mat4_identity())
