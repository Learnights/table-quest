"""
Battle maps: a grid of 5-foot squares with terrain, for positional combat.

Claude (or a campaign file) describes the map as rows of characters:

    .  floor              #  wall (blocks movement and sight)
    o  pillar / boulder   (blocks movement; three-quarters cover behind it)
    T  tree               (blocks movement; three-quarters cover)
    =  low wall / crates  (difficult to cross; half cover behind it)
    ~  shallow water      (difficult terrain)
    :  rubble / mud       (difficult terrain)
    +  open door          (floor)

Squares are named like a spreadsheet: column letter, row number. A1 is the top-left.
This module checks and repairs a map, finds paths, measures distance (2024 rules: every
square, diagonal or not, is 5 ft), and works out line of sight and cover.
"""
from __future__ import annotations

import heapq
import random
import re

FLOOR, WALL, PILLAR, TREE, LOW, WATER, RUBBLE, DOOR = ".", "#", "o", "T", "=", "~", ":", "+"
BLOCK_MOVE = {WALL, PILLAR, TREE}
DIFFICULT = {LOW, WATER, RUBBLE}
LEGEND = {FLOOR: "floor", WALL: "wall", PILLAR: "pillar", TREE: "tree", LOW: "low wall",
          WATER: "water", RUBBLE: "rubble", DOOR: "door"}
COLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_W, MAX_H, MIN_W, MIN_H = 20, 12, 8, 6


def name(x: int, y: int) -> str:
    return f"{COLS[x]}{y + 1}"


def parse(sq: str):
    m = re.match(r"\s*([A-Za-z])\s*(\d+)\s*$", str(sq or ""))
    if not m:
        return None
    return COLS.index(m.group(1).upper()), int(m.group(2)) - 1


class Grid:
    def __init__(self, rows: list, title: str = ""):
        self.title = title
        self.rows = [list(r) for r in rows]
        self.h = len(self.rows)
        self.w = len(self.rows[0]) if self.rows else 0
        self.notes: list = []

    # ------------------------------------------------------------ building
    @classmethod
    def from_spec(cls, spec: dict | None, seed=None) -> "Grid":
        """Make a playable map from Claude's description, repairing what's broken."""
        rnd = random.Random(seed)
        spec = spec or {}
        rows = [str(r) for r in (spec.get("rows") or []) if str(r).strip()]
        notes = []
        if not rows:
            return cls.arena(spec.get("title", "Open ground"), rnd)
        rows = rows[:MAX_H]
        w = max(MIN_W, min(MAX_W, max(len(r) for r in rows)))
        clean = []
        for r in rows:
            r = "".join(c if c in LEGEND else (FLOOR if c in " ,_-" else (WALL if c in "|X" else FLOOR)) for c in r)
            clean.append((r + FLOOR * w)[:w])
        while len(clean) < MIN_H:
            clean.append(FLOOR * w)
        g = cls(clean, spec.get("title", ""))
        if len(rows) != len(spec.get("rows") or []) or any(len(str(r)) != w for r in spec.get("rows") or []):
            notes.append("map size adjusted")
        g.notes = notes
        return g

    @classmethod
    def arena(cls, title, rnd) -> "Grid":
        w, h = 14, 9
        rows = [[FLOOR] * w for _ in range(h)]
        for _ in range(7):
            x, y = rnd.randrange(2, w - 2), rnd.randrange(1, h - 1)
            rows[y][x] = rnd.choice([PILLAR, LOW, RUBBLE, LOW, TREE])
        g = cls(["".join(r) for r in rows], title)
        g.notes = ["no map given: generated open ground"]
        return g

    # ------------------------------------------------------------ queries
    def inside(self, x, y) -> bool:
        return 0 <= x < self.w and 0 <= y < self.h

    def at(self, x, y) -> str:
        return self.rows[y][x] if self.inside(x, y) else WALL

    def walkable(self, x, y) -> bool:
        return self.inside(x, y) and self.at(x, y) not in BLOCK_MOVE

    def cost(self, x, y) -> int:
        return 2 if self.at(x, y) in DIFFICULT else 1

    @staticmethod
    def dist(a, b) -> int:
        """Squares between two positions (each square is 5 ft, diagonals too)."""
        return max(abs(a[0] - b[0]), abs(a[1] - b[1]))

    def neighbours(self, x, y):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == dy == 0:
                    continue
                nx, ny = x + dx, y + dy
                if not self.walkable(nx, ny):
                    continue
                if dx and dy and (not self.walkable(x + dx, y) or not self.walkable(x, y + dy)):
                    continue   # no squeezing diagonally past a wall corner
                yield nx, ny

    def costs_from(self, start, blocked=frozenset(), passable=frozenset(), limit=99) -> dict:
        """Movement cost (in squares) to every reachable square. blocked: squares with enemies
        (can't enter); passable: squares with allies (can pass, not stop). Returns {pos: cost}."""
        best = {start: 0}
        q = [(0, start)]
        while q:
            c, p = heapq.heappop(q)
            if c > best.get(p, 99) or c >= limit:
                continue
            for n in self.neighbours(*p):
                if n in blocked:
                    continue
                nc = c + self.cost(*n)
                if nc <= limit and nc < best.get(n, 99):
                    best[n] = nc
                    heapq.heappush(q, (nc, n))
        return best

    def path(self, start, goal, blocked=frozenset(), limit=99) -> list:
        """Cheapest path start -> goal (list of squares, excluding start), or []."""
        best = {start: 0}
        prev = {}
        q = [(0, start)]
        while q:
            c, p = heapq.heappop(q)
            if p == goal:
                break
            if c > best.get(p, 99):
                continue
            for n in self.neighbours(*p):
                if n in blocked and n != goal:
                    continue
                nc = c + self.cost(*n)
                if nc <= limit and nc < best.get(n, 99):
                    best[n] = nc
                    prev[n] = p
                    heapq.heappush(q, (nc, n))
        if goal not in prev:
            return []
        out = [goal]
        while out[-1] in prev and prev[out[-1]] != start:
            out.append(prev[out[-1]])
        return out[::-1]

    def line(self, a, b) -> list:
        """Squares crossed by a line between two square centres (not including the ends)."""
        (x0, y0), (x1, y1) = a, b
        n = max(abs(x1 - x0), abs(y1 - y0))
        out = []
        for i in range(1, n):
            t = i / n
            x, y = round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t)
            if (x, y) not in out and (x, y) not in (a, b):
                out.append((x, y))
        return out

    def cover(self, attacker, target, creatures=()) -> int:
        """Cover the target has against the attacker: 0, 2 (half), 5 (three-quarters),
        or 99 (total: can't be targeted). Obstacles right next to the attacker are ignored
        (you can shoot over your own barricade). creatures: positions of other creatures."""
        best = 0
        for sq in self.line(attacker, target):
            t = self.at(*sq)
            if t == WALL:
                return 99
            if self.dist(sq, attacker) <= 1 and t != WALL:
                continue
            if t in (PILLAR, TREE):
                best = max(best, 5)
            elif t == LOW:
                best = max(best, 2)
            elif sq in creatures:
                best = max(best, 2)
        return best

    def free_near(self, pos, taken, max_r=6):
        """The nearest walkable, unoccupied square to pos."""
        if self.walkable(*pos) and pos not in taken:
            return pos
        for r in range(1, max_r + 1):
            ring = [(pos[0] + dx, pos[1] + dy) for dx in range(-r, r + 1) for dy in range(-r, r + 1)
                    if max(abs(dx), abs(dy)) == r]
            for p in ring:
                if self.walkable(*p) and p not in taken:
                    return p
        return None

    def ensure_path(self, a, b):
        """Carve a straight corridor if there's no way between a and b (keeps the fight possible)."""
        if self.path(a, b):
            return False
        x, y = a
        while (x, y) != b:          # straight steps only, so no wall corners block the corridor
            if x != b[0]:
                x += 1 if b[0] > x else -1
            else:
                y += 1 if b[1] > y else -1
            if self.at(x, y) in BLOCK_MOVE:
                self.rows[y][x] = FLOOR
        self.notes.append("opened a path between the sides")
        return True

    def place(self, wanted: list, count: int, side: str, taken: set) -> list:
        """Starting squares: use the wanted ones if valid, otherwise fill from the side's edge."""
        out = []
        for sq in wanted or []:
            p = parse(sq)
            if p and self.inside(*p):
                p = self.free_near(p, taken)
                if p:
                    out.append(p)
                    taken.add(p)
            if len(out) == count:
                return out
        # default zones: party bottom-left, foes top-right
        cands = sorted(((x, y) for y in range(self.h) for x in range(self.w) if self.walkable(x, y)),
                       key=lambda p: (p[0] - p[1] * 1.3) if side == "party" else (-(p[0]) + p[1] * 1.3))
        for p in cands:
            if len(out) == count:
                break
            if p not in taken:
                out.append(p)
                taken.add(p)
        return out

    def describe(self) -> str:
        """Text version for Claude (rows with coordinates)."""
        head = "   " + "".join(COLS[x] for x in range(self.w))
        body = [f"{y + 1:>2} " + "".join(r) for y, r in enumerate(self.rows)]
        return "\n".join([head] + body)
