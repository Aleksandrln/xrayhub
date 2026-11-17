"""Мини-вселенная «О программе»: сохранение массы и импульса при ударах, предел числа тел, кадр."""
from __future__ import annotations

import math

from gui.pages import universe
from gui.pages.universe import Universe, _Body


def _totals(bodies: list[_Body]) -> tuple[float, float, float]:
    return sum(b.m for b in bodies), sum(b.m * b.vx for b in bodies), sum(b.m * b.vy for b in bodies)


def _pair(dv: float, m1: float = 2.0, m2: float = 1.5) -> tuple[_Body, _Body]:
    return _Body(0, 100, 0, 80, m1, (200, 100, 50)), _Body(5, 100, dv, 80, m2, (50, 100, 200))


def test_slow_hit_merges():
    a, b = _pair(10.0)
    out = Universe(seed=1)._collide(a, b, room=10)
    assert len(out) == 1
    assert all(math.isclose(x, y) for x, y in zip(_totals(out), _totals([a, b])))


def test_fast_hit_shatters():
    a, b = _pair(200.0)
    out = Universe(seed=1)._collide(a, b, room=10)
    assert 2 <= len(out) <= 10 and all(o.immune > 0 for o in out)
    assert all(math.isclose(x, y, abs_tol=1e-9) for x, y in zip(_totals(out), _totals([a, b])))


def test_shatter_needs_room():
    a, b = _pair(200.0)
    assert len(Universe(seed=1)._collide(a, b, room=1)) == 1


def test_long_run_stays_bounded():
    u = Universe(seed=3)
    for _ in range(30 * 120):
        u.step(1 / 30)
    assert 0 < len(u.bodies) <= universe._MAX_BODIES
    assert all(math.isfinite(b.x) and math.hypot(b.x, b.y) <= universe.RADIUS * 2.5 for b in u.bodies)


def test_frame_far_to_near_with_star():
    u = Universe(seed=4)
    rows = u.frame()
    assert len(rows) == len(u.bodies) + 1
    assert [r["y"] for r in rows] == sorted(r["y"] for r in rows)
    assert any(r["x"] == 0 and r["y"] == 0 for r in rows)
    assert all(0 <= r[c] <= 255 for r in rows for c in ("red", "green", "blue"))
