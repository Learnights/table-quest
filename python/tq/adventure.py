"""Load and check an adventure file, and work out its map."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import yaml

from .engine import Item, Monster

ACTION_KEYS = {"say", "check", "fight", "give", "heal", "hurt", "goto", "end", "banner"}


@dataclass
class Adventure:
    title: str
    subtitle: str
    tone: str
    intro: str
    start: str
    scenes: dict
    monsters: dict
    items: dict
    places: dict = field(default_factory=dict)   # name -> (x, y) in 0..100
    paths: set = field(default_factory=set)      # {(place_a, place_b)}

    def monster(self, key: str) -> Monster:
        return Monster.from_spec(key, self.monsters[key])

    def item(self, key: str) -> Item:
        spec = self.items[key]
        return Item(key=key, name=spec.get("name", key), effect=spec.get("effect", "heal"),
                    amount=int(spec.get("amount", 3)))

    def place_of(self, scene_key: str) -> str:
        return self.scenes[scene_key].get("place", "")


def _walk(actions, visit):
    for a in actions or []:
        visit(a)
        for k in ("pass", "fail", "win", "lose"):
            if k in a:
                _walk(a[k], visit)


def load(path: str) -> Adventure:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    scenes = data.get("scenes") or {}
    adv = Adventure(title=data.get("title", "Untitled"), subtitle=data.get("subtitle", ""),
                    tone=data.get("tone", ""), intro=data.get("intro", ""),
                    start=data.get("start") or next(iter(scenes)), scenes=scenes,
                    monsters=data.get("monsters") or {}, items=data.get("items") or {})
    problems = check(adv)
    if problems:
        raise ValueError("Problems in %s:\n  - %s" % (path, "\n  - ".join(problems)))
    _layout(adv, data.get("map") or {})
    return adv


def check(adv: Adventure) -> list:
    """Catch typos before the kids are sitting at the table."""
    errs = []
    if adv.start not in adv.scenes:
        errs.append(f"start: '{adv.start}' is not a scene")
    for key, sc in adv.scenes.items():
        for c in sc.get("choices") or []:
            if len(str(c.get("label", ""))) > 18:
                errs.append(f"{key}: choice label longer than 18 characters: {c.get('label')!r}")
        blocks = [sc.get("then")] + [c.get("then") for c in sc.get("choices") or []]

        def visit(a, key=key):
            if not isinstance(a, dict) or not (set(a) & ACTION_KEYS):
                errs.append(f"{key}: not an action: {a!r}")
                return
            if "goto" in a and a["goto"] not in adv.scenes:
                errs.append(f"{key}: goto '{a['goto']}' is not a scene")
            if "fight" in a and a["fight"] not in adv.monsters:
                errs.append(f"{key}: fight '{a['fight']}' is not a monster")
            if "give" in a and a["give"] not in adv.items:
                errs.append(f"{key}: give '{a['give']}' is not an item")
            if "check" in a and a["check"].get("stat") not in ("strong", "sneaky", "clever", "kind"):
                errs.append(f"{key}: check stat must be strong, sneaky, clever or kind")
        for b in blocks:
            _walk(b, visit)
        if not sc.get("choices") and not sc.get("then"):
            errs.append(f"{key}: needs choices or then")
    return errs


def _layout(adv: Adventure, given: dict):
    # places in story order (breadth-first from the start)
    order, seen, queue = [], set(), [adv.start]
    edges = set()
    while queue:
        k = queue.pop(0)
        if k in seen:
            continue
        seen.add(k)
        sc = adv.scenes[k]
        p = sc.get("place") or sc.get("title", k)
        sc["place"] = p
        if p not in order:
            order.append(p)
        targets = []
        blocks = [sc.get("then")] + [c.get("then") for c in sc.get("choices") or []]
        for b in blocks:
            _walk(b, lambda a: targets.append(a["goto"]) if isinstance(a, dict) and "goto" in a else None)
        for t in targets:
            tp = adv.scenes[t].get("place") or adv.scenes[t].get("title", t)
            if tp != p:
                edges.add(tuple(sorted((p, tp))))
            queue.append(t)
    for k, sc in adv.scenes.items():  # scenes nobody reaches still get a place
        sc.setdefault("place", sc.get("title", k))
        if sc["place"] not in order:
            order.append(sc["place"])
    for p in given:
        if p not in order:
            order.append(p)
    n = len(order)
    for i, p in enumerate(order):
        if p in given:
            adv.places[p] = tuple(given[p])
        else:  # a gentle zig-zag from bottom-left to top-right
            t = i / max(1, n - 1)
            adv.places[p] = (10 + 80 * t, 70 - 45 * t + 15 * math.sin(i * 2.1))
    adv.paths = edges
