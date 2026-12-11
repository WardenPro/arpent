"""Outlines of the départements (arpent/departements.py): Etalab's file, and
where each one's label goes."""
from __future__ import annotations

import pytest

from arpent import departements
from arpent.departements import label_point


def _inside(polygon, point):
    """Even-odd test, holes included."""
    x, y = point
    xs = departements._crossings(polygon, y)
    return any(a <= x <= b for a, b in zip(xs[::2], xs[1::2], strict=True))


def _square(x0, y0, size):
    return [[x0, y0], [x0 + size, y0], [x0 + size, y0 + size], [x0, y0 + size], [x0, y0]]


def test_every_departement_is_read_once():
    outlines = departements.outlines()
    assert outlines is departements.outlines()
    assert len(outlines) == 109 and {"01", "2A", "2B", "54", "95", "971", "974", "976"} <= set(outlines)
    nancy = outlines["54"]
    assert (nancy.code, nancy.nom) == ("54", "Meurthe-et-Moselle")
    assert nancy.bbox == pytest.approx((5.426, 48.35, 7.123, 49.563))
    assert nancy.geometry["type"] == "MultiPolygon"


@pytest.mark.parametrize("code", sorted(departements.outlines()))
def test_each_label_sits_inside_its_departement(code):
    dep = departements.outlines()[code]
    polygons = departements._polygons(dep.geometry)
    assert any(_inside(polygon, dep.label) for polygon in polygons)
    w, s, e, n = dep.bbox
    assert w <= dep.label[0] <= e and s <= dep.label[1] <= n


def test_a_convex_outline_is_labelled_at_its_centroid():
    assert label_point([_square(0, 0, 2)]) == pytest.approx((1, 1))
    # Wound either way.
    assert label_point([_square(0, 0, 2)[::-1]]) == pytest.approx((1, 1))
    triangle = [[0, 0], [6, 0], [0, 3], [0, 0]]
    assert label_point([triangle]) == pytest.approx((2, 1))


def test_the_centroid_of_an_outline_either_way_round():
    triangle = [[0, 0], [6, 0], [0, 3], [0, 0]]
    assert departements._centroid(triangle) == pytest.approx((2, 1))
    assert departements._centroid(triangle[::-1]) == pytest.approx((2, 1))
    assert departements._centroid(_square(2, 3, 2)) == pytest.approx((3, 4))
    # An L: a 4×1 foot and a 1×3 upright, 7 square units.
    ell = [[0, 0], [4, 0], [4, 1], [1, 1], [1, 4], [0, 4], [0, 0]]
    assert departements._centroid(ell) == pytest.approx((9.5 / 7, 9.5 / 7))
    # Its centroid is off the L, at the inner corner: the upright is labelled.
    assert label_point([ell]) == pytest.approx((0.5, 9.5 / 7))


def test_a_vertex_on_the_line_is_crossed_once():
    # A diamond: the line through its middle meets two vertices, not edges.
    diamond = [[0, 1], [1, 0], [2, 1], [1, 2], [0, 1]]
    assert departements._crossings([diamond], 1) == [0, 2]
    assert label_point([diamond]) == (1, 1)


def test_a_centroid_on_the_outline_itself_is_kept():
    # A 3×1 foot and a 1×3 upright: the centroid (1, 1.5) is on the upright's edge.
    ell = [[0, 0], [3, 0], [3, 1], [1, 1], [1, 4], [0, 4], [0, 0]]
    assert label_point([ell]) == (1, 1.5)
    mirrored = [[-x, y] for x, y in ell]
    assert label_point([mirrored]) == (-1, 1.5)


def test_a_crescent_is_labelled_in_its_widest_arm():
    # A U open to the north: its centroid falls in the gap between the arms.
    u = [[0, 0], [10, 0], [10, 10], [7, 10], [7, 2], [4, 2], [4, 10], [0, 10], [0, 0]]
    x, y = label_point([u])
    assert not _inside([u], departements._centroid(u))
    # On the centroid's latitude the west arm (0-4) is wider than the east one (7-10).
    assert (x, y) == pytest.approx((2, departements._centroid(u)[1]))
    assert _inside([u], (x, y))
    # The east arm the wider (6-10 against 0-3.5): the label goes east.
    wide_east = [[0, 0], [10, 0], [10, 10], [6, 10], [6, 2], [3.5, 2], [3.5, 10], [0, 10], [0, 0]]
    cx, cy = departements._centroid(wide_east)
    assert 3.5 < cx < 6
    assert label_point([wide_east]) == pytest.approx((8, cy))


def test_a_departement_around_an_enclave_is_labelled_off_the_hole():
    ring, hole = _square(0, 0, 10), _square(3, 3, 6)
    x, y = label_point([ring, hole])
    assert (x, y) == pytest.approx((1.5, 5))
    assert _inside([ring, hole], (x, y)) and not _inside([hole], (x, y))


def test_the_mainland_carries_the_label_and_the_islands_widen_the_box():
    feature = {"properties": {"code": "99", "nom": "Archipel"},
               "geometry": {"type": "MultiPolygon",
                            "coordinates": [[_square(20, 20, 1)], [_square(0, 0, 4)], [_square(-3, 9, 1)]]}}
    dep = departements._departement(feature)
    assert (dep.code, dep.nom) == ("99", "Archipel")
    assert dep.label == pytest.approx((2, 2))
    assert dep.bbox == (-3, 0, 21, 21)
    single = departements._departement({"properties": {"code": "98", "nom": "Bloc"},
                                        "geometry": {"type": "Polygon",
                                                     "coordinates": [_square(1, 1, 2), _square(1.5, 1.5, 1)]}})
    assert single.bbox == (1, 1, 3, 3) and single.geometry["type"] == "Polygon"
