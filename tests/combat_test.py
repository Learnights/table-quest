"""Hundreds of random fights: pregens (levels 1-3) against SRD monsters, random choices.
Checks nothing crashes, fights end, and the rules state stays sane."""
import os, random, sys, traceback
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
from tq import srd, rules5e
from tq.combat import Combat

ENCOUNTERS = [["goblin warrior"] * 4, ["wolf"] * 3, ["zombie"] * 3 + ["skeleton"], ["giant spider"],
              ["ogre"], ["bugbear warrior", "goblin warrior", "goblin warrior"], ["bandit"] * 3 + ["bandit captain"],
              ["ghoul", "ghoul"], ["cultist"] * 4, ["hobgoblin warrior"] * 2, ["animated armor"], ["owlbear"],
              ["brown bear"], ["dire wolf", "wolf"], ["kobold warrior"] * 5 if srd.find("monsters", "kobold warrior") else ["goblin minion"] * 6]
wins = {"victory": 0, "defeat": 0, "timeout": 0}
for n in range(400):
    rules5e.seed(n); random.seed(n)
    lv = 1 + n % 3
    party = [srd.pregen(i, lv) for i in random.sample(range(6), random.randint(3, 6))]
    foes = [srd.monster(k, f"{srd.find('monsters', k)['name']} {i+1}") for i, k in enumerate(random.choice(ENCOUNTERS))]
    cbt = Combat(party, foes, log=lambda s: None)
    try:
        cbt.roll_initiative()
        turns = 0
        while turns < 300:
            x = cbt.next_turn()
            if x is None:
                break
            turns += 1
            if x.c.side == "party":
                for _ in range(4):
                    opts = cbt.options(x)
                    label, act = random.choice(opts[:-1] or opts) if random.random() < 0.9 else opts[-1]
                    if act["do"] == "end":
                        break
                    tg = cbt.targets_for(x, act)
                    if act["do"] in ("attack", "cast", "divine spark", "spiritual weapon", "help") and not tg:
                        continue
                    cbt.act(x, act, random.sample(tg, min(len(tg), 2)) if tg else [])
                    if not x.action and not x.bonus:
                        break
            else:
                cbt.monster_turn(x)
            cbt.end_turn(x)
            for y in cbt.all:
                assert y.c.hp >= 0 and y.c.hp <= y.c.max_hp, (y.name, y.c.hp, y.c.max_hp)
                if isinstance(y.c, rules5e.Character):
                    assert all(v >= 0 for v in y.c.slots.values())
        wins[cbt.over or "timeout"] += 1
    except Exception:
        print("fight", n, "crashed:"); traceback.print_exc()
        print(cbt.summary()); print("\n".join(cbt.lines[-12:]))
        sys.exit(1)
print("400 fights ok:", wins)
