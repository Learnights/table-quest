#!/usr/bin/env python3
"""
Build Table Quest's rules data from the SRD 5.2.1 JSON (CC-BY-4.0).

    python3 tools/build_srd.py /path/to/5.5e_SRD_5.2.1/.build/03_json

Source: https://github.com/JHerrin00/5.5e_SRD_5.2.1 (a Markdown/JSON conversion of
the SRD 5.2.1 by Wizards of the Coast LLC). Writes python/tq/srd/*.json.

Attacks, saving-throw effects, spell damage and healing are parsed into numbers the
engine can roll. The original wording is kept beside them so the Claude DM can
handle anything the parser doesn't (riders, special traits, odd spells).
"""
from __future__ import annotations

import json
import os
import re
import sys

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python", "tq", "srd")

ATTACK = re.compile(
    r"_(Melee|Ranged|Melee or Ranged) Attack Roll:_ \+(\d+)(?:, reach (\d+) ft\.)?"
    r"(?:,? or)?(?:,? range (\d+)/(\d+) ft\.)?.*?_Hit(?::_|_:) (\d+)(?: \(([0-9d +−-]+)\))? (\w+) damage"
    r"(?:,? plus (\d+)(?: \(([0-9d +−-]+)\))? (\w+) damage)?", re.S)
SAVE = re.compile(r"_(Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma) Saving Throw:_ DC (\d+)")
DMG = re.compile(r"\d+ \(([0-9d +−-]+)\) (\w+) damage")
ABIL = {"Strength": "str", "Dexterity": "dex", "Constitution": "con", "Intelligence": "int",
        "Wisdom": "wis", "Charisma": "cha"}
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def dice(s: str) -> str:
    return s.replace("−", "-").replace(" ", "")


def parse_action(a: dict) -> dict:
    out = {"name": a["name"], "text": a["desc"]}
    m = ATTACK.search(a["desc"])
    if m:
        kind, hit, reach, rn, rl, flat, dmg, dtype, xflat, xdmg, xtype = m.groups()
        dmg = dmg or flat               # tiny creatures: "1 Piercing damage", no dice
        if xtype:
            xdmg = xdmg or xflat
        out["attack"] = {
            "to_hit": int(hit), "damage": dice(dmg), "dtype": dtype.lower(),
            "reach": int(reach) if reach else (0 if kind == "Ranged" else 5),
            "range": [int(rn), int(rl)] if rn else None,
        }
        rest = a["desc"][m.end():].strip(" .")
        if xdmg and rest.startswith("if the attack roll had Advantage"):
            out["attack"]["adv_extra"] = f"{dice(xdmg)} {xtype.lower()}"
            rest = rest[len("if the attack roll had Advantage"):].strip(" .")
        elif xdmg:
            out["attack"]["extra"] = f"{dice(xdmg)} {xtype.lower()}"
        if rest:
            out["attack"]["rider"] = rest
    s = SAVE.search(a["desc"])
    if s and "attack" not in out:
        d = DMG.search(a["desc"][s.end():])
        out["save"] = {"ability": ABIL[s.group(1)], "dc": int(s.group(2)),
                       "damage": f"{dice(d.group(1))} {d.group(2).lower()}" if d else "",
                       "half": "Half damage" in a["desc"] or "half as much" in a["desc"]}
    if a["name"].startswith("Multiattack"):
        n = re.search(r"makes (two|three|four|five|six)", a["desc"])
        out["multiattack"] = WORDS[n.group(1)] if n else 2
    return out


def monster(m: dict) -> dict:
    ab = {k.lower(): v for k, v in m["abilities"].items()}
    return {
        "name": m["name"], "group": m.get("group"), "size": (m.get("size") or ["Medium"])[0],
        "type": m["type"], "subtype": m.get("subtype"), "alignment": m.get("alignment"),
        "ac": m["ac"], "hp": m["hp"], "hit_dice": m.get("hit_dice"), "speed": m.get("speed_text"),
        "initiative": m.get("initiative", 0),
        "scores": {k: v["score"] for k, v in ab.items()},
        "saves": {k: v["save"] for k, v in ab.items() if v["save"] != v["mod"]},
        "skills": {k.lower(): v for k, v in (m.get("skill_bonuses") or {}).items()},
        "vulnerable": m.get("vulnerabilities"), "resist": m.get("resistances"),
        "immune": m.get("damage_immunities") or m.get("immunities"),
        "condition_immune": m.get("condition_immunities"),
        "senses": m.get("senses"), "passive": m.get("passive_perception"),
        "languages": m.get("languages"), "cr": m["cr"], "xp": m.get("xp") or 0, "pb": m.get("pb") or 2,
        "traits": [{"name": t["name"], "text": t["desc"]} for t in m.get("traits") or []],
        "actions": [parse_action(a) for a in m.get("actions") or []],
        "bonus_actions": [parse_action(a) for a in m.get("bonus_actions") or []],
        "reactions": [{"name": a["name"], "text": a["desc"]} for a in m.get("reactions") or []],
        "legendary": [{"name": a["name"], "text": a["desc"]} for a in m.get("legendary_actions") or []],
    }


def spell(s: dict) -> dict:
    d = s["description"]
    out = {k: s.get(k) for k in ("name", "level", "school", "classes", "casting_time", "ritual", "range",
                                 "components", "duration", "concentration", "higher_level",
                                 "cantrip_upgrade")}
    out["text"] = d
    mech = {}
    heal = re.search(r"regains? (?:a number of )?Hit Points equal to (\d+d\d+)", d)
    if heal:
        mech["heal"] = heal.group(1)
    if re.search(r"(melee|ranged) spell attack", d, re.I):
        mech["attack"] = "melee" if re.search(r"melee spell attack", d, re.I) else "ranged"
    sv = re.search(r"(Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma) saving throw", d)
    if sv:
        mech["save"] = ABIL[sv.group(1)]
        mech["half"] = bool(re.search(r"half as much damage|half damage", d, re.I))
    dm = re.search(r"(\d+d\d+) (Acid|Bludgeoning|Cold|Fire|Force|Lightning|Necrotic|Piercing|Poison|"
                   r"Psychic|Radiant|Slashing|Thunder) damage", d)
    if dm:
        mech["damage"] = f"{dm.group(1)} {dm.group(2).lower()}"
    up = re.search(r"increases by (\d+d\d+) for each spell slot level above", s.get("higher_level") or "")
    if up:
        mech["per_slot"] = up.group(1)
    if mech:
        out["mech"] = mech
    return out


def main(src):
    os.makedirs(OUT, exist_ok=True)
    load = lambda f: json.load(open(os.path.join(src, f + ".json"), encoding="utf-8"))
    mons = [monster(m) for m in load("monsters") + load("animals")]
    spells = [spell(s) for s in load("spells")]
    eq = load("equipment")
    data = {
        "monsters": {m["name"].lower(): m for m in mons},
        "spells": {s["name"].lower(): s for s in spells},
        "weapons": {w["name"].lower(): w for w in eq["weapons"]},
        "armor": {a["name"].lower(): a for a in eq["armor"]},
        "classes": {c["name"].lower(): c for c in load("classes")},
        "species": {c["name"].lower(): c for c in load("species")},
        "backgrounds": {c["name"].lower(): c for c in load("backgrounds")},
        "feats": {c["name"].lower(): c for c in load("feats")},
    }
    for k, v in data.items():
        with open(os.path.join(OUT, k + ".json"), "w", encoding="utf-8") as f:
            json.dump(v, f, ensure_ascii=False, separators=(",", ":"))
    parsed = sum(1 for m in mons for a in m["actions"] if "attack" in a or "save" in a)
    total = sum(1 for m in mons for a in m["actions"] if not a["name"].startswith("Multiattack"))
    mech = sum(1 for s in spells if "mech" in s)
    print(f"{len(mons)} monsters ({parsed}/{total} actions parsed), {len(spells)} spells "
          f"({mech} with mechanics), {len(data['weapons'])} weapons -> {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/srdsrc/b/.build/03_json")
