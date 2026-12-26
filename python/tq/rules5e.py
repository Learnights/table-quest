"""
Fifth-edition rules core: dice, abilities, checks, saves, attacks, damage,
conditions, death saves, spells and rests.

Rules material from the System Reference Document 5.2.1 (2024 rules, CC-BY-4.0), see README.

Everything here is plain Python with no I/O, so the game screen, the handhelds
and the Claude DM all call the same functions and get the same, fair results.
Every resolver returns a result object with a short `text` for the TV and the DM.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
ABILITY_NAMES = {"str": "Strength", "dex": "Dexterity", "con": "Constitution",
                 "int": "Intelligence", "wis": "Wisdom", "cha": "Charisma"}
SKILLS = {
    "acrobatics": "dex", "animal handling": "wis", "arcana": "int", "athletics": "str",
    "deception": "cha", "history": "int", "insight": "wis", "intimidation": "cha",
    "investigation": "int", "medicine": "wis", "nature": "int", "perception": "wis",
    "performance": "cha", "persuasion": "cha", "religion": "int", "sleight of hand": "dex",
    "stealth": "dex", "survival": "wis",
}
# conditions the engine understands (SRD); plus a few spell effects tracked the same way
CONDITIONS = ("blinded", "charmed", "deafened", "frightened", "grappled", "incapacitated",
              "invisible", "paralyzed", "petrified", "poisoned", "prone", "restrained",
              "stunned", "unconscious")
EFFECTS = ("blessed", "shield", "shield of faith", "mage armor", "dodging", "guidance",
           "guiding bolt", "slowed", "hidden", "asleep", "drowsy", "turned", "vexed by", "sapped")

rng = random.Random()


def seed(n):
    rng.seed(n)


def mod(score: int) -> int:
    return (score - 10) // 2


def prof_bonus(level_or_cr: float) -> int:
    lv = max(1, int(level_or_cr))
    return 2 + (lv - 1) // 4


def signed(n: int) -> str:
    return f"+{n}" if n >= 0 else str(n)


# ---------------------------------------------------------------- dice
_DICE = re.compile(r"([+-]?)\s*(?:(\d*)d(\d+)|(\d+))")


@dataclass
class Roll:
    expr: str
    total: int
    dice: list            # individual die results
    bonus: int

    def __str__(self):
        return f"{self.total}"


def roll(expr: str | int, crit: bool = False, min_die: int = 0) -> Roll:
    """'2d6+3', '1d8', '4' ... crit doubles the dice (not the bonus).
    min_die: treat lower die results as this (2024 Great Weapon Fighting: 1s and 2s count as 3)."""
    if isinstance(expr, int):
        return Roll(str(expr), expr, [], expr)
    total, dice, bonus = 0, [], 0
    for sign, n, sides, flat in _DICE.findall(expr.replace(" ", "")):
        s = -1 if sign == "-" else 1
        if sides:
            count = int(n or 1) * (2 if crit else 1)
            for _ in range(count):
                r = max(rng.randint(1, int(sides)), min(min_die, int(sides)))
                dice.append(r)
                total += s * r
        else:
            bonus += s * int(flat)
            total += s * int(flat)
    return Roll(expr, total, dice, bonus)


def average(expr: str) -> int:
    total = 0.0
    for sign, n, sides, flat in _DICE.findall(expr.replace(" ", "")):
        s = -1 if sign == "-" else 1
        total += s * (int(n or 1) * (int(sides) + 1) / 2 if sides else int(flat))
    return int(total)


@dataclass
class D20:
    natural: int
    rolls: list
    bonus: int
    total: int
    mode: str              # "" | "advantage" | "disadvantage"

    @property
    def nat20(self):
        return self.natural == 20

    @property
    def nat1(self):
        return self.natural == 1


def d20(bonus: int = 0, adv: bool = False, dis: bool = False, lucky: bool = False,
        forced: int | None = None) -> D20:
    """Roll a d20 with advantage/disadvantage (they cancel). lucky = halfling reroll of 1s.
    forced: use this natural roll instead (a roll the player made on their handheld)."""
    def one():
        r = rng.randint(1, 20)
        if lucky and r == 1:
            r = rng.randint(1, 20)
        return r
    mode = "advantage" if adv and not dis else ("disadvantage" if dis and not adv else "")
    if forced is not None:
        rolls = [forced]
        if mode:
            rolls.append(one())
    else:
        rolls = [one()] + ([one()] if mode else [])
    nat = max(rolls) if mode == "advantage" else (min(rolls) if mode == "disadvantage" else rolls[0])
    return D20(nat, rolls, bonus, nat + bonus, mode)


# ---------------------------------------------------------------- creatures
@dataclass
class Attack:
    name: str
    to_hit: int
    damage: str              # dice, e.g. "1d8+3"
    dtype: str = "slashing"
    reach: int = 5           # melee reach in feet; 0 for ranged-only
    range: tuple | None = None   # (normal, long) for ranged/thrown
    finesse: bool = False
    ability: str = "str"
    extra: str = ""          # extra damage dice, e.g. "2d8 poison" on hit
    on_hit: dict | None = None   # {"save": "con", "dc": 11, "condition": "poisoned", "rounds": 10, "half": "..."}
    spell: bool = False
    mastery: str = ""        # weapon mastery property the wielder can use (2024): topple, vex, sap, graze...
    adv_extra: str = ""      # extra damage when the roll had advantage (goblins)
    rider: str = ""          # wording the engine doesn't apply itself; the DM handles it
    light: bool = False
    two_handed: bool = False

    @property
    def melee(self):
        return self.reach > 0

    def describe(self):
        rng_ = f", range {self.range[0]}/{self.range[1]} ft" if self.range else ""
        return f"{self.name}: {signed(self.to_hit)} to hit, {self.damage} {self.dtype}{rng_}"


@dataclass(eq=False)
class Creature:
    name: str
    ac: int = 10
    hp: int = 1
    max_hp: int = 1
    scores: dict = field(default_factory=lambda: {a: 10 for a in ABILITIES})
    prof: int = 2
    save_profs: set = field(default_factory=set)
    skill_profs: set = field(default_factory=set)
    expertise: set = field(default_factory=set)
    speed: int = 30
    attacks: list = field(default_factory=list)
    resist: set = field(default_factory=set)
    vulnerable: set = field(default_factory=set)
    immune: set = field(default_factory=set)
    condition_immune: set = field(default_factory=set)
    conditions: dict = field(default_factory=dict)  # name -> {"rounds": n|None, "save": (ab, dc)|None, "source": str}
    temp_hp: int = 0
    traits: set = field(default_factory=set)
    side: str = "foe"
    is_pc: bool = False
    exhaustion: int = 0       # 2024: each level is -2 to every d20 test
    inspiration: bool = False # Heroic Inspiration: reroll one die
    concentration: str = ""   # spell being concentrated on

    # ---- numbers
    def mod(self, a: str) -> int:
        return mod(self.scores[a])

    def save_bonus(self, a: str) -> int:
        return self.mod(a) + (self.prof if a in self.save_profs else 0)

    def skill_bonus(self, s: str) -> int:
        b = self.mod(SKILLS[s])
        if s in self.expertise:
            b += 2 * self.prof
        elif s in self.skill_profs:
            b += self.prof
        elif "jack of all trades" in self.traits:
            b += self.prof // 2
        return b

    def passive(self, skill: str = "perception") -> int:
        return 10 + self.skill_bonus(skill)

    def current_ac(self) -> int:
        ac = self.ac
        if self.has("shield"):
            ac += 5
        if self.has("shield of faith"):
            ac += 2
        return ac

    # ---- state
    def has(self, cond: str) -> bool:
        return cond in self.conditions

    def add(self, cond: str, rounds: int | None = None, save: tuple | None = None, source: str = ""):
        if cond in self.condition_immune:
            return False
        self.conditions[cond] = {"rounds": rounds, "save": save, "source": source}
        if cond in ("paralyzed", "stunned", "unconscious", "petrified"):
            self.conditions.setdefault("incapacitated", {"rounds": rounds, "save": None, "source": cond})
        if self.has("incapacitated"):
            self.concentration = ""   # 2024: incapacitated ends concentration
        return True

    def remove(self, cond: str):
        self.conditions.pop(cond, None)
        if cond in ("paralyzed", "stunned", "unconscious", "petrified", "asleep"):
            if not any(self.has(c) for c in ("paralyzed", "stunned", "unconscious", "petrified")):
                inc = self.conditions.get("incapacitated")
                if inc and inc.get("source") != "incapacitated":
                    self.conditions.pop("incapacitated", None)

    @property
    def down(self) -> bool:
        return self.hp <= 0

    @property
    def can_act(self) -> bool:
        return not self.down and not self.has("incapacitated")

    def status(self) -> str:
        bits = [f"HP {self.hp}/{self.max_hp}", f"AC {self.current_ac()}"]
        if self.temp_hp:
            bits.append(f"+{self.temp_hp} temp")
        bits += sorted(self.conditions)
        if self.exhaustion:
            bits.append(f"exhaustion {self.exhaustion}")
        return ", ".join(bits)

    # ---- rolls
    def check(self, skill_or_ability: str, adv=False, dis=False, forced=None, bonus=0) -> D20:
        s = skill_or_ability.lower()
        b = self.skill_bonus(s) if s in SKILLS else self.mod(s[:3])
        dis = dis or self.has("poisoned") or self.has("frightened")
        if self.has("guidance"):
            bonus += roll("1d4").total
            self.remove("guidance")
        return d20(b + bonus - 2 * self.exhaustion, adv, dis, lucky="lucky" in self.traits, forced=forced)

    def save(self, a: str, adv=False, dis=False, forced=None) -> D20:
        bonus = self.save_bonus(a)
        if self.has("blessed"):
            bonus += roll("1d4").total
        if a == "dex" and self.has("dodging"):
            adv = True
        if a == "dex" and self.has("restrained"):
            dis = True
        r = d20(bonus - 2 * self.exhaustion, adv, dis, lucky="lucky" in self.traits, forced=forced)
        if a in ("str", "dex") and (self.has("paralyzed") or self.has("stunned") or self.has("unconscious")):
            r.total = -99  # automatic failure
        return r

    def initiative(self, forced=None) -> D20:
        adv = "advantage on initiative" in self.traits or self.has("invisible")
        dis = self.has("incapacitated")
        bonus = self.mod("dex") + (self.prof if "alert" in self.traits else 0) - 2 * self.exhaustion
        return d20(bonus, adv=adv, dis=dis, forced=forced)

    # ---- damage and healing
    def take_damage(self, amount: int, dtype: str = "", crit: bool = False, source: str = "") -> dict:
        """Apply damage with resistances. Returns {'dealt', 'note', 'dropped', 'died', ...}."""
        note = ""
        if self.hp <= 0 and not self.is_pc:
            return {"dealt": 0, "note": "", "dropped": False, "died": False}
        if dtype in self.immune:
            return {"dealt": 0, "note": "immune", "dropped": False, "died": False}
        if dtype in self.resist:
            amount //= 2
            note = "resisted"
        elif dtype in self.vulnerable:
            amount *= 2
            note = "vulnerable!"
        if self.temp_hp:
            soak = min(self.temp_hp, amount)
            self.temp_hp -= soak
            amount -= soak
        was_up = self.hp > 0
        out = {"dealt": amount, "note": note, "dropped": False, "died": False}
        if amount <= 0:
            return out
        if not was_up:
            out.update(self._hit_while_down(amount, crit))
            return out
        over = amount - self.hp
        self.hp -= amount
        if self.has("asleep"):
            self.remove("asleep")
            self.remove("unconscious")
        if self.concentration:
            dc = min(30, max(10, amount // 2))
            r = self.save("con")
            if r.total < dc:
                out["lost_concentration"] = self.concentration
                self.concentration = ""
        if self.hp <= 0:
            out.update(self._drop(over, amount, dtype, crit))
        return out

    def _drop(self, overflow: int, amount: int = 0, dtype: str = "", crit: bool = False) -> dict:
        """Hit points reached 0."""
        if "undead fortitude" in self.traits and dtype != "radiant" and not crit:
            if self.save("con").total >= 5 + amount:
                self.hp = 1
                return {"dropped": False, "died": False, "note": "undead fortitude!"}
        self.hp = 0
        if self.is_pc:
            if overflow >= self.max_hp:
                return {"dropped": True, "died": True}
            for c in ("hidden", "dodging", "blessed", "guidance"):
                self.remove(c)
            self.add("unconscious")
            self.add("prone")
            return {"dropped": True, "died": False}
        return {"dropped": True, "died": True}

    def _hit_while_down(self, amount, crit):
        return {"dropped": False, "died": not self.is_pc}

    def heal(self, amount: int) -> int:
        if amount <= 0 or ("dead" in self.conditions):
            return 0
        before = self.hp
        self.hp = min(self.max_hp, self.hp + amount)
        if before <= 0 and self.hp > 0:
            self.remove("unconscious")
            if hasattr(self, "death_saves"):
                self.death_saves = [0, 0]
                self.stable = False
        return self.hp - before


# ---------------------------------------------------------------- characters
@dataclass(eq=False)
class Character(Creature):
    cls: str = "Fighter"
    level: int = 1
    species: str = "Human"
    hit_die: int = 10
    hit_dice: int = 1
    spell_ability: str = ""
    cantrips: list = field(default_factory=list)
    spells: list = field(default_factory=list)       # prepared / known
    slots: dict = field(default_factory=dict)        # level -> remaining
    max_slots: dict = field(default_factory=dict)
    resources: dict = field(default_factory=dict)    # "second wind": 1 ...
    max_resources: dict = field(default_factory=dict)
    death_saves: list = field(default_factory=lambda: [0, 0])  # successes, failures
    stable: bool = False
    dead: bool = False
    inventory: list = field(default_factory=list)
    gold: int = 0
    xp: int = 0
    player: str = ""        # controller MAC / player name
    background: str = ""
    notes: str = ""

    def __post_init__(self):
        self.is_pc = True
        self.side = "party"

    @property
    def spell_dc(self) -> int:
        return 8 + self.prof + self.mod(self.spell_ability) if self.spell_ability else 0

    @property
    def spell_attack(self) -> int:
        return self.prof + self.mod(self.spell_ability) if self.spell_ability else 0

    def _hit_while_down(self, amount, crit):
        if self.dead:
            return {"dropped": False, "died": True}
        if amount >= self.max_hp:
            self.dead = True
            return {"dropped": False, "died": True}
        self.stable = False
        self.death_saves[1] += 2 if crit else 1
        if self.death_saves[1] >= 3:
            self.dead = True
            return {"dropped": False, "died": True, "death_save": "failed"}
        return {"dropped": False, "died": False, "death_save": f"{self.death_saves[1]} failures"}

    def _drop(self, overflow, amount=0, dtype="", crit=False):
        if overflow < self.max_hp and self.use("relentless endurance"):
            self.hp = 1
            return {"dropped": False, "died": False, "note": "Relentless Endurance: stays up with 1 HP!"}
        return super()._drop(overflow, amount, dtype, crit)

    def death_save(self, forced=None) -> tuple:
        """Roll a death save at the start of the turn. Returns (D20, text)."""
        r = d20(0, lucky="lucky" in self.traits, forced=forced)
        if r.natural == 20:
            self.hp = 1
            self.death_saves = [0, 0]
            self.remove("unconscious")
            return r, f"{self.name} rolls a natural 20 and wakes up with 1 HP!"
        if r.natural == 1:
            self.death_saves[1] += 2
        elif r.total >= 10:
            self.death_saves[0] += 1
        else:
            self.death_saves[1] += 1
        s, f = self.death_saves
        if f >= 3:
            self.dead = True
            return r, f"{self.name} fails a third death save and dies."
        if s >= 3:
            self.stable = True
            self.death_saves = [0, 0]
            return r, f"{self.name} is stable (still unconscious at 0 HP)."
        return r, f"{self.name} death save: {r.natural} ({s} successes, {f} failures)"

    def use(self, resource: str) -> bool:
        if self.resources.get(resource, 0) > 0:
            self.resources[resource] -= 1
            return True
        return False

    def spend_slot(self, level: int) -> int | None:
        """Use a slot of at least `level`. Returns the slot level used, or None."""
        for lv in sorted(self.slots):
            if lv >= level and self.slots[lv] > 0:
                self.slots[lv] -= 1
                return lv
        return None

    def short_rest(self, dice_to_spend: int | None = None) -> str:
        healed = 0
        spend = self.hit_dice if dice_to_spend is None else min(dice_to_spend, self.hit_dice)
        while spend > 0 and self.hp < self.max_hp:
            healed += self.heal(max(1, roll(f"1d{self.hit_die}").total + self.mod("con")))
            self.hit_dice -= 1
            spend -= 1
        for r in ("second wind", "action surge", "channel divinity"):
            if r in self.max_resources:
                self.resources[r] = self.max_resources[r]
        if "arcane recovery" in self.resources and self.resources["arcane recovery"]:
            budget = max(1, (self.level + 1) // 2)
            for lv in sorted(self.max_slots, reverse=True):
                while budget >= lv and self.slots[lv] < self.max_slots[lv]:
                    self.slots[lv] += 1
                    budget -= lv
            self.resources["arcane recovery"] = 0
        return f"{self.name} rests and recovers {healed} HP."

    def long_rest(self) -> str:
        self.hp = self.max_hp
        self.temp_hp = 0
        self.slots = dict(self.max_slots)
        self.resources = dict(self.max_resources)
        self.hit_dice = min(self.level, self.hit_dice + max(1, self.level // 2))
        self.death_saves, self.stable = [0, 0], False
        for c in list(self.conditions):
            self.remove(c)
        return f"{self.name} is fully rested."


@dataclass(eq=False)
class Monster(Creature):
    key: str = ""
    cr: float = 0
    xp: int = 0
    kind: str = ""
    multiattack: list = field(default_factory=list)   # attack names used together
    tactics: str = ""
    description: str = ""


# ---------------------------------------------------------------- resolution
@dataclass
class Result:
    text: str
    success: bool = False
    data: dict = field(default_factory=dict)


def attack_mode(attacker: Creature, target: Creature, attack: Attack, allies_near_target: int = 0,
                adv: bool = False, dis: bool = False) -> tuple:
    """Work out advantage and disadvantage from conditions. Returns (adv, dis, reasons)."""
    why = []
    if attacker.has("helped"):
        adv = True; why.append("helped"); attacker.remove("helped")
    if attacker.has("hidden") or attacker.has("invisible"):
        adv = True; why.append("unseen")
    if target.has("blinded") or target.has("restrained") or target.has("paralyzed") \
            or target.has("stunned") or target.has("unconscious") or target.has("petrified"):
        adv = True; why.append("target helpless" if not target.has("restrained") else "target restrained")
    if target.has("guiding bolt"):
        adv = True; why.append("guiding bolt"); target.remove("guiding bolt")
    if target.has("prone"):
        if attack.melee:
            adv = True; why.append("target prone")
        else:
            dis = True; why.append("target prone (ranged)")
    if "pack tactics" in attacker.traits and allies_near_target > 0:
        adv = True; why.append("pack tactics")
    if attacker.has("poisoned") or attacker.has("blinded") or attacker.has("prone") \
            or attacker.has("restrained") or attacker.has("frightened"):
        dis = True; why.append("attacker hampered")
    if target.has("dodging") and not target.has("incapacitated"):
        dis = True; why.append("target dodging")
    if target.has("invisible") or target.has("hidden"):
        dis = True; why.append("target unseen")
    return adv, dis, why


def resolve_attack(attacker: Creature, target: Creature, attack: Attack, *, allies_near_target=0,
                   adv=False, dis=False, forced=None, sneak_ok=None, within_5ft=True, cover=0) -> Result:
    """One attack roll and its damage, applied to the target."""
    adv, dis, why = attack_mode(attacker, target, attack, allies_near_target, adv, dis)
    vex = target.conditions.get("vexed by")
    if vex and vex.get("source") == attacker.name:
        adv = True; why.append("vex"); target.remove("vexed by")
    if attacker.has("sapped"):
        dis = True; why.append("sapped"); attacker.remove("sapped")
    bonus = attack.to_hit - 2 * attacker.exhaustion
    if attacker.has("blessed"):
        bonus += roll("1d4").total
    r = d20(bonus, adv, dis, lucky="lucky" in attacker.traits, forced=forced)
    crit_on = 19 if "improved critical" in attacker.traits and not attack.spell else 20
    crit = r.natural >= crit_on
    ac = target.current_ac() + cover
    if within_5ft and attack.melee and (target.has("paralyzed") or target.has("unconscious")):
        if r.natural != 1 and r.total >= ac:
            crit = True
    hit = (r.natural != 1) and (crit or r.total >= ac)
    attacker.remove("hidden")
    mode = f" ({r.mode})" if r.mode else ""
    if not hit:
        text = (f"{attacker.name} attacks {target.name} with {attack.name}: "
                f"{r.natural}{signed(r.bonus)} = {r.total} vs AC {ac}{' (cover)' if cover else ''}{mode}. Miss!")
        if attack.mastery == "graze":
            g = max(0, attacker.mod(attack.ability))
            if g:
                res = target.take_damage(g, attack.dtype)
                text += f" Graze: {res['dealt']} {attack.dtype} damage anyway." + _down_text(target, [res])
        return Result(text, False, {"roll": r.natural, "total": r.total, "hit": False, "why": why})
    gwf = 3 if "great weapon fighting" in attacker.traits and attack.melee and attack.two_handed else 0
    dmg = roll(attack.damage, crit=crit, min_die=gwf).total
    savage = ""
    if "savage attacker" in attacker.traits and not attack.spell and isinstance(attacker, Character) \
            and attacker.resources.get("savage", 1):
        again = roll(attack.damage, crit=crit, min_die=gwf).total
        attacker.resources["savage"] = 0
        if again > dmg:
            dmg, savage = again, " (savage attacker)"
    parts = [f"{dmg} {attack.dtype}{savage}"]
    total = {attack.dtype: dmg}
    extras = [attack.extra] if attack.extra else []
    if attack.adv_extra and r.mode == "advantage":
        extras.append(attack.adv_extra)
    for ex in extras:
        n, _, t = ex.partition(" ")
        e = roll(n, crit=crit).total
        total[t or attack.dtype] = total.get(t or attack.dtype, 0) + e
        parts.append(f"{e} {t}")
    # sneak attack
    if isinstance(attacker, Character) and attacker.cls == "Rogue" and attacker.resources.get("sneak attack", 0) \
            and (attack.finesse or attack.range) and not attack.spell:
        ok = sneak_ok if sneak_ok is not None else ((adv and not dis) or allies_near_target > 0)
        if ok and not (dis and not adv):
            dice = (attacker.level + 1) // 2
            s = roll(f"{dice}d6", crit=crit).total
            total[attack.dtype] += s
            attacker.resources["sneak attack"] = 0
            parts.append(f"{s} sneak attack")
    results = []
    for t, amount in total.items():
        results.append(target.take_damage(amount, t, crit=crit, source=attacker.name))
    dealt = sum(x["dealt"] for x in results)
    notes = [x["note"] for x in results if x.get("note")]
    text = (f"{attacker.name} {'CRITS' if crit else 'hits'} {target.name} with {attack.name}: "
            f"{r.natural}{signed(r.bonus)} = {r.total}{mode}. {dealt} damage ({', '.join(parts)})")
    if notes:
        text += f" [{', '.join(notes)}]"
    text += "."
    # rider effects (poison, knock prone, grab...)
    if attack.on_hit and not target.down:
        text += " " + apply_rider(attack.on_hit, attacker, target).text
    if not target.down and dealt > 0:
        text += _mastery(attack, attacker, target)
    text += _down_text(target, results)
    return Result(text, True, {"roll": r.natural, "total": r.total, "hit": True, "crit": crit,
                               "damage": dealt, "why": why})


def _mastery(attack: Attack, attacker: Creature, target: Creature) -> str:
    """2024 weapon mastery effects that the engine applies on a hit."""
    m = attack.mastery
    dc = 8 + attacker.mod(attack.ability) + attacker.prof
    if m == "topple":
        s = target.save("con")
        if s.total < dc:
            target.add("prone")
            return f" Topple: {target.name} falls prone (Con save {s.total} vs DC {dc})."
        return f" Topple: {target.name} keeps its feet."
    if m == "vex":
        target.add("vexed by", rounds=2, source=attacker.name)
        return f" Vex: {attacker.name} has advantage on the next attack against {target.name}."
    if m == "sap":
        target.add("sapped", rounds=2, source=attacker.name)
        return f" Sap: {target.name} has disadvantage on its next attack."
    if m == "slow":
        target.add("slowed", rounds=2, source=attacker.name)
        return f" Slow: {target.name}'s speed drops by 10 ft."
    if m == "push":
        return f" Push: {target.name} can be shoved 10 ft away."
    return ""


def apply_rider(eff: dict, source: Creature, target: Creature) -> Result:
    """{'save': 'con', 'dc': 11, 'condition': 'poisoned', 'rounds': 10, 'damage': '2d8 poison', 'half': True}"""
    ok = False
    if eff.get("save"):
        s = target.save(eff["save"])
        ok = s.total >= eff["dc"]
        txt = f"{target.name} {ABILITY_NAMES[eff['save']]} save {s.total} vs DC {eff['dc']}: {'saved' if ok else 'failed'}."
    else:
        txt = ""
    if eff.get("damage"):
        n, _, t = eff["damage"].partition(" ")
        d = roll(n).total
        if ok:
            d = d // 2 if eff.get("half") else 0
        if d:
            target.take_damage(d, t)
            txt += f" {d} {t} damage."
    if eff.get("condition") and not ok:
        if target.add(eff["condition"], eff.get("rounds"),
                      (eff["save"], eff["dc"]) if eff.get("repeat") else None, source.name):
            txt += f" {target.name} is {eff['condition']}!"
    return Result(txt.strip(), not ok)


def _down_text(target, results) -> str:
    if any(r.get("died") for r in results):
        return f" {target.name} {'dies' if target.is_pc else 'is defeated'}!"
    if any(r.get("dropped") for r in results):
        return f" {target.name} drops to 0 HP and falls unconscious!"
    if any(r.get("death_save") for r in results):
        return f" {target.name} is hit while down ({[r['death_save'] for r in results if r.get('death_save')][0]})."
    lost = [r.get("lost_concentration") for r in results if r.get("lost_concentration")]
    if lost:
        return f" {target.name} loses concentration on {lost[0]}."
    return ""


def ability_check(c: Creature, skill: str, dc: int, adv=False, dis=False, forced=None) -> Result:
    r = c.check(skill, adv, dis, forced)
    ok = r.total >= dc
    mode = f" ({r.mode})" if r.mode else ""
    return Result(f"{c.name} {skill.title()} check: {r.natural}{signed(r.bonus)} = {r.total}{mode} "
                  f"vs DC {dc}: {'success' if ok else 'failure'}.", ok,
                  {"roll": r.natural, "total": r.total})


def saving_throw(c: Creature, ability: str, dc: int, adv=False, dis=False, forced=None) -> Result:
    r = c.save(ability, adv, dis, forced)
    ok = r.total >= dc
    shown = "auto-fail" if r.total == -99 else f"{r.natural}{signed(r.bonus)} = {r.total}"
    return Result(f"{c.name} {ABILITY_NAMES[ability]} save: {shown} vs DC {dc}: "
                  f"{'saved' if ok else 'failed'}.", ok, {"roll": r.natural, "total": r.total})


def end_of_turn(c: Creature) -> list:
    """Tick durations and let repeat saves happen. Returns lines of text."""
    out = []
    if c.has("drowsy"):                      # 2024 Sleep: second save or fall asleep
        dc = c.conditions["drowsy"].get("dc", 12)
        src = c.conditions["drowsy"].get("source", "")
        c.remove("drowsy")
        r = c.save("wis")
        if r.total >= dc:
            out.append(f"{c.name} fights off the sleep (Wis save {r.total}).")
        else:
            c.add("asleep", source=src)
            c.add("unconscious", source=src)
            out.append(f"{c.name} falls asleep (Wis save {r.total})!")
    for name, info in list(c.conditions.items()):
        if info.get("save"):
            ab, dc = info["save"]
            r = c.save(ab)
            if r.total >= dc:
                c.remove(name)
                out.append(f"{c.name} shakes off {name} ({ABILITY_NAMES[ab]} save {r.total}).")
                continue
        if info.get("rounds") is not None:
            info["rounds"] -= 1
            if info["rounds"] <= 0:
                c.remove(name)
                if name in CONDITIONS or name == "slowed":
                    out.append(f"{c.name} is no longer {name}.")
                elif name in ("blessed", "guidance", "shield of faith"):
                    out.append(f"{name.title()} on {c.name} wears off.")
    return out


def start_of_turn(c: Creature) -> list:
    out = []
    for e in ("dodging", "shield"):
        if c.has(e):
            c.remove(e)
    # weapon-mastery marks this creature put on others expire on its turn (handled by rounds)
    if isinstance(c, Character):
        if c.cls == "Rogue":
            c.resources["sneak attack"] = 1
        c.resources["savage"] = 1
    return out
