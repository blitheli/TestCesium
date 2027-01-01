#!/usr/bin/env python3
"""Run albedo replacement and DEM normal writing into a new tileset directory."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare lit lunar south pole tiles")
    parser.add_argument("--tiles", default=r"F:\GIS\out\ldem80s")
    parser.add_argument("--dem", default=r"F:\GIS\LDEM_80S_20MPP_ADJ.tiff")
    parser.add_argument("--albedo", default="", help="WAC EMP GeoTIFF, required for step 1")
    parser.add_argument("--lola-albedo", default="", help="Optional LOLA albedo for PSR fill")
    parser.add_argument("--out", default=r"F:\GIS\out\ldem80s_lit")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--skip-albedo", action="store_true", help="Only write normals")
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def run(script: str, extra: list[str]) -> None:
    cmd = [sys.executable, str(ROOT / script), *extra]
    print(" ".join(cmd))
    subprocess.check_call(cmd)


def main() -> None:
    args = parse_args()
    out_dir = Path(args.out)
    mid_dir = out_dir.parent / (out_dir.name + "_albedo")
    overwrite = ["--overwrite"] if args.overwrite else []
    limit = ["--limit", str(args.limit)] if args.limit else []
    workers = ["--workers", str(args.workers)]

    tiles_for_normals = args.tiles
    if not args.skip_albedo:
        if not args.albedo:
            raise SystemExit(
                "step 1 needs --albedo pointing at WAC_EMP_643NM_P900S0000_304P.TIF. "
                "If that file is not downloaded yet, rerun with --skip-albedo to write normals only."
            )
        albedo_cmd = [
            "--tiles",
            args.tiles,
            "--albedo",
            args.albedo,
            "--out",
            str(mid_dir),
            *workers,
            *limit,
            *overwrite,
        ]
        if args.lola_albedo:
            albedo_cmd.extend(["--lola-albedo", args.lola_albedo])
        run("replace_albedo.py", albedo_cmd)
        tiles_for_normals = str(mid_dir)

    run(
        "write_dem_normals.py",
        [
            "--tiles",
            tiles_for_normals,
            "--dem",
            args.dem,
            "--out",
            str(out_dir),
            *workers,
            *limit,
            *overwrite,
        ],
    )
    print("done. Point the page or the directory junction at:")
    print(f"  {out_dir}")
    print("Keep the original F:\\GIS\\out\\ldem80s unchanged.")


if __name__ == "__main__":
    main()
