"""
The table: handhelds, the TV view, and the host console, for the 5e game.

Everything that needs a player to do something goes through here: picking heroes,
voting, rolling (the d20 the player rolls on the handheld is the roll the engine uses),
and taking combat turns. The DM (Claude, or the scripted test DM) calls these.
"""
from __future__ import annotations

import queue
import random
import threading
import time
from collections import deque

import handhelds as hh

from . import rules5e, spells, srd
from .combat import Combat

ASK = "? Ask the DM"
ELSE = "Something else..."
MENU_BYTES = 200        # what fits in one SCREEN packet's text
LABEL = 18              # characters per controller menu row


class Quit(Exception):
    pass


class HostInput(Exception):
    """The host typed something while players were choosing."""

    def __init__(self, line):
        super().__init__(line)
        self.line = line


def short(s: str, n: int = LABEL) -> str:
    s = hh.ascii_text(str(s))
    return s if len(s) <= n else s[: n - 1] + "."


FILLER = ("the ", "a ", "an ", "to ", "of ", "your ", "some ", "his ", "her ", "their ", "its ", "at ",
          "about ", "for ", "into ", "with ")


def compact(s: str, n: int = LABEL) -> str:
    """Fit a menu option on the controller: drop filler words, then cut at a word break."""
    s = hh.ascii_text(str(s)).strip()
    if len(s) <= n:
        return s
    words = s.split()
    out = [words[0]] + [w for w in words[1:] if (w.lower() + " ") not in FILLER]
    t = " ".join(out)
    if len(t) <= n:
        return t
    cut = ""
    for w in out:
        if len(cut) + len(w) + (1 if cut else 0) > n:
            break
        cut = f"{cut} {w}".strip()
    return cut if len(cut) >= n // 2 else t[:n]


def health_word(c) -> str:
    if c.hp <= 0:
        return "down"
    f = c.hp / max(1, c.max_hp)
    return "unhurt" if f >= 1 else "lightly hurt" if f > 0.66 else "bloodied" if f > 0.33 else "badly hurt"


class Player:
    def __init__(self, mac: str, hero):
        self.mac = mac
        self.hero = hero

    @property
    def name(self):
        return self.hero.name

    @property
    def first(self):
        return self.hero.name.split()[0]


class Table:
    def __init__(self, hub, voice=None, pace=1.0, log=print, host_log=print):
        self.hub = hub
        self.voice = voice
        self.pace = pace
        self.log = log            # shown on the TV log
        self.host = host_log      # private: printed in the Terminal
        self.players: list[Player] = []
        self.commands: queue.Queue = queue.Queue()   # host console lines
        self.go = threading.Event()      # Enter on an empty line / Space on the TV
        self.quit = False
        self.lock = threading.Lock()
        self.combat: Combat | None = None
        self.flavor = None        # tq.flavor.Flavor: Claude-written combat narration
        self.v = {
            "phase": "title", "title": "", "subtitle": "", "text": "", "text_at": 0.0,
            "choices": [], "votes": [], "winner": -1, "prompt": "", "timer_end": 0.0,
            "party": [], "foes": [], "order": [], "turn": "", "round": 0,
            "dice": None, "banner": None, "log": deque(maxlen=6), "thinking": False,
            "asks": [], "map": {"places": {}, "paths": [], "visited": [], "place": "", "from": "", "at": 0.0},
            "summary": [], "mech": "", "grid": None,
        }
        self.ask_dm = None        # set by the DM: answers a mid-combat question (text -> text)

    # ------------------------------------------------------------ view (TV) helpers
    def show(self, **kw):
        with self.lock:
            self.v.update(kw)
            if "text" in kw:
                self.v["text_at"] = time.time()

    def snapshot(self) -> dict:
        with self.lock:
            v = dict(self.v)
            v["log"] = list(self.v["log"])
            v["map"] = dict(self.v["map"])
            return v

    def tv_log(self, line: str):
        with self.lock:
            self.v["log"].append(line)
        self.log(line)

    def banner(self, text, color=(255, 214, 102)):
        self.show(banner=(text, time.time(), color))

    def dice(self, who, value, sides=20, label=""):
        self.show(dice=(who, value, sides, time.time(), label))

    def refresh_party(self, turn: str = "", status: dict | None = None):
        status = status or {}
        cards = []
        for p in self.players:
            h = p.hero
            st = status.get(p.mac, "")
            if h.hp <= 0:
                st = "dead" if h.dead else ("stable" if h.stable else "dying")
            conds = [c for c in sorted(h.conditions) if c in rules5e.CONDITIONS or c in (
                "blessed", "hidden", "dodging", "shield of faith")]
            cards.append({"name": h.name, "cls": f"{h.species} {h.cls} {h.level}", "hp": h.hp, "max_hp": h.max_hp,
                          "ac": h.current_ac(), "conds": conds, "status": st, "turn": h.name == turn,
                          "slots": dict(h.slots), "tag": p.mac[-4:]})
        self.show(party=cards)
        if self.combat and self.combat.grid is not None:
            self.publish_grid(turn)
        if self.combat:
            foes = [{"name": x.name, "health": health_word(x.c), "conds": sorted(
                c for c in x.c.conditions if c in rules5e.CONDITIONS), "turn": x.name == turn}
                for x in self.combat.all if x.c.side != "party"]
            self.show(foes=foes, order=[x.name for x in self.combat.order], turn=turn,
                      round=self.combat.round)

    def publish_grid(self, turn: str = "", reach=None):
        cbt = self.combat
        g = cbt.grid
        toks = []
        for x in cbt.all:
            if not x.pos:
                continue
            nm = x.name.split()
            label = nm[0][0] + (nm[-1] if nm[-1].isdigit() else (nm[0][1] if len(nm[0]) > 1 else ""))
            cls = x.c.cls if x.c.is_pc else ""
            toks.append({"name": x.name, "label": label[:2].upper() if not x.c.is_pc else nm[0][:2],
                         "x": x.pos[0], "y": x.pos[1], "side": x.c.side, "cls": cls,
                         "down": x.c.hp <= 0, "turn": x.name == turn, "hidden": x.c.has("hidden")})
        cur = next((y for y in cbt.all if y.name == turn), None)
        if reach is None and cur is not None and cur.c.is_pc and cur.move_left > 0 and cur.c.hp > 0:
            reach = list(cbt.reachable(cur))
        self.show(grid={"rows": ["".join(r) for r in g.rows], "title": g.title, "tokens": toks,
                        "reach": reach or []})

    def set_map(self, places: dict, paths: list):
        with self.lock:
            self.v["map"].update(places=places, paths=paths)

    def move_to(self, place: str):
        with self.lock:
            m = self.v["map"]
            if m.get("place") != place:
                m["from"], m["place"], m["at"] = m.get("place", ""), place, time.time()
                if place not in m["visited"]:
                    m["visited"].append(place)

    # ------------------------------------------------------------ timing and host input
    def sleep(self, t, skippable=False):
        end = time.time() + t * self.pace
        while time.time() < end:
            if self.quit:
                raise Quit
            if skippable and self.go.is_set():
                self.go.clear()
                return
            time.sleep(0.05)

    def pending_host(self):
        try:
            return self.commands.get_nowait()
        except queue.Empty:
            return None

    def narrate(self, text: str, title: str | None = None, wait=True):
        text = text.strip()
        kw = {"text": text, "choices": [], "votes": [], "winner": -1, "prompt": "", "thinking": False, "mech": ""}
        if title:
            kw["title"] = title
        self.show(**kw)
        self.host(f"[TV] {title + ': ' if title else ''}{text}")
        if self.voice:
            self.voice.say(text)
        for p in self.players:
            self.status_screen(p, "Look at the TV")
        if wait:
            self.go.clear()
            self.sleep(max(2.0, len(text) / 40 + 1.0), skippable=True)
            while self.voice and self.voice.busy() and not self.go.is_set():
                self.sleep(0.2)
            self.go.clear()

    def status_screen(self, p: Player, msg: str = "", buzz=hh.NONE):
        h = p.hero
        if h.hp <= 0:
            state = "DEAD" if h.dead else ("STABLE at 0 HP" if h.stable else f"DYING {h.death_saves[0]}ok {h.death_saves[1]}x")
        else:
            state = f"HP {h.hp}/{h.max_hp}  AC {h.current_ac()}"
        conds = ", ".join(c for c in sorted(h.conditions) if c in rules5e.CONDITIONS)
        slots = " ".join(f"L{k}:{v}" for k, v in sorted(h.slots.items())) if h.slots else ""
        text = "\n".join(x for x in (state, conds, slots, msg) if x)
        self.hub.screen(p.mac, hh.WAIT, short(h.name, 17), text[:200], buzz)

    # ------------------------------------------------------------ asking players
    def _collect(self, asks: dict, done, timeout=None, interruptible=True, on_answer=None):
        """asks: {mac: seq}. Waits for answers. Returns {mac: value}."""
        got = {}
        end = time.time() + timeout * max(self.pace, 0.05) if timeout else None
        if timeout:
            self.show(timer_end=time.time() + timeout)
        self.go.clear()
        try:
            while True:
                if self.quit:
                    raise Quit
                for mac, seq in asks.items():
                    v = self.hub.answer(mac, seq)
                    if v is not None and got.get(mac) != v:
                        got[mac] = v
                        if on_answer:
                            on_answer(mac, v)
                if all(m in got and done(got[m]) for m in asks):
                    return got
                if self.go.is_set() or (end and time.time() > end):
                    return got
                if interruptible:
                    line = self.pending_host()
                    if line is not None:
                        raise HostInput(line)
                time.sleep(0.06)
        finally:
            self.show(timer_end=0)
            self.go.clear()

    def menu(self, p: Player, title: str, labels: list, buzz=hh.DOUBLE, timeout=None,
             interruptible=False) -> int | None:
        """One player picks from a list. Long lists are split into pages with More..."""
        labels = [compact(x) for x in labels]
        pages, cur, size = [], [], 0
        for i, lab in enumerate(labels):
            if cur and size + len(lab) + 1 > MENU_BYTES - 12:
                pages.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += len(lab) + 1
        pages.append(cur)
        page = 0
        while True:
            idx = pages[page]
            opts = [labels[i] for i in idx]
            more = len(pages) > 1
            if more:
                opts.append("More..." if page < len(pages) - 1 else "Back to start")
            seq = self.hub.screen(p.mac, hh.CHOICE, short(title, 17), "\n".join(opts), buzz, hh.FLAG_LOCK)
            got = self._collect({p.mac: seq}, lambda v: True, timeout, interruptible)
            v = got.get(p.mac)
            if v is None:
                return None
            if more and v == len(opts) - 1:
                page = (page + 1) % len(pages)
                buzz = hh.BLIP
                continue
            return idx[v]

    def roll(self, p: Player, title: str, prompt: str, sides: int = 20, count: int = 1, timeout=30) -> int:
        """The player pulls the trigger to roll. Returns the natural roll (sum of dice)."""
        self.show(prompt=f"{p.first}: pull the trigger to roll!")
        seq = self.hub.screen(p.mac, hh.DICE, short(title, 17), prompt[:120], hh.HEARTBEAT, hh.FLAG_LOCK, sides, count)
        got = self._collect({p.mac: seq}, lambda v: True, timeout, interruptible=False)
        v = got.get(p.mac)
        if v is None or not (count <= v <= sides * count):
            v = sum(random.randint(1, sides) for _ in range(count))
        self.show(prompt="")
        return v

    def vote(self, prompt: str, options: list, who: list | None = None, timeout=None,
             allow_else=True) -> dict:
        """Players pick from options at the same time. Raises HostInput if the host types.
        Returns {'picks': {name: label}, 'winner': label, 'asks': [...], 'else': [...]}"""
        voters = [p for p in (who or self.players) if p.hero.hp > 0] or (who or self.players)
        full = [hh.ascii_text(str(o)).strip() for o in options][:8]      # shown on the TV, lettered
        letters = "ABCDEFGH"
        # the controller shows the letter and a short reminder; the TV has the full text
        opts = [f"{letters[i]} {compact(o, LABEL - 1)}" for i, o in enumerate(full)]
        menu = opts + ([ELSE, ASK] if allow_else else [ASK])
        while sum(len(x) + 1 for x in menu) > MENU_BYTES:
            opts = [o[:max(3, len(o) - 2)] for o in opts]
            menu = opts + ([ELSE, ASK] if allow_else else [ASK])
        ask_i = len(menu) - 1
        self.show(choices=full, votes=[], winner=-1, prompt=prompt, asks=[])
        self.host(f"[VOTE] {prompt}: {' | '.join(full)}")
        asks_seen = []
        asks = {p.mac: self.hub.screen(p.mac, hh.CHOICE, "WHAT DO YOU DO?", "\n".join(menu), hh.TRIPLE)
                for p in voters}
        status = {p.mac: "thinking" for p in voters}
        self.refresh_party(status=status)

        def on_answer(mac, v):
            p = next(x for x in voters if x.mac == mac)
            if v == ask_i:
                status[mac] = "asking"
                if p.first not in asks_seen:
                    asks_seen.append(p.first)
                    self.show(asks=list(asks_seen))
                    self.host(f"*** {p.name} has a question - type it here ***")
            else:
                status[mac] = "ready"
            self.refresh_party(status=status)

        try:
            got = self._collect(asks, lambda v: v != ask_i, timeout, True, on_answer)
        finally:
            self.refresh_party()
        picks, counts = {}, [0] * len(opts)
        elses = []
        for p in voters:
            v = got.get(p.mac)
            if v is None or v >= len(menu) or v == ask_i:
                continue
            if menu[v] == ELSE:
                elses.append(p.name)
                picks[p.name] = ELSE
            elif v < len(opts):
                picks[p.name] = full[v]
                counts[v] += 1
        if any(counts):
            top = max(counts)
            winner = full[random.choice([i for i, c in enumerate(counts) if c == top])]
        else:
            winner = ELSE if elses else (full[0] if full else "")
        self.show(votes=counts, winner=full.index(winner) if winner in full else -1)
        self.host(f"[VOTE RESULT] {picks} -> {winner}" + (f"; something else: {elses}" if elses else ""))
        self.sleep(1.5)
        return {"picks": picks, "winner": winner, "asks": asks_seen, "else": elses}

    # ------------------------------------------------------------ setup
    def join(self, level: int, min_players=1):
        """Each handheld joins and picks one of the pre-made heroes."""
        self.show(phase="join", title="Join the party", text="Switch on your controller and press CENTER.",
                  prompt="Host: press Enter in the Terminal when everyone has joined")
        asked, joined = {}, []
        self.go.clear()
        settle = time.time()
        while True:
            if self.quit:
                raise Quit
            for c in self.hub.present():
                if c.mac not in asked:
                    asked[c.mac] = self.hub.screen(c.mac, hh.TEXT, "TABLE QUEST", "Press CENTER to join.",
                                                   hh.HEARTBEAT, hh.FLAG_ACK)
                    settle = time.time()
                elif c.mac not in joined and self.hub.answer(c.mac, asked[c.mac]) is not None:
                    joined.append(c.mac)
                    self.hub.screen(c.mac, hh.WAIT, "JOINED", "Pick your hero next...", hh.UP)
                    settle = time.time()
            self.show(party=[{"name": f"Player {i + 1}", "cls": "", "hp": 0, "max_hp": 0, "ac": 0, "conds": [],
                              "status": "ready" if m in joined else "thinking", "turn": False, "slots": {},
                              "tag": m[-4:]} for i, m in enumerate(asked)])
            line = self.pending_host()
            if (self.go.is_set() or line is not None) and len(joined) >= min_players:
                break
            if asked and len(joined) == len(asked) and time.time() - settle > 4 * max(self.pace, 0.05):
                break
            time.sleep(0.1)
        self.go.clear()
        # hero pick: first come, first served
        free = list(range(len(srd.PREGENS)))
        names = [p["name"] for p in srd.PREGENS]
        blurbs = "\n".join(f"{p['name']}: {p['blurb']}" for p in srd.PREGENS)
        self.show(phase="play", title="Choose your hero", text=blurbs, choices=[], prompt="Pick on your controller")
        chosen = {}
        seqs = {m: self.hub.screen(m, hh.CHOICE, "PICK YOUR HERO", "\n".join(short(n) for n in names),
                                   hh.DOUBLE, hh.FLAG_LOCK) for m in joined}
        end = time.time() + 90 * max(self.pace, 0.05)
        while len(chosen) < len(joined) and time.time() < end and not self.go.is_set():
            if self.quit:
                raise Quit
            for m in joined:
                if m in chosen:
                    continue
                v = self.hub.answer(m, seqs[m])
                if v is None:
                    continue
                if v in free:
                    chosen[m] = v
                    free.remove(v)
                    self.hub.screen(m, hh.WAIT, short(names[v], 17), "Great choice!", hh.UP)
                else:   # taken: ask again with what's left
                    seqs[m] = self.hub.screen(m, hh.CHOICE, "TAKEN! PICK AGAIN",
                                              "\n".join(short(names[i]) for i in free), hh.DOWN, hh.FLAG_LOCK)
                    remap = list(free)
                    v2 = None
                    t2 = time.time() + 60 * max(self.pace, 0.05)
                    while v2 is None and time.time() < t2 and not self.quit:
                        v2 = self.hub.answer(m, seqs[m])
                        time.sleep(0.06)
                    pick = remap[v2] if v2 is not None and v2 < len(remap) else remap[0]
                    chosen[m] = pick
                    free.remove(pick)
            time.sleep(0.06)
        for m in joined:
            if m not in chosen:
                chosen[m] = free.pop(0)
        self.go.clear()
        self.players = [Player(m, srd.build(srd.PREGENS[chosen[m]], level)) for m in joined]
        for p in self.players:
            p.hero.player = p.mac
            self.status_screen(p, "Look at the TV", hh.UP)
        self.refresh_party()
        self.host("Party: " + ", ".join(f"{p.name} ({p.mac[-4:]})" for p in self.players))
        return self.players

    def find(self, name: str) -> Player | None:
        n = (name or "").lower().strip()
        for p in self.players:
            if p.name.lower() == n or p.first.lower() == n:
                return p
        for p in self.players:
            if n and n in p.name.lower():
                return p
        return None

    # ------------------------------------------------------------ rolls the DM asks for
    def check(self, p: Player, skill: str, dc: int, adv=False, dis=False, reason="") -> rules5e.Result:
        label = skill.title()
        b = p.hero.skill_bonus(skill.lower()) if skill.lower() in rules5e.SKILLS else p.hero.mod(skill.lower()[:3])
        self.show(text=f"{p.name} makes a {label} check{': ' + reason if reason else ''}.", choices=[])
        nat = self.roll(p, f"{label[:11]} CHECK", f"{label} {b:+d}. Pull the trigger!")
        r = rules5e.ability_check(p.hero, skill.lower(), dc, adv, dis, forced=nat)
        self.dice(p.first, r.data["roll"], 20, f"{r.data['total']} {'SUCCESS' if r.success else 'FAIL'}")
        self.tv_log(r.text)
        self.hub.buzz(p.mac, hh.UP if r.success else hh.DOWN)
        self.sleep(2.0)
        return r

    def save(self, p: Player, ability: str, dc: int, adv=False, dis=False) -> rules5e.Result:
        ab = ability.lower()[:3]
        nat = self.roll(p, f"{ab.upper()} SAVE", f"{rules5e.ABILITY_NAMES[ab]} save {p.hero.save_bonus(ab):+d}")
        r = rules5e.saving_throw(p.hero, ab, dc, adv, dis, forced=nat)
        self.dice(p.first, r.data["roll"], 20, "SAVED" if r.success else "FAILED")
        self.tv_log(r.text)
        self.sleep(2.0)
        return r

    def group_check(self, skill: str, dc: int, who: list | None = None) -> dict:
        """Everyone rolls at once; the group succeeds if at least half succeed."""
        ps = [p for p in (who or self.players) if p.hero.hp > 0]
        label = skill.title()
        self.show(text=f"Everyone: {label} check!", choices=[], prompt="Everyone pull the trigger!")
        seqs = {p.mac: self.hub.screen(p.mac, hh.DICE, short(f"{label} CHECK", 17),
                                       f"{label} {p.hero.skill_bonus(skill.lower()) if skill.lower() in rules5e.SKILLS else 0:+d}",
                                       hh.HEARTBEAT, hh.FLAG_LOCK, 20, 1) for p in ps}
        got = self._collect(seqs, lambda v: True, 40, interruptible=False)
        results, passes = {}, 0
        for p in ps:
            nat = got.get(p.mac)
            nat = nat if nat and 1 <= nat <= 20 else random.randint(1, 20)
            r = rules5e.ability_check(p.hero, skill.lower(), dc, forced=nat)
            results[p.name] = r
            passes += r.success
            self.dice(p.first, nat, 20, f"{r.data['total']} {'OK' if r.success else 'FAIL'}")
            self.tv_log(r.text)
            self.sleep(0.8)
        ok = passes * 2 >= len(ps)
        self.banner(f"{label}: {passes} of {len(ps)} - {'SUCCESS' if ok else 'FAILURE'}",
                    (120, 230, 140) if ok else (255, 120, 110))
        self.show(prompt="")
        self.sleep(2.0)
        return {"success": ok, "passes": passes, "results": results}

    # ------------------------------------------------------------ combat
    def run_combat(self, foes: list, surprise=None, foe_band="near", narrator=None, grid=None,
                   party_start=None, foe_start=None) -> dict:
        """Run a whole fight on the controllers. narrator(event_text) lets the DM add colour
        between rounds (optional). Returns {'outcome', 'log'}."""
        heroes = [p.hero for p in self.players]
        self.combat = cbt = Combat(heroes, foes, log=lambda s: None, foe_band=foe_band, surprise=surprise,
                                   grid=grid, party_start=party_start, foe_start=foe_start)
        self.show(phase="combat", choices=[], votes=[], grid=None)
        if grid is not None:
            self.refresh_party()
            self.host("[MAP]\n" + grid.describe() + ("\n(" + "; ".join(grid.notes) + ")" if grid.notes else ""))
        self.banner("ROLL FOR INITIATIVE!", (255, 120, 110))
        # everyone rolls initiative on their handheld at once
        seqs = {p.mac: self.hub.screen(p.mac, hh.DICE, "INITIATIVE", f"d20 {p.hero.mod('dex'):+d}",
                                       hh.TRIPLE, hh.FLAG_LOCK, 20, 1) for p in self.players if p.hero.hp > 0}
        got = self._collect(seqs, lambda v: True, 30, interruptible=False)
        forced = {p.name: got.get(p.mac) for p in self.players if got.get(p.mac)}
        cbt.roll_initiative(forced)
        self.tv_log(cbt.lines[0])
        self.host("[COMBAT] " + "; ".join(f"{m.name} HP {m.hp} AC {m.ac}" for m in foes))
        self.refresh_party()
        self.sleep(2.0)
        lines_seen = len(cbt.lines)
        rounds_seen = cbt.round
        while True:
            x = cbt.next_turn()
            self._flush(cbt, lines_seen)
            lines_seen = len(cbt.lines)
            if x is None:
                break
            if narrator and cbt.round != rounds_seen:
                rounds_seen = cbt.round
                narrator(f"Round {cbt.round} begins.")
            self.refresh_party(turn=x.name)
            if x.c.side != "party":
                self.show(text=f"{x.name}'s turn...", choices=[])
                self.sleep(0.8)
                cbt.monster_turn(x)
            else:
                self.hero_turn(x)
            cbt.end_turn(x)
            self._flush(cbt, lines_seen)
            lines_seen = len(cbt.lines)
            self.refresh_party(turn="")
            for p in self.players:
                if p.hero is not x.c:
                    self.status_screen(p, "")
        outcome = cbt.over or "ended"
        self.banner("VICTORY!" if outcome == "victory" else "DEFEAT...",
                    (120, 230, 140) if outcome == "victory" else (255, 120, 110))
        self.sleep(2.5)
        log = list(cbt.lines)
        for p in self.players:        # fight-only effects end with the fight
            for cond in ("grappled", "restrained", "prone", "hidden", "dodging", "frightened", "vexed by",
                         "sapped", "slowed", "shield", "guiding bolt", "helped"):
                if cond == "prone" and p.hero.hp <= 0:
                    continue
                p.hero.remove(cond)
        self.combat = None
        self.show(phase="play", foes=[], order=[], turn="", grid=None)
        self.refresh_party()
        return {"outcome": outcome, "log": log,
                "party": {p.name: p.hero.status() for p in self.players},
                "foes": {m.name: ("defeated" if m.hp <= 0 else f"{m.hp}/{m.max_hp} HP") for m in foes}}

    def _context(self, cbt, line: str) -> str:
        """Who is in this line: what they are, what they wield, how hurt they are now."""
        bits = []
        for x in cbt.all:
            if x.name not in line:
                continue
            c = x.c
            where = ""
            if cbt.grid is not None and x.pos:
                from .battlemap import LEGEND
                near = {LEGEND[cbt.grid.at(x.pos[0] + dx, x.pos[1] + dy)] for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                        if cbt.grid.inside(x.pos[0] + dx, x.pos[1] + dy)} - {"floor"}
                where = f" at {cbt.square(x.pos)}" + (f" near {', '.join(sorted(near))}" if near else "")
                if cbt.grid.at(*x.pos) in "~:":
                    where += f", standing in {LEGEND[cbt.grid.at(*x.pos)]}"
            if c.is_pc:
                gear = ", ".join(a.name.lower() for a in c.attacks)
                bits.append(f"{c.name}: {c.species} {c.cls.lower()} ({gear}), {health_word(c)}{where}")
            else:
                d = getattr(c, "data", {})
                kind = f"{d.get('size', '')} {d.get('type', '')}".strip().lower()
                bits.append(f"{c.name}: a {getattr(c, 'key', c.name)} ({kind}), now {health_word(c)}{where}")
        return "; ".join(bits)

    def _flush(self, cbt, start):
        for line in cbt.lines[start:]:
            if line.startswith("Initiative"):
                continue
            self.tv_log(line)
            text = None
            if self.flavor and self.flavor.wants(line):
                self.show(prompt="...", thinking=False)
                text = self.flavor.describe(line, self._context(cbt, line))
                self.show(prompt="")
            if text:
                self.show(text=text, mech=line)
                self.host(f"  ~ {text}")
                if self.voice:
                    self.voice.say(text)
                self.go.clear()
                self.sleep(max(2.0, len(text) / 30), skippable=True)
                while self.voice and self.voice.busy() and not self.go.is_set():
                    self.sleep(0.2)
                self.go.clear()
            else:
                self.show(text=line, mech="")
                if "CRITS" in line or "drops to 0" in line or "defeated" in line:
                    self.sleep(1.6)
                else:
                    self.sleep(1.1)

    def pick_square(self, p, x):
        """Move menu: suggested spots, or any square by column letter and row number."""
        from .battlemap import COLS
        cbt = self.combat
        sug = cbt.move_suggestions(x)
        labels = [lab for lab, _ in sug] + ["Pick a square...", "Cancel"]
        j = self.menu(p, "MOVE WHERE?", labels, timeout=60)
        if j is None or j == len(labels) - 1:
            return None
        if j < len(sug):
            return sug[j][1]
        g = cbt.grid
        letters = COLS[:g.w]
        self.show(prompt=f"{p.first}: pick a column, then a row")
        seq = self.hub.screen(p.mac, hh.LETTERS, "COLUMN?", letters, hh.BLIP, hh.FLAG_LOCK)
        got = self._collect({p.mac: seq}, lambda v: True, 45, interruptible=False)
        col = got.get(p.mac)
        if col is None or chr(col) not in letters:
            return None
        seq = self.hub.screen(p.mac, hh.NUMBER, f"ROW? (col {chr(col)})", "Row number", hh.BLIP,
                              hh.FLAG_LOCK, 1, g.h)
        got = self._collect({p.mac: seq}, lambda v: True, 45, interruptible=False)
        row = got.get(p.mac)
        self.show(prompt="")
        if row is None or not 1 <= row <= g.h:
            return None
        dest = (letters.index(chr(col)), row - 1)
        reach = cbt.reachable(x)
        if dest not in reach:      # too far or blocked: go as close as possible
            if not reach:
                return None
            dest = min(reach, key=lambda q: (g.dist(q, dest), reach[q]))
        return dest

    def combat_question(self, p):
        """A player asks the DM something mid-fight: the host types it, the DM answers on the TV."""
        self.show(asks=[p.first], prompt=f"{p.first} has a question for the DM")
        self.host(f"\n>>> {p.name} has a question (type it here):")
        line = None
        end = time.time() + 120
        while line is None and time.time() < end and not self.quit:
            line = self.pending_host()
            if line is not None and not line.strip():
                line = None
            time.sleep(0.1)
        self.show(asks=[], prompt="")
        if not line:
            return
        self.show(thinking=True)
        try:
            answer = self.ask_dm(line.strip())
        finally:
            self.show(thinking=False)
        if answer:
            self.narrate(answer, "The DM")

    def hero_turn(self, x):
        p = next(pl for pl in self.players if pl.hero is x.c)
        cbt = self.combat
        self.show(text=f"{p.name}'s turn!", choices=[], prompt=f"{p.first}, choose on your controller")
        self.hub.buzz(p.mac, hh.HEARTBEAT)
        for p2 in self.players:
            if p2 is not p:
                self.status_screen(p2, f"{p.first}'s turn")
        for _ in range(10):
            if cbt.over:
                break
            opts = cbt.options(x)
            if self.ask_dm:
                opts.insert(len(opts) - 1, ("? Ask the DM", {"do": "ask"}))
            labels = [o[0] for o in opts]
            if cbt.grid is not None:
                self.publish_grid(x.name)
            i = self.menu(p, f"{p.first.upper()}'S TURN", labels, buzz=hh.BLIP, timeout=90)
            if i is None:
                self.tv_log(f"{p.first} hesitates.")
                break
            label, act = opts[i]
            if act["do"] == "end":
                break
            if act["do"] == "ask":
                self.combat_question(p)
                continue
            if act["do"] == "move" and act.get("to") == "grid":
                dest = self.pick_square(p, x)
                if dest is None:
                    continue
                before = len(cbt.lines)
                cbt.act(x, dict(act, dest=dest))
                self._flush(cbt, before)
                self.refresh_party(turn=x.name)
                continue
            targets = cbt.targets_for(x, act)
            chosen = []
            if act["do"] in ("attack", "cast", "divine spark", "spiritual weapon", "help"):
                if not targets:
                    self.status_screen(p, "No target for that!")
                    self.sleep(1.2)
                    continue
                spell_name = act.get("spell", "")
                multi = {"Bless": 3, "Magic Missile": 3, "Scorching Ray": 3, "Burning Hands": 3, "Sleep": 3,
                         "Aid": 3, "Shatter": 3}.get(spell_name, 1)
                pool = list(targets)
                for k in range(multi):
                    labs = [f"{t.name} ({health_word(t.c)})" if t.c.side != x.c.side else
                            f"{t.name} {t.c.hp}/{t.c.max_hp}" for t in pool]
                    if k > 0:
                        labs.append("Done")
                    j = self.menu(p, "TARGET?" if k == 0 else f"TARGET {k + 1}?", labs, timeout=60)
                    if j is None or (k > 0 and j == len(pool)):
                        break
                    chosen.append(pool[j])
                    if spell_name not in ("Magic Missile", "Scorching Ray"):
                        pool.pop(j)
                    if not pool:
                        break
                if not chosen:
                    chosen = [targets[0]]
            forced = None
            needs_roll = act["do"] == "attack" or act["do"] == "spiritual weapon" or (
                act["do"] == "cast" and (srd.spell(act["spell"]).get("mech") or {}).get("attack")
                and act["spell"] not in ("Scorching Ray",))
            if needs_roll:
                forced = self.roll(p, "ATTACK!", f"{label} vs {chosen[0].name}", 20, 1, timeout=30)
                self.dice(p.first, forced, 20, label)
                self.sleep(0.9)
            before = len(cbt.lines)
            cbt.act(x, act, chosen, forced=forced)
            self._flush(cbt, before)
            self.refresh_party(turn=x.name)
            if not x.action and not x.bonus and x.move_left <= 0:
                break
            if not x.action and not any(o[1]["do"] not in ("end",) for o in cbt.options(x)):
                break
        self.show(prompt="")
        self.status_screen(p, "Turn over")
