"""
Table Quest - controller test. Tries every kind of screen on every controller.

    pip install pyserial
    python demo.py            (or: python demo.py COM5)

Plug the hub into this computer, switch the controllers on, then run it.
"""
import sys
import time

import handhelds as hh

hub = hh.Hub(sys.argv[1] if len(sys.argv) > 1 else None)

print("Waiting for controllers to show up...")
time.sleep(3)
print("Present:", ", ".join(f"{c.mac[-4:]} ({c.battery}%)" for c in hub.present()) or "none")
if not hub.present():
    sys.exit("No controllers heard. Are they switched on and flashed with TQ_Controller?")

print("\n1. Join: everyone press CENTER")
players = hub.join("JOIN THE PARTY", "Press CENTER to join the adventure!", timeout=60)
names = ["ARIN", "BREN", "CORA", "DUNE", "ELKA", "FENN", "GRIM", "HALE"]
for p, n in zip(players, names):
    p.name = n
print("Joined in this order:", ", ".join(f"{p.name}={p.mac[-4:]}" for p in players))
hub.show(players, "WELCOME", "You are...")
for p in players:
    hub.show(p, f"YOU ARE {p.name}", "Look at the big screen.", buzz=hh.UP)
time.sleep(2)

print("\n2. Everyone chooses at once (20 s)")
ans = hub.choose_all(players, "A DOOR CREAKS", ["Open it", "Knock first", "Run away", "Hide"],
                     timeout=20)
for p in players:
    v = ans[p.mac]
    print(f"  {p.name}: {['Open it', 'Knock first', 'Run away', 'Hide'][v] if v is not None else '(no answer)'}")

print("\n3. Initiative: each rolls a d20, in turn")
inits = {}
for p in players:
    hub.show([q for q in players if q is not p], "WAIT", f"{p.name} is rolling...")
    inits[p.name] = hub.roll(p, 20, title="INITIATIVE", prompt="Roll for initiative!", timeout=30)
    print(f"  {p.name} rolled {inits[p.name]}")
order = sorted(inits, key=lambda n: -(inits[n] or 0))
print("  Order:", " > ".join(order))
hub.show(players, "INITIATIVE", "\n".join(f"{i + 1}. {n} ({inits[n]})" for i, n in enumerate(order)))
time.sleep(3)

print("\n4. Buzzer race: first trigger wins")
hub.show(players, "GET READY", "Hands on triggers...")
time.sleep(2)
win = hub.buzzer(players, "TREASURE!", "First to grab it!", timeout=15)
winner = hub.controllers[win] if win else None
print("  Winner:", winner.name if winner else "nobody")
for p in players:
    if p is winner:
        hub.show(p, "YOU GOT IT!", "The gold is yours.", buzz=hh.UP)
    else:
        hub.show(p, "TOO SLOW", f"{winner.name if winner else 'Nobody'} grabbed it.", buzz=hh.DOWN)
time.sleep(3)

first = players[0]
print(f"\n5. {first.name} picks a letter and a number")
letter = hub.pick_letter(first, "PICK A LETTER", "BCDFGHJKLMNPQRSTVWXYZ", timeout=30)
number = hub.pick_number(first, "HOW MANY GOLD?", "Bet some gold", 0, 50, timeout=30)
print(f"  letter {letter}, number {number}")

print("\n6. Long text with scrolling, and everyone presses OK")
hub.message(players, "THE TAVERN",
            "The fire crackles. A hooded stranger slides a map across the table. "
            "\"The dragon sleeps,\" she whispers, \"but not for long.\" Scroll with UP and DOWN.",
            wait=True, timeout=60)
print("  everyone pressed OK")

hub.show(players, "THE END", "Controller test done. Thanks!", buzz=hh.TRIPLE)
print("\nDone.")
hub.close()
