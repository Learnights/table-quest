"""Pretend hub with pretend controllers, for trying the game without hardware.
Answers come back after a short random delay. python game.py --sim 4"""
from __future__ import annotations

import random
import threading
import time

from handhelds import (BUZZER, CHOICE, DICE, FLAG_ACK, LETTERS, NUMBER, TEXT, Controller)


class SimHub:
    def __init__(self, players: int = 4, speed: float = 1.0, log=print):
        self.speed = speed
        self.controllers = {}
        for i in range(players):
            mac = "51A0000000%02X" % (i + 1)
            self.controllers[mac] = Controller(mac, here=True, batt_mv=3900 - 60 * i)
        self._resp = {}
        self._lock = threading.Lock()
        self._seq = 100
        self.screens = {}  # mac -> (kind, title, text) for the test log
        log(f"Simulated hub with {players} controllers")

    def present(self):
        return list(self.controllers.values())

    def screen(self, mac, kind, title="", text="", buzz=0, flags=0, a=0, b=0):
        mac = getattr(mac, "mac", mac)
        with self._lock:
            self._seq += 1
            seq = self._seq
        self.screens[mac] = (kind, title, text)
        value = None
        if kind == CHOICE:
            opts = [o for o in text.split("\n") if o]
            # mostly real choices; now and then someone asks a question (last option "? Ask")
            # pretend players don't pick "Something else..." (that needs a human host to type)
            real = [i for i, o in enumerate(opts) if not o.startswith("Something else")]
            pick = random.choice(real)
            if opts[-1].startswith("?") and len(real) > 1 and random.random() < 0.85:
                pick = random.choice([i for i in real if i != len(opts) - 1])
            value = pick
        elif kind == DICE:
            value = sum(random.randint(1, max(2, a)) for _ in range(max(1, b)))
        elif kind == TEXT and flags & FLAG_ACK:
            value = 1
        elif kind == LETTERS:
            value = ord(random.choice(text))
        elif kind == NUMBER:
            value = random.randint(a, b)
        elif kind == BUZZER:
            value = 1
        if kind == CHOICE and text.split("\n")[value].startswith("?"):
            # asked a question, then picks a real option a bit later
            real = random.randrange(len(text.split("\n")) - 1)
            threading.Timer(4.0 * self.speed, lambda: self._resp.__setitem__(
                (mac, seq), (real, int(time.time() * 1000)))).start()
        if value is not None:
            delay = random.uniform(0.3, 2.5) * self.speed

            def answer(seq=seq, value=value, mac=mac):
                with self._lock:
                    self._resp[(mac, seq)] = (value, int(time.time() * 1000))
            threading.Timer(delay, answer).start()
        return seq

    def answer(self, mac, seq):
        r = self._resp.get((getattr(mac, "mac", mac), seq))
        return None if r is None else r[0]

    def answer_at(self, mac, seq):
        r = self._resp.get((getattr(mac, "mac", mac), seq))
        return None if r is None else r[1]

    def buzz(self, mac, pattern=1):
        pass

    def close(self):
        pass
