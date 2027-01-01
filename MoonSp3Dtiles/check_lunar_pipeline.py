#!/usr/bin/env python3
"""Small-sample checks for DEM normals, albedo replacement, and Lunar-Lambert math."""

from __future__ import annotations

import io
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from glb_io import inspect_glb, primitive_arrays, read_glb, write_glb, Glb
from lunar_coords import (
    MOON_RADIUS_M,
    Z_UP_TO_Y_UP,
    ecef_to_lonlat,
    lonlat_to_ecef,
    lunar_lambert,
    south_polar_stereo_forward,
    south_polar_stereo_inverse,
)
from raster_io import classify_raster_name, refuse_if_not_albedo


def assert_true(cond: bool, message: str) -> None:
    if not cond:
        raise AssertionError(message)


def write_geotiff(path: Path, data: np.ndarray, west: float, north: float, pixel: float) -> None:
    import rasterio
    from rasterio.transform import from_origin

    transform = from_origin(west, north, pixel, pixel)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=data.shape[0],
        width=data.shape[1],
        count=1,
        dtype="float32",
        transform=transform,
        crs=None,
    ) as ds:
        ds.write(data.astype(np.float32), 1)


def encode_png(gray: np.ndarray) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(gray, mode="L").save(buf, format="PNG")
    return buf.getvalue()


def make_grid_glb(path: Path, lon: np.ndarray, lat: np.ndarray, height: np.ndarray, texture: np.ndarray) -> None:
    rows, cols = lon.shape
    positions_z = lonlat_to_ecef(lon.reshape(-1), lat.reshape(-1), height.reshape(-1), MOON_RADIUS_M)
    # 3D Tiles convention: mesh stays z-up, node matrix converts z-up to y-up, runtime converts back.
    positions_y = positions_z.astype(np.float32)
    u = np.linspace(0.0, 1.0, cols)
    v = np.linspace(1.0, 0.0, rows)
    uu, vv = np.meshgrid(u, v)
    uvs = np.stack([uu.reshape(-1), vv.reshape(-1)], axis=1).astype(np.float32)
    indices = []
    for r in range(rows - 1):
        for c in range(cols - 1):
            i00 = r * cols + c
            i10 = r * cols + c + 1
            i01 = (r + 1) * cols + c
            i11 = (r + 1) * cols + c + 1
            indices.extend([i00, i01, i10, i10, i01, i11])
    indices = np.asarray(indices, dtype=np.uint32)
    png = encode_png(texture)

    def align(buf: bytearray) -> None:
        while len(buf) % 4:
            buf.append(0)

    blob = bytearray()
    views = []

    def add_view(payload: bytes, target: int | None = None) -> int:
        align(blob)
        offset = len(blob)
        blob.extend(payload)
        view = {"buffer": 0, "byteOffset": offset, "byteLength": len(payload)}
        if target is not None:
            view["target"] = target
        views.append(view)
        return len(views) - 1

    pos_view = add_view(positions_y.tobytes(), 34962)
    uv_view = add_view(uvs.tobytes(), 34962)
    idx_view = add_view(indices.tobytes(), 34963)
    img_view = add_view(png)
    accessors = [
        {
            "bufferView": pos_view,
            "componentType": 5126,
            "count": int(positions_y.shape[0]),
            "type": "VEC3",
            "min": positions_y.min(axis=0).astype(float).tolist(),
            "max": positions_y.max(axis=0).astype(float).tolist(),
        },
        {
            "bufferView": uv_view,
            "componentType": 5126,
            "count": int(uvs.shape[0]),
            "type": "VEC2",
        },
        {
            "bufferView": idx_view,
            "componentType": 5125,
            "count": int(indices.size),
            "type": "SCALAR",
        },
    ]
    gltf = {
        "asset": {"version": "2.0", "generator": "check_lunar_pipeline"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
        "images": [{"bufferView": img_view, "mimeType": "image/png"}],
        "samplers": [{"magFilter": 9729, "minFilter": 9729}],
        "textures": [{"sampler": 0, "source": 0}],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0.0,
                    "roughnessFactor": 1.0,
                }
            }
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "nodes": [
            {
                "mesh": 0,
                "matrix": Z_UP_TO_Y_UP.reshape(16, order="F").astype(float).tolist(),
            }
        ],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
    }
    write_glb(path, Glb(json=gltf, bin=blob))


def build_sample(work: Path) -> dict[str, Path]:
    work.mkdir(parents=True, exist_ok=True)
    pixel = 200.0
    n = 41
    half = (n - 1) * pixel / 2.0
    xs = np.linspace(-half, half, n)
    ys = np.linspace(half, -half, n)
    xx, yy = np.meshgrid(xs, ys)
    # Broad bowl plus a ridge, heights in meters relative to the sphere.
    dem = 800.0 * np.exp(-(xx * xx + yy * yy) / (2.0 * 2500.0 * 2500.0)) * -1.0
    dem += 250.0 * np.exp(-((xx - 1800.0) ** 2) / (2.0 * 700.0 * 700.0))
    dem_path = work / "sample_dem.tif"
    write_geotiff(dem_path, dem, west=-half - pixel / 2.0, north=half + pixel / 2.0, pixel=pixel)

    albedo = 0.12 + 0.04 * np.cos(xx / 1800.0) * np.cos(yy / 1800.0)
    albedo_path = work / "sample_wac_emp_albedo.tif"
    write_geotiff(albedo_path, albedo, west=-half - pixel / 2.0, north=half + pixel / 2.0, pixel=pixel)

    lon, lat = south_polar_stereo_inverse(xx, yy, radius_m=MOON_RADIUS_M)
    tiles_dir = work / "tiles"
    tiles_dir.mkdir()
    hill = np.clip(140 + 80 * (yy / max(half, 1.0)), 0, 255).astype(np.uint8)

    def write_tile(name: str, row_slice, col_slice) -> dict:
        tile_lon = lon[row_slice, col_slice]
        tile_lat = lat[row_slice, col_slice]
        tile_h = dem[row_slice, col_slice]
        tex = hill[row_slice, col_slice]
        glb_path = tiles_dir / name
        make_grid_glb(glb_path, tile_lon, tile_lat, tile_h, tex)
        corners = lonlat_to_ecef(
            np.array([tile_lon.min(), tile_lon.max(), tile_lon.min(), tile_lon.max()]),
            np.array([tile_lat.min(), tile_lat.min(), tile_lat.max(), tile_lat.max()]),
            np.zeros(4),
            MOON_RADIUS_M,
        )
        center = corners.mean(axis=0)
        radius = float(np.max(np.linalg.norm(corners - center, axis=1)) + 2000.0)
        return {
            "boundingVolume": {"sphere": [float(center[0]), float(center[1]), float(center[2]), radius]},
            "geometricError": 0,
            "content": {"uri": name},
        }

    children = [
        write_tile("tile_w.glb", slice(0, n), slice(0, n // 2 + 1)),
        write_tile("tile_e.glb", slice(0, n), slice(n // 2, n)),
    ]
    root_sphere = children[0]["boundingVolume"]["sphere"]
    tileset = {
        "asset": {"version": "1.0", "generator": "STK AgTerrain2Tiles sample"},
        "geometricError": 5000,
        "root": {
            "boundingVolume": {"sphere": [0.0, 0.0, -MOON_RADIUS_M, 20000.0]},
            "geometricError": 2000,
            "refine": "REPLACE",
            "children": children,
        },
    }
    tileset_path = tiles_dir / "tileset.json"
    tileset_path.write_text(json.dumps(tileset, indent=2), encoding="utf-8")
    return {
        "dem": dem_path,
        "albedo": albedo_path,
        "tileset": tileset_path,
        "tiles": tiles_dir,
        "root_sphere": root_sphere,
    }


def test_projection_roundtrip() -> None:
    lon = np.deg2rad(np.array([0.0, 45.0, 130.0, -80.0]))
    lat = np.deg2rad(np.array([-90.0, -85.0, -80.2, -88.5]))
    x, y = south_polar_stereo_forward(lon, lat)
    lon2, lat2 = south_polar_stereo_inverse(x, y)
    assert_true(np.allclose(lat, lat2, atol=1e-10), "latitude roundtrip failed")
    # longitude is undefined at the pole
    mask = lat > np.deg2rad(-89.999)
    assert_true(np.allclose(np.cos(lon[mask]), np.cos(lon2[mask]), atol=1e-8), "longitude roundtrip failed")
    xyz = lonlat_to_ecef(lon, lat, np.zeros_like(lat))
    lon3, lat3, h3 = ecef_to_lonlat(xyz)
    assert_true(np.allclose(lat, lat3, atol=1e-10), "ecef latitude failed")
    assert_true(np.allclose(h3, 0.0, atol=1e-6), "ecef height failed")


def test_lunar_lambert() -> None:
    mu0 = np.array([0.0, 0.5, 1.0])
    mu = np.array([1.0, 0.5, 1.0])
    phase = np.array([0.0, 0.4, 1.2])
    shade = lunar_lambert(mu0, mu, phase)
    assert_true(shade[0] == 0.0, "night side should be dark")
    assert_true(shade[2] > shade[1] > shade[0], "lit geometries should increase with illumination")
    lambert = lunar_lambert(np.array([0.7]), np.array([0.7]), np.array([math.pi]))
    assert_true(abs(float(lambert[0]) - 0.7) < 1e-9, "phase=pi should fall back to Lambert")


def test_refuse_hillshade() -> None:
    assert_true(classify_raster_name(Path("LDEM_80S_20MPP_ADJ_HILL.tiff")) == "hillshade", "hillshade name")
    try:
        refuse_if_not_albedo(Path("LDEM_80S_20MPP_ADJ_HILL.tiff"))
    except SystemExit:
        pass
    else:
        raise AssertionError("hillshade raster should be refused")
    try:
        refuse_if_not_albedo(Path("Lunar_LRO_LROC-WAC_Mosaic_global_100m_June2013.tif"))
    except SystemExit:
        pass
    else:
        raise AssertionError("morphology mosaic should be refused")


def test_pipeline(work: Path) -> None:
    sample = build_sample(work / "src")
    before = inspect_glb(sample["tiles"] / "tile_w.glb")
    assert_true(before["has_normals"] is False, "sample GLB should start without NORMAL")

    albedo_out = work / "albedo_tiles"
    normals_out = work / "lit_tiles"
    import subprocess

    subprocess.check_call(
        [
            sys.executable,
            str(ROOT / "replace_albedo.py"),
            "--tiles",
            str(sample["tiles"]),
            "--albedo",
            str(sample["albedo"]),
            "--out",
            str(albedo_out),
        ]
    )
    subprocess.check_call(
        [
            sys.executable,
            str(ROOT / "write_dem_normals.py"),
            "--tiles",
            str(albedo_out),
            "--dem",
            str(sample["dem"]),
            "--out",
            str(normals_out),
        ]
    )

    west = read_glb(normals_out / "tile_w.glb")
    east = read_glb(normals_out / "tile_e.glb")
    west_arr = primitive_arrays(west)
    east_arr = primitive_arrays(east)
    assert_true(west_arr["has_normals"], "west tile missing NORMAL")
    assert_true(east_arr["has_normals"], "east tile missing NORMAL")
    west_n = west_arr["normals"]
    lengths = np.linalg.norm(west_n, axis=1)
    assert_true(np.allclose(lengths, 1.0, atol=1e-4), "normals should be unit length")

    # Shared edge vertices should get nearly the same world slope because both tiles sample one DEM.
    from glb_io import choose_world_matrix
    from lunar_coords import transform_points

    west_world = transform_points(choose_world_matrix(west, None, west_arr["positions"]), west_arr["positions"])
    east_world = transform_points(choose_world_matrix(east, None, east_arr["positions"]), east_arr["positions"])
    assert_true(float(np.median(west_world[:, 2])) < -1.0e6, "sample vertices should sit on the lunar south pole")
    matched = 0
    max_delta = 0.0
    for i, pw in enumerate(west_world):
        d = np.linalg.norm(east_world - pw, axis=1)
        j = int(np.argmin(d))
        if d[j] < 1.0:
            matched += 1
            max_delta = max(max_delta, float(np.linalg.norm(west_n[i] - east_arr["normals"][j])))
    assert_true(matched >= 5, "expected shared edge vertices between neighboring sample tiles")
    assert_true(max_delta < 0.08, f"seam normals diverged: {max_delta}")

    # Texture should no longer be the synthetic hillshade ramp.
    from glb_io import extract_image_bytes
    from PIL import Image

    src_img = np.array(Image.open(io.BytesIO(extract_image_bytes(read_glb(sample["tiles"] / "tile_w.glb"))[0])))
    dst_img = np.array(Image.open(io.BytesIO(extract_image_bytes(west)[0])))
    assert_true(src_img.shape == dst_img.shape, "texture size changed")
    assert_true(float(np.mean(np.abs(src_img.astype(np.float32) - dst_img.astype(np.float32)))) > 8.0, "albedo rewrite did not change the hillshade texture")

    html = (ROOT / "moonsp3dtiles.html").read_text(encoding="utf-8")
    for token in [
        "lunarLambert",
        "czm_lightDirectionEC",
        "LightingModel.UNLIT",
        "shadowMap.darkness = 0.02",
        "timeline: true",
        "HAS_NORMALS",
        "ldem80s_lit",
    ]:
        assert_true(token in html, f"page missing {token}")


def main() -> None:
    test_projection_roundtrip()
    test_lunar_lambert()
    test_refuse_hillshade()
    with tempfile.TemporaryDirectory(prefix="moonsp-") as tmp:
        test_pipeline(Path(tmp))
    print("check_lunar_pipeline: all checks passed")


if __name__ == "__main__":
    main()
