"""Random fights on battle maps: movement, cover, reach, opportunity attacks, monster pathing."""
import os, random, sys, traceback
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
from tq import srd, rules5e
from tq.combat import Combat
from tq.battlemap import Grid

MAPS = [
    {"title": "Smugglers' cave", "rows": [
        "##############",
        "#....~~~~....#",
        "#.o..~~~~..o.#",
        "#....=..=....#",
        "#............#",
        "#..::....::..#",
        "#.o........o.#",
        "######++######"]},
    {"title": "Forest road", "rows": ["..T....T...T..", "......=.......", ".T..........T.", "....::::......",
                                      "..............", ".T....=...T...", "......T......."]},
    {"title": "broken map", "rows": ["#####", "#..###########", "?!?..", ""]},
    {},
]
ENC = [["goblin warrior"] * 4, ["wolf"] * 3, ["bandit"] * 3 + ["bandit captain"], ["giant spider"], ["ogre"],
       ["skeleton"] * 3, ["cultist"] * 4 + ["cultist fanatic"], ["bugbear warrior", "goblin warrior"]]
wins = {}
moves = oas = covered = 0
for n in range(300):
    rules5e.seed(n); random.seed(n)
    party = [srd.pregen(i, 1 + n % 3) for i in random.sample(range(6), random.randint(2, 5))]
    foes = [srd.monster(k, f"{k} {i}") for i, k in enumerate(random.choice(ENC))]
    g = Grid.from_spec(random.choice(MAPS), seed=n)
    cbt = Combat(party, foes, log=lambda s: None, grid=g, party_start=["A9", "B9"], foe_start=["Z1"])
    try:
        assert all(x.pos and g.walkable(*x.pos) for x in cbt.all), "bad start square"
        assert len({x.pos for x in cbt.all}) == len(cbt.all), "two creatures share a square"
        cbt.roll_initiative()
        turns = 0
        while turns < 400:
            x = cbt.next_turn()
            if x is None:
                break
            turns += 1
            if x.c.side == "party":
                for _ in range(5):
                    opts = cbt.options(x)
                    label, act = random.choice(opts)
                    if act["do"] == "end":
                        break
                    if act["do"] == "move":
                        sug = cbt.move_suggestions(x)
                        r = cbt.reachable(x)
                        dest = random.choice(sug)[1] if sug and random.random() < 0.7 else (random.choice(list(r)) if r else None)
                        if dest:
                            act = dict(act, dest=dest)
                            moves += 1
                        else:
                            continue
                        cbt.act(x, act)
                        continue
                    tg = cbt.targets_for(x, act)
                    if act["do"] in ("attack", "cast", "divine spark", "spiritual weapon", "help") and not tg:
                        continue
                    cbt.act(x, act, random.sample(tg, min(len(tg), 2)) if tg else [])
                    if not x.action and not x.bonus and x.move_left <= 0:
                        break
            else:
                cbt.monster_turn(x)
            cbt.end_turn(x)
            live = [y for y in cbt.all if not (y.c.down and not y.c.is_pc)]
            ps = [y.pos for y in live]
            assert len(ps) == len(set(ps)), ("overlap", [(y.name, y.pos) for y in live])
            assert all(g.walkable(*p) for p in ps), "creature inside a wall"
        oas += sum("Opportunity attack" in l for l in cbt.lines)
        covered += sum("(cover)" in l for l in cbt.lines)
        wins[cbt.over or "timeout"] = wins.get(cbt.over or "timeout", 0) + 1
    except Exception:
        print("fight", n, "crashed:"); traceback.print_exc()
        print(g.describe()); print(cbt.summary()); print("\n".join(cbt.lines[-15:]))
        sys.exit(1)
print("300 map fights ok:", wins, "| player moves:", moves, "| opportunity attacks:", oas, "| misses due to cover:", covered)
