#!/usr/bin/env python3
"""Generate a synthetic CFD voxel tileset for the CfdVoxel demo.

The field is an analytic, axisymmetric stand-in for a slender launch-vehicle
forebody in transonic flow. It is NOT a Fluent/SU2 solution.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# Grid in 3D Tiles box order: x, y, z (z up).
NX, NY, NZ = 32, 32, 64

# Local ENU box, meters. Origin is the box center.
HALF_X = 12.0
HALF_Y = 12.0
HALF_Z = 28.0

# Place the volume above a generic site so the rocket is easy to see.
LON_DEG = 100.291
LAT_DEG = 40.958
HEIGHT_M = 1600.0

# Analytic body, meters, z up, nose toward +z.
BODY_RADIUS = 1.55
NOSE_Z = 11.0
SHOULDER_Z = 8.2
TAIL_Z = -9.0

MACH_INF = 1.35
GAMMA = 1.4


def clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def body_radius_at(z: float) -> float:
    if z >= NOSE_Z or z <= TAIL_Z:
        return 0.0
    if z >= SHOULDER_Z:
        return BODY_RADIUS * (NOSE_Z - z) / (NOSE_Z - SHOULDER_Z)
    if z <= TAIL_Z + 1.4:
        return BODY_RADIUS * (z - TAIL_Z) / 1.4
    return BODY_RADIUS


def sample_field(x: float, y: float, z: float) -> tuple[float, float, float, float]:
    """Return (mach, pressure_ratio, temperature_ratio, solid)."""
    r = math.hypot(x, y)
    radius = body_radius_at(z)
    solid = 1.0 if radius > 0.0 and r <= radius else 0.0

    # Distance outside the local body surface. Negative means inside.
    gap = r - max(radius, 0.08)

    # Bow shock: a curved surface ahead of the nose.
    shock_z = NOSE_Z + 1.15 + 0.085 * r * r
    behind_shock = z < shock_z and z > TAIL_Z - 6.0
    shock_core = math.exp(-((z - shock_z) ** 2) / 0.55) * math.exp(-(r * r) / 90.0)

    mach = MACH_INF
    pressure = 1.0
    temperature = 1.0

    if behind_shock:
        # Rankine-Hugoniot-like jump, then a gradual recovery.
        mach = 0.62 + 0.16 * smoothstep(NOSE_Z - 1.0, TAIL_Z, z)
        pressure = 2.35 - 0.40 * smoothstep(NOSE_Z, TAIL_Z, z)
        temperature = 1.34 - 0.08 * smoothstep(NOSE_Z, TAIL_Z, z)

    # Shock sheet itself.
    mach -= 0.48 * shock_core
    pressure += 0.95 * shock_core
    temperature += 0.28 * shock_core

    # Shoulder expansion: flow re-accelerates above freestream.
    expansion = math.exp(-((z - SHOULDER_Z) ** 2) / 6.5) * smoothstep(BODY_RADIUS, 6.0, r)
    mach = max(mach, MACH_INF + 0.42 * expansion)
    pressure -= 0.32 * expansion
    temperature -= 0.10 * expansion

    # Near-wall boundary layer: slower, hotter.
    if radius > 0.0 and gap > 0.0:
        bl = math.exp(-(gap * gap) / 0.55) * smoothstep(TAIL_Z, SHOULDER_Z, z)
        mach -= 0.55 * bl
        pressure += 0.12 * bl
        temperature += 0.35 * bl

    # Ahead of the shock, keep a visible freestream band.
    if z > shock_z + 1.2:
        mach = MACH_INF
        pressure = 1.0
        temperature = 1.0

    # Wake / plume-like low-speed hot core behind the tail.
    if z < TAIL_Z:
        wake = math.exp(-(r * r) / 7.5) * math.exp(-((z - TAIL_Z) ** 2) / 28.0)
        mach -= 0.70 * wake
        pressure -= 0.18 * wake
        temperature += 0.62 * wake

    if solid:
        mach = 0.0
        pressure = 1.0
        temperature = 1.15

    return (
        clamp(mach, 0.0, 2.2),
        clamp(pressure, 0.4, 3.4),
        clamp(temperature, 0.7, 2.0),
        solid,
    )


def voxel_center(i: int, n: int, half: float) -> float:
    return -half + (i + 0.5) * (2.0 * half / n)


def build_fields() -> dict[str, list[float]]:
    fields = {name: [0.0] * (NX * NY * NZ) for name in ("mach", "pressure", "temperature", "solid")}
    for z_i in range(NZ):
        z = voxel_center(z_i, NZ, HALF_Z)
        for y_i in range(NY):
            y = voxel_center(y_i, NY, HALF_Y)
            for x_i in range(NX):
                x = voxel_center(x_i, NX, HALF_X)
                mach, pressure, temperature, solid = sample_field(x, y, z)
                # 3D Tiles x-contiguous layout.
                index = x_i + NX * (y_i + NY * z_i)
                fields["mach"][index] = mach
                fields["pressure"][index] = pressure
                fields["temperature"][index] = temperature
                fields["solid"][index] = solid
    return fields


def to_gltf_order(values: list[float]) -> list[float]:
    """Convert 3D Tiles [x, y, z] samples to glTF y-up voxel order.

    Spec: a 3D Tiles voxel [x, y, z] relocates to [x, z, (Ny - 1) - y] in glTF.
    glTF dimensions are [Nx, Nz, Ny], first axis contiguous.
    """
    out = [0.0] * len(values)
    for gz in range(NY):
        for gy in range(NZ):
            for gx in range(NX):
                tx = gx
                ty = (NY - 1) - gz
                tz = gy
                src = tx + NX * (ty + NY * tz)
                dst = gx + NX * (gy + NZ * gz)
                out[dst] = values[src]
    return out


def write_f32(path: Path, values: list[float]) -> None:
    path.write_bytes(struct.pack("<" + "f" * len(values), *values))


def enu_transform(lon_deg: float, lat_deg: float, height_m: float) -> list[float]:
    lon = math.radians(lon_deg)
    lat = math.radians(lat_deg)
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    sin_lon = math.sin(lon)
    cos_lon = math.cos(lon)
    n = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    x = (n + height_m) * cos_lat * cos_lon
    y = (n + height_m) * cos_lat * sin_lon
    z = (n * (1.0 - e2) + height_m) * sin_lat

    east = (-sin_lon, cos_lon, 0.0)
    north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)
    up = (cos_lat * cos_lon, cos_lat * sin_lon, sin_lat)

    # 3D Tiles column-major matrix.
    return [
        east[0], east[1], east[2], 0.0,
        north[0], north[1], north[2], 0.0,
        up[0], up[1], up[2], 0.0,
        x, y, z, 1.0,
    ]


def min_max(values: list[float]) -> tuple[float, float]:
    return min(values), max(values)


def main() -> None:
    tile_dir = DATA / "tiles" / "0" / "0" / "0"
    subtree_dir = DATA / "subtrees" / "0" / "0" / "0"
    tile_dir.mkdir(parents=True, exist_ok=True)
    subtree_dir.mkdir(parents=True, exist_ok=True)

    fields = build_fields()
    stats = {}
    accessors = []
    buffer_views = []
    buffers = []
    attributes = {}
    properties = {}
    schema_props = {}

    for i, name in enumerate(("mach", "pressure", "temperature", "solid")):
        ordered = to_gltf_order(fields[name])
        filename = f"{name}.bin"
        write_f32(tile_dir / filename, ordered)
        byte_length = len(ordered) * 4
        lo, hi = min_max(fields[name])
        stats[name] = {"min": lo, "max": hi}
        buffers.append({"uri": filename, "byteLength": byte_length})
        buffer_views.append({"buffer": i, "byteOffset": 0, "byteLength": byte_length})
        accessors.append(
            {
                "bufferView": i,
                "byteOffset": 0,
                "componentType": 5126,
                "count": NX * NY * NZ,
                "min": [lo],
                "max": [hi],
                "type": "SCALAR",
            }
        )
        attr = f"_{name.upper()}"
        attributes[attr] = i
        properties[name] = {"attribute": attr}
        schema_props[name] = {"type": "SCALAR", "componentType": "FLOAT32"}

    gltf = {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["EXT_primitive_voxels", "EXT_structural_metadata"],
        "extensionsRequired": ["EXT_primitive_voxels", "EXT_structural_metadata"],
        "extensions": {
            "EXT_structural_metadata": {
                "schema": {"classes": {"voxel": {"properties": schema_props}}},
                "propertyAttributes": [{"class": "voxel", "properties": properties}],
            }
        },
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": attributes,
                        "mode": 2147483647,
                        "extensions": {
                            "EXT_primitive_voxels": {
                                "shape": 0,
                                "dimensions": [NX, NZ, NY],
                            },
                            "EXT_structural_metadata": {"propertyAttributes": [0]},
                        },
                    }
                ]
            }
        ],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": buffers,
    }
    (tile_dir / "0.gltf").write_text(json.dumps(gltf, indent=2) + "\n", encoding="utf-8")

    tileset = {
        "asset": {"version": "1.1"},
        "schema": {"id": "voxel", "classes": {"voxel": {"properties": schema_props}}},
        "statistics": {
            "classes": {
                "voxel": {
                    "count": NX * NY * NZ,
                    "properties": stats,
                }
            }
        },
        "geometricError": 0.0,
        "root": {
            "boundingVolume": {
                "box": [
                    0.0, 0.0, 0.0,
                    HALF_X, 0.0, 0.0,
                    0.0, HALF_Y, 0.0,
                    0.0, 0.0, HALF_Z,
                ]
            },
            "geometricError": 0.0,
            "refine": "REPLACE",
            "transform": enu_transform(LON_DEG, LAT_DEG, HEIGHT_M),
            "content": {
                "uri": "tiles/{level}/{x}/{y}/{z}.gltf",
                "extensions": {
                    "3DTILES_content_voxels": {
                        "dimensions": [NX, NY, NZ],
                        "class": "voxel",
                    }
                },
            },
            "implicitTiling": {
                "subdivisionScheme": "OCTREE",
                "subtreeLevels": 1,
                "availableLevels": 1,
                "subtrees": {"uri": "subtrees/{level}/{x}/{y}/{z}.json"},
            },
        },
        "extensionsUsed": ["3DTILES_content_voxels"],
        "extensionsRequired": ["3DTILES_content_voxels"],
    }
    (DATA / "tileset.json").write_text(json.dumps(tileset, indent=2) + "\n", encoding="utf-8")

    subtree = {
        "tileAvailability": {"constant": 1},
        "contentAvailability": [{"constant": 1}],
        "childSubtreeAvailability": {"constant": 0},
    }
    (subtree_dir / "0.json").write_text(json.dumps(subtree, indent=2) + "\n", encoding="utf-8")

    meta = {
        "synthetic": True,
        "note": "Analytic CFD-like field, not a Fluent or SU2 solution.",
        "grid": [NX, NY, NZ],
        "halfAxesMeters": [HALF_X, HALF_Y, HALF_Z],
        "origin": {"longitude": LON_DEG, "latitude": LAT_DEG, "height": HEIGHT_M},
        "fields": stats,
        "machInf": MACH_INF,
    }
    (DATA / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
