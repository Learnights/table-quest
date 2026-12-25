"""
Plays an adventure: the TV shows the story, the handhelds take the choices.

Flow: title -> join -> pick heroes -> scenes (vote, checks, fights) -> ending.
The host console (Tab on the TV window) can add questions, narration, new
choices and jumps at any time. In stage 2 a Claude Dungeon Master plugs into
the same hooks (see `dm`).
"""
from __future__ import annotations

import random
import time

import handhelds as hh
from .engine import CLASSES, HERO_NAMES, Hero, check, d

END = "__END__"
ASK = "? Ask"


class Quit(Exception):
    pass


class Game:
    def __init__(self, hub, state, adv, voice=None, pace: float = 1.0, log=print):
        self.hub, self.st, self.adv, self.voice = hub, state, adv, voice
        self.pace, self.log = pace, log
        self.heroes: list[Hero] = []
        self.status: dict = {}        # hero mac -> status chip
        self.jump = None              # scene key from /go
        self.notes: list = []         # /note lines (for the stage-2 DM)
        self.dm = None                # stage 2: Claude Dungeon Master
        self.ending = ""
        self.vote_time = 90           # seconds before a vote closes by itself

    # ------------------------------------------------------------ basics
    def sleep(self, t: float, skippable=False):
        end = time.time() + t * self.pace
        while time.time() < end:
            if self.st.quit:
                raise Quit
            if skippable and self.st.skip.is_set():
                self.st.skip.clear()
                return
            self.console()
            time.sleep(0.05)

    def narrate(self, text: str, title: str | None = None):
        kw = {"text": text.strip(), "choices": [], "votes": [], "winner": -1, "prompt": ""}
        if title is not None:
            kw["title"] = title
        self.st.update(**kw)
        if self.voice:
            self.voice.say(text)
        self.st.skip.clear()
        self.sleep(max(2.5, self.st.read_time(text) + 1.5), skippable=True)
        while self.voice and self.voice.busy() and not self.st.skip.is_set():
            self.sleep(0.2)
        self.st.skip.clear()

    def refresh(self):
        cards = []
        for h in self.heroes:
            s = self.status.get(h.mac, "")
            if h.ko and s not in ("turn",):
                s = "ko"
            cards.append(hh_card(h, s))
        self.st.update(heroes=cards)

    def set_status(self, heroes, s):
        for h in heroes:
            self.status[h.mac] = s
        self.refresh()

    def hero_screen(self, h: Hero, msg: str, buzz=hh.NONE):
        items = ", ".join(i.name for i in h.items) or "no items"
        state = "KNOCKED OUT" if h.ko else f"HP {h.hp}/{h.max_hp}"
        self.hub.screen(h, hh.WAIT, h.name, f"{h.cls}  {state}\n{items}\n{msg}", buzz)

    def everyone_wait(self, msg: str, but=None):
        for h in self.heroes:
            if h is not but:
                self.hero_screen(h, msg)

    def up(self):
        return [h for h in self.heroes if not h.ko]

    # ------------------------------------------------------------ host console
    def console(self, ctx=None):
        """Handle lines typed on the TV window. ctx: the vote in progress, if any."""
        while not self.st.commands.empty():
            line = self.st.commands.get().strip()
            if not line:
                continue
            if not line.startswith("/"):
                self.st.ask_line("Q: " + line)
                self.log("Question: " + line)
                if self.dm:
                    self.dm.question(self, line, ctx)
                continue
            cmd, _, arg = line[1:].partition(" ")
            cmd = cmd.lower()
            if cmd == "say" and arg:
                self.st.ask_line("DM: " + arg)
                if self.voice:
                    self.voice.say(arg)
            elif cmd == "add" and arg:
                if ctx is not None:
                    ctx["added"].append(arg[:18])
                else:
                    self.st.ask_line("(/add works while the party is choosing)")
            elif cmd == "go" and arg:
                key = self.find_scene(arg)
                if key:
                    self.jump = key
                    self.st.go.set()
                else:
                    self.st.ask_line(f"(no scene or place called '{arg}')")
            elif cmd in ("continue", "back"):
                if ctx is not None:
                    ctx["continue"] = True
                    self.st.go.set()
            elif cmd == "note" and arg:
                self.notes.append(arg)
                self.log("DM note: " + arg)
                if self.dm:
                    self.dm.note(self, arg)
            elif cmd == "close":
                self.st.go.set()
            elif cmd in ("heal", "hurt"):
                who, _, n = arg.rpartition(" ")
                for h in self.find_heroes(who):
                    (h.heal if cmd == "heal" else h.hurt)(int(n) if n.isdigit() else 2)
                self.refresh()
            elif cmd == "help":
                self.st.ask_line("/say  /add  /go  /continue  /note  /close  /heal NAME n  /hurt NAME n")
            else:
                self.st.ask_line(f"(unknown command /{cmd} - try /help)")

    def find_scene(self, name: str):
        n = name.lower().strip()
        for k, sc in self.adv.scenes.items():
            if n in (k.lower(), sc.get("place", "").lower(), sc.get("title", "").lower()):
                return k
        for k, sc in self.adv.scenes.items():
            if n in k.lower() or n in sc.get("place", "").lower():
                return k
        return None

    def find_heroes(self, who: str):
        if who.lower() in ("all", "everyone", ""):
            return self.heroes
        return [h for h in self.heroes if who.lower() in h.name.lower()]

    # ------------------------------------------------------------ asking the handhelds
    def ask(self, heroes, kind, title, text="", a=0, b=0, flags=0, buzz=hh.NONE,
            timeout=None, done=None, on_answer=None, ctx=None, waiting="thinking"):
        """Put a screen on several handhelds and collect answers, updating the TV live.
        Returns {mac: value} (None for no answer)."""
        seqs = {h.mac: self.hub.screen(h, kind, title, text, buzz, flags, a, b) for h in heroes}
        last = {}
        self.set_status(heroes, waiting)
        self.st.go.clear()
        end = time.time() + timeout * max(self.pace, 0.05) if timeout else None
        if timeout:
            self.st.update(timer_end=time.time() + timeout)
        while True:
            if self.st.quit:
                raise Quit
            for h in heroes:
                v = self.hub.answer(h, seqs[h.mac])
                if v is not None and last.get(h.mac) != v:
                    last[h.mac] = v
                    if on_answer:
                        on_answer(h, v)
                    self.status[h.mac] = "asking" if (done and not done(v)) else "ready"
                    self.refresh()
            if all(h.mac in last and (done is None or done(last[h.mac])) for h in heroes):
                break
            if self.st.go.is_set() or (end and time.time() > end):
                break
            self.console(ctx)
            if ctx and (ctx.get("added") or ctx.get("continue")):
                break
            if self.jump:
                break
            time.sleep(0.08)
        self.st.go.clear()
        self.st.update(timer_end=0)
        self.set_status(heroes, "")
        self._seqs = seqs
        return {h.mac: last.get(h.mac) for h in heroes}

    def roll(self, h: Hero, title: str, prompt: str, sides=20, timeout=25):
        """One hero rolls on their handheld (auto-rolls if they don't)."""
        self.everyone_wait(f"{h.name} is rolling!", but=h)
        self.status[h.mac] = "rolling"
        self.st.update(turn=h.name, prompt=f"{h.name}: pull the trigger to roll!")
        v = self.ask([h], hh.DICE, title, prompt, a=sides, b=1, flags=hh.FLAG_LOCK,
                     buzz=hh.HEARTBEAT, timeout=timeout, waiting="rolling")[h.mac]
        if v is None:
            v = d(sides)
            self.st.log(f"{h.name} took too long - the dice rolled themselves")
        self.st.dice(h.name, v, sides, title.title())
        if sides == 20:
            h.note(v)
        self.sleep(1.2)
        return v

    def buzz_race(self, heroes, title, text):
        self.st.update(prompt="First to pull the trigger!")
        seqs_before = None
        res = self.ask(heroes, hh.BUZZER, title, text, buzz=hh.TRIPLE, timeout=20,
                       done=lambda v: True, waiting="thinking")
        hits = [(self.hub.answer_at(h, self._seqs[h.mac]) or 1e18, i, h)
                for i, h in enumerate(heroes) if res[h.mac] is not None]
        winner = min(hits)[2] if hits else random.choice(heroes)
        _ = seqs_before
        self.st.banner(f"{winner.name} jumps in!")
        self.sleep(1.5)
        return winner

    # ------------------------------------------------------------ the game
    def run(self):
        try:
            self.title()
            self.join()
            self.make_heroes()
            self.narrate(self.adv.intro, title=self.adv.title)
            key = self.adv.start
            while key and key != END:
                key = self.scene(key)
            self.finale()
        except Quit:
            pass

    def title(self):
        self.st.update(phase="title", title=self.adv.title, subtitle=self.adv.subtitle,
                       places=self.adv.places, paths=sorted(self.adv.paths))
        self.sleep(3)

    def join(self):
        self.st.update(phase="join", title="Join the party!",
                       text="Switch on your controller and press CENTER to join.",
                       prompt="Host: press Enter on this screen to start")
        asked, joined = {}, []
        self.st.go.clear()
        while True:
            if self.st.quit:
                raise Quit
            for c in self.hub.present():
                if c.mac not in asked:
                    asked[c.mac] = self.hub.screen(c, hh.TEXT, "JOIN THE PARTY",
                                                   "Press CENTER to join the adventure!",
                                                   hh.HEARTBEAT, hh.FLAG_ACK)
                elif c.mac not in joined and self.hub.answer(c, asked[c.mac]) is not None:
                    joined.append(c.mac)
                    self.hub.screen(c, hh.WAIT, "YOU'RE IN!", "Get ready to pick a hero...", hh.UP)
            self.st.update(heroes=[_join_card(m, i, m in joined)
                                   for i, m in enumerate(asked)])
            everyone = asked and len(joined) == len(asked)
            if (self.st.go.is_set() and joined) or (everyone and len(joined) >= 1 and self._settled(asked)):
                break
            self.console()
            time.sleep(0.1)
        self.st.go.clear()
        self.heroes = [Hero(mac=m, name=f"P{i + 1}") for i, m in enumerate(joined)]
        self.log(f"{len(self.heroes)} players joined")

    def _settled(self, asked):
        # wait a moment after the last controller appeared, in case more are switching on
        if not hasattr(self, "_join_t") or len(asked) != getattr(self, "_join_n", 0):
            self._join_t, self._join_n = time.time(), len(asked)
        return time.time() - self._join_t > 3 * max(self.pace, 0.05)

    def make_heroes(self):
        classes = list(CLASSES)
        blurbs = "\n".join(f"{c}: {CLASSES[c]['blurb']}" for c in classes)
        self.st.update(phase="play", title="Choose your hero", text=blurbs,
                       prompt="Pick a class on your controller")
        self.refresh()
        picks = self.ask(self.heroes, hh.CHOICE, "PICK A CLASS", "\n".join(classes),
                         flags=hh.FLAG_LOCK, buzz=hh.DOUBLE, timeout=60)
        offers = {}
        chosen = {h.mac: classes[picks[h.mac] if picks[h.mac] is not None else random.randrange(4)]
                  for h in self.heroes}
        for klass in classes:
            group = [h for h in self.heroes if chosen[h.mac] == klass]
            if not group:
                continue
            names = list(HERO_NAMES[klass])
            random.shuffle(names)
            per = max(2, min(4, len(names) // len(group)))
            n = 1
            while len(names) < per * len(group):   # lots of the same class: add numbered names
                names.append(f"{klass} {n}")
                n += 1
            for i, h in enumerate(group):
                offers[h.mac] = (klass, names[i * per:(i + 1) * per])
                h.cls = klass
        self.st.update(text="Now pick a name for your hero!", prompt="Pick a name")
        seqs = {}
        for h in self.heroes:
            klass, names = offers[h.mac]
            seqs[h.mac] = names
        answers = {}
        # each hero gets their own list of names
        for h in self.heroes:
            self.status[h.mac] = "thinking"
        pending = {h.mac: self.hub.screen(h, hh.CHOICE, f"NAME YOUR {h.cls.upper()}",
                                          "\n".join(seqs[h.mac]), hh.BLIP, hh.FLAG_LOCK)
                   for h in self.heroes}
        self.refresh()
        end = time.time() + 60 * max(self.pace, 0.05)
        self.st.go.clear()
        while len(answers) < len(self.heroes) and time.time() < end and not self.st.go.is_set():
            if self.st.quit:
                raise Quit
            for h in self.heroes:
                v = self.hub.answer(h, pending[h.mac])
                if v is not None and h.mac not in answers:
                    answers[h.mac] = v
                    self.status[h.mac] = "ready"
                    self.refresh()
            self.console()
            time.sleep(0.08)
        self.st.go.clear()
        made = []
        for h in self.heroes:
            klass, names = offers[h.mac]
            name = names[answers.get(h.mac) or 0]
            made.append(Hero.make(h.mac, klass, name))
        self.heroes = made
        self.status = {}
        self.refresh()
        for h in self.heroes:
            self.hero_screen(h, "Look at the big screen!", hh.UP)
        party = ", ".join(f"{h.name} the {h.cls}" for h in self.heroes)
        self.narrate(f"Our heroes: {party}.", title="The Party")

    def scene(self, key: str):
        sc = self.adv.scenes[key]
        self.jump = None
        self.st.update(mode="map", monster=None, initiative=[], turn="")
        self.st.move_to(sc["place"])
        self.everyone_wait("Look at the big screen!")
        self.narrate(sc.get("text", ""), title=sc.get("title", sc["place"]))
        if self.jump:
            return self.jump
        choices = sc.get("choices") or []
        while choices:
            pick, label = self.vote([c["label"] for c in choices])
            if self.jump:
                return self.jump
            if pick < len(choices):
                nxt = self.do(choices[pick].get("then"))
                return nxt or self.jump
            nxt = self.host_decides(label)  # a choice the host added
            if nxt != "repeat":
                return nxt
            self.narrate(sc.get("text", ""), title=sc.get("title"))
        return self.do(sc.get("then")) or self.jump

    def vote(self, labels):
        """Everyone picks at once. Returns (index, label). '? Ask' flags a question."""
        labels = list(labels)
        while True:
            options = labels + [ASK]
            ask_i = len(options) - 1
            ctx = {"added": [], "continue": False}
            self.st.update(choices=labels, votes=[], winner=-1,
                           prompt="Choose on your controllers!  (? Ask = ask the DM a question)")

            def on_answer(h, v, ask_i=ask_i):
                if v == ask_i:
                    self.st.ask_line(f"{h.name} has a question!")
                    self.log(f"{h.name} has a question")

            ans = self.ask(self.heroes, hh.CHOICE, "WHAT DO YOU DO?", "\n".join(options),
                           buzz=hh.TRIPLE, done=lambda v, ask_i=ask_i: v != ask_i,
                           on_answer=on_answer, ctx=ctx, timeout=self.vote_time)
            if ctx["added"]:
                for lab in ctx["added"]:
                    labels.append(lab)
                    self.st.banner(f"New choice: {lab}")
                self.sleep(1.5)
                continue
            if self.jump:
                return 0, ""
            counts = [0] * len(labels)
            for v in ans.values():
                if v is not None and v < len(labels):
                    counts[v] += 1
            top = max(counts)
            best = [i for i, c in enumerate(counts) if c == top]
            pick = random.choice(best)
            self.st.update(votes=counts, winner=pick, prompt="")
            if len(best) > 1:
                self.st.banner("A tie! The dice decide...")
            self.st.log(f"The party chose: {labels[pick]}")
            self.sleep(2.5)
            return pick, labels[pick]

    def host_decides(self, label):
        self.narrate(f"{label}! The Dungeon Master is deciding what happens...")
        self.st.update(prompt="Host: /say what happens, then /go <place> or /continue")
        ctx = {"added": [], "continue": False}
        self.st.go.clear()
        while not self.jump and not ctx["continue"]:
            if self.st.quit:
                raise Quit
            self.console(ctx)
            time.sleep(0.1)
        self.st.go.clear()
        self.st.update(prompt="")
        return self.jump or "repeat"

    # ------------------------------------------------------------ actions
    def do(self, actions):
        for a in actions or []:
            if self.jump:
                return self.jump
            if "say" in a:
                self.narrate(a["say"])
            if "banner" in a:
                self.st.banner(a["banner"])
                self.sleep(2)
            if "give" in a:
                self.give(a["give"], a.get("to", "random"))
            if "heal" in a:
                for h in self.heroes:
                    h.heal(int(a["heal"]))
                self.st.banner(f"Everyone heals {a['heal']}!", (120, 230, 140))
                self.refresh()
                self.sleep(1.5)
            if "hurt" in a:
                for h in self.up():
                    h.hurt(int(a["hurt"]))
                self.st.banner(f"Ouch! Everyone loses {a['hurt']} HP", (255, 120, 110))
                self.refresh()
                self.sleep(1.5)
            if "check" in a:
                ok = self.check(a["check"])
                nxt = self.do(a.get("pass" if ok else "fail"))
                if nxt:
                    return nxt
            if "fight" in a:
                won = self.fight(a["fight"])
                nxt = self.do(a.get("win" if won else "lose"))
                if nxt:
                    return nxt
            if "goto" in a:
                return a["goto"]
            if "end" in a:
                self.ending = a["end"]
                return END
        return None

    def give(self, key, to):
        item = self.adv.item(key)
        if to == "all":
            for h in self.heroes:
                h.items.append(self.adv.item(key))
            self.st.banner(f"Everyone gets: {item.name}!", (120, 200, 255))
        else:
            who = self.buzz_race(self.heroes, "GRAB IT!", item.name) if to == "volunteer" \
                else random.choice(self.heroes)
            who.items.append(item)
            self.st.banner(f"{who.name} gets: {item.name}!", (120, 200, 255))
        self.refresh()
        for h in self.heroes:
            self.hero_screen(h, "Look at the big screen!")
        self.sleep(2)

    def check(self, spec) -> bool:
        stat, dc, who = spec["stat"], int(spec.get("dc", 10)), spec.get("who", "all")
        name = stat.upper()
        self.st.update(prompt=f"{name} CHECK: roll {dc} or more")
        rollers = self.up() or self.heroes
        if who == "all":
            results = {}

            def on_answer(h, v):
                results[h.mac] = v
                h.note(v)
                ok = check(v, h.bonus(stat), dc)
                self.st.dice(h.name, v, 20, f"+{h.bonus(stat)} = {v + h.bonus(stat)}  {'PASS' if ok else 'MISS'}")
                self.st.log(f"{h.name} rolled {v}+{h.bonus(stat)} {'- pass' if ok else '- miss'}")

            self.narrate(f"Everyone roll! {name} check: you need {dc} or more.")
            ans = self.ask(rollers, hh.DICE, f"{name} CHECK",
                           f"Need {dc} or more", a=20, b=1, flags=hh.FLAG_LOCK,
                           buzz=hh.HEARTBEAT, timeout=30, on_answer=on_answer, waiting="rolling")
            passes = 0
            for h in rollers:
                v = ans[h.mac] if ans[h.mac] is not None else d(20)
                ok = check(v, h.bonus(stat), dc)
                passes += ok
                self.hub.buzz(h, hh.UP if ok else hh.DOWN)
            success = passes * 2 >= len(rollers)
            self.sleep(1.5)
            self.st.banner(f"{passes} of {len(rollers)} made it - {'SUCCESS!' if success else 'FAILED!'}",
                           (120, 230, 140) if success else (255, 120, 110))
        else:
            if who == "volunteer":
                h = self.buzz_race(rollers, "WHO WILL TRY?", f"{name} check, {dc}+")
            else:
                top = max(x.bonus(stat) for x in rollers)
                h = random.choice([x for x in rollers if x.bonus(stat) == top])
                self.st.banner(f"{h.name} is best at this!")
                self.sleep(1.5)
            v = self.roll(h, f"{name} CHECK", f"Need {dc}, you add +{h.bonus(stat)}")
            success = check(v, h.bonus(stat), dc)
            self.hub.buzz(h, hh.UP if success else hh.DOWN)
            self.st.banner(f"{h.name}: {v} + {h.bonus(stat)} = {v + h.bonus(stat)}  "
                           f"{'SUCCESS!' if success else 'FAILED!'}",
                           (120, 230, 140) if success else (255, 120, 110))
        self.sleep(2.5)
        self.st.update(prompt="")
        return success

    # ------------------------------------------------------------ fights
    def fight(self, key) -> bool:
        m = self.adv.monster(key)
        self.st.update(mode="battle", monster=(m.name, m.hp, m.max_hp), choices=[], votes=[])
        self.narrate(f"{m.name}: \"{m.taunt}\"" if m.taunt else f"A {m.name} attacks!", title=f"FIGHT: {m.name}")
        for h in self.heroes:
            h.defending = False
        # initiative: everyone rolls at once
        self.narrate("Roll for initiative! Highest goes first.")
        init = {}

        def on_answer(h, v):
            init[h.mac] = v
            self.st.dice(h.name, v, 20, "initiative")

        ans = self.ask(self.up(), hh.DICE, "INITIATIVE", "Highest goes first!", a=20, b=1,
                       flags=hh.FLAG_LOCK, buzz=hh.HEARTBEAT, timeout=30, on_answer=on_answer,
                       waiting="rolling")
        order = [(ans[h.mac] or d(20), random.random(), h) for h in self.up()]
        order.append((d(20), random.random(), m))
        order.sort(key=lambda t: (-t[0], t[1]))
        actors = [t[2] for t in order]
        self.st.update(initiative=[a.name for a in actors])
        self.st.log("Order: " + ", ".join(a.name for a in actors))
        self.sleep(2)
        while True:
            for a in actors:
                if m.hp <= 0 or not self.up() or self.jump:
                    break
                if a is m:
                    self.monster_turn(m)
                elif not a.ko:
                    self.hero_turn(a, m)
            if m.hp <= 0 or not self.up() or self.jump:
                break
        won = m.hp <= 0
        self.st.update(turn="", initiative=[])
        if won:
            self.st.banner(f"VICTORY! The {m.name} is beaten!", (120, 230, 140))
            for h in self.heroes:
                self.hub.buzz(h, hh.UP)
        else:
            self.st.banner("Everyone is knocked out...", (255, 120, 110))
        self.sleep(3)
        woke = [h for h in self.heroes if h.ko]
        for h in woke:
            h.ko, h.hp = False, 1
        if woke:
            self.st.log(", ".join(h.name for h in woke) + " wake up grumpy with 1 HP")
        for h in self.heroes:
            h.defending = False
        self.st.update(mode="map", monster=None)
        self.refresh()
        return won

    def hero_turn(self, h: Hero, m):
        h.defending = False
        self.status = {x.mac: "" for x in self.heroes}
        self.status[h.mac] = "turn"
        self.st.update(turn=h.name, prompt=f"{h.name}'s turn!")
        self.refresh()
        self.everyone_wait(f"{h.name}'s turn", but=h)
        opts, acts = [], []
        attack = "Zap" if h.cls == "Wizard" else ("Sneak attack" if h.cls == "Rogue" else "Attack")
        opts.append(attack); acts.append("attack")
        hurt = [x for x in self.heroes if x.hp < x.max_hp]
        if h.cls == "Healer" and hurt:
            opts.append("Heal a friend"); acts.append("heal")
        opts.append("Defend"); acts.append("defend")
        for it in h.items:
            if it.effect == "heal":
                opts.append(f"Use {it.name}"[:18]); acts.append(("item", it))
        pick = self.ask([h], hh.CHOICE, f"{h.name.upper()}'S TURN"[:17], "\n".join(opts),
                        a=40, flags=hh.FLAG_LOCK, buzz=hh.HEARTBEAT, timeout=40, waiting="turn")[h.mac]
        act = acts[pick if pick is not None else 0]
        if act == "attack":
            stat = {"Wizard": "clever", "Rogue": "sneaky"}.get(h.cls, "strong")
            bonus = h.bonus(stat)
            v = self.roll(h, attack.upper(), f"Hit on {m.dc}+, you add +{bonus}")
            if check(v, bonus, m.dc):
                dmg = d(8 if h.cls == "Wizard" else 6) + h.attack_bonus()
                if h.cls == "Rogue" and v >= 18:
                    dmg *= 2
                if m.weak_to and m.weak_to == stat:
                    dmg += 2
                m.hp = max(0, m.hp - dmg)
                h.damage_done += dmg
                self.st.hit("monster")
                self.st.update(monster=(m.name, m.hp, m.max_hp))
                self.st.banner(f"{h.name} hits for {dmg}!" + ("  CRITICAL!" if v == 20 else ""),
                               (120, 230, 140))
                self.hub.buzz(h, hh.UP)
            else:
                self.st.banner(f"{h.name} misses!", (200, 200, 200))
                self.hub.buzz(h, hh.DOWN)
        elif act == "heal":
            targets = sorted(hurt, key=lambda x: x.hp - x.max_hp)[:4]
            if len(targets) == 1:
                t = targets[0]
            else:
                tp = self.ask([h], hh.CHOICE, "HEAL WHO?", "\n".join(
                    f"{x.name} {x.hp}/{x.max_hp}"[:18] for x in targets), flags=hh.FLAG_LOCK,
                    timeout=30, waiting="turn")[h.mac]
                t = targets[tp if tp is not None else 0]
            v = self.roll(h, "HEALING", f"Heal {t.name}", sides=6)
            got = t.heal(v + 2)
            h.heals_given += got
            self.st.banner(f"{h.name} heals {t.name} for {got}!", (120, 230, 140))
            self.hub.buzz(t, hh.UP)
        elif act == "defend":
            h.defending = True
            self.st.banner(f"{h.name} raises a shield!" if h.cls == "Knight" else f"{h.name} defends!")
        else:
            it = act[1]
            h.items.remove(it)
            got = h.heal(it.amount)
            self.st.banner(f"{h.name} uses {it.name}: +{got} HP", (120, 230, 140))
        self.status[h.mac] = ""
        self.refresh()
        self.sleep(2.2)

    def monster_turn(self, m):
        self.st.update(turn=m.name, prompt=f"The {m.name} attacks!")
        self.sleep(1.2)
        t = random.choice(self.up())
        v = d(20)
        self.st.dice(m.name, v, 20, f"needs {m.to_hit}")
        self.sleep(1.4)
        if v >= m.to_hit:
            dmg = t.hurt(m.hits + (1 if v == 20 else 0))
            self.st.hit(t.name)
            if dmg == 0:
                self.st.banner(f"{t.name} blocks the attack!", (120, 200, 255))
            else:
                self.st.banner(f"The {m.name} bonks {t.name} for {dmg}!", (255, 120, 110))
                self.hub.buzz(t, hh.DOWN)
            if t.ko:
                self.sleep(1.5)
                self.st.banner(f"{t.name} is knocked out!", (255, 120, 110))
                self.hub.buzz(t, hh.LONG)
        else:
            self.st.banner(f"The {m.name} misses {t.name}!", (200, 200, 200))
        self.refresh()
        self.hero_screen(t, "Ouch!" if v >= m.to_hit else "Phew, it missed!")
        self.sleep(2.2)

    # ------------------------------------------------------------ the end
    def finale(self):
        lines = []
        if self.heroes:
            top = max(self.heroes, key=lambda h: h.damage_done)
            luck = max(self.heroes, key=lambda h: h.best_roll)
            kind = max(self.heroes, key=lambda h: h.heals_given)
            if top.damage_done:
                lines.append(f"Mightiest hero: {top.name} ({top.damage_done} damage)")
            lines.append(f"Luckiest roll: {luck.name} ({luck.best_roll})")
            if kind.heals_given:
                lines.append(f"Kindest friend: {kind.name} ({kind.heals_given} HP healed)")
        self.st.update(phase="end", title="THE END", text=self.ending or "The adventure is over!",
                       summary=lines, mode="map", monster=None)
        if self.voice:
            self.voice.say(self.ending)
        for h in self.heroes:
            self.hub.screen(h, hh.WAIT, "THE END", f"{self.ending[:80]}\n\nThanks for playing, {h.name}!",
                            hh.TRIPLE)
        while not self.st.quit:
            time.sleep(0.2)


def hh_card(h: Hero, status: str):
    from .state import HeroCard
    return HeroCard(name=h.name, cls=h.cls, hp=h.hp, max_hp=h.max_hp, status=status,
                    items=len(h.items), tag=h.mac[-4:])


def _join_card(mac, i, joined):
    from .state import HeroCard
    return HeroCard(name=f"Player {i + 1}", cls="", hp=0, max_hp=0,
                    status="ready" if joined else "thinking", tag=mac[-4:])
