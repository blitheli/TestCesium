#!/usr/bin/env python3
"""Write smooth DEM-slope NORMAL attributes into lunar south pole GLB tiles.

Default: read --tiles, write a new directory, leave the original tiles untouched.
Normals come from the original DEM, so neighboring tiles share one slope field.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from glb_io import add_or_replace_normals, choose_world_matrix, primitive_arrays, read_glb, write_glb
from lunar_coords import transform_normals, transform_points
from raster_io import dem_ecef_normals, read_raster
from tileset_walk import walk_tileset

_DEM_CACHE = {}


def cached_dem(dem_path: str):
    raster = _DEM_CACHE.get(dem_path)
    if raster is None:
        raster = read_raster(Path(dem_path))
        _DEM_CACHE[dem_path] = raster
    return raster


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write DEM-slope normals into 3D Tiles GLB files")
    parser.add_argument("--tiles", required=True, help="Source tileset directory or tileset.json")
    parser.add_argument("--dem", required=True, help="LOLA DEM GeoTIFF, e.g. LDEM_80S_20MPP_ADJ.tiff")
    parser.add_argument("--out", required=True, help="Output tileset directory")
    parser.add_argument("--radius", type=float, default=1737400.0, help="Moon sphere radius in meters")
    parser.add_argument("--workers", type=int, default=1, help="Process count")
    parser.add_argument("--limit", type=int, default=0, help="Only process the first N GLB files, 0 = all")
    parser.add_argument("--overwrite", action="store_true", help="Allow writing into an existing output directory")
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


def process_one(src_glb: str, dst_glb: str, tile_transform: list[float], dem_path: str, radius: float) -> dict:
    glb = read_glb(Path(src_glb))
    arrays = primitive_arrays(glb)
    matrix = choose_world_matrix(
        glb,
        np.asarray(tile_transform, dtype=np.float64).reshape((4, 4), order="F"),
        arrays["positions"],
    )
    world = transform_points(matrix, arrays["positions"])
    dem = cached_dem(dem_path)
    normals_world = dem_ecef_normals(dem, world, radius_m=radius)
    normals_local = transform_normals(matrix, normals_world)
    add_or_replace_normals(glb, normals_local)
    write_glb(Path(dst_glb), glb)
    return {
        "src": src_glb,
        "dst": dst_glb,
        "vertices": int(len(arrays["positions"])),
        "had_normals": bool(arrays["has_normals"]),
    }


def main() -> None:
    args = parse_args()
    src_json = tileset_json_path(Path(args.tiles)).resolve()
    src_dir = src_json.parent
    out_dir = Path(args.out).resolve()
    dem_path = Path(args.dem).resolve()
    if not dem_path.exists():
        raise SystemExit(f"DEM not found: {dem_path}")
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

    print(f"writing DEM normals for {len(jobs)} GLB files -> {out_dir}")
    results = []
    if args.workers <= 1:
        for src, dst, transform in jobs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            results.append(
                process_one(
                    str(src),
                    str(dst),
                    transform.reshape(16, order="F").tolist(),
                    str(dem_path),
                    args.radius,
                )
            )
            if len(results) % 50 == 0 or len(results) == len(jobs):
                print(f"  {len(results)}/{len(jobs)}")
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = []
            for src, dst, transform in jobs:
                dst.parent.mkdir(parents=True, exist_ok=True)
                futures.append(
                    pool.submit(
                        process_one,
                        str(src),
                        str(dst),
                        transform.reshape(16, order="F").tolist(),
                        str(dem_path),
                        args.radius,
                    )
                )
            for future in as_completed(futures):
                results.append(future.result())
                if len(results) % 50 == 0 or len(results) == len(jobs):
                    print(f"  {len(results)}/{len(jobs)}")

    report = {
        "source": str(src_dir),
        "output": str(out_dir),
        "dem": str(dem_path),
        "glb_count": len(results),
        "vertices": int(sum(item["vertices"] for item in results)),
    }
    (out_dir / "normals_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
