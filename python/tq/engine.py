"""
Table Quest rules: heroes, monsters, dice. Kept small on purpose so a
7-year-old can follow it: four stats, one d20 roll per action, nobody dies
(0 HP = knocked out until the fight ends).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

STATS = ("strong", "sneaky", "clever", "kind")

# class -> starting HP, stat bonuses, what it's good at (shown when picking)
CLASSES = {
    "Knight": dict(hp=12, strong=3, sneaky=0, clever=0, kind=1,
                   blurb="Tough. Defending blocks ALL damage."),
    "Rogue":  dict(hp=10, strong=1, sneaky=3, clever=1, kind=0,
                   blurb="Sneaky. Hits harder on a big roll."),
    "Wizard": dict(hp=8,  strong=0, sneaky=0, clever=3, kind=1,
                   blurb="Clever. Casts Zap instead of attacking."),
    "Healer": dict(hp=10, strong=0, sneaky=1, clever=1, kind=3,
                   blurb="Kind. Can heal a friend."),
}

HERO_NAMES = {
    "Knight": ["Sir Crumb", "Dame Pebble", "Sir Waffle", "Lady Brick", "Sir Bonk", "Dame Thistle"],
    "Rogue":  ["Shadow", "Quick Paws", "Whisper", "Pickle", "Slink", "Moth"],
    "Wizard": ["Fizzwick", "Zappa", "Moonbean", "Sparkle", "Old Owl", "Glimmer"],
    "Healer": ["Clover", "Sunny", "Bandage", "Marigold", "Sprout", "Honeydew"],
}


def d(sides: int, n: int = 1) -> int:
    return sum(random.randint(1, sides) for _ in range(n))


@dataclass
class Item:
    key: str
    name: str
    effect: str = "heal"     # heal | attack | check
    amount: int = 3


@dataclass(eq=False)
class Hero:
    mac: str                 # controller
    name: str = "?"
    cls: str = "Knight"
    hp: int = 10
    max_hp: int = 10
    stats: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    ko: bool = False
    defending: bool = False
    # for the end-of-game summary
    damage_done: int = 0
    best_roll: int = 0
    heals_given: int = 0

    @classmethod
    def make(cls, mac: str, klass: str, name: str) -> "Hero":
        c = CLASSES[klass]
        return cls(mac=mac, name=name, cls=klass, hp=c["hp"], max_hp=c["hp"],
                   stats={s: c[s] for s in STATS})

    def bonus(self, stat: str) -> int:
        b = self.stats.get(stat, 0)
        b += sum(i.amount for i in self.items if i.effect == "check")
        return b

    def attack_bonus(self) -> int:
        return sum(i.amount for i in self.items if i.effect == "attack")

    def hurt(self, n: int) -> int:
        if self.ko:
            return 0
        if self.defending:
            n = 0 if self.cls == "Knight" else (n + 1) // 2
        n = min(n, self.hp)
        self.hp -= n
        if self.hp <= 0:
            self.hp = 0
            self.ko = True
        return n

    def heal(self, n: int) -> int:
        before = self.hp
        self.hp = min(self.max_hp, self.hp + n)
        if self.hp > 0:
            self.ko = False
        return self.hp - before

    def note(self, roll: int):
        self.best_roll = max(self.best_roll, roll)


@dataclass
class Monster:
    key: str
    name: str
    hp: int
    max_hp: int
    dc: int = 11             # what heroes must roll (d20 + bonus) to hit it
    hits: int = 3            # damage per hit
    to_hit: int = 9          # monster hits when its d20 >= this
    taunt: str = ""
    weak_to: str = ""        # a stat; heroes using it hit for +2

    @classmethod
    def from_spec(cls, key: str, spec: dict) -> "Monster":
        hp = int(spec.get("hp", 10))
        return cls(key=key, name=spec.get("name", key.title()), hp=hp, max_hp=hp,
                   dc=int(spec.get("dc", 11)), hits=int(spec.get("hits", 3)),
                   to_hit=int(spec.get("to_hit", 9)), taunt=spec.get("taunt", ""),
                   weak_to=spec.get("weak_to", ""))


def check(roll: int, bonus: int, dc: int) -> bool:
    """d20 + bonus vs DC. A natural 20 always works, a natural 1 always fails."""
    if roll == 20:
        return True
    if roll == 1:
        return False
    return roll + bonus >= dc
