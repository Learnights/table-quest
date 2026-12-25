"""Plays the whole Goblin King adventure with pretend players and a pretend host typing
in the console. No window. python3 tests/sim_game_test.py"""
import os, sys, threading, time, random
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "python"))
from tq.adventure import load
from tq.runner import Game, END
from tq.simhub import SimHub
from tq.state import State

def play(seed, host_script, answer_speed=0.03):
    random.seed(seed)
    adv = load(os.path.join(HERE, "..", "adventures", "goblin_king.yaml"))
    st = State()
    hub = SimHub(4, speed=answer_speed, log=lambda m: None)
    lines = []
    g = Game(hub, st, adv, pace=0.03, log=lines.append)
    t = threading.Thread(target=g.run, daemon=True)
    t.start()
    host_script(st, g)
    deadline = time.time() + 120
    while st.v.phase != "end" and time.time() < deadline and t.is_alive():
        time.sleep(0.05)
    st.quit = True
    assert st.v.phase == "end", f"seed {seed}: game did not finish (at {st.v.title!r})"
    return st, g, lines

def nothing(st, g):
    pass

def host(st, g):
    # wait for the first vote, ask a question, add a choice
    while not st.v.choices:
        time.sleep(0.02)
    st.commands.put("Can we climb the mushrooms?")
    st.commands.put("/say Yes, they're bouncy!")
    st.commands.put("/add Climb a mushroom")
    # wait until the new choice is on the board, then the party may pick it
    end = time.time() + 20
    while "Climb a mushroom" not in st.v.choices:
        assert time.time() < end, "the added choice never appeared"
        time.sleep(0.02)
    print("  added choice is on the board:", st.v.choices)
    def later():
        # whenever the host is asked to decide, jump to the caves
        while not st.quit:
            if "Host:" in st.v.prompt:
                st.commands.put("/say You bounce from cap to cap all the way to the caves!")
                st.commands.put("/go caves")
                return
            if st.v.title.startswith("The Troll"):
                return
            time.sleep(0.02)
    threading.Thread(target=later, daemon=True).start()

for seed in range(6):
    st, g, lines = play(seed, nothing)
    print("seed", seed, "ok:", st.v.text[:60])
st, g, lines = play(99, host, answer_speed=1.5)
print("host test ok. visited:", st.v.visited)
print("  console lines seen:", [l for l in lines if "Question" in l])
assert any("climb the mushrooms" in l for l in lines)
print("ALL OK")
