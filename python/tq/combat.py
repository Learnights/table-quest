"""
Combat: initiative, turns, theatre-of-the-mind positions, player actions, monster AI.

Positions are kept simple: each creature is either ENGAGED in melee with some enemies,
or standing back at NEAR (within about 30 ft) or FAR range. That's enough for the rules
that matter at the table: melee needs to be engaged, ranged attacks while engaged have
disadvantage, leaving melee without Disengage provokes opportunity attacks, and Sneak
Attack / Pack Tactics need an ally next to the target.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .rules5e import (Character, Creature, Monster, Result, ability_check, d20, end_of_turn, roll,
                      resolve_attack, start_of_turn)
from . import spells as sp


@dataclass
class Combatant:
    c: Creature
    init: int = 0
    tiebreak: float = 0.0
    band: str = "near"                      # engaged | near | far
    engaged: set = field(default_factory=set)   # ids of enemy Combatants in melee with this one
    action: bool = True
    bonus: bool = True
    reaction: bool = True
    moved: bool = False
    recharge: dict = field(default_factory=dict)   # monster action name -> available?
    pos: tuple | None = None                # grid square (x, y) when there is a battle map
    move_left: int = 0                      # squares of movement left this turn
    disengaged: bool = False

    @property
    def name(self):
        return self.c.name


class Combat:
    def __init__(self, party: list, foes: list, log=print, foe_band="near", surprise=None,
                 grid=None, party_start=None, foe_start=None):
        self.log = log
        self.all = [Combatant(x) for x in party] + [Combatant(x, band=foe_band) for x in foes]
        self.grid = grid
        if grid is not None:
            taken = set()
            ps = grid.place(party_start, len(party), "party", taken)
            fs = grid.place(foe_start, len(foes), "foes", taken)
            for cbt, p in zip([x for x in self.all if x.c.side == "party"], ps):
                cbt.pos = p
            for cbt, p in zip([x for x in self.all if x.c.side != "party"], fs):
                cbt.pos = p
            for f in fs:              # every monster must be able to reach the party
                if ps:
                    grid.ensure_path(ps[0], f)
            for p in ps[1:]:
                grid.ensure_path(ps[0], p)
        self.round = 0
        self.turn_i = -1
        self.order: list[Combatant] = []
        self.surprised = surprise or set()   # "party" or "foes": they have disadvantage on initiative
        self.lines: list = []

    # ------------------------------------------------------------ helpers
    def cb(self, creature) -> Combatant:
        for x in self.all:
            if x.c is creature or x.name == creature:
                return x
        raise KeyError(creature)

    def allies(self, x: Combatant):
        return [y for y in self.all if y.c.side == x.c.side and y is not x and not y.c.down]

    def enemies(self, x: Combatant):
        return [y for y in self.all if y.c.side != x.c.side and not y.c.down]

    def allies_near(self, attacker: Combatant, target: Combatant) -> int:
        """Allies of the attacker next to the target and able to act (Sneak Attack, Pack Tactics)."""
        if self.grid is not None:
            return sum(1 for y in self.allies(attacker)
                       if y.pos and target.pos and self.grid.dist(y.pos, target.pos) <= 1
                       and not y.c.has("incapacitated"))
        return sum(1 for y in self.allies(attacker)
                   if id(target) in y.engaged and not y.c.has("incapacitated"))

    # ---- grid helpers
    def at(self, pos):
        return next((y for y in self.all if y.pos == pos and not (y.c.down and not y.c.is_pc)), None)

    def occupied(self, but=None) -> set:
        return {y.pos for y in self.all if y.pos and y is not but and not (y.c.down and not y.c.is_pc)}

    def reach(self, x: Combatant) -> int:
        return max([a.reach // 5 for a in x.c.attacks if a.melee] or [1])

    def adjacent_foes(self, x: Combatant, reach=1) -> list:
        return [e for e in self.enemies(x) if e.pos and x.pos and self.grid.dist(e.pos, x.pos) <= reach]

    def cover_for(self, attacker: Combatant, target: Combatant) -> int:
        others = {y.pos for y in self.all if y.pos and y is not attacker and y is not target and not y.c.down}
        return self.grid.cover(attacker.pos, target.pos, others)

    def _blocked(self, x: Combatant) -> frozenset:
        """Squares x can't move through: anyone not on its side (downed heroes included)."""
        return frozenset(y.pos for y in self.all if y.pos and y is not x and y.c.side != x.c.side
                         and not (y.c.down and not y.c.is_pc))

    def reachable(self, x: Combatant) -> dict:
        """Squares this creature can move to this turn (and stop on), with their cost."""
        costs = self.grid.costs_from(x.pos, blocked=self._blocked(x), limit=x.move_left)
        taken = self.occupied(but=x)
        return {p: c for p, c in costs.items() if p not in taken and p != x.pos}

    def square(self, pos) -> str:
        from .battlemap import name
        return name(*pos)

    def move(self, x: Combatant, dest) -> str:
        """Walk to dest along the cheapest path, provoking opportunity attacks when leaving reach."""
        if not self.grid or not x.pos or dest == x.pos:
            return ""
        if dest in self.occupied(but=x):
            return f"{self.square(dest)} is taken."
        path = self.grid.path(x.pos, dest, blocked=self._blocked(x), limit=x.move_left)
        if not path:
            return f"{x.name} can't get to {self.square(dest)} from here."
        lines = []
        last_free = x.pos
        taken = self.occupied(but=x)
        for step in path:
            before = {id(e): e for e in self.enemies(x) if self.grid.dist(e.pos, x.pos) <= self.reach(e)}
            cost = self.grid.cost(*step)
            if cost > x.move_left:
                break
            x.move_left -= cost
            x.pos = step
            if step not in taken:
                last_free = step
            if not x.disengaged and not x.c.has("hidden"):
                for e in before.values():
                    if self.grid.dist(e.pos, x.pos) > self.reach(e) and e.reaction and e.c.can_act:
                        a = next((a for a in e.c.attacks if a.melee), None)
                        if a:
                            e.reaction = False
                            lines.append("Opportunity attack! " + resolve_attack(e.c, x.c, a).text)
                            if x.c.down:
                                break
            if x.c.down:
                break
        if x.pos in taken:        # stopped in a friend's square: step back to the last free one
            x.pos = last_free
        x.moved = True
        lines.append(f"{x.name} {'falls' if x.c.down else 'moves'} at {self.square(x.pos)}."
                     if x.c.down else f"{x.name} moves to {self.square(x.pos)}.")
        return " ".join(lines)

    def approach(self, x: Combatant, t: Combatant, reach=1) -> str:
        """Walk toward t along the real route (around walls), as far as this turn allows."""
        g = self.grid
        if g.dist(x.pos, t.pos) <= reach:
            return ""
        taken = self.occupied(but=x)
        blocked = self._blocked(x) - {t.pos}
        costs = g.costs_from(x.pos, blocked=blocked, limit=60)
        goals = [p for p in costs if g.dist(p, t.pos) <= reach and p not in taken and p != t.pos]
        if not goals:
            return ""
        goal = min(goals, key=lambda p: costs[p])
        route = g.path(x.pos, goal, blocked=blocked)
        stop, spent = None, 0
        for p in route:
            spent += g.cost(*p)
            if spent > x.move_left:
                break
            if p not in taken:
                stop = p
        return self.move(x, stop) if stop else ""

    def move_suggestions(self, x: Combatant) -> list:
        """Useful destinations for the Move menu: [(label, pos)]."""
        opts = self.reachable(x)
        if not opts:
            return []
        out, used = [], set()
        foes = [e for e in self.enemies(x) if e.pos]
        for e in sorted(foes, key=lambda e: self.grid.dist(x.pos, e.pos))[:3]:
            adj = [(c, p) for p, c in opts.items() if self.grid.dist(p, e.pos) <= 1]
            if adj:
                p = min(adj)[1]
                out.append((f"Next to {e.name.split()[0]}{' ' + e.name.split()[-1] if e.name.split()[-1].isdigit() else ''} ({self.square(p)})", p))
                used.add(p)
        if foes:
            def exposure(p):
                return sum(1 for e in foes if self.grid.cover(e.pos, p) < 2)
            safe = sorted((p for p in opts if p not in used), key=lambda p: (exposure(p), -min(self.grid.dist(p, e.pos) for e in foes)))
            if safe and exposure(safe[0]) < len(foes):
                out.append((f"Into cover ({self.square(safe[0])})", safe[0]))
                used.add(safe[0])
            far = max((p for p in opts if p not in used), key=lambda p: min(self.grid.dist(p, e.pos) for e in foes), default=None)
            if far:
                out.append((f"Back off ({self.square(far)})", far))
        return out

    def engage(self, a: Combatant, b: Combatant):
        a.engaged.add(id(b)); b.engaged.add(id(a))
        a.band = b.band = "engaged"

    def disengage_all(self, a: Combatant, band="near"):
        for y in self.all:
            y.engaged.discard(id(a))
            if not y.engaged and y.band == "engaged":
                y.band = "near"
        a.engaged.clear()
        a.band = band

    def say(self, text: str):
        self.lines.append(text)
        self.log(text)

    @property
    def over(self) -> str:
        party = [x for x in self.all if x.c.side == "party"]
        foes = [x for x in self.all if x.c.side != "party"]
        if all(x.c.down for x in foes):
            return "victory"
        if all(x.c.down and (getattr(x.c, "dead", False) or x.c.hp <= 0) for x in party):
            return "defeat"
        return ""

    # ------------------------------------------------------------ initiative and turns
    def roll_initiative(self, forced: dict | None = None):
        forced = forced or {}
        for x in self.all:
            dis = (x.c.side == "party" and "party" in self.surprised) or \
                  (x.c.side != "party" and "foes" in self.surprised)
            r = x.c.initiative(forced=forced.get(x.name))
            if dis and forced.get(x.name) is None:
                r = d20(r.bonus, dis=True)
            x.init = r.total
            x.tiebreak = x.c.mod("dex") + random.random()
        self.order = sorted(self.all, key=lambda x: (-x.init, -x.tiebreak))
        self.say("Initiative: " + ", ".join(f"{x.name} {x.init}" for x in self.order))
        self.round = 1
        self.say("-- Round 1 --")
        return self.order

    def next_turn(self) -> Combatant | None:
        """Advance to the next creature that can take a turn. Returns None when the fight is over."""
        for _ in range(len(self.order) * 2 + 1):
            if self.over:
                return None
            self.turn_i += 1
            if self.turn_i >= len(self.order):
                self.turn_i = 0
                self.round += 1
                self.say(f"-- Round {self.round} --")
            x = self.order[self.turn_i]
            if x.c.down and not x.c.is_pc:
                continue
            x.action = x.bonus = x.reaction = True
            x.moved = False
            x.disengaged = False
            x.move_left = x.c.speed // 5 - (2 if x.c.has("slowed") else 0)
            if x.c.has("grappled") or x.c.has("restrained"):
                x.move_left = 0
            if x.c.has("prone") and x.c.hp > 0:      # standing up costs half your speed
                x.c.remove("prone")
                x.move_left = max(0, x.move_left - x.c.speed // 10)
            for line in start_of_turn(x.c):
                self.say(line)
            if x.c.is_pc and x.c.hp <= 0:
                if not x.c.dead and not x.c.stable:
                    _, text = x.c.death_save()
                    self.say(text)
                self.end_turn(x)
                continue
            return x
        return None

    def end_turn(self, x: Combatant):
        for line in end_of_turn(x.c):
            self.say(line)

    # ------------------------------------------------------------ what a hero can do
    def options(self, x: Combatant) -> list:
        """Menu for a player's turn: list of (label, action dict). Labels fit the handheld (18 chars)."""
        c = x.c
        opts = []
        foes = self.enemies(x)
        if not c.can_act:
            return [("End turn", {"do": "end"})]
        if x.action:
            for a in c.attacks:
                if a.melee or a.range:
                    opts.append((a.name[:18], {"do": "attack", "attack": a.name}))
            if isinstance(c, Character):
                for s in c.cantrips + c.spells:
                    spl = sp.srd.spell(s)
                    if not spl or "Bonus" in spl["casting_time"] or "Reaction" in spl["casting_time"]:
                        continue
                    if spl["level"] and not any(v > 0 and lv >= spl["level"] for lv, v in c.slots.items()):
                        continue
                    if s in ("Mage Hand", "Prestidigitation", "Light", "Thaumaturgy", "Mage Armor"):
                        continue
                    opts.append((f"Cast {s}"[:18], {"do": "cast", "spell": s}))
                if c.cls == "Cleric" and c.resources.get("channel divinity"):
                    opts.append(("Divine Spark", {"do": "divine spark"}))
            opts.append(("Dodge", {"do": "dodge"}))
            if self.grid is not None:
                opts.append(("Dash", {"do": "dash"}))
                if self.adjacent_foes(x, 2):
                    opts.append(("Disengage", {"do": "disengage"}))
            elif x.band == "engaged":
                opts.append(("Disengage", {"do": "disengage"}))
            opts.append(("Hide", {"do": "hide"}) if not c.has("hidden") else ("Help an ally", {"do": "help"}))
        if x.bonus and isinstance(c, Character):
            if c.resources.get("second wind") and c.hp < c.max_hp:
                opts.append(("Second Wind", {"do": "second wind"}))
            if c.cls == "Rogue" and c.level >= 2:
                opts.append(("Cunning: Hide", {"do": "hide", "bonus": True}))
                if self.grid is not None:
                    opts.append(("Cunning: Dash", {"do": "dash", "bonus": True}))
                if x.band == "engaged" or (self.grid is not None and self.adjacent_foes(x, 2)):
                    opts.append(("Cunning: Disengage", {"do": "disengage", "bonus": True}))
            if "Healing Word" in c.spells and c.slots.get(1, 0) + c.slots.get(2, 0) > 0:
                opts.append(("Healing Word", {"do": "cast", "spell": "Healing Word", "bonus": True}))
            if c.resources.get("spiritual weapon") and c.concentration == "Spiritual Weapon":
                opts.append(("Spirit Weapon atk", {"do": "spiritual weapon"}))
        if isinstance(c, Character) and c.resources.get("action surge") and not x.action:
            opts.append(("Action Surge", {"do": "action surge"}))
        if self.grid is not None:
            if x.move_left > 0 and self.reachable(x):
                opts.insert(0, (f"Move ({x.move_left * 5} ft left)", {"do": "move", "to": "grid"}))
        elif not x.moved and foes:
            if x.band != "engaged":
                opts.append(("Move to melee", {"do": "move", "to": "engaged"}))
            else:
                opts.append(("Fall back", {"do": "move", "to": "near"}))
        opts.append(("End turn", {"do": "end"}))
        return opts

    def targets_for(self, x: Combatant, act: dict) -> list:
        """Who the chosen action can target: list of Combatants."""
        do = act["do"]
        if self.grid is not None:
            return self._grid_targets(x, act)
        if do in ("attack",):
            a = next(a for a in x.c.attacks if a.name == act["attack"])
            foes = self.enemies(x)
            if a.melee and not a.range:
                engaged = [f for f in foes if id(f) in x.engaged]
                return engaged or ([] if x.moved else foes)   # not engaged yet: moving in is free this turn
            return foes
        if do == "cast":
            s = sp.srd.spell(act["spell"])
            heal = "heal" in (s.get("mech") or {}) or s["name"] in ("Bless", "Shield of Faith", "Aid",
                                                                     "Spare the Dying", "Lesser Restoration",
                                                                     "Guidance", "Healing Word")
            if heal:
                return [y for y in self.all if y.c.side == x.c.side and not getattr(y.c, "dead", False)]
            return self.enemies(x)
        if do in ("divine spark",):
            return [y for y in self.all if not getattr(y.c, "dead", False)]
        if do in ("help", "spiritual weapon"):
            return self.enemies(x) if do == "spiritual weapon" else self.allies(x)
        return []

    def _spell_range(self, spell: dict) -> int:
        r = str(spell.get("range", "")).lower()
        if r.startswith("touch"):
            return 1
        if r.startswith("self"):
            import re as _re
            m = _re.search(r"(\d+)-foot", r)
            return int(m.group(1)) // 5 if m else 0
        import re as _re
        m = _re.search(r"(\d+)\s*feet", r)
        return int(m.group(1)) // 5 if m else 24

    def _grid_targets(self, x: Combatant, act: dict) -> list:
        do = act["do"]
        g = self.grid
        foes = [e for e in self.enemies(x) if e.pos]
        if do == "attack":
            a = next(a for a in x.c.attacks if a.name == act["attack"])
            out = []
            reach = max(1, a.reach // 5) if a.melee else 0
            far = (a.range[1] // 5) if a.range else 0
            moves = self.reachable(x) if (a.melee and x.move_left > 0) else {}
            for e in foes:
                d = g.dist(x.pos, e.pos)
                if a.melee and d <= reach:
                    out.append(e)
                elif a.range and d <= far and self.cover_for(x, e) < 99:
                    out.append(e)
                elif a.melee and any(g.dist(p, e.pos) <= reach for p in moves):
                    out.append(e)     # can step in and strike
            return out
        if do == "cast":
            s = sp.srd.spell(act["spell"])
            rng = self._spell_range(s)
            friendly = "heal" in (s.get("mech") or {}) or s["name"] in (
                "Bless", "Shield of Faith", "Aid", "Spare the Dying", "Lesser Restoration", "Guidance", "Healing Word")
            pool = [y for y in self.all if y.c.side == x.c.side and y.pos and not getattr(y.c, "dead", False)] \
                if friendly else foes
            if rng == 0:
                rng = 1
            return [y for y in pool if g.dist(x.pos, y.pos) <= rng and (friendly or self.cover_for(x, y) < 99)]
        if do == "divine spark":
            return [y for y in self.all if y.pos and not getattr(y.c, "dead", False) and g.dist(x.pos, y.pos) <= 6]
        if do == "spiritual weapon":
            return foes
        if do == "help":
            return [a for a in self.allies(x) if a.pos and g.dist(a.pos, x.pos) <= 1]
        return []

    def act(self, x: Combatant, act: dict, targets: list | None = None, forced=None) -> str:
        """Carry out a player's choice. forced: natural d20 the player rolled on the handheld."""
        c, do = x.c, act["do"]
        targets = targets or []
        text = ""
        if do == "attack" and self.grid is not None:
            a = next(a for a in c.attacks if a.name == act["attack"])
            t = targets[0]
            pre = ""
            reach = max(1, a.reach // 5)
            d = self.grid.dist(x.pos, t.pos)
            if a.melee and d > reach and not (a.range and d <= a.range[1] // 5):
                pre = self.approach(x, t, reach)
                if pre:
                    self.say(pre)
                if x.c.down or self.grid.dist(x.pos, t.pos) > reach:
                    text = f"{c.name} can't reach {t.name} this turn."
                    self.say(text)
                    return text
            d = self.grid.dist(x.pos, t.pos)
            ranged_use = not (a.melee and d <= reach)
            if ranged_use and a.melee:
                a = _thrown(a)
            dis = False
            cover = 0
            if ranged_use:
                cover = self.cover_for(x, t)
                if self.adjacent_foes(x):
                    dis = True
                if a.range and d > a.range[0] // 5:
                    dis = True
            r = resolve_attack(c, t.c, a, allies_near_target=self.allies_near(x, t), dis=dis, forced=forced,
                               cover=cover if cover < 99 else 0)
            text = r.text
            x.action = False
        elif do == "attack":
            a = next(a for a in c.attacks if a.name == act["attack"])
            t = targets[0]
            if a.melee and not a.range and id(t) not in x.engaged:
                self._move_in(x, t)
            elif a.melee and a.range and id(t) not in x.engaged and x.band != "engaged":
                a = _thrown(a)
            dis = (not a.melee) and bool(x.engaged)   # ranged attack while in melee
            r = resolve_attack(c, t.c, a, allies_near_target=self.allies_near(x, t), dis=dis, forced=forced)
            text = r.text
            x.action = False
        elif do == "cast":
            s = act["spell"]
            spl = sp.srd.spell(s)
            if self.grid is not None and s == "Sleep" and targets:     # 5-foot sphere around the point
                centre = targets[0].pos
                targets = [y for y in self.all if y.pos and not y.c.down and self.grid.dist(y.pos, centre) <= 1]
            near = {id(t.c): self.allies_near(x, t) for t in targets}
            cov = {id(t.c): min(5, self.cover_for(x, t)) for t in targets if self.grid is not None and t.c.side != c.side}
            r = sp.cast(c, s, [t.c for t in targets], forced=[forced] if forced else None, allies_near=near, cover=cov)
            text = r.text
            if act.get("bonus") or "Bonus" in spl["casting_time"]:
                x.bonus = False
            else:
                x.action = False
            if spl.get("range", "").lower().startswith("touch") and targets and targets[0].c.side != c.side:
                self._move_in(x, targets[0])
        elif do == "divine spark":
            t = targets[0]
            c.use("channel divinity")
            amount = roll(f"{1 + (c.level >= 7) + (c.level >= 13) + (c.level >= 18)}d8").total + c.mod("wis")
            if t.c.side == c.side:
                got = t.c.heal(amount)
                text = f"{c.name} sends a Divine Spark: {t.name} regains {got} HP."
            else:
                s = t.c.save("con")
                dmg = amount if s.total < c.spell_dc else amount // 2
                res = t.c.take_damage(dmg, "radiant")
                text = (f"{c.name} hurls a Divine Spark at {t.name} (Con save {s.total} vs DC {c.spell_dc}): "
                        f"{res['dealt']} radiant damage." + (" Defeated!" if t.c.down else ""))
            x.action = False
        elif do == "spiritual weapon":
            from .rules5e import Attack, signed
            a = Attack("Spiritual Weapon", c.spell_attack, f"1d8{signed(c.mod('wis'))}", "force", spell=True)
            text = resolve_attack(c, targets[0].c, a, forced=forced).text
            x.bonus = False
        elif do == "dash":
            x.move_left += c.speed // 5
            text = f"{c.name} dashes: {x.move_left * 5} ft of movement left."
            if act.get("bonus"):
                x.bonus = False
            else:
                x.action = False
        elif do == "move" and act.get("to") == "grid":
            dest = act.get("dest") or (targets[0].pos if targets else None)
            text = self.move(x, dest) if dest else ""
        elif do == "dodge":
            c.add("dodging", rounds=1)
            text = f"{c.name} takes the Dodge action: attacks against them have disadvantage."
            x.action = False
        elif do == "disengage" and self.grid is not None:
            x.disengaged = True
            text = f"{c.name} disengages: moving away won't provoke attacks this turn."
            if act.get("bonus"):
                x.bonus = False
            else:
                x.action = False
        elif do == "disengage":
            self.disengage_all(x, "near")
            text = f"{c.name} disengages and steps back safely."
            if act.get("bonus"):
                x.bonus = False
            else:
                x.action = False
            x.moved = True
        elif do == "hide":
            best = max((e.c.passive("perception") for e in self.enemies(x)), default=10)
            r = ability_check(c, "stealth", max(15, best))
            if r.success:
                c.add("hidden")
            text = r.text + (f" {c.name} is hidden!" if r.success else f" {c.name} is spotted.")
            if act.get("bonus"):
                x.bonus = False
            else:
                x.action = False
        elif do == "help":
            t = targets[0] if targets else None
            if t:
                t.c.add("helped", rounds=1)
            text = f"{c.name} helps {t.name if t else 'an ally'}: their next roll has advantage."
            x.action = False
        elif do == "second wind":
            c.use("second wind")
            got = c.heal(roll(f"1d10+{c.level}").total)
            text = f"{c.name} catches a Second Wind and regains {got} HP."
            x.bonus = False
        elif do == "action surge":
            c.use("action surge")
            x.action = True
            text = f"{c.name} surges into action and takes another action!"
        elif do == "move":
            if act["to"] == "engaged":
                foes = targets or [min(self.enemies(x), key=lambda f: len(f.engaged))]
                text = self._move_in(x, foes[0])
            else:
                text = self._fall_back(x)
            x.moved = True
        elif do == "end":
            text = ""
        if text:
            self.say(text)
        return text

    def _move_in(self, x: Combatant, t: Combatant) -> str:
        if id(t) in x.engaged:
            return ""
        x.moved = True
        self.engage(x, t)
        return f"{x.name} closes in on {t.name}."

    def _fall_back(self, x: Combatant) -> str:
        lines = []
        for e in self.enemies(x):
            if id(e) in x.engaged and e.reaction and e.c.can_act and e.c.attacks:
                a = next((a for a in e.c.attacks if a.melee), None)
                if a:
                    e.reaction = False
                    lines.append(f"Opportunity attack! " + resolve_attack(e.c, x.c, a).text)
        self.disengage_all(x, "near")
        lines.append(f"{x.name} falls back.")
        return " ".join(lines)

    # ------------------------------------------------------------ monsters
    def monster_turn(self, x: Combatant, plan: dict | None = None) -> list:
        """Default tactics; `plan` (from the DM) can name a target or action instead."""
        m = x.c
        out = []
        if not m.can_act:
            out.append(f"{m.name} can't act.")
            return out
        if self.grid is not None:
            return self._grid_monster_turn(x, plan or {})
        foes = [f for f in self.enemies(x)]
        conscious = [f for f in foes if f.c.hp > 0]
        if not foes:
            return out
        plan = plan or {}
        melee = [a for a in m.attacks if a.melee]
        ranged = [a for a in m.attacks if a.range and not a.melee]
        # recharge abilities (web, breath)
        data = getattr(m, "data", {})
        for a in data.get("actions", []):
            if "Recharge" in a["name"]:
                if not x.recharge.get(a["name"], True) and roll("1d6").total >= int(a["name"].split("Recharge ")[1][0]):
                    x.recharge[a["name"]] = True
        target = None
        if plan.get("target"):
            target = next((f for f in foes if f.name.lower().startswith(plan["target"].lower())), None)
        engaged = [f for f in conscious if id(f) in x.engaged]
        if target is None:
            pool = engaged or conscious or foes
            target = min(pool, key=lambda f: (f.c.current_ac() + f.c.hp / 4 + random.random() * 4))
        # special save action (recharge) used when ready, a third of the time
        spec = next((a for a in data.get("actions", []) if "save" in a and x.recharge.get(a["name"], True)), None)
        if spec and random.random() < 0.35 and not plan.get("attack"):
            x.recharge[spec["name"]] = False
            sv = spec["save"]
            r = target.c.save(sv["ability"])
            ok = r.total >= sv["dc"]
            txt = f"{m.name} uses {spec['name']} on {target.name}: {sv['ability'].title()} save {r.total} vs DC {sv['dc']} - {'saved' if ok else 'failed'}."
            if sv.get("damage"):
                n, _, t = sv["damage"].partition(" ")
                dmg = roll(n).total
                dmg = dmg // 2 if ok and sv.get("half") else (0 if ok else dmg)
                if dmg:
                    res = target.c.take_damage(dmg, t)
                    txt += f" {res['dealt']} {t} damage."
            if not ok:
                txt += f" (Effect: {spec['text'][:160]})"
                if "Restrained" in spec["text"]:
                    target.c.add("restrained", save=("str", sv["dc"]), source=m.name)
            out.append(txt)
            self.say(txt)
            return out
        use_ranged = ranged and (not melee or (x.band != "engaged" and random.random() < 0.6))
        if not use_ranged and melee and id(target) not in x.engaged:
            if x.band == "engaged" and engaged:
                target = engaged[0]
            else:
                out.append(self._move_in(x, target))
        attack = (ranged or melee)[0] if use_ranged else (melee or ranged)[0]
        if plan.get("attack"):
            attack = next((a for a in m.attacks if a.name.lower().startswith(plan["attack"].lower())), attack)
        n = m.multiattack[0] if m.multiattack else 1
        for i in range(n):
            if target.c.down and target.c.is_pc and target.c.hp <= 0 and i > 0:
                others = [f for f in conscious if f is not target and (id(f) in x.engaged or attack.range)]
                if not others:
                    break
                target = others[0]
            dis = bool(attack.range and not attack.melee and x.band == "engaged")
            r = resolve_attack(m, target.c, attack, allies_near_target=self.allies_near(x, target), dis=dis)
            out.append(r.text)
        for line in out:
            if line:
                self.say(line)
        # nimble escape etc.: goblins hide after attacking at range
        if "nimble escape" in " ".join(a["name"].lower() for a in data.get("bonus_actions", [])) and use_ranged:
            if ability_check(m, "stealth", 13).success:
                m.add("hidden")
                self.say(f"{m.name} ducks out of sight.")
        return out

    def _grid_monster_turn(self, x: Combatant, plan: dict) -> list:
        """Monster tactics on a map: close in and hit, or keep a clear shot and shoot."""
        m, g = x.c, self.grid
        out = []
        foes = [f for f in self.enemies(x) if f.pos and f.c.hp > 0] or [f for f in self.enemies(x) if f.pos]
        if not foes:
            return out
        melee = [a for a in m.attacks if a.melee]
        ranged = [a for a in m.attacks if a.range]
        prefers_range = bool(ranged) and (not melee or (melee and ranged[0].to_hit >= melee[0].to_hit
                                                         and m.mod("dex") > m.mod("str")))
        target = None
        if plan.get("target"):
            target = next((f for f in foes if f.name.lower().startswith(plan["target"].lower())), None)
        if target is None:
            def score(f):
                return g.dist(x.pos, f.pos) * 2 + f.c.current_ac() / 3 + f.c.hp / 6 + random.random() * 2
            target = min(foes, key=score)
        # recharge abilities (web, breath) stay with the default AI
        data = getattr(m, "data", {})
        adjacent = self.adjacent_foes(x)
        if melee and (adjacent or not prefers_range):
            if not adjacent or target not in adjacent:
                if adjacent:
                    target = min(adjacent, key=lambda f: f.c.hp)
                else:
                    step = self.approach(x, target, max(1, melee[0].reach // 5))
                    if step:
                        out.append(step)
                        self.say(step)
            if g.dist(x.pos, target.pos) <= max(1, melee[0].reach // 5) and not m.down:
                atk = melee[0]
                if plan.get("attack"):
                    atk = next((a for a in m.attacks if a.name.lower().startswith(plan["attack"].lower())), atk)
                n = m.multiattack[0] if m.multiattack else 1
                for i in range(n):
                    if target.c.hp <= 0 and i > 0:
                        others = [f for f in self.adjacent_foes(x) if f.c.hp > 0]
                        if not others:
                            break
                        target = others[0]
                    r = resolve_attack(m, target.c, atk, allies_near_target=self.allies_near(x, target))
                    out.append(r.text)
                    self.say(r.text)
            return out
        if ranged:
            atk = ranged[0]
            shots = [f for f in foes if g.dist(x.pos, f.pos) <= atk.range[1] // 5 and self.cover_for(x, f) < 99]
            if not shots or (adjacent and x.move_left):
                # find a square with a clear shot (and away from melee)
                opts = self.reachable(x)
                good = [p for p in opts if any(g.cover(p, f.pos) < 99 and g.dist(p, f.pos) <= atk.range[0] // 5
                                               for f in foes)]
                if good:
                    dest = max(good, key=lambda p: (min(g.dist(p, f.pos) for f in foes) >= 2,
                                                    -opts[p] / 10, min(g.dist(p, f.pos) for f in foes)))
                    step = self.move(x, dest)
                    out.append(step)
                    self.say(step)
                shots = [f for f in foes if g.dist(x.pos, f.pos) <= atk.range[1] // 5 and self.cover_for(x, f) < 99]
            if shots:
                t = target if target in shots else min(shots, key=lambda f: (self.cover_for(x, f), f.c.hp))
                n = m.multiattack[0] if m.multiattack else 1
                for _ in range(n):
                    if t.c.hp <= 0:
                        break
                    d = g.dist(x.pos, t.pos)
                    dis = bool(self.adjacent_foes(x)) or d > atk.range[0] // 5
                    cov = self.cover_for(x, t)
                    r = resolve_attack(m, t.c, atk, allies_near_target=self.allies_near(x, t), dis=dis,
                                       cover=cov if cov < 99 else 0)
                    out.append(r.text)
                    self.say(r.text)
                if "nimble escape" in " ".join(a["name"].lower() for a in data.get("bonus_actions", [])):
                    if g.cover(min(foes, key=lambda f: g.dist(x.pos, f.pos)).pos, x.pos) >= 2 and \
                            ability_check(m, "stealth", 13).success:
                        m.add("hidden")
                        self.say(f"{m.name} ducks out of sight.")
            elif not out:
                step = self.approach(x, target, 1)
                if step:
                    out.append(step)
                    self.say(step)
        return out

    def summary(self) -> str:
        bits = []
        for x in self.order or self.all:
            if self.grid is not None and x.pos:
                where = f"at {self.square(x.pos)}"
            else:
                where = "engaged with " + ", ".join(y.name for y in self.all if id(y) in x.engaged) \
                    if x.engaged else x.band
            bits.append(f"{x.name} [{x.c.side}] {x.c.status()}; {where}")
        return "\n".join(bits)


def _thrown(a):
    from dataclasses import replace
    return replace(a, reach=0)
