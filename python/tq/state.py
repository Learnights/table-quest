"""What the TV screen shows. The game thread writes it, the screen reads it."""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class HeroCard:
    name: str
    cls: str
    hp: int
    max_hp: int
    status: str = ""        # "" | thinking | ready | turn | ko | rolling
    items: int = 0
    tag: str = ""           # controller id, shown before heroes are named


@dataclass
class View:
    phase: str = "title"    # title | join | play | end
    title: str = ""
    subtitle: str = ""
    text: str = ""
    text_at: float = 0.0    # when the text appeared (typewriter)
    choices: list = field(default_factory=list)
    votes: list = field(default_factory=list)      # count per choice, shown after voting
    winner: int = -1
    prompt: str = ""        # small line under the text
    timer_end: float = 0.0  # countdown shown with the prompt
    heroes: list = field(default_factory=list)
    monster: tuple | None = None                   # (name, hp, max_hp)
    initiative: list = field(default_factory=list)  # names in order
    turn: str = ""
    dice: tuple | None = None                       # (who, value, sides, at, label)
    banner: tuple | None = None                     # (text, at, color)
    log: deque = field(default_factory=lambda: deque(maxlen=5))
    summary: list = field(default_factory=list)     # end screen lines
    # map
    mode: str = "map"       # map | battle
    places: dict = field(default_factory=dict)      # name -> (x, y) 0..100
    paths: list = field(default_factory=list)
    place: str = ""
    place_from: str = ""
    moved_at: float = 0.0
    visited: list = field(default_factory=list)
    hit: tuple | None = None                        # (target name or "monster", at)
    # host console
    console_open: bool = False
    console_text: str = ""
    questions: list = field(default_factory=list)   # recent questions/answers shown on screen


class State:
    CPS = 45  # typewriter characters per second

    def __init__(self):
        self._lock = threading.Lock()
        self.v = View()
        self.quit = False
        self.commands = queue.Queue()   # lines typed in the host console
        self.go = threading.Event()     # Enter on an empty console: close a vote / start
        self.skip = threading.Event()   # Space: skip the narration wait

    def update(self, **kw):
        with self._lock:
            for k, val in kw.items():
                setattr(self.v, k, val)
            if "text" in kw:
                self.v.text_at = time.time()

    def log(self, line: str):
        with self._lock:
            self.v.log.append(line)

    def dice(self, who: str, value: int, sides: int = 20, label: str = ""):
        with self._lock:
            self.v.dice = (who, value, sides, time.time(), label)

    def banner(self, text: str, color=(255, 214, 102)):
        with self._lock:
            self.v.banner = (text, time.time(), color)

    def snapshot(self) -> View:
        with self._lock:
            v = self.v
            return View(**{**v.__dict__, "heroes": [HeroCard(**h.__dict__) for h in v.heroes],
                           "log": deque(v.log, maxlen=5), "choices": list(v.choices),
                           "votes": list(v.votes), "initiative": list(v.initiative),
                           "summary": list(v.summary), "visited": list(v.visited),
                           "questions": list(v.questions), "paths": list(v.paths)})

    def move_to(self, place: str):
        with self._lock:
            if place == self.v.place:
                return
            self.v.place_from = self.v.place
            self.v.place = place
            self.v.moved_at = time.time()
            if place not in self.v.visited:
                self.v.visited.append(place)

    def hit(self, target: str):
        with self._lock:
            self.v.hit = (target, time.time())

    def ask_line(self, line: str):
        with self._lock:
            self.v.questions = (self.v.questions + [line])[-3:]

    def read_time(self, text: str) -> float:
        return len(text) / self.CPS
