"""
SRD 5.2.1 data (2024 rules): look things up, build monsters and characters.

Data files in tq/srd/ are made by tools/build_srd.py from the System Reference
Document 5.2.1 by Wizards of the Coast LLC, licensed CC-BY-4.0.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from .rules5e import ABILITIES, Attack, Character, Monster, mod, prof_bonus

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "srd")
DAMAGE_TYPES = ("acid", "bludgeoning", "cold", "fire", "force", "lightning", "necrotic", "piercing",
                "poison", "psychic", "radiant", "slashing", "thunder")


@lru_cache(maxsize=None)
def table(name: str) -> dict:
    with open(os.path.join(HERE, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def find(kind: str, name: str):
    """Case-insensitive lookup with a forgiving fallback ('goblin' finds 'goblin warrior')."""
    t = table(kind)
    n = name.lower().strip()
    if n in t:
        return t[n]
    hits = [k for k in t if k.startswith(n)] or [k for k in t if n in k]
    return t[hits[0]] if hits else None


def spell(name: str) -> dict | None:
    return find("spells", name)


def _types(text) -> set:
    if not text:
        return set()
    return {t for t in DAMAGE_TYPES if t in str(text).lower()}


def _cr(cr) -> float:
    cr = str(cr)
    if "/" in cr:
        a, b = cr.split("/")
        return int(a) / int(b)
    return float(cr)


# ---------------------------------------------------------------- monsters
def monster(name: str, label: str = "") -> Monster:
    d = find("monsters", name)
    if d is None:
        raise KeyError(f"No SRD monster called {name!r}")
    attacks, multi = [], []
    for a in d["actions"]:
        if "attack" in a:
            at = a["attack"]
            ranged_only = not at["reach"]
            attacks.append(Attack(
                name=a["name"], to_hit=at["to_hit"], damage=at["damage"], dtype=at["dtype"],
                reach=at["reach"], range=tuple(at["range"]) if at.get("range") else None,
                ability="dex" if ranged_only else "str", extra=at.get("extra", ""),
                adv_extra=at.get("adv_extra", ""), rider=at.get("rider", ""),
                on_hit=_rider(at.get("rider", ""), d)))
        if "multiattack" in a:
            multi = [a["multiattack"], a["text"]]
    m = Monster(
        name=label or d["name"], key=d["name"].lower(), ac=d["ac"], hp=d["hp"], max_hp=d["hp"],
        scores=dict(d["scores"]), prof=d.get("pb", 2), cr=_cr(d["cr"]), xp=d.get("xp", 0),
        kind=d["type"], attacks=attacks, multiattack=multi,
        resist=_types(d.get("resist")), vulnerable=_types(d.get("vulnerable")),
        immune=_types(d.get("immune")),
        condition_immune={c for c in ("blinded", "charmed", "deafened", "frightened", "grappled",
                                      "paralyzed", "petrified", "poisoned", "prone", "restrained",
                                      "stunned", "unconscious", "exhaustion")
                          if c in str(d.get("condition_immune") or d.get("immune") or "").lower()},
        traits={t["name"].lower() for t in d["traits"]},
        description=_summary(d),
    )
    # saves: the data gives totals; store as proficiency where they differ from the modifier
    for ab, total in d.get("saves", {}).items():
        if total != mod(m.scores[ab]):
            m.save_profs.add(ab)
    for sk, total in d.get("skills", {}).items():
        from .rules5e import SKILLS
        if sk in SKILLS:
            if total - mod(m.scores[SKILLS[sk]]) >= 2 * m.prof:
                m.expertise.add(sk)
            else:
                m.skill_profs.add(sk)
    if not m.attacks:          # never leave a monster with nothing to do
        b = mod(m.scores["str"])
        m.attacks.append(Attack(name="Strike", to_hit=b + m.prof, damage=f"1{b:+d}" if b else "1",
                                dtype="bludgeoning", reach=5))
    m.data = d   # full stat block, for the DM
    return m


def _rider(text: str, d: dict):
    """Turn common riders into engine effects; anything else stays text for the DM."""
    if not text:
        return None
    t = text.lower()
    eff = {}
    s = re.search(r"(strength|dexterity|constitution|intelligence|wisdom|charisma) saving throw[^.]*?dc (\d+)", t) \
        or re.search(r"dc (\d+) (strength|dexterity|constitution|intelligence|wisdom|charisma) saving throw", t)
    if s:
        g = s.groups()
        ab, dc = (g[0], g[1]) if not g[0].isdigit() else (g[1], g[0])
        eff["save"], eff["dc"] = ab[:3], int(dc)
    for cond in ("prone", "poisoned", "grappled", "restrained", "paralyzed", "frightened", "blinded", "stunned"):
        if f"{cond} condition" in t or f"has the {cond}" in t:
            eff["condition"] = cond
            break
    if "condition" in eff and "escape dc" in t:
        eff.pop("save", None)  # a grab: no save to avoid it, the DM handles escaping
    if "end of each of its turns" in t or "repeat the save" in t:
        eff["repeat"] = True
    dm = re.search(r"\d+ \(([0-9d +−-]+)\) (\w+) damage", text)
    if dm and "save" in eff:
        eff["damage"] = f"{dm.group(1).replace(' ', '').replace('−', '-')} {dm.group(2).lower()}"
        eff["half"] = "half" in t
    if "medium or smaller" in t and eff.get("condition") == "prone" and "save" not in eff:
        eff["size_limit"] = "medium"
    return eff or None


def _summary(d: dict) -> str:
    acts = "; ".join(f"{a['name']}: {a['text']}" for a in d["actions"])
    traits = "; ".join(f"{t['name']}: {t['text']}" for t in d["traits"])
    bonus = "; ".join(f"{a['name']}: {a['text']}" for a in d.get("bonus_actions", []))
    react = "; ".join(f"{a['name']}: {a['text']}" for a in d.get("reactions", []))
    out = f"{d['name']} ({d['size']} {d['type']}, CR {d['cr']}). AC {d['ac']}, HP {d['hp']}, speed {d['speed']}."
    for label, txt in (("Traits", traits), ("Actions", acts), ("Bonus actions", bonus), ("Reactions", react)):
        if txt:
            out += f" {label}: {txt}"
    return out


# ---------------------------------------------------------------- characters
CLASS = {
    "Fighter": dict(die=10, saves={"str", "con"}, armor="heavy",
                    second_wind={1: 2, 2: 2, 3: 2}, masteries=3),
    "Rogue":   dict(die=8, saves={"dex", "int"}, armor="light", masteries=2),
    "Wizard":  dict(die=6, saves={"int", "wis"}, armor="none", ability="int",
                    slots={1: {1: 2}, 2: {1: 3}, 3: {1: 4, 2: 2}}, prepared={1: 4, 2: 5, 3: 6}),
    "Cleric":  dict(die=8, saves={"wis", "cha"}, armor="medium", ability="wis",
                    slots={1: {1: 2}, 2: {1: 3}, 3: {1: 4, 2: 2}}, prepared={1: 4, 2: 5, 3: 6}),
}
SUBCLASS = {"Fighter": "Champion", "Rogue": "Thief", "Wizard": "Evoker", "Cleric": "Life Domain"}


def weapon_attack(c: Character, name: str, masteries=(), style: str = "") -> Attack:
    w = find("weapons", name)
    props = w["properties"].lower()
    dice_, dtype = w["damage"].split(" ", 1) if " " in w["damage"] else (w["damage"], "bludgeoning")
    ranged = "ammunition" in props
    finesse = "finesse" in props
    ability = "dex" if ranged or (finesse and c.mod("dex") >= c.mod("str")) else "str"
    to_hit = c.mod(ability) + c.prof + (2 if style == "archery" and ranged else 0)
    rng = re.search(r"range (\d+)/(\d+)", props)
    dmg_bonus = c.mod(ability)
    return Attack(
        name=w["name"], to_hit=to_hit, damage=f"{dice_}{dmg_bonus:+d}" if dmg_bonus else dice_,
        dtype=dtype.lower(), reach=0 if ranged else (10 if "reach" in props else 5),
        range=(int(rng.group(1)), int(rng.group(2))) if rng else None,
        finesse=finesse, ability=ability, light="light" in props, two_handed="two-handed" in props,
        mastery=w["mastery"].lower() if w["name"].lower() in masteries else "")


def armor_class(c: Character, armor: str = "", shield: bool = False, style: str = "") -> int:
    dex = c.mod("dex")
    if not armor:
        ac = 10 + dex
    else:
        a = find("armor", armor)
        base = int(re.match(r"(\d+)", a["ac"]).group(1))
        if "Dex" not in a["ac"]:
            ac = base
        elif "max 2" in a["ac"]:
            ac = base + min(dex, 2)
        else:
            ac = base + dex
    if shield:
        ac += 2
    if style == "defense" and armor:
        ac += 1
    return ac


def build(spec: dict, level: int = 1) -> Character:
    """Make a character from a short spec (see PREGENS)."""
    cls = spec["class"]
    info = CLASS[cls]
    level = max(1, min(3, level))
    scores = dict(spec["scores"])
    c = Character(name=spec["name"], cls=cls, level=level, species=spec["species"],
                  background=spec.get("background", ""), scores=scores, prof=prof_bonus(level),
                  hit_die=info["die"], hit_dice=level)
    c.save_profs = set(info["saves"])
    c.skill_profs = {s.lower() for s in spec.get("skills", [])}
    c.expertise = {s.lower() for s in spec.get("expertise", [])}
    if cls == "Wizard" and level >= 2 and spec.get("scholar"):
        c.expertise.add(spec["scholar"].lower())
    c.traits = {t.lower() for t in spec.get("traits", [])}
    style = spec.get("style", "")
    if style:
        c.traits.add(style)
    if spec.get("feat"):
        c.traits.add(spec["feat"].lower())
    # species
    sp = spec["species"].lower()
    if sp == "halfling":
        c.traits.update({"lucky", "brave"})
    if sp == "dwarf":
        c.resist.add("poison")
        c.traits.add("dwarven toughness")
    if sp == "orc":
        c.traits.add("relentless endurance")
        c.resources["relentless endurance"] = c.max_resources["relentless endurance"] = 1
    if sp == "elf":
        c.skill_profs.add("perception")
        c.traits.add("fey ancestry")
    if sp == "human":
        c.inspiration = True
    if sp == "tiefling":
        c.resist.add("fire")
    if cls == "Fighter" and level >= 3:
        c.traits.update({"improved critical", "advantage on initiative"})
    # hit points: max at level 1, then the fixed average
    con = c.mod("con")
    hp = info["die"] + con + (level - 1) * (info["die"] // 2 + 1 + con)
    if "dwarven toughness" in c.traits:
        hp += level
    if "tough" in c.traits:
        hp += 2 * level
    c.hp = c.max_hp = hp
    # gear
    masteries = {m.lower() for m in spec.get("masteries", [])}
    c.attacks = [weapon_attack(c, w, masteries, style) for w in spec.get("weapons", [])]
    c.ac = armor_class(c, spec.get("armor", ""), spec.get("shield", False), style)
    c.inventory = list(spec.get("gear", []))
    c.gold = spec.get("gold", 0)
    # class resources
    res = {}
    if cls == "Fighter":
        res["second wind"] = info["second_wind"][level]
        if level >= 2:
            res["action surge"] = 1
    if cls == "Rogue":
        res["sneak attack"] = 1
    if cls == "Wizard":
        res["arcane recovery"] = 1
    if cls == "Cleric" and level >= 2:
        res["channel divinity"] = 2
    c.resources.update(res)
    c.max_resources.update(res)
    # spells
    if "ability" in info:
        c.spell_ability = info["ability"]
        c.max_slots = dict(info["slots"][level])
        c.slots = dict(c.max_slots)
        c.cantrips = list(spec.get("cantrips", []))
        by_level = spec.get("spells_by_level", {})
        prepared = []
        for lv in range(1, level + 1):
            prepared += by_level.get(lv, [])
        if cls == "Cleric" and level >= 3:
            for s in ("Aid", "Bless", "Cure Wounds", "Lesser Restoration"):
                if s not in prepared:
                    prepared.append(s)
        c.spells = prepared
        if spec.get("mage_armor"):
            c.notes = "Casts Mage Armor each morning (AC 13 + Dex)."
            c.ac = max(c.ac, 13 + c.mod("dex"))
    c.subclass = SUBCLASS[cls] if level >= 3 else ""
    c.blurb = spec.get("blurb", "")
    return c


def _scores(**kw):
    s = {a: 10 for a in ABILITIES}
    s.update(kw)
    return s


# Six pre-made heroes. 2024 rules: standard array (15,14,13,12,10,8),
# then the background's +2/+1. Each has a one-line pitch for the pick screen.
PREGENS = [
    dict(name="Bren Stonehelm", class_="Fighter", species="Dwarf", background="Soldier",
         blurb="Dwarf fighter. Shield wall, hard to kill.",
         scores=_scores(str=17, dex=13, con=15, int=8, wis=12, cha=10),
         skills=["Athletics", "Intimidation", "Perception", "Survival"], style="defense",
         feat="Savage Attacker", armor="Chain Mail", shield=True,
         weapons=["Longsword", "Javelin"], masteries=["Longsword", "Javelin", "Greatsword"],
         gear=["Javelins (8)", "Dungeoneer's Pack"], gold=4),
    dict(name="Kaela Swift", class_="Fighter", species="Human", background="Soldier",
         blurb="Human archer. Deadly at range.",
         scores=_scores(str=12, dex=17, con=15, int=10, wis=13, cha=8),
         skills=["Athletics", "Intimidation", "Perception", "Insight", "Survival"], style="archery",
         feat="Savage Attacker", armor="Studded Leather Armor",
         weapons=["Longbow", "Shortsword", "Scimitar"], masteries=["Longbow", "Shortsword", "Scimitar"],
         gear=["Arrows (20)", "Quiver", "Dungeoneer's Pack"], gold=11),
    dict(name="Pip Underbough", class_="Rogue", species="Halfling", background="Criminal",
         blurb="Halfling rogue. Sneaky, lucky, picks locks.",
         scores=_scores(str=8, dex=17, con=14, int=12, wis=14, cha=10),
         skills=["Sleight of Hand", "Stealth", "Acrobatics", "Perception", "Investigation", "Deception"],
         expertise=["Stealth", "Perception"], feat="Alert", armor="Leather Armor",
         weapons=["Shortsword", "Shortbow", "Dagger"], masteries=["Shortsword", "Shortbow"],
         gear=["Thieves' Tools", "Daggers (2)", "Arrows (20)", "Burglar's Pack"], gold=8),
    dict(name="Lyra Moonwhisper", class_="Wizard", species="Elf", background="Sage",
         blurb="Elf wizard. Fire, frost and force.",
         scores=_scores(str=8, dex=14, con=13, int=17, wis=13, cha=10),
         skills=["Arcana", "History", "Investigation", "Insight"], scholar="Arcana",
         feat="Magic Initiate", mage_armor=True, weapons=["Dagger", "Quarterstaff"],
         cantrips=["Fire Bolt", "Ray of Frost", "Shocking Grasp", "Mage Hand", "Prestidigitation"],
         spells_by_level={1: ["Magic Missile", "Shield", "Burning Hands", "Mage Armor"],
                          2: ["Sleep"], 3: ["Scorching Ray"]},
         gear=["Spellbook", "Arcane Focus", "Scholar's Pack"], gold=5),
    dict(name="Thora Brightwater", class_="Cleric", species="Human", background="Acolyte",
         blurb="Human cleric of life. Heals and smites.",
         scores=_scores(str=14, dex=10, con=13, int=8, wis=17, cha=13),
         skills=["Insight", "Religion", "Medicine", "Persuasion"], feat="Magic Initiate",
         traits=["Protector"], armor="Chain Mail", shield=True, weapons=["Mace"],
         cantrips=["Sacred Flame", "Guidance", "Spare the Dying", "Thaumaturgy", "Light"],
         spells_by_level={1: ["Cure Wounds", "Healing Word", "Guiding Bolt", "Bless"],
                          2: ["Shield of Faith"], 3: ["Spiritual Weapon"]},
         gear=["Holy Symbol", "Priest's Pack"], gold=7),
    dict(name="Mog Ironjaw", class_="Fighter", species="Orc", background="Soldier",
         blurb="Orc fighter. Big sword, gets back up.",
         scores=_scores(str=17, dex=13, con=15, int=8, wis=12, cha=10),
         skills=["Athletics", "Intimidation", "Perception", "Survival"], style="great weapon fighting",
         feat="Savage Attacker", armor="Chain Mail", weapons=["Greatsword", "Javelin"],
         masteries=["Greatsword", "Javelin", "Longsword"], gear=["Javelins (8)", "Dungeoneer's Pack"], gold=4),
]
for p in PREGENS:
    p["class"] = p.pop("class_")


def pregen(name_or_index, level: int = 1) -> Character:
    if isinstance(name_or_index, int):
        return build(PREGENS[name_or_index], level)
    for p in PREGENS:
        if p["name"].lower().startswith(str(name_or_index).lower()):
            return build(p, level)
    raise KeyError(name_or_index)
