#!/usr/bin/env python3
"""
Try the 5e rules in the terminal: you play the heroes, the engine plays the monsters.

    python3 fight.py                               4 heroes vs 3 goblins, level 2
    python3 fight.py --level 3 --foes ogre
    python3 fight.py --party bren,pip,lyra,thora --foes "bandit captain,bandit,bandit"
    python3 fight.py --auto                        let the engine pick random actions too
    python3 fight.py --sheets                      show the character sheets and stop
    python3 fight.py --monster "giant spider"      show an SRD stat block and stop

Every roll is printed, so you can check the maths.
"""
from __future__ import annotations

import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tq import rules5e, spells, srd       # noqa: E402
from tq.combat import Combat              # noqa: E402


def sheet(c) -> str:
    sc = "  ".join(f"{a.upper()} {c.scores[a]} ({c.mod(a):+d})" for a in rules5e.ABILITIES)
    lines = [f"== {c.name}: level {c.level} {c.species} {c.cls}" + (f" ({c.subclass})" if c.subclass else ""),
             f"   AC {c.ac}  HP {c.max_hp}  Speed {c.speed}  Proficiency +{c.prof}  Initiative {c.mod('dex'):+d}",
             f"   {sc}",
             f"   Saves: " + ", ".join(f"{a} {c.save_bonus(a):+d}" for a in sorted(c.save_profs)),
             f"   Skills: " + ", ".join(f"{s} {c.skill_bonus(s):+d}" + ("*" if s in c.expertise else "")
                                      for s in sorted(c.skill_profs | c.expertise)),
             f"   Traits: " + ", ".join(sorted(c.traits))]
    for a in c.attacks:
        lines.append(f"   {a.describe()}" + (f"  [mastery: {a.mastery}]" if a.mastery else ""))
    if c.spell_ability:
        lines.append(f"   Spell DC {c.spell_dc}, spell attack {c.spell_attack:+d}, slots {c.slots}")
        lines.append(f"   Cantrips: {', '.join(c.cantrips)}")
        lines.append(f"   Prepared: {', '.join(c.spells)}")
    if c.resources:
        lines.append(f"   Resources: {c.resources}")
    return "\n".join(lines)


def ask(prompt, options):
    for i, o in enumerate(options, 1):
        print(f"   {i}. {o}")
    while True:
        s = input(f"{prompt} > ").strip()
        if s.isdigit() and 1 <= int(s) <= len(options):
            return int(s) - 1
        if s.lower() in ("q", "quit"):
            sys.exit(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--party", default="bren,pip,lyra,thora", help="names: bren kaela pip lyra thora mog")
    ap.add_argument("--level", type=int, default=2)
    ap.add_argument("--foes", default="goblin warrior,goblin warrior,goblin warrior")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--sheets", action="store_true")
    ap.add_argument("--monster")
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()
    if args.seed is not None:
        rules5e.seed(args.seed); random.seed(args.seed)
    if args.monster:
        m = srd.find("monsters", args.monster)
        print(srd._summary(m) if m else "Not found")
        return
    party = [srd.pregen(n.strip(), args.level) for n in args.party.split(",")]
    if args.sheets:
        for c in party:
            print(sheet(c))
        return
    names = [f.strip() for f in args.foes.split(",")]
    counts = {n: names.count(n) for n in names}
    seen = {}
    foes = []
    for n in names:
        base = srd.find("monsters", n)["name"]
        seen[n] = seen.get(n, 0) + 1
        foes.append(srd.monster(n, f"{base} {seen[n]}" if counts[n] > 1 else base))
    for c in party:
        print(sheet(c))
    for m in foes:
        print(f"== {m.name}: AC {m.ac}, HP {m.max_hp}; " + "; ".join(a.describe() for a in m.attacks))
    print()
    cbt = Combat(party, foes, log=lambda s: print("  " + s))
    cbt.roll_initiative()
    while True:
        x = cbt.next_turn()
        if x is None:
            break
        if x.c.side != "party":
            cbt.monster_turn(x)
            cbt.end_turn(x)
            continue
        print(f"\n>> {x.name}'s turn  ({x.c.status()}; {x.band})")
        while True:
            opts = cbt.options(x)
            if args.auto:
                label, act = random.choice(opts[:-1] or opts) if random.random() < 0.85 else opts[-1]
            else:
                i = ask("Action", [o[0] for o in opts])
                label, act = opts[i]
            if act["do"] == "end":
                break
            tg = cbt.targets_for(x, act)
            if act["do"] in ("attack", "cast", "divine spark", "spiritual weapon", "help"):
                if not tg:
                    print("   No valid targets.")
                    if args.auto:
                        break
                    continue
                multi = act["do"] == "cast" and spells.srd.spell(act["spell"])["name"] in (
                    "Bless", "Magic Missile", "Scorching Ray", "Burning Hands", "Sleep", "Aid", "Shatter")
                if args.auto:
                    chosen = random.sample(tg, min(len(tg), 3 if multi else 1))
                elif multi:
                    print("   Targets (numbers separated by commas):")
                    for j, t in enumerate(tg, 1):
                        print(f"   {j}. {t.name} ({t.c.status()})")
                    s = input("Targets > ")
                    chosen = [tg[int(v) - 1] for v in s.replace(" ", "").split(",") if v.isdigit()
                              and 1 <= int(v) <= len(tg)] or [tg[0]]
                else:
                    chosen = [tg[ask("Target", [f"{t.name} ({t.c.status()})" for t in tg])]]
            else:
                chosen = []
            cbt.act(x, act, chosen)
            if cbt.over or (not x.action and not x.bonus):
                break
        cbt.end_turn(x)
    print(f"\n*** {cbt.over.upper() or 'OVER'} ***")
    print(cbt.summary())


if __name__ == "__main__":
    main()
