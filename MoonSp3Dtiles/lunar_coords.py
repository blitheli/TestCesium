"""Moon body-fixed coordinates and south polar stereographic projection."""

from __future__ import annotations

import math
from typing import Iterable

import numpy as np

MOON_RADIUS_M = 1737400.0


def lonlat_to_ecef(lon_rad: np.ndarray, lat_rad: np.ndarray, height_m: np.ndarray, radius_m: float = MOON_RADIUS_M) -> np.ndarray:
    r = radius_m + height_m
    cos_lat = np.cos(lat_rad)
    x = r * cos_lat * np.cos(lon_rad)
    y = r * cos_lat * np.sin(lon_rad)
    z = r * np.sin(lat_rad)
    return np.stack([x, y, z], axis=-1)


def ecef_to_lonlat(xyz: np.ndarray, radius_m: float = MOON_RADIUS_M) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x = xyz[..., 0]
    y = xyz[..., 1]
    z = xyz[..., 2]
    lon = np.arctan2(y, x)
    hyp = np.hypot(x, y)
    lat = np.arctan2(z, hyp)
    height = np.sqrt(x * x + y * y + z * z) - radius_m
    return lon, lat, height


def south_polar_stereo_forward(
    lon_rad: np.ndarray,
    lat_rad: np.ndarray,
    radius_m: float = MOON_RADIUS_M,
    lon0_rad: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Spherical south polar stereographic, true scale at the pole, lon0 = 0.

    Matches LOLA GDR polar maps: center latitude -90, center longitude 0,
    x = rho * sin(lon - lon0), y = rho * cos(lon - lon0) wait:
    LOLA/PDS polar stereographic typically uses
    x east, y toward lon0? Standard USGS south polar:
    x = rho * sin(lon - lon0)
    y = rho * cos(lon - lon0)
    with rho = 2 R tan(pi/4 + lat/2).
    """
    rho = 2.0 * radius_m * np.tan(0.25 * math.pi + 0.5 * lat_rad)
    dlon = lon_rad - lon0_rad
    x = rho * np.sin(dlon)
    y = rho * np.cos(dlon)
    return x, y


def south_polar_stereo_inverse(
    x: np.ndarray,
    y: np.ndarray,
    radius_m: float = MOON_RADIUS_M,
    lon0_rad: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    rho = np.hypot(x, y)
    lat = 2.0 * np.arctan(rho / (2.0 * radius_m)) - 0.5 * math.pi
    lon = lon0_rad + np.arctan2(x, y)
    lon = (lon + math.pi) % (2.0 * math.pi) - math.pi
    return lon, lat


def mat4_identity() -> np.ndarray:
    return np.eye(4, dtype=np.float64)


def mat4_from_column_major(values: Iterable[float]) -> np.ndarray:
    arr = np.asarray(list(values), dtype=np.float64)
    if arr.size != 16:
        raise ValueError("4x4 matrix must have 16 numbers")
    return arr.reshape((4, 4), order="F")


def mat4_from_trs(translation=None, rotation=None, scale=None) -> np.ndarray:
    t = np.zeros(3, dtype=np.float64) if translation is None else np.asarray(translation, dtype=np.float64)
    s = np.ones(3, dtype=np.float64) if scale is None else np.asarray(scale, dtype=np.float64)
    if rotation is None:
        r = np.eye(3, dtype=np.float64)
    else:
        q = np.asarray(rotation, dtype=np.float64)
        x, y, z, w = q
        r = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ],
            dtype=np.float64,
        )
    m = mat4_identity()
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


Y_UP_TO_Z_UP = np.array(
    [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, -1.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)

Z_UP_TO_Y_UP = np.array(
    [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, -1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)


def transform_points(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    ones = np.ones((points.shape[0], 1), dtype=np.float64)
    homo = np.concatenate([points.astype(np.float64), ones], axis=1)
    out = homo @ matrix.T
    return out[:, :3]


def transform_normals(matrix: np.ndarray, normals_world: np.ndarray) -> np.ndarray:
    linear = matrix[:3, :3]
    # n_local = normalize(M^T * n_world) when M maps local -> world and is invertible.
    local = normals_world @ linear
    lens = np.linalg.norm(local, axis=1, keepdims=True)
    lens = np.maximum(lens, 1e-12)
    return local / lens


def lunar_lambert(mu0: np.ndarray, mu: np.ndarray, phase_rad: np.ndarray, weight: np.ndarray | None = None) -> np.ndarray:
    """McEwen-style Lunar-Lambert mix of Lambert and Lommel-Seeliger.

    L(g) defaults to 1 - g/pi, matching the page shader.
    """
    mu0 = np.clip(mu0, 0.0, 1.0)
    mu = np.clip(mu, 0.0, 1.0)
    if weight is None:
        weight = np.clip(1.0 - phase_rad / math.pi, 0.0, 1.0)
    lommel = 2.0 * mu0 / np.maximum(mu0 + mu, 1e-4)
    return (1.0 - weight) * mu0 + weight * lommel
