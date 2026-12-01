"""HEALPix (NESTED scheme) key helpers, built on cdshealpix (BSD-3-Clause).

Points are stored as NESTED ipix (uint64) at a fixed depth. A NESTED id at depth d
is a Z-order id inside one of the 12 base cells, so a coarser cell at depth d' < d
is exactly the contiguous id range [ipix << 2(d-d'), ((ipix + 1) << 2(d-d')) - 1].
Query regions (bbox, polygon, cone) are therefore turned into a sorted list of
disjoint [lo, hi] ranges at the storage depth and queried with BETWEEN.

Longitudes may be given in -180..180 (or 0..360); cdshealpix works in 0..360 and
the cell centers returned here are mapped back to -180..180.

The sphere is a unit sphere: lon/lat are used as spherical coordinates, and
distances in metres use the mean Earth radius below.
"""

from __future__ import annotations

from typing import Sequence

import astropy.units as u
import cdshealpix.nested as hp
import numpy as np
from astropy.coordinates import Latitude, Longitude

EARTH_RADIUS_M = 6_371_008.8

Range = tuple[int, int]


def _lon(values) -> Longitude:
    # Longitude wraps into [0, 360) deg, so -180..180 input is accepted as is.
    return Longitude(np.asarray(values, dtype=np.float64) * u.deg)


def _lat(values) -> Latitude:
    return Latitude(np.asarray(values, dtype=np.float64) * u.deg)


def healpix_cell_width_m(depth: int) -> float:
    """Approximate cell width (square root of the cell area) in metres."""
    return float(np.sqrt(4 * np.pi / (12 * 4**depth)) * EARTH_RADIUS_M)


# -----------------------------------------------------------------------
# Points
# -----------------------------------------------------------------------

def healpix_encode_points(lon, lat, depth: int) -> np.ndarray:
    """Return NESTED ipix (uint64, shape (n,)) of points at `depth`."""
    lon = np.atleast_1d(np.asarray(lon, dtype=np.float64))
    lat = np.atleast_1d(np.asarray(lat, dtype=np.float64))
    return hp.lonlat_to_healpix(_lon(lon), _lat(lat), depth).astype(np.uint64)


def healpix_cell_center(ipix, depth: int) -> tuple[np.ndarray, np.ndarray]:
    """Return (lon, lat) in degrees of cell centers, lon in -180..180."""
    ipix = np.atleast_1d(np.asarray(ipix, dtype=np.uint64))
    lon, lat = hp.healpix_to_lonlat(ipix, depth)
    lon_deg = (lon.deg + 180.0) % 360.0 - 180.0
    return lon_deg, lat.deg


# -----------------------------------------------------------------------
# Ranges
# -----------------------------------------------------------------------

def expand_cells_to_ranges(ipix, cell_depth, depth: int) -> list[Range]:
    """Expand cells of mixed depths (<= `depth`) into merged [lo, hi] ranges at `depth`.

    Ranges are sorted, disjoint, and touching ranges are merged, so the cover is exact
    (no id is added that is not inside one of the given cells).
    """
    ipix = np.atleast_1d(np.asarray(ipix, dtype=np.uint64))
    cell_depth = np.broadcast_to(np.atleast_1d(np.asarray(cell_depth, dtype=np.int64)),
                                 ipix.shape)
    if ipix.size == 0:
        return []
    if (cell_depth > depth).any():
        raise ValueError(f"cells deeper than target depth {depth}")
    shift = (2 * (depth - cell_depth)).astype(np.uint64)
    lo = ipix << shift
    hi = ((ipix + np.uint64(1)) << shift) - np.uint64(1)
    order = np.argsort(lo, kind="stable")
    lo, hi = lo[order], hi[order]

    ranges: list[Range] = []
    cur_lo, cur_hi = int(lo[0]), int(hi[0])
    for a, b in zip(lo[1:].tolist(), hi[1:].tolist()):
        if a <= cur_hi + 1:
            cur_hi = max(cur_hi, b)
        else:
            ranges.append((cur_lo, cur_hi))
            cur_lo, cur_hi = a, b
    ranges.append((cur_lo, cur_hi))
    return ranges


def in_ranges(ipix, ranges: Sequence[Range]) -> np.ndarray:
    """Vectorised membership test of ipix in sorted, disjoint ranges."""
    ipix = np.atleast_1d(np.asarray(ipix, dtype=np.uint64))
    if not ranges:
        return np.zeros(ipix.shape, dtype=bool)
    los = np.array([r[0] for r in ranges], dtype=np.uint64)
    his = np.array([r[1] for r in ranges], dtype=np.uint64)
    idx = np.searchsorted(los, ipix, side="right") - 1
    ok = idx >= 0
    idx_c = np.clip(idx, 0, None)
    return ok & (ipix <= his[idx_c])


def ranges_to_sql(ranges: Sequence[Range], col: str = "ipix") -> str:
    """OR-ed BETWEEN predicate for a list of ranges."""
    return " OR ".join(f"({col} BETWEEN {lo} AND {hi})" for lo, hi in ranges)


# -----------------------------------------------------------------------
# Region covers
# -----------------------------------------------------------------------

def healpix_bbox_cells(
    minx: float, miny: float, maxx: float, maxy: float, depth: int, *, flat: bool = False
) -> tuple[np.ndarray, np.ndarray]:
    """Cells (ipix, depth) overlapping a lon/lat box, via cdshealpix `zone_search`.

    A zone has meridian and parallel edges, which is what a lon/lat bbox is
    (`box_search` would use great-circle edges instead). With flat=False the cover is
    a MOC that may contain cells coarser than `depth`.

    A degenerate box (zero width or height) falls back to the cells of its corners.
    """
    if maxx < minx or maxy < miny:
        raise ValueError("bbox must satisfy minx <= maxx and miny <= maxy")
    if maxx - minx >= 360.0:
        raise ValueError("bbox wider than 360 degrees is not supported")
    if maxx > minx and maxy > miny:
        ipix, d, _ = hp.zone_search(
            Longitude(minx * u.deg), Latitude(miny * u.deg),
            Longitude(maxx * u.deg), Latitude(maxy * u.deg),
            depth=depth, flat=flat,
        )
        if len(ipix):
            return ipix.astype(np.uint64), d.astype(np.int64)
    corners = healpix_encode_points([minx, maxx, minx, maxx], [miny, miny, maxy, maxy], depth)
    corners = np.unique(corners)
    return corners, np.full(corners.shape, depth, dtype=np.int64)


def healpix_bbox_ranges(
    minx: float, miny: float, maxx: float, maxy: float, depth: int
) -> list[Range]:
    """Sorted, disjoint [lo, hi] ranges at `depth` covering a lon/lat box."""
    ipix, d = healpix_bbox_cells(minx, miny, maxx, maxy, depth, flat=False)
    return expand_cells_to_ranges(ipix, d, depth)


def healpix_polygon_ranges(polygon, depth: int) -> list[Range]:
    """Ranges at `depth` covering a shapely Polygon (exterior ring), via `polygon_search`."""
    coords = np.asarray(polygon.exterior.coords, dtype=np.float64)
    if len(coords) > 1 and np.array_equal(coords[0], coords[-1]):
        coords = coords[:-1]
    ipix, d, _ = hp.polygon_search(_lon(coords[:, 0]), _lat(coords[:, 1]), depth)
    return expand_cells_to_ranges(ipix, d, depth)


def healpix_cone_ranges(lon: float, lat: float, radius_m: float, depth: int) -> list[Range]:
    """Ranges at `depth` covering a spherical cap of `radius_m`, via `cone_search`."""
    ipix, d, _ = hp.cone_search(
        Longitude(lon * u.deg), Latitude(lat * u.deg),
        (radius_m / EARTH_RADIUS_M) * u.rad, depth,
    )
    return expand_cells_to_ranges(ipix, d, depth)


def healpix_naive_bbox_range(
    minx: float, miny: float, maxx: float, maxy: float, depth: int
) -> Range:
    """Single [min, max] range of the four corners' ipix (the naive scheme).

    This reproduces study-pg-spatial-index/systems/healpix/bench/points/*.sql, which
    queries `ipix BETWEEN min(corners) AND max(corners)`. It is not a cover: NESTED ids
    are a Z-order inside tilted base cells, so the box interior can fall outside it.
    """
    corners = healpix_encode_points([minx, maxx, minx, maxx], [miny, miny, maxy, maxy], depth)
    return int(corners.min()), int(corners.max())
