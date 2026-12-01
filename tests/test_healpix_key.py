"""Tests for the HEALPix (NESTED) key helpers.

These tests use synthetic points only; they do not read data/.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from cng_spatial_index.healpix_key import (
    expand_cells_to_ranges,
    healpix_bbox_ranges,
    healpix_cell_center,
    healpix_cone_ranges,
    healpix_encode_points,
    healpix_naive_bbox_range,
    healpix_polygon_ranges,
    in_ranges,
)

# Taito-ku, Tokyo (the bench area)
TAITO_LON = 139.785
TAITO_LAT = 35.713
EARTH_R_M = 6_371_008.8


def _cell_width_m(depth: int) -> float:
    # sqrt(4*pi / (12 * 4**depth)) radians
    return math.sqrt(4 * math.pi / (12 * 4**depth)) * EARTH_R_M


def _haversine_m(lon1, lat1, lon2, lat2):
    lon1, lat1, lon2, lat2 = map(np.radians, (lon1, lat1, lon2, lat2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_R_M * np.arcsin(np.sqrt(a))


def _random_bbox(rng, lon0, lat0, spread, max_size):
    cx = lon0 + rng.uniform(-spread, spread)
    cy = lat0 + rng.uniform(-spread, spread)
    w = rng.uniform(max_size / 50, max_size)
    h = rng.uniform(max_size / 50, max_size)
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def _points_in_bbox(rng, bbox, n):
    minx, miny, maxx, maxy = bbox
    lon = rng.uniform(minx, maxx, n)
    lat = rng.uniform(miny, maxy, n)
    # include the four corners and edge midpoints: closed-box semantics like bbox_cols
    lon = np.concatenate([lon, [minx, maxx, minx, maxx, (minx + maxx) / 2, minx]])
    lat = np.concatenate([lat, [miny, miny, maxy, maxy, maxy, (miny + maxy) / 2]])
    return lon, lat


# -----------------------------------------------------------------------
# Point encoding
# -----------------------------------------------------------------------

@pytest.mark.parametrize("depth", [13, 15, 17])
def test_point_roundtrip_center_is_near(depth):
    rng = np.random.default_rng(depth)
    lon = rng.uniform(-180, 180, 2000)
    lat = rng.uniform(-85, 85, 2000)
    ipix = healpix_encode_points(lon, lat, depth)
    assert ipix.dtype == np.uint64
    assert ipix.max() < 12 * 4**depth
    clon, clat = healpix_cell_center(ipix, depth)
    assert clon.min() >= -180 and clon.max() <= 180
    d = _haversine_m(lon, lat, clon, clat)
    # a cell is roughly a rhombus of side ~cell_width; its center is within one width
    assert d.max() < 1.5 * _cell_width_m(depth)


def test_negative_longitude_is_same_as_wrapped():
    a = healpix_encode_points(np.array([-10.0, -179.9]), np.array([5.0, -30.0]), 15)
    b = healpix_encode_points(np.array([350.0, 180.1]), np.array([5.0, -30.0]), 15)
    assert np.array_equal(a, b)


def test_point_scalar_input():
    ipix = healpix_encode_points(TAITO_LON, TAITO_LAT, 17)
    assert ipix.shape == (1,)


# -----------------------------------------------------------------------
# Range helpers
# -----------------------------------------------------------------------

def test_expand_coarse_cell_to_target_depth():
    # a depth-15 cell expands to 4**2 consecutive depth-17 ids
    ranges = expand_cells_to_ranges(np.array([5], dtype=np.uint64), np.array([15]), 17)
    assert ranges == [(5 * 16, 5 * 16 + 15)]


def test_expand_merges_adjacent_and_mixed_depths():
    ipix = np.array([1, 8, 9, 3], dtype=np.uint64)
    depth = np.array([13, 14, 14, 14])
    # depth13 cell 1 -> depth14 [4, 7]; depth14 3 is alone; 8,9 adjacent to [4,7]
    assert expand_cells_to_ranges(ipix, depth, 14) == [(3, 9)]


def test_expand_rejects_finer_cells():
    with pytest.raises(ValueError):
        expand_cells_to_ranges(np.array([1], dtype=np.uint64), np.array([16]), 15)


def _assert_sorted_disjoint(ranges):
    assert ranges, "empty cover"
    for lo, hi in ranges:
        assert lo <= hi
    for (_, h1), (l2, _) in zip(ranges, ranges[1:]):
        # strictly separated: touching ranges should have been merged
        assert h1 + 1 < l2


# -----------------------------------------------------------------------
# Cover correctness: no false negatives
# -----------------------------------------------------------------------

@pytest.mark.parametrize("depth", [13, 15, 17])
def test_bbox_cover_contains_all_points_taito(depth):
    rng = np.random.default_rng(100 + depth)
    for _ in range(60):
        bbox = _random_bbox(rng, TAITO_LON, TAITO_LAT, 0.05, 0.1)
        ranges = healpix_bbox_ranges(*bbox, depth)
        _assert_sorted_disjoint(ranges)
        lon, lat = _points_in_bbox(rng, bbox, 400)
        ipix = healpix_encode_points(lon, lat, depth)
        assert in_ranges(ipix, ranges).all(), bbox


@pytest.mark.parametrize("depth", [13, 17])
def test_bbox_cover_contains_all_points_global(depth):
    rng = np.random.default_rng(200 + depth)
    for _ in range(60):
        lon0 = rng.uniform(-179, 179)
        lat0 = rng.uniform(-80, 80)
        bbox = _random_bbox(rng, lon0, lat0, 0.0, 0.2)
        ranges = healpix_bbox_ranges(*bbox, depth)
        _assert_sorted_disjoint(ranges)
        lon, lat = _points_in_bbox(rng, bbox, 300)
        ipix = healpix_encode_points(lon, lat, depth)
        assert in_ranges(ipix, ranges).all(), bbox


def test_bbox_cover_across_prime_meridian():
    rng = np.random.default_rng(7)
    bbox = (-0.03, 51.47, 0.02, 51.50)  # Greenwich
    ranges = healpix_bbox_ranges(*bbox, 15)
    lon, lat = _points_in_bbox(rng, bbox, 2000)
    assert in_ranges(healpix_encode_points(lon, lat, 15), ranges).all()


def test_bbox_cover_is_not_absurdly_large():
    # a ~1 km box at depth 17 (~50 m cells) must not cover more than a few x its area
    bbox = (TAITO_LON - 0.005, TAITO_LAT - 0.005, TAITO_LON + 0.005, TAITO_LAT + 0.005)
    ranges = healpix_bbox_ranges(*bbox, 17)
    n_cells = sum(hi - lo + 1 for lo, hi in ranges)
    box_area = (0.01 * 111_320 * math.cos(math.radians(TAITO_LAT))) * (0.01 * 110_574)
    assert n_cells * _cell_width_m(17) ** 2 < 2.0 * box_area


def test_polygon_cover_contains_all_points():
    from shapely.geometry import Point, Polygon

    rng = np.random.default_rng(11)
    poly = Polygon([(139.77, 35.70), (139.80, 35.705), (139.795, 35.73), (139.775, 35.72)])
    ranges = healpix_polygon_ranges(poly, 16)
    _assert_sorted_disjoint(ranges)
    minx, miny, maxx, maxy = poly.bounds
    lon = rng.uniform(minx, maxx, 5000)
    lat = rng.uniform(miny, maxy, 5000)
    inside = np.array([poly.covers(Point(x, y)) for x, y in zip(lon, lat)])
    ipix = healpix_encode_points(lon[inside], lat[inside], 16)
    assert in_ranges(ipix, ranges).all()


@pytest.mark.parametrize("radius_m", [100, 500, 2000])
def test_cone_cover_contains_all_points(radius_m):
    rng = np.random.default_rng(radius_m)
    depth = 16
    ranges = healpix_cone_ranges(TAITO_LON, TAITO_LAT, radius_m, depth)
    _assert_sorted_disjoint(ranges)
    deg = radius_m / 90_000
    lon = TAITO_LON + rng.uniform(-deg * 1.3, deg * 1.3, 20_000)
    lat = TAITO_LAT + rng.uniform(-deg, deg, 20_000)
    inside = _haversine_m(TAITO_LON, TAITO_LAT, lon, lat) <= radius_m
    assert inside.sum() > 1000
    ipix = healpix_encode_points(lon[inside], lat[inside], depth)
    assert in_ranges(ipix, ranges).all()


# -----------------------------------------------------------------------
# Naive four-corner min/max range
# -----------------------------------------------------------------------

def test_naive_range_is_single_ordered_range():
    lo, hi = healpix_naive_bbox_range(139.78, 35.71, 139.79, 35.72, 15)
    assert lo <= hi


def test_naive_range_can_miss_points():
    """Reproduce a false negative of the four-corner min/max range.

    Hypothesis: the NESTED grid is tilted with respect to the lon/lat axes, so the
    four corners of a lon/lat box are not the extreme ipix values of the box.
    We search random boxes around Taito-ku and require at least one miss.
    """
    rng = np.random.default_rng(42)
    found = None
    for _ in range(2000):
        bbox = _random_bbox(rng, TAITO_LON, TAITO_LAT, 0.05, 0.05)
        depth = int(rng.integers(13, 18))
        lo, hi = healpix_naive_bbox_range(*bbox, depth)
        lon, lat = _points_in_bbox(rng, bbox, 300)
        ipix = healpix_encode_points(lon, lat, depth)
        miss = (ipix < lo) | (ipix > hi)
        if miss.any():
            found = (bbox, depth, int(miss.sum()))
            break
    assert found is not None, "naive four-corner range never missed a point"
