"""
Casting spells (2024 rules). Common spells are implemented exactly; any other SRD
spell falls back to its parsed numbers (attack, save, damage, healing), and if it has
none the slot is spent and the DM narrates the effect from the spell's text.
"""
from __future__ import annotations

from .rules5e import (Attack, Character, Creature, Result, _down_text, average, roll,
                      saving_throw, resolve_attack, signed)
from . import srd


def cantrip_dice(c: Character) -> int:
    lv = c.level
    return 1 + (lv >= 5) + (lv >= 11) + (lv >= 17)


def _scale(expr: str, n: int) -> str:
    num, _, sides = expr.partition("d")
    return f"{int(num or 1) * n}d{sides}"


def _concentrate(c: Character, name: str) -> str:
    note = f" ({c.name} stops concentrating on {c.concentration}.)" if c.concentration else ""
    if c.concentration in ("Bless", "Shield of Faith", "Hold Person", "Sleep"):
        _end_effect(c, c.concentration)
    c.concentration = name
    return note


def _end_effect(c: Character, spell: str):
    cond = {"Bless": "blessed", "Shield of Faith": "shield of faith", "Hold Person": "paralyzed",
            "Sleep": "unconscious"}.get(spell)
    for t in getattr(c, "_affected", {}).get(spell, []):
        if cond and t.conditions.get(cond, {}).get("source") == c.name:
            t.remove(cond)
            if cond == "unconscious":
                t.remove("asleep")


def _track(c, spell, targets):
    if not hasattr(c, "_affected"):
        c._affected = {}
    c._affected[spell] = list(targets)


def can_cast(c: Character, name: str) -> tuple:
    s = srd.spell(name)
    if s is None:
        return False, f"No SRD spell called {name}"
    known = [x.lower() for x in c.cantrips + c.spells]
    if s["name"].lower() not in known:
        return False, f"{c.name} doesn't have {s['name']} prepared"
    if s["level"] and not any(v > 0 and lv >= s["level"] for lv, v in c.slots.items()):
        return False, f"{c.name} has no level {s['level']}+ spell slots left"
    return True, ""


def cast(c: Character, name: str, targets: list, slot: int | None = None, forced: list | None = None,
         allies_near: dict | None = None, cover: dict | None = None) -> Result:
    """Cast a spell. targets: creatures (may be empty for self spells). forced: natural d20s the
    players rolled on their handhelds, used in order for attack rolls."""
    s = srd.spell(name)
    if s is None:
        return Result(f"There is no spell called {name}.")
    ok, why = can_cast(c, name)
    if not ok:
        return Result(why + ".")
    lv = s["level"]
    used = 0
    if lv:
        used = c.spend_slot(max(lv, slot or lv))
    up = max(0, used - lv) if lv else 0
    forced = list(forced or [])
    allies_near = allies_near or {}
    cover = cover or {}
    key = s["name"]
    text = f"{c.name} casts {key}" + (f" (level {used} slot)" if lv and used != lv else "") + ". "
    dc, atk = c.spell_dc, c.spell_attack
    out = []
    conc_note = _concentrate(c, key) if s["concentration"] else ""

    def spell_attack(target, dmg, dtype, ranged=True):
        a = Attack(name=key, to_hit=atk, damage=dmg, dtype=dtype, reach=0 if ranged else 5,
                   range=(120, 120) if ranged else None, spell=True, ability=c.spell_ability)
        r = resolve_attack(c, target, a, forced=forced.pop(0) if forced else None,
                           allies_near_target=allies_near.get(id(target), 0), cover=cover.get(id(target), 0))
        if not r.success and lv == 0 and c.subclass == "Evoker":   # Potent Cantrip
            half = roll(dmg).total // 2
            if half:
                res = target.take_damage(half, dtype)
                r.text += f" Potent Cantrip: {res['dealt']} {dtype} damage anyway." + _down_text(target, [res])
        return r

    def save_damage(target, ability, dmg, dtype, half=True):
        sv = saving_throw(target, ability, dc)
        total = roll(dmg).total
        if sv.success:
            total = total // 2 if (half or (lv == 0 and c.subclass == "Evoker")) else 0
        res = target.take_damage(total, dtype) if total else {"dealt": 0}
        return Result(f"{sv.text} {res['dealt']} {dtype} damage." + (_down_text(target, [res]) if total else ""),
                      not sv.success)

    def heal(target, dice_expr, bonus_mod=True):
        amount = roll(dice_expr).total + (c.mod(c.spell_ability) if bonus_mod else 0)
        if lv and c.subclass == "Life Domain":
            amount += 2 + used                      # Disciple of Life
        got = target.heal(amount)
        return f"{target.name} regains {got} HP ({target.hp}/{target.max_hp})."

    k = key.lower()
    n = cantrip_dice(c)
    # ---------------------------------------------------------- exact implementations
    if k == "magic missile":
        darts = 3 + up
        hits = {}
        for i in range(darts):
            t = targets[i % len(targets)] if targets else None
            if t is None:
                break
            hits.setdefault(t, 0)
            hits[t] += roll("1d4+1").total
        for t, dmg in hits.items():
            if t.has("shield"):
                out.append(f"{t.name}'s Shield blocks the darts.")
                continue
            res = t.take_damage(dmg, "force")
            out.append(f"{t.name} takes {res['dealt']} force damage." + _down_text(t, [res]))
    elif k == "scorching ray":
        for i in range(3 + up):
            t = targets[i % len(targets)]
            out.append(spell_attack(t, "2d6", "fire").text)
    elif k in ("fire bolt", "ray of frost", "chill touch", "shocking grasp"):
        dmg = {"fire bolt": "1d10 fire", "ray of frost": "1d8 cold", "chill touch": "1d10 necrotic",
               "shocking grasp": "1d8 lightning"}[k]
        d, t_ = dmg.split()
        r = spell_attack(targets[0], _scale(d, n), t_, ranged=k not in ("chill touch", "shocking grasp"))
        if r.success and k == "ray of frost":
            targets[0].add("slowed", rounds=1, source=c.name)
            r.text += f" {targets[0].name}'s speed drops by 10 ft."
        out.append(r.text)
    elif k == "sacred flame":
        out.append(save_damage(targets[0], "dex", _scale("1d8", n), "radiant", half=False).text)
    elif k == "guiding bolt":
        r = spell_attack(targets[0], f"{4 + up}d6", "radiant")
        if r.success and not targets[0].down:
            targets[0].add("guiding bolt", rounds=2, source=c.name)
            r.text += f" The next attack against {targets[0].name} has advantage."
        out.append(r.text)
    elif k == "burning hands":
        for t in targets:
            out.append(save_damage(t, "dex", f"{3 + up}d6", "fire").text)
    elif k == "shatter":
        for t in targets:
            out.append(save_damage(t, "con", f"{3 + up}d8", "thunder").text)
    elif k in ("cure wounds", "healing word"):
        die = "2d8" if k == "cure wounds" else "2d4"
        num = int(die[0]) * (1 + up)
        out.append(heal(targets[0], f"{num}{die[1:]}"))
    elif k == "aid":
        bonus = 5 * (1 + up)
        for t in targets[:3]:
            t.max_hp += bonus
            t.heal(bonus)
            out.append(f"{t.name}'s HP maximum and HP rise by {bonus}.")
    elif k == "bless":
        for t in targets[:3 + up]:
            t.add("blessed", rounds=10, source=c.name)
        _track(c, key, targets)
        out.append(f"Blessed: {', '.join(t.name for t in targets[:3 + up])} add 1d4 to attacks and saves.")
    elif k == "shield of faith":
        targets[0].add("shield of faith", rounds=100, source=c.name)
        _track(c, key, targets[:1])
        out.append(f"{targets[0].name} gains +2 AC.")
    elif k == "shield":
        c.add("shield", rounds=1, source=c.name)
        out.append(f"{c.name} gains +5 AC until the start of their next turn.")
    elif k == "mage armor":
        t = targets[0] if targets else c
        t.ac = max(t.ac, 13 + t.mod("dex"))
        out.append(f"{t.name}'s AC is now {t.current_ac()}.")
    elif k == "guidance":
        t = targets[0] if targets else c
        t.add("guidance", rounds=10, source=c.name)
        out.append(f"{t.name} can add 1d4 to one ability check.")
    elif k == "spare the dying":
        t = targets[0]
        if t.hp <= 0 and isinstance(t, Character):
            t.stable = True
            t.death_saves = [0, 0]
            out.append(f"{t.name} is stable.")
        else:
            out.append("Nothing happens.")
    elif k == "sleep":
        hit = []
        for t in targets:
            if "fey ancestry" in t.traits or getattr(t, "kind", "") in ("Undead", "Construct"):
                out.append(f"{t.name} is unaffected.")
                continue
            sv = saving_throw(t, "wis", dc)
            if sv.success:
                out.append(sv.text)
            else:
                t.add("incapacitated", rounds=1, source=c.name)
                t.add("drowsy", save=None, source=c.name)
                t.conditions["drowsy"]["dc"] = dc
                hit.append(t)
                out.append(sv.text + f" {t.name} is drowsy (incapacitated); if it fails again next turn it falls asleep.")
        _track(c, key, hit)
    elif k == "hold person":
        hit = []
        for t in targets[:1 + up]:
            if getattr(t, "kind", "Humanoid") != "Humanoid":
                out.append(f"{t.name} isn't a humanoid; the spell has no effect.")
                continue
            sv = saving_throw(t, "wis", dc)
            out.append(sv.text)
            if not sv.success:
                t.add("paralyzed", save=("wis", dc), source=c.name)
                hit.append(t)
                out.append(f"{t.name} is paralyzed!")
        _track(c, key, hit)
    elif k == "spiritual weapon":
        r = spell_attack(targets[0], f"{1 + up}d8{signed(c.mod(c.spell_ability))}", "force", ranged=False)
        c.resources["spiritual weapon"] = 1
        out.append(r.text + " The spectral weapon stays; it can attack again as a bonus action.")
    elif k == "lesser restoration":
        t = targets[0]
        for cond in ("blinded", "deafened", "paralyzed", "poisoned"):
            if t.has(cond):
                t.remove(cond)
                out.append(f"{t.name} is no longer {cond}.")
                break
        else:
            out.append(f"{t.name} has nothing to cure.")
    else:
        # ------------------------------------------------------ generic, from the parsed data
        m = s.get("mech") or {}
        dmg = m.get("damage", "")
        if dmg and lv == 0:
            d_, t_ = dmg.split()
            dmg = f"{_scale(d_, n)} {t_}"
        elif dmg and up and m.get("per_slot"):
            d_, t_ = dmg.split()
            base, sides = d_.split("d")
            add = int(m["per_slot"].split("d")[0]) * up
            dmg = f"{int(base) + add}d{sides} {t_}"
        if "heal" in m and targets:
            out.append(heal(targets[0], m["heal"]))
        elif "attack" in m and dmg and targets:
            d_, t_ = dmg.split()
            out.append(spell_attack(targets[0], d_, t_, ranged=m["attack"] == "ranged").text)
        elif "save" in m and dmg:
            d_, t_ = dmg.split()
            for t in targets:
                out.append(save_damage(t, m["save"], d_, t_, m.get("half", False)).text)
        elif "save" in m:
            for t in targets:
                out.append(saving_throw(t, m["save"], dc).text)
            out.append(f"(DM: apply the rest of {key} from its description.)")
        else:
            out.append(f"(DM: narrate {key}: {s['text'][:300]})")
    return Result(text + " ".join(out) + conc_note, True, {"slot": used, "spell": key})


def describe(name: str) -> str:
    s = srd.spell(name)
    if not s:
        return name
    lvl = "cantrip" if s["level"] == 0 else f"level {s['level']}"
    conc = ", concentration" if s["concentration"] else ""
    return f"{s['name']} ({lvl}, {s['casting_time']}, {s['range']}{conc}): {s['text']}"
