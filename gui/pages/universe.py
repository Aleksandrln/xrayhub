"""Мини-вселенная страницы «О программе»: звезда в центре, планеты на орбитах, тяготение тел друг к другу;
медленное столкновение — слияние, быстрое — осколки. Плоский диск в px мира, полуявный метод Эйлера.
Экранную проекцию (наклон диска, масштаб) считает разметка (`AboutPage` в ui/pages/about.slint)."""
from __future__ import annotations

import colorsys
import math
import random
from dataclasses import dataclass

RADIUS = 400.0  # край диска; разметка вписывает его в небо
_G = 900.0
_STAR_MASS = 1000.0
_STAR_R = 16.0
_STAR_COLOR = (255.0, 214.0, 120.0)
_MAX_BODIES = 48  # попарное тяготение — N²/2 на шаг
_PLANETS = 12  # меньше тел массой от 1 — рождается новое
_SPAWN_EVERY = 1.2  # с
_MIN_FRAGMENT = 0.15
_SHATTER_SPEED = 55.0  # px/с: относительная скорость удара, выше — осколки
_IMMUNE = 0.5  # с: осколки одного удара не сталкиваются друг с другом сразу после рождения
_SOFT2 = 16.0  # смягчение тяготения на малых расстояниях, px²
_SUBSTEPS = 2
_HEAT_FADE = 1.2  # 1/с: остывание после удара
_DEPTH = 0.15  # ближняя часть диска крупнее на столько


@dataclass
class _Body:
    x: float
    y: float
    vx: float
    vy: float
    m: float
    color: tuple[float, float, float]
    heat: float = 0.0  # 0…1: раскалено ударом
    immune: float = 0.0

    @property
    def r(self) -> float:
        return 2.5 + 2.8 * self.m ** (1 / 3)


def _mix(a: tuple[float, float, float], wa: float, b: tuple[float, float, float], wb: float
         ) -> tuple[float, float, float]:
    return tuple((x * wa + y * wb) / (wa + wb) for x, y in zip(a, b))


class Universe:
    def __init__(self, seed: int | None = None) -> None:
        self._rnd = random.Random(seed)
        self.bodies: list[_Body] = []
        self._star_heat = 0.0
        self._spawn_in = 0.0
        for _ in range(_PLANETS - 2):
            self.spawn()

    def spawn(self, x: float | None = None, y: float | None = None) -> None:
        """Новая планета на орбите (почти круговой, иногда встречной) — в (x, y) или в случайном месте."""
        rnd = self._rnd
        if len(self.bodies) >= _MAX_BODIES:
            return
        if x is None or y is None:
            angle, dist = rnd.uniform(0, math.tau), rnd.uniform(0.25, 0.95) * RADIUS
            x, y = dist * math.cos(angle), dist * math.sin(angle)
        dist = math.hypot(x, y)
        if dist < _STAR_R * 3:
            return
        v = math.sqrt(_G * _STAR_MASS / dist) * rnd.uniform(0.85, 1.1) * (-1 if rnd.random() < 0.12 else 1)
        radial = rnd.uniform(-0.1, 0.1) * v
        vx = (-y * v + x * radial) / dist
        vy = (x * v + y * radial) / dist
        m = min(max(rnd.lognormvariate(0.3, 0.8), 0.3), 10.0)
        rgb = colorsys.hsv_to_rgb(rnd.random(), rnd.uniform(0.4, 0.8), rnd.uniform(0.85, 1.0))
        self.bodies.append(_Body(x, y, vx, vy, m, tuple(c * 255 for c in rgb)))

    def step(self, dt: float) -> None:
        h = dt / _SUBSTEPS
        for _ in range(_SUBSTEPS):
            self._move(h)
        fade = _HEAT_FADE * dt
        self._star_heat = max(0.0, self._star_heat - fade)
        for b in self.bodies:
            b.heat = max(0.0, b.heat - fade)
            b.immune = max(0.0, b.immune - dt)
        self._spawn_in -= dt
        if self._spawn_in <= 0 and sum(b.m >= 1 for b in self.bodies) < _PLANETS:
            self.spawn()
            self._spawn_in = _SPAWN_EVERY

    def _move(self, dt: float) -> None:
        bs = self.bodies
        n = len(bs)
        rs = [b.r for b in bs]
        ax, ay = [0.0] * n, [0.0] * n
        hits: list[tuple[int, int]] = []
        for i in range(n):
            a = bs[i]
            d2 = a.x * a.x + a.y * a.y + _SOFT2
            k = _G * _STAR_MASS / (d2 * math.sqrt(d2))
            ax[i] -= k * a.x
            ay[i] -= k * a.y
            for j in range(i + 1, n):
                b = bs[j]
                dx, dy = b.x - a.x, b.y - a.y
                d2 = dx * dx + dy * dy
                if d2 < (rs[i] + rs[j]) ** 2 and not (a.immune and b.immune):
                    hits.append((i, j))
                k = _G / ((d2 + _SOFT2) * math.sqrt(d2 + _SOFT2))
                ax[i] += k * b.m * dx
                ay[i] += k * b.m * dy
                ax[j] -= k * a.m * dx
                ay[j] -= k * a.m * dy
        for i, b in enumerate(bs):
            b.vx += ax[i] * dt
            b.vy += ay[i] * dt
            b.x += b.vx * dt
            b.y += b.vy * dt
        gone: set[int] = set()
        born: list[_Body] = []
        for i, j in hits:
            if i not in gone and j not in gone:
                gone.update((i, j))
                born += self._collide(bs[i], bs[j], _MAX_BODIES - n + 2 - len(born))
        for i, b in enumerate(bs):
            d = math.hypot(b.x, b.y)
            if d < _STAR_R + rs[i]:
                gone.add(i)
                self._star_heat = 1.0
            elif d > RADIUS * 2.5:  # улетело
                gone.add(i)
        self.bodies = [b for i, b in enumerate(bs) if i not in gone] + born

    def _collide(self, a: _Body, b: _Body, room: int) -> list[_Body]:
        """Тела вместо a и b; масса и импульс сохраняются. room — сколько тел можно создать."""
        rnd = self._rnd
        m = a.m + b.m
        x, y = (a.x * a.m + b.x * b.m) / m, (a.y * a.m + b.y * b.m) / m
        vx, vy = (a.vx * a.m + b.vx * b.m) / m, (a.vy * a.m + b.vy * b.m) / m
        dv = math.hypot(a.vx - b.vx, a.vy - b.vy)
        color = _mix(a.color, a.m, b.color, b.m)
        heat = min(1.0, max(a.heat, b.heat) + dv / _SHATTER_SPEED * 0.6)
        big, small = (a, b) if a.m >= b.m else (b, a)
        # Крупное тело при не очень сильном ударе остаётся ядром и теряет часть массы, остальное — осколки.
        core = big.m * max(0.0, 1.3 - dv / _SHATTER_SPEED * 0.5) if big.m > 3 * small.m else 0.0
        core = min(core, big.m)
        debris = m - core
        count = min(int(debris / _MIN_FRAGMENT), 3 + int(dv / _SHATTER_SPEED * 2), 8, room - (1 if core else 0))
        if dv < _SHATTER_SPEED or count < 2:
            return [_Body(x, y, vx, vy, m, color, heat, max(a.immune, b.immune))]
        out = [_Body(x, y, vx, vy, core, big.color, 1.0, _IMMUNE)] if core else []
        weights = [rnd.uniform(0.3, 1.0) for _ in range(count)]
        total = sum(weights)
        spread = max(a.r, b.r)
        base = rnd.uniform(0, math.tau)
        for i, w in enumerate(weights):
            angle = base + math.tau * i / count + rnd.uniform(-0.3, 0.3)
            cos, sin = math.cos(angle), math.sin(angle)
            speed = dv * rnd.uniform(0.2, 0.45)
            shade = rnd.uniform(0.75, 1.0)
            out.append(_Body(x + cos * spread, y + sin * spread, vx + cos * speed, vy + sin * speed, debris * w / total,
                             tuple(c * shade for c in color), 1.0, _IMMUNE))
        # Разлёт несимметричен по массам: сдвиг скоростей возвращает исходный импульс.
        px = sum(o.vx * o.m for o in out) - vx * m
        py = sum(o.vy * o.m for o in out) - vy * m
        for o in out:
            o.vx -= px / m
            o.vy -= py / m
        return out

    def frame(self) -> list[dict]:
        """Строки модели About.bodies: от дальних к ближним (по y мира), звезда — тело в центре."""
        items = [(0.0, 0.0, _STAR_R, _STAR_COLOR, self._star_heat, 18.0 + 14.0 * self._star_heat)]
        for b in self.bodies:
            items.append((b.x, b.y, b.r, b.color, b.heat, 10.0 * b.heat))
        items.sort(key=lambda it: it[1])
        rows = []
        for x, y, r, color, heat, glow in items:
            red, green, blue = (round(c + (255 - c) * heat * 0.7) for c in _mix(color, 1.0, (255, 160, 60), heat))
            rows.append({"x": x, "y": y, "size": 2 * r * (1 + _DEPTH * y / RADIUS),
                         "red": red, "green": green, "blue": blue, "glow": glow})
        return rows

    def stars(self, count: int = 90) -> list[dict]:
        """Неподвижные звёзды фона: доли ширины и высоты неба, яркость."""
        rnd = self._rnd
        return [{"x": rnd.random(), "y": rnd.random(), "alpha": rnd.uniform(0.15, 0.7)} for _ in range(count)]
