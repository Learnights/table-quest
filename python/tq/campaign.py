"""
Campaign files: load, check, and track what the party has done.

The file (campaigns/*.yaml) is the DM's book. CampaignState is the record of play:
where the party is, which goals are done, which secrets are found, NPC attitudes,
flags, and a log. The DM reveals secrets and completes goals through this, so the
TV only ever shows what the party has earned, and nothing gets forgotten.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import yaml

from . import srd


@dataclass
class Campaign:
    data: dict
    path: str = ""

    @property
    def title(self):
        return self.data.get("title", "Untitled")

    @property
    def scenes(self) -> dict:
        return self.data.get("scenes", {})

    @property
    def npcs(self) -> dict:
        return self.data.get("npcs", {})

    def scene(self, key) -> dict:
        return self.scenes[key]

    def secret(self, sid):
        for k, sc in self.scenes.items():
            for s in sc.get("secrets", []):
                if s["id"] == sid:
                    return k, s
        return None, None

    def goal(self, gid):
        for k, sc in self.scenes.items():
            for g in sc.get("goals", []):
                if g["id"] == gid:
                    return k, g
        return None, None

    def encounter(self, eid):
        for k, sc in self.scenes.items():
            for e in sc.get("encounters", []):
                if e["id"] == eid:
                    return k, e
        return None, None

    def monsters_for(self, eid) -> list:
        """Build the monsters for an encounter, with readable unique names."""
        _, e = self.encounter(eid)
        if e is None:
            raise KeyError(eid)
        out = []
        for spec in e["monsters"]:
            n = int(spec.get("count", 1))
            base = srd.find("monsters", spec["srd"])["name"]
            for i in range(n):
                name = spec.get("name") or (f"{base} {i + 1}" if n > 1 else base)
                m = srd.monster(spec["srd"], name)
                if spec.get("hp"):
                    m.hp = m.max_hp = int(spec["hp"])
                m.note = spec.get("note", "")
                out.append(m)
        return out


def load(path: str) -> Campaign:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    c = Campaign(data, path)
    problems = check(c)
    if problems:
        raise ValueError(f"Problems in {path}:\n  - " + "\n  - ".join(problems))
    return c


def check(c: Campaign) -> list:
    errs = []
    d = c.data
    if not c.scenes:
        return ["no scenes"]
    if d.get("start") not in c.scenes:
        errs.append(f"start: '{d.get('start')}' is not a scene")
    ids = set()
    for k, sc in c.scenes.items():
        for kind in ("goals", "secrets", "encounters"):
            for item in sc.get(kind, []) or []:
                if "id" not in item:
                    errs.append(f"{k}: a {kind[:-1]} has no id")
                elif item["id"] in ids:
                    errs.append(f"{k}: id '{item['id']}' is used twice")
                else:
                    ids.add(item["id"])
        for n in sc.get("npcs", []) or []:
            if n not in c.npcs:
                errs.append(f"{k}: npc '{n}' is not in the npcs section")
        for e in sc.get("encounters", []) or []:
            for m in e.get("monsters", []):
                if not srd.find("monsters", str(m.get("srd", ""))):
                    errs.append(f"{k}: '{m.get('srd')}' is not an SRD monster")
    for k, sc in c.scenes.items():
        for x in sc.get("exits", []) or []:
            if x.get("to") not in c.scenes:
                errs.append(f"{k}: exit to '{x.get('to')}' is not a scene")
            if x.get("requires") and x["requires"] not in ids:
                errs.append(f"{k}: exit requires '{x['requires']}', which is not a goal or secret id")
    for key, n in c.npcs.items():
        if n.get("stats") and not srd.find("monsters", n["stats"]):
            errs.append(f"npc {key}: stats '{n['stats']}' is not an SRD monster")
    return errs


@dataclass
class CampaignState:
    scene: str = ""
    visited: list = field(default_factory=list)
    goals: list = field(default_factory=list)       # completed goal ids
    secrets: list = field(default_factory=list)     # found secret ids
    fought: list = field(default_factory=list)      # encounter ids already run
    attitudes: dict = field(default_factory=dict)   # npc key -> friendly|neutral|hostile|...
    flags: dict = field(default_factory=dict)       # anything else the DM wants to remember
    notes: list = field(default_factory=list)       # DM's running notes / story so far
    ended: str = ""

    # ---------------------------------------------------------------- changes
    def go(self, c: Campaign, scene: str) -> str:
        if scene not in c.scenes:
            return f"There is no scene '{scene}'."
        self.scene = scene
        if scene not in self.visited:
            self.visited.append(scene)
        return f"The party moves to {c.scene(scene).get('title', scene)}."

    def reveal(self, c: Campaign, sid: str) -> str:
        _, s = c.secret(sid)
        if s is None:
            return f"No secret '{sid}'."
        if sid not in self.secrets:
            self.secrets.append(sid)
        return s["text"]

    def complete(self, c: Campaign, gid: str) -> str:
        _, g = c.goal(gid)
        if g is None:
            return f"No goal '{gid}'."
        if gid not in self.goals:
            self.goals.append(gid)
        return f"Goal done: {g['text']}"

    # ---------------------------------------------------------------- views
    def exits(self, c: Campaign) -> list:
        """Exits from the current scene, each with open=True/False."""
        out = []
        for x in c.scene(self.scene).get("exits", []) or []:
            req = x.get("requires")
            out.append({**x, "open": not req or req in self.goals or req in self.secrets})
        return out

    def found_here(self, c: Campaign) -> list:
        return [s for s in c.scene(self.scene).get("secrets", []) or [] if s["id"] in self.secrets]

    def dm_brief(self, c: Campaign) -> str:
        """Everything the DM needs about the current scene, with progress marked."""
        sc = c.scene(self.scene)
        lines = [f"SCENE: {sc.get('title', self.scene)} [{self.scene}]",
                 f"Read-aloud: {sc.get('read_aloud', '').strip()}"]
        if sc.get("dm_notes"):
            lines.append(f"DM notes: {sc['dm_notes'].strip()}")
        for g in sc.get("goals", []) or []:
            mark = "DONE" if g["id"] in self.goals else "open"
            lines.append(f"Goal [{g['id']}] ({mark}): {g['text']} Done when: {g.get('done_when', '')}")
        for s in sc.get("secrets", []) or []:
            mark = "FOUND" if s["id"] in self.secrets else "hidden"
            lines.append(f"Secret [{s['id']}] ({mark}): {s['text']} Found by: {s.get('found_by', '')}")
        for e in sc.get("encounters", []) or []:
            mark = "already fought" if e["id"] in self.fought else "not yet"
            mons = ", ".join(f"{m.get('count', 1)}x {m.get('name') or m['srd']}" for m in e["monsters"])
            lines.append(f"Encounter [{e['id']}] ({mark}): {mons}. Trigger: {e.get('trigger', '')} "
                         f"Tactics: {e.get('tactics', '')} Avoid: {e.get('avoid', '')}")
        for n in sc.get("npcs", []) or []:
            npc = c.npcs[n]
            att = self.attitudes.get(n, "neutral")
            lines.append(f"NPC [{n}] {npc['name']} ({att}): {npc.get('role', '')} Wants: {npc.get('wants', '')} "
                         f"Knows: {npc.get('knows', '')} Secret: {npc.get('secret', '-')} Voice: {npc.get('voice', '')}")
        for x in self.exits(c):
            lines.append(f"Exit -> {x['to']}: {x['label']} ({'open' if x['open'] else 'needs ' + x['requires']})")
        if sc.get("treasure"):
            lines.append(f"Treasure: {sc['treasure']}")
        if sc.get("ending"):
            lines.append("This is an ending scene: wrap up the story.")
        return "\n".join(lines)

    def to_json(self) -> str:
        return json.dumps(self.__dict__, indent=1)

    @classmethod
    def from_json(cls, s: str) -> "CampaignState":
        return cls(**json.loads(s))


def layout(c: Campaign) -> tuple:
    """Map positions for the TV: one place per distinct scene 'place', laid out in story order.
    Scenes can give map: [x, y] (0-100) to place themselves."""
    import math
    order, seen, queue, edges = [], set(), [c.data.get("start")], set()
    place = lambda k: c.scene(k).get("place") or c.scene(k).get("title", k)
    while queue:
        k = queue.pop(0)
        if k in seen or k not in c.scenes:
            continue
        seen.add(k)
        p = place(k)
        if p not in order:
            order.append(p)
        for x in c.scene(k).get("exits", []) or []:
            if x.get("to") in c.scenes:
                q = place(x["to"])
                if q != p:
                    edges.add(tuple(sorted((p, q))))
                queue.append(x["to"])
    for k in c.scenes:
        if place(k) not in order:
            order.append(place(k))
    given = {place(k): tuple(sc["map"]) for k, sc in c.scenes.items() if sc.get("map")}
    n = len(order)
    places = {}
    for i, p in enumerate(order):
        t = i / max(1, n - 1)
        places[p] = given.get(p, (10 + 80 * t, 70 - 45 * t + 15 * math.sin(i * 2.1)))
    return places, sorted(edges)
