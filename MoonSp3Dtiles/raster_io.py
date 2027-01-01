"""Read DEM / albedo rasters and sample them in moon body-fixed coordinates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from lunar_coords import (
    MOON_RADIUS_M,
    ecef_to_lonlat,
    south_polar_stereo_forward,
)

HILLSHADE_MARKERS = ("hill", "hillshade", "adj_hill")
MORPHOLOGY_MARKERS = ("mosaic_global", "wac_global", "morpholog")


@dataclass
class Raster:
    data: np.ndarray
    transform: tuple[float, float, float, float, float, float]
    nodata: float | None
    path: Path
    kind: str

    @property
    def height(self) -> int:
        return int(self.data.shape[0])

    @property
    def width(self) -> int:
        return int(self.data.shape[1])


def classify_raster_name(path: Path) -> str:
    name = path.name.lower()
    if any(marker in name for marker in HILLSHADE_MARKERS):
        return "hillshade"
    if any(marker in name for marker in MORPHOLOGY_MARKERS):
        return "morphology"
    if "ldem" in name and "hill" not in name:
        return "dem"
    if "ldam" in name or "albedo" in name or "wac_emp" in name:
        return "albedo"
    return "unknown"


def refuse_if_not_albedo(path: Path) -> None:
    kind = classify_raster_name(path)
    if kind == "hillshade":
        raise SystemExit(
            f"{path} looks like a hillshade, not an unshaded albedo. "
            "Use WAC empirically normalized reflectance or LOLA albedo."
        )
    if kind == "morphology":
        raise SystemExit(
            f"{path} looks like a morphology mosaic, which still contains lighting. "
            "Use WAC_EMP_643NM_P900S0000_304P, not Lunar_LRO_LROC-WAC_Mosaic_global_100m_June2013."
        )


def _affine_from_rasterio(ds) -> tuple[float, float, float, float, float, float]:
    t = ds.transform
    return (float(t.a), float(t.b), float(t.c), float(t.d), float(t.e), float(t.f))


def read_geotiff(path: Path) -> Raster:
    path = Path(path)
    try:
        import rasterio
    except ImportError as exc:
        raise SystemExit(
            "Reading GeoTIFF needs rasterio. On Windows: pip install rasterio numpy pillow"
        ) from exc
    with rasterio.open(path) as ds:
        data = ds.read(1).astype(np.float64)
        nodata = ds.nodata
        transform = _affine_from_rasterio(ds)
    return Raster(
        data=data,
        transform=transform,
        nodata=None if nodata is None else float(nodata),
        path=path,
        kind=classify_raster_name(path),
    )


def _parse_lbl_value(text: str, key: str) -> str | None:
    match = re.search(rf"{key}\s*=\s*([^\n]+)", text)
    if not match:
        return None
    return match.group(1).strip().strip('"')


def read_lola_pds(img_path: Path, lbl_path: Path | None = None) -> Raster:
    img_path = Path(img_path)
    if lbl_path is None:
        candidate = img_path.with_suffix(".LBL")
        if not candidate.exists():
            candidate = img_path.with_suffix(".lbl")
        lbl_path = candidate
    text = Path(lbl_path).read_text(encoding="ascii", errors="replace")
    lines = int(float(_parse_lbl_value(text, "LINES") or "0"))
    samples = int(float(_parse_lbl_value(text, "LINE_SAMPLES") or "0"))
    sample_type = (_parse_lbl_value(text, "SAMPLE_TYPE") or "PC_REAL").upper()
    bits = int(float(_parse_lbl_value(text, "SAMPLE_BITS") or "32"))
    scale = float(_parse_lbl_value(text, "MAP_SCALE") or "1000")
    line_off = float(_parse_lbl_value(text, "LINE_PROJECTION_OFFSET") or str(lines / 2.0))
    samp_off = float(_parse_lbl_value(text, "SAMPLE_PROJECTION_OFFSET") or str(samples / 2.0))
    if bits != 32 or "REAL" not in sample_type:
        raise SystemExit(f"{img_path} is not a 32-bit float LOLA IMG")
    dtype = "<f4" if sample_type.startswith("PC") else ">f4"
    data = np.fromfile(img_path, dtype=dtype, count=lines * samples).astype(np.float64).reshape(lines, samples)
    # PDS polar: sample 1 is left, line 1 is top. Pixel centers use projection offsets.
    # x = (sample - SAMPLE_PROJECTION_OFFSET) * MAP_SCALE
    # y = (LINE_PROJECTION_OFFSET - line) * MAP_SCALE
    # rasterio affine: x = c + a * col, y = f + e * row, col/row 0-based, pixel center +0.5
    # col = sample - 1, so x = (col + 1 - samp_off) * scale = scale * col + scale * (1 - samp_off)
    # For pixel-is-point vs area, LOLA labels say pixel registration.
    west = scale * (0.5 - samp_off)
    north = scale * (line_off - 0.5)
    transform = (scale, 0.0, west, 0.0, -scale, north)
    return Raster(data=data, transform=transform, nodata=None, path=img_path, kind="albedo")


def read_raster(path: Path) -> Raster:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".tif", ".tiff"}:
        return read_geotiff(path)
    if suffix == ".img":
        return read_lola_pds(path)
    raise SystemExit(f"unsupported raster type: {path}")


def map_xy_to_rowcol(raster: Raster, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a, b, c, d, e, f = raster.transform
    if abs(b) > 1e-12 or abs(d) > 1e-12:
        det = a * e - b * d
        col = (e * (x - c) - b * (y - f)) / det
        row = (-d * (x - c) + a * (y - f)) / det
    else:
        col = (x - c) / a
        row = (y - f) / e
    # geotransform maps pixel corner; sample at pixel center
    return row - 0.5, col - 0.5


def bilinear_sample(raster: Raster, row: np.ndarray, col: np.ndarray) -> np.ndarray:
    data = raster.data
    h, w = data.shape
    r0 = np.floor(row).astype(np.int64)
    c0 = np.floor(col).astype(np.int64)
    r1 = r0 + 1
    c1 = c0 + 1
    wr = row - r0
    wc = col - c0
    r0c = np.clip(r0, 0, h - 1)
    r1c = np.clip(r1, 0, h - 1)
    c0c = np.clip(c0, 0, w - 1)
    c1c = np.clip(c1, 0, w - 1)
    v00 = data[r0c, c0c]
    v01 = data[r0c, c1c]
    v10 = data[r1c, c0c]
    v11 = data[r1c, c1c]
    sampled = (v00 * (1 - wc) + v01 * wc) * (1 - wr) + (v10 * (1 - wc) + v11 * wc) * wr
    inside = (row >= -0.5) & (col >= -0.5) & (row <= h - 0.5) & (col <= w - 0.5)
    sampled = np.where(inside, sampled, np.nan)
    if raster.nodata is not None:
        sampled = np.where(np.isclose(sampled, raster.nodata), np.nan, sampled)
    return sampled


def sample_raster_lonlat(raster: Raster, lon: np.ndarray, lat: np.ndarray, radius_m: float = MOON_RADIUS_M) -> np.ndarray:
    x, y = south_polar_stereo_forward(lon, lat, radius_m=radius_m)
    row, col = map_xy_to_rowcol(raster, x, y)
    return bilinear_sample(raster, row, col)


def sample_raster_ecef(raster: Raster, xyz: np.ndarray, radius_m: float = MOON_RADIUS_M) -> np.ndarray:
    lon, lat, _ = ecef_to_lonlat(xyz, radius_m=radius_m)
    return sample_raster_lonlat(raster, lon, lat, radius_m=radius_m)


def dem_ecef_normals(dem: Raster, xyz: np.ndarray, radius_m: float = MOON_RADIUS_M, pixel_step: float = 1.0) -> np.ndarray:
    """Smooth normals from DEM slope. Adjacent tiles share the same DEM, so seams match."""
    lon, lat, _ = ecef_to_lonlat(xyz, radius_m=radius_m)
    x, y = south_polar_stereo_forward(lon, lat, radius_m=radius_m)
    a, _, _, _, e, _ = dem.transform
    dx = abs(a) * pixel_step
    dy = abs(e) * pixel_step

    def height_at(xx, yy):
        row, col = map_xy_to_rowcol(dem, xx, yy)
        return bilinear_sample(dem, row, col)

    h_l = height_at(x - dx, y)
    h_r = height_at(x + dx, y)
    h_d = height_at(x, y - dy)
    h_u = height_at(x, y + dy)
    from lunar_coords import lonlat_to_ecef

    # Reconstruct neighbor points with DEM heights and take the cross product.
    # Adjacent tiles sample the same DEM, so the slope field is continuous across seams.
    p_l = lonlat_to_ecef(*_inverse_xy(x - dx, y, radius_m), h_l, radius_m)
    p_r = lonlat_to_ecef(*_inverse_xy(x + dx, y, radius_m), h_r, radius_m)
    p_d = lonlat_to_ecef(*_inverse_xy(x, y - dy, radius_m), h_d, radius_m)
    p_u = lonlat_to_ecef(*_inverse_xy(x, y + dy, radius_m), h_u, radius_m)
    tangent_x = p_r - p_l
    tangent_y = p_u - p_d
    normals = np.cross(tangent_x, tangent_y)
    # Keep outward: compare with radial up.
    radial = xyz / np.maximum(np.linalg.norm(xyz, axis=1, keepdims=True), 1e-12)
    flip = np.sum(normals * radial, axis=1) < 0.0
    normals[flip] *= -1.0
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    bad = ~np.isfinite(lens[:, 0]) | (lens[:, 0] < 1e-12)
    normals = normals / np.maximum(lens, 1e-12)
    normals[bad] = radial[bad]
    return normals


def _inverse_xy(x, y, radius_m):
    from lunar_coords import south_polar_stereo_inverse

    return south_polar_stereo_inverse(x, y, radius_m=radius_m)


def stretch_albedo_to_u8(values: np.ndarray, scale: float | None = None) -> np.ndarray:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros(values.shape, dtype=np.uint8)
    vmax = float(np.nanmax(finite))
    if scale is None:
        if vmax > 1.5:
            scale = vmax
        else:
            # WAC EMP I/F is typically 0.05-0.25. Stretch to 8-bit so lighting contrast stays visible.
            scale = 0.25
    gray = np.clip(values / scale, 0.0, 1.0)
    gray = np.where(np.isfinite(gray), gray, 0.0)
    return np.round(gray * 255.0).astype(np.uint8)
