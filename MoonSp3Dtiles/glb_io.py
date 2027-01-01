"""Minimal GLB reader/writer for unquantized POSITION / TEXCOORD_0 / NORMAL meshes."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from lunar_coords import (
    Y_UP_TO_Z_UP,
    mat4_from_column_major,
    mat4_from_trs,
    mat4_identity,
    transform_points,
)

GLB_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942

COMPONENT_DTYPE = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
TYPE_COUNT = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


def _pad4(n: int) -> int:
    return (n + 3) & ~3


@dataclass
class Glb:
    json: dict[str, Any]
    bin: bytearray
    path: Path | None = None
    extras: dict[str, Any] = field(default_factory=dict)


def read_glb(path: Path) -> Glb:
    data = path.read_bytes()
    if len(data) < 12:
        raise ValueError(f"{path} is too small to be a GLB")
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC:
        raise ValueError(f"{path} is not a GLB")
    if version != 2:
        raise ValueError(f"{path} GLB version {version} is not 2")
    offset = 12
    json_doc = None
    bin_chunk = b""
    while offset + 8 <= len(data) and offset < length:
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == JSON_CHUNK:
            json_doc = json.loads(chunk.decode("utf-8"))
        elif chunk_type == BIN_CHUNK:
            bin_chunk = chunk
    if json_doc is None:
        raise ValueError(f"{path} has no JSON chunk")
    return Glb(json=json_doc, bin=bytearray(bin_chunk), path=path)


def write_glb(path: Path, glb: Glb) -> None:
    json_bytes = json.dumps(glb.json, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    json_pad = _pad4(len(json_bytes)) - len(json_bytes)
    json_bytes = json_bytes + (b" " * json_pad)
    bin_bytes = bytes(glb.bin)
    bin_pad = _pad4(len(bin_bytes)) - len(bin_bytes)
    bin_bytes = bin_bytes + (b"\x00" * bin_pad)
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    header = struct.pack("<III", GLB_MAGIC, 2, total)
    json_header = struct.pack("<II", len(json_bytes), JSON_CHUNK)
    bin_header = struct.pack("<II", len(bin_bytes), BIN_CHUNK)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + json_header + json_bytes + bin_header + bin_bytes)


def _accessor_bytes(glb: Glb, accessor_index: int) -> tuple[np.ndarray, dict[str, Any]]:
    accessor = glb.json["accessors"][accessor_index]
    if "sparse" in accessor:
        raise ValueError("sparse accessors are not supported")
    view = glb.json["bufferViews"][accessor["bufferView"]]
    dtype = COMPONENT_DTYPE[accessor["componentType"]]
    ncomp = TYPE_COUNT[accessor["type"]]
    count = accessor["count"]
    byte_offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("byteStride", ncomp * np.dtype(dtype).itemsize)
    item_size = ncomp * np.dtype(dtype).itemsize
    if stride == item_size:
        raw = np.frombuffer(glb.bin, dtype=dtype, count=count * ncomp, offset=byte_offset)
        array = raw.reshape(count, ncomp) if ncomp > 1 else raw
    else:
        array = np.empty((count, ncomp), dtype=dtype)
        for i in range(count):
            start = byte_offset + i * stride
            array[i] = np.frombuffer(glb.bin, dtype=dtype, count=ncomp, offset=start)
        if ncomp == 1:
            array = array.reshape(count)
    if accessor.get("normalized"):
        info = np.iinfo(dtype)
        array = array.astype(np.float32) / float(info.max)
    return np.array(array, copy=True), accessor


def node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node:
        return mat4_from_column_major(node["matrix"])
    return mat4_from_trs(node.get("translation"), node.get("rotation"), node.get("scale"))


def mesh_node_matrix(glb: Glb) -> np.ndarray:
    """Accumulated glTF node matrix for the first mesh node."""
    nodes = glb.json.get("nodes", [])
    scenes = glb.json.get("scenes", [{}])
    scene_index = glb.json.get("scene", 0)
    roots = scenes[scene_index].get("nodes", [0] if nodes else [])

    parent = {i: None for i in range(len(nodes))}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            parent[child] = i

    mesh_nodes = [i for i, node in enumerate(nodes) if "mesh" in node]
    if not mesh_nodes:
        node_world = mat4_identity()
    else:
        node_index = mesh_nodes[0]
        chain = []
        current = node_index
        while current is not None:
            chain.append(current)
            current = parent[current]
        node_world = mat4_identity()
        for idx in reversed(chain):
            node_world = node_world @ node_local_matrix(nodes[idx])
        if roots and mesh_nodes[0] not in roots and parent[mesh_nodes[0]] is None:
            node_world = node_local_matrix(nodes[mesh_nodes[0]])

    return node_world


def mesh_world_matrix(glb: Glb, tile_transform: np.ndarray | None = None, apply_y_up_to_z_up: bool = True) -> np.ndarray:
    """Map glTF mesh coordinates to 3D Tiles z-up world coordinates."""
    node_world = mesh_node_matrix(glb)
    tile = mat4_identity() if tile_transform is None else tile_transform
    if apply_y_up_to_z_up:
        return tile @ Y_UP_TO_Z_UP @ node_world
    return tile @ node_world


def choose_world_matrix(glb: Glb, tile_transform: np.ndarray | None, positions: np.ndarray, moon_radius_m: float = 1737400.0) -> np.ndarray:
    """Pick the axis convention that puts vertices on the lunar sphere."""
    candidates = [
        mesh_world_matrix(glb, tile_transform, True),
        mesh_world_matrix(glb, tile_transform, False),
    ]
    best = candidates[0]
    best_score = None
    for matrix in candidates:
        world = transform_points(matrix, positions)
        radii = np.linalg.norm(world, axis=1)
        median_z = float(np.median(world[:, 2]))
        # South polar tiles sit on the negative z hemisphere. Axis swaps keep radius but move the patch off the pole.
        pole_penalty = 0.0 if median_z < -0.5 * moon_radius_m else moon_radius_m
        score = abs(float(np.median(radii)) - moon_radius_m) + pole_penalty
        if best_score is None or score < best_score:
            best = matrix
            best_score = score
    return best


def primitive_arrays(glb: Glb) -> dict[str, Any]:
    meshes = glb.json.get("meshes", [])
    if not meshes:
        raise ValueError("GLB has no meshes")
    prim = meshes[0]["primitives"][0]
    if prim.get("extensions"):
        raise ValueError(f"compressed or extended primitive is not supported: {list(prim['extensions'])}")
    attrs = prim["attributes"]
    if "POSITION" not in attrs:
        raise ValueError("POSITION missing")
    positions, _ = _accessor_bytes(glb, attrs["POSITION"])
    result: dict[str, Any] = {
        "primitive": prim,
        "positions": positions.astype(np.float64),
        "has_normals": "NORMAL" in attrs,
        "has_texcoord": "TEXCOORD_0" in attrs,
    }
    if "NORMAL" in attrs:
        normals, _ = _accessor_bytes(glb, attrs["NORMAL"])
        result["normals"] = normals.astype(np.float64)
    if "TEXCOORD_0" in attrs:
        uvs, _ = _accessor_bytes(glb, attrs["TEXCOORD_0"])
        result["uvs"] = uvs.astype(np.float64)
    if "indices" in prim:
        indices, _ = _accessor_bytes(glb, prim["indices"])
        result["indices"] = indices.astype(np.int64).reshape(-1)
    else:
        result["indices"] = np.arange(len(positions), dtype=np.int64)
    return result


def world_positions(glb: Glb, tile_transform: np.ndarray | None = None) -> np.ndarray:
    arrays = primitive_arrays(glb)
    matrix = choose_world_matrix(glb, tile_transform, arrays["positions"])
    return transform_points(matrix, arrays["positions"])


def _append_aligned(glb: Glb, payload: bytes) -> int:
    pad = _pad4(len(glb.bin)) - len(glb.bin)
    if pad:
        glb.bin.extend(b"\x00" * pad)
    offset = len(glb.bin)
    glb.bin.extend(payload)
    return offset


def add_or_replace_normals(glb: Glb, normals_local: np.ndarray) -> None:
    normals = np.asarray(normals_local, dtype=np.float32)
    if normals.ndim != 2 or normals.shape[1] != 3:
        raise ValueError("normals must be Nx3")
    payload = normals.tobytes(order="C")
    offset = _append_aligned(glb, payload)
    glb.json.setdefault("bufferViews", [])
    glb.json.setdefault("accessors", [])
    view_index = len(glb.json["bufferViews"])
    glb.json["bufferViews"].append(
        {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(payload),
            "target": 34962,
        }
    )
    accessor_index = len(glb.json["accessors"])
    glb.json["accessors"].append(
        {
            "bufferView": view_index,
            "componentType": 5126,
            "count": int(normals.shape[0]),
            "type": "VEC3",
            "max": normals.max(axis=0).astype(float).tolist(),
            "min": normals.min(axis=0).astype(float).tolist(),
        }
    )
    for mesh in glb.json.get("meshes", []):
        for prim in mesh.get("primitives", []):
            prim.setdefault("attributes", {})["NORMAL"] = accessor_index
    glb.json["buffers"][0]["byteLength"] = len(glb.bin)


def replace_base_color_image(glb: Glb, image_bytes: bytes, mime: str = "image/png") -> None:
    images = glb.json.get("images")
    if not images:
        raise ValueError("GLB has no embedded images")
    image = images[0]
    if "bufferView" not in image:
        raise ValueError("external image URIs are not supported")
    view_index = image["bufferView"]
    offset = _append_aligned(glb, image_bytes)
    glb.json["bufferViews"][view_index]["byteOffset"] = offset
    glb.json["bufferViews"][view_index]["byteLength"] = len(image_bytes)
    image["mimeType"] = mime
    image.pop("uri", None)
    glb.json["buffers"][0]["byteLength"] = len(glb.bin)


def extract_image_bytes(glb: Glb) -> tuple[bytes, str]:
    images = glb.json.get("images")
    if not images:
        raise ValueError("GLB has no images")
    image = images[0]
    view = glb.json["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    end = start + view["byteLength"]
    return bytes(glb.bin[start:end]), image.get("mimeType", "image/png")


def inspect_glb(path: Path) -> dict[str, Any]:
    glb = read_glb(path)
    arrays = primitive_arrays(glb)
    materials = glb.json.get("materials", [])
    unlit = False
    for mat in materials:
        if "KHR_materials_unlit" in mat.get("extensions", {}):
            unlit = True
    return {
        "path": str(path),
        "vertex_count": int(len(arrays["positions"])),
        "has_normals": bool(arrays["has_normals"]),
        "has_texcoord": bool(arrays["has_texcoord"]),
        "unlit": unlit,
        "extensionsUsed": glb.json.get("extensionsUsed", []),
        "image_count": len(glb.json.get("images", [])),
    }
