#!/usr/bin/env python3
"""Replace baked hillshade textures with unshaded lunar albedo.

Primary source: LROC WAC empirically normalized 643 nm south polar mosaic.
Permanent shadow fill: LOLA 1064 nm albedo.
This script never invents a fake albedo. If the rasters are missing, it stops.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from glb_io import (
    extract_image_bytes,
    choose_world_matrix,
    primitive_arrays,
    read_glb,
    replace_base_color_image,
    write_glb,
)
from lunar_coords import transform_points
from raster_io import read_raster, refuse_if_not_albedo, sample_raster_ecef, stretch_albedo_to_u8
from tileset_walk import walk_tileset

_RASTER_CACHE = {}


def cached_raster(path: str | None):
    if not path:
        return None
    raster = _RASTER_CACHE.get(path)
    if raster is None:
        raster = read_raster(Path(path))
        _RASTER_CACHE[path] = raster
    return raster

MISSING_DATA_HELP = """
Missing unshaded albedo. Local files currently known:
  F:/GIS/LDEM_80S_20MPP_ADJ_HILL.tiff   hillshade, already baked, do not reuse
  F:/GIS/LDEM_80S_20MPP_ADJ.tiff        DEM, used for normals, not albedo
  E:/GIS/Lunar_LRO_LROC-WAC_Mosaic_global_100m_June2013.tif
      morphology mosaic, still contains lighting, do not use as albedo

Download:
  WAC EMP 643 nm south polar:
    https://pds.lroc.im-ldi.com/data/LRO-L-LROC-5-RDR-V1.0/LROLRC_2001/DATA/MDR/WAC_EMP/WAC_EMP_643NM_P900S0000_304P.TIF
  LOLA south polar albedo, for permanently shadowed fill:
    http://imbrium.mit.edu/DATA/LOLA_GDR/POLAR/FLOAT_IMG/LDAM_50S_1000M_FLOAT.IMG
    http://imbrium.mit.edu/DATA/LOLA_GDR/POLAR/FLOAT_IMG/LDAM_50S_1000M_FLOAT.LBL

Do not commit these rasters or the 45 GB tileset.
""".strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bake unshaded albedo into 3D Tiles GLB textures")
    parser.add_argument("--tiles", required=True, help="Source tileset directory or tileset.json")
    parser.add_argument("--albedo", help="WAC EMP GeoTIFF")
    parser.add_argument("--lola-albedo", help="Optional LOLA albedo GeoTIFF or PDS IMG")
    parser.add_argument("--out", required=True, help="Output tileset directory")
    parser.add_argument("--radius", type=float, default=1737400.0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--albedo-scale", type=float, default=0.0, help="0 = auto")
    parser.add_argument("--check-only", action="store_true", help="Only check that albedo files exist")
    return parser.parse_args()


def tileset_json_path(tiles: Path) -> Path:
    tiles = Path(tiles)
    if tiles.is_file():
        return tiles
    candidate = tiles / "tileset.json"
    if not candidate.exists():
        raise SystemExit(f"tileset.json not found under {tiles}")
    return candidate


def copy_tileset_tree(src_dir: Path, dst_dir: Path) -> None:
    for path in src_dir.rglob("*"):
        rel = path.relative_to(src_dir)
        target = dst_dir / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.suffix.lower() not in {".glb"}:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def decode_image_size(image_bytes: bytes) -> tuple[int, int]:
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit("Pillow is required: pip install pillow") from exc
    with Image.open(io.BytesIO(image_bytes)) as image:
        return image.size


def encode_png_gray(gray: np.ndarray) -> bytes:
    from PIL import Image

    image = Image.fromarray(gray, mode="L")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def rasterize_albedo(
    positions_world: np.ndarray,
    uvs: np.ndarray,
    indices: np.ndarray,
    width: int,
    height: int,
    albedo_raster,
    lola_raster,
    radius: float,
    albedo_scale: float | None,
) -> np.ndarray:
    canvas = np.full((height, width), np.nan, dtype=np.float64)
    tris = indices.reshape(-1, 3)
    for i0, i1, i2 in tris:
        pts = np.stack([uvs[i0], uvs[i1], uvs[i2]], axis=0)
        xs = pts[:, 0] * (width - 1)
        ys = (1.0 - pts[:, 1]) * (height - 1)
        min_x = max(int(np.floor(xs.min())), 0)
        max_x = min(int(np.ceil(xs.max())), width - 1)
        min_y = max(int(np.floor(ys.min())), 0)
        max_y = min(int(np.ceil(ys.max())), height - 1)
        if min_x > max_x or min_y > max_y:
            continue
        v0 = np.array([xs[0], ys[0]], dtype=np.float64)
        v1 = np.array([xs[1], ys[1]], dtype=np.float64)
        v2 = np.array([xs[2], ys[2]], dtype=np.float64)
        denom = (v1[1] - v2[1]) * (v0[0] - v2[0]) + (v2[0] - v1[0]) * (v0[1] - v2[1])
        if abs(denom) < 1e-12:
            continue
        grid_x, grid_y = np.meshgrid(
            np.arange(min_x, max_x + 1, dtype=np.float64),
            np.arange(min_y, max_y + 1, dtype=np.float64),
        )
        w0 = ((v1[1] - v2[1]) * (grid_x - v2[0]) + (v2[0] - v1[0]) * (grid_y - v2[1])) / denom
        w1 = ((v2[1] - v0[1]) * (grid_x - v2[0]) + (v0[0] - v2[0]) * (grid_y - v2[1])) / denom
        w2 = 1.0 - w0 - w1
        mask = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(mask):
            continue
        world = (
            w0[mask][:, None] * positions_world[i0]
            + w1[mask][:, None] * positions_world[i1]
            + w2[mask][:, None] * positions_world[i2]
        )
        sample = sample_raster_ecef(albedo_raster, world, radius_m=radius)
        if lola_raster is not None:
            fill = (~np.isfinite(sample)) | (sample <= 0.0)
            if np.any(fill):
                sample = sample.copy()
                sample[fill] = sample_raster_ecef(lola_raster, world[fill], radius_m=radius)
        canvas[grid_y[mask].astype(np.int64), grid_x[mask].astype(np.int64)] = sample
    mask = np.isfinite(canvas)
    if np.any(mask):
        canvas = np.where(mask, canvas, float(np.nanmean(canvas[mask])))
    else:
        canvas[:] = 0.0
    return stretch_albedo_to_u8(canvas, scale=albedo_scale)


def process_one(
    src_glb: str,
    dst_glb: str,
    tile_transform: list[float],
    albedo_path: str,
    lola_path: str | None,
    radius: float,
    albedo_scale: float,
) -> dict:
    glb = read_glb(Path(src_glb))
    arrays = primitive_arrays(glb)
    if not arrays["has_texcoord"]:
        raise ValueError(f"{src_glb} has no TEXCOORD_0")
    image_bytes, _mime = extract_image_bytes(glb)
    width, height = decode_image_size(image_bytes)
    matrix = choose_world_matrix(
        glb,
        np.asarray(tile_transform, dtype=np.float64).reshape((4, 4), order="F"),
        arrays["positions"],
    )
    world = transform_points(matrix, arrays["positions"])
    albedo = cached_raster(albedo_path)
    lola = cached_raster(lola_path)
    scale = None if albedo_scale <= 0.0 else albedo_scale
    gray = rasterize_albedo(
        world,
        arrays["uvs"],
        arrays["indices"],
        width,
        height,
        albedo,
        lola,
        radius,
        scale,
    )
    replace_base_color_image(glb, encode_png_gray(gray), "image/png")
    Path(dst_glb).parent.mkdir(parents=True, exist_ok=True)
    write_glb(Path(dst_glb), glb)
    return {"src": src_glb, "dst": dst_glb, "width": width, "height": height}


def main() -> None:
    args = parse_args()
    if not args.albedo:
        raise SystemExit(MISSING_DATA_HELP)
    albedo_path = Path(args.albedo)
    if not albedo_path.exists():
        raise SystemExit(f"albedo raster not found: {albedo_path}\n\n{MISSING_DATA_HELP}")
    refuse_if_not_albedo(albedo_path)
    lola_path = Path(args.lola_albedo) if args.lola_albedo else None
    if lola_path is not None:
        if not lola_path.exists():
            raise SystemExit(f"LOLA albedo not found: {lola_path}")
        refuse_if_not_albedo(lola_path)
    if args.check_only:
        print("albedo inputs look usable")
        print(f"  WAC/primary: {albedo_path}")
        if lola_path:
            print(f"  LOLA fill: {lola_path}")
        return

    src_json = tileset_json_path(Path(args.tiles)).resolve()
    src_dir = src_json.parent
    out_dir = Path(args.out).resolve()
    if out_dir.resolve() == src_dir.resolve():
        raise SystemExit("refusing to overwrite the source tileset, pass a different --out directory")
    if out_dir.exists() and any(out_dir.iterdir()) and not args.overwrite:
        raise SystemExit(f"{out_dir} already exists, pass --overwrite to reuse it")
    out_dir.mkdir(parents=True, exist_ok=True)
    copy_tileset_tree(src_dir, out_dir)

    jobs = []
    for content_path, transform, _tile in walk_tileset(src_json):
        rel = content_path.relative_to(src_dir)
        jobs.append((content_path, out_dir / rel, transform))
        if args.limit and len(jobs) >= args.limit:
            break
    if not jobs:
        raise SystemExit("no GLB content found in the tileset")

    print(f"replacing hillshade textures for {len(jobs)} GLB files -> {out_dir}")
    results = []
    worker_args = []
    for src, dst, transform in jobs:
        worker_args.append(
            (
                str(src),
                str(dst),
                transform.reshape(16, order="F").tolist(),
                str(albedo_path),
                None if lola_path is None else str(lola_path),
                args.radius,
                args.albedo_scale,
            )
        )
    if args.workers <= 1:
        for item in worker_args:
            results.append(process_one(*item))
            if len(results) % 20 == 0 or len(results) == len(jobs):
                print(f"  {len(results)}/{len(jobs)}")
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(process_one, *item) for item in worker_args]
            for future in as_completed(futures):
                results.append(future.result())
                if len(results) % 20 == 0 or len(results) == len(jobs):
                    print(f"  {len(results)}/{len(jobs)}")

    report = {
        "source": str(src_dir),
        "output": str(out_dir),
        "albedo": str(albedo_path),
        "lola_albedo": None if lola_path is None else str(lola_path),
        "glb_count": len(results),
    }
    (out_dir / "albedo_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
