"""
The Dungeon Master: Claude, through the API, using tools that run on the engine.

Claude never rolls dice or changes HP itself. It narrates, offers choices, and calls
tools (checks, saves, combat, reveal_secret, move_to_scene...) which the engine and
the handhelds carry out. Results come back to Claude as tool results.

ScriptedDM drives the same tools without Claude, for testing with no API key.
"""
from __future__ import annotations

import json
import random
import time

from . import srd, spells
from .campaign import Campaign, CampaignState
from .table import ELSE, HostInput, Quit, Table, short

MODEL = "claude-sonnet-5-5"

TOOLS = [
    {"name": "narrate", "description": "Show narration or NPC dialogue on the TV (and read it aloud). Keep each call to 1-5 sentences.",
     "input_schema": {"type": "object", "properties": {
         "text": {"type": "string"},
         "title": {"type": "string", "description": "Optional heading, e.g. the scene name or the NPC speaking."}},
         "required": ["text"]}},
    {"name": "offer_choices", "description": (
        "Ask the players what they do. The options appear in full on the TV, lettered A, B, C...; players "
        "vote by letter on their controllers, which also offer 'Something else...' and '? Ask the DM'. "
        "Keep each option a short action, under about 40 characters. Returns each player's pick and the majority. "
        "Use 'who' to ask only some players (e.g. one player's decision)."),
     "input_schema": {"type": "object", "properties": {
         "prompt": {"type": "string", "description": "Short question shown on the TV."},
         "options": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 8},
         "who": {"type": "array", "items": {"type": "string"}, "description": "Player/character names; omit for everyone."}},
         "required": ["prompt", "options"]}},
    {"name": "ability_check", "description": "One character makes an ability check; the player rolls on their controller.",
     "input_schema": {"type": "object", "properties": {
         "character": {"type": "string"},
         "skill": {"type": "string", "description": "A skill (stealth, insight, athletics...) or an ability (str, dex...)."},
         "dc": {"type": "integer"}, "advantage": {"type": "boolean"}, "disadvantage": {"type": "boolean"},
         "reason": {"type": "string"}}, "required": ["character", "skill", "dc"]}},
    {"name": "group_check", "description": "Everyone (or the named characters) rolls the same check; succeeds if at least half succeed.",
     "input_schema": {"type": "object", "properties": {
         "skill": {"type": "string"}, "dc": {"type": "integer"},
         "who": {"type": "array", "items": {"type": "string"}}}, "required": ["skill", "dc"]}},
    {"name": "saving_throw", "description": "A character makes a saving throw (trap, poison, spell...).",
     "input_schema": {"type": "object", "properties": {
         "character": {"type": "string"}, "ability": {"type": "string"}, "dc": {"type": "integer"}},
         "required": ["character", "ability", "dc"]}},
    {"name": "start_combat", "description": (
        "Start a fight. Give an encounter id from the campaign, or a list of SRD monsters. The engine runs the "
        "whole fight on the controllers and returns the outcome and a log. Narrate the aftermath after."),
     "input_schema": {"type": "object", "properties": {
         "encounter": {"type": "string"},
         "monsters": {"type": "array", "items": {"type": "object", "properties": {
             "srd": {"type": "string"}, "count": {"type": "integer"}, "name": {"type": "string"}}, "required": ["srd"]}},
         "surprise": {"type": "string", "enum": ["none", "party", "foes"], "description": "Who is surprised."},
         "distance": {"type": "string", "enum": ["engaged", "near", "far"]},
         "map": {"type": "object", "description": (
             "The battlefield, drawn as rows of characters, one per 5-ft square (8-20 wide, 6-12 tall). "
             "Legend: . floor  # wall  o pillar/boulder (blocks, gives 3/4 cover)  T tree (blocks, 3/4 cover)  "
             "= low wall/crates/barrels (difficult, half cover)  ~ shallow water (difficult)  : rubble/mud "
             "(difficult)  + open door. Squares are named like A1 (column letter, row number; A1 top-left). "
             "Make it match the scene: walls of a room or cave, cover to hide behind, a few hazards. "
             "Give starting squares for the party and the monsters (in the order of the monster list)."),
             "properties": {
                 "title": {"type": "string"},
                 "rows": {"type": "array", "items": {"type": "string"}},
                 "party_start": {"type": "array", "items": {"type": "string"}},
                 "foe_start": {"type": "array", "items": {"type": "string"}}},
             "required": ["rows"]}}}},
    {"name": "reveal_secret", "description": "Mark a campaign secret as found. Call this BEFORE narrating it. Only when the party earned it.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "complete_goal", "description": "Mark a scene goal as done.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "move_to_scene", "description": "The party goes to another scene. Returns that scene's full DM briefing.",
     "input_schema": {"type": "object", "properties": {"scene": {"type": "string"}}, "required": ["scene"]}},
    {"name": "get_scene_brief", "description": "Re-read the current scene's briefing and progress.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "party_status", "description": "Current HP, AC, conditions, spell slots, items of every hero.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "damage", "description": "Deal damage to a character outside combat (trap, fall...).",
     "input_schema": {"type": "object", "properties": {
         "character": {"type": "string"}, "amount": {"type": "integer"}, "type": {"type": "string"}},
         "required": ["character", "amount"]}},
    {"name": "heal", "description": "Restore hit points to a character (potion, NPC healer...).",
     "input_schema": {"type": "object", "properties": {
         "character": {"type": "string"}, "amount": {"type": "integer"}}, "required": ["character", "amount"]}},
    {"name": "give_item", "description": "Give an item or gold to a character.",
     "input_schema": {"type": "object", "properties": {
         "character": {"type": "string"}, "item": {"type": "string"}, "gold": {"type": "integer"}},
         "required": ["character"]}},
    {"name": "rest", "description": "The party takes a short or long rest.",
     "input_schema": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["short", "long"]}},
                      "required": ["kind"]}},
    {"name": "set_attitude", "description": "Record how an NPC now feels about the party.",
     "input_schema": {"type": "object", "properties": {"npc": {"type": "string"}, "attitude": {"type": "string"}},
                      "required": ["npc", "attitude"]}},
    {"name": "note", "description": "Write a short note in your DM notebook (important events, promises, clues). Your notes are kept when old conversation is trimmed.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "lookup", "description": "Look up an SRD monster stat block or spell text.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["monster", "spell"]}, "name": {"type": "string"}},
         "required": ["kind", "name"]}},
    {"name": "end_adventure", "description": "The adventure is over. Give a short epilogue.",
     "input_schema": {"type": "object", "properties": {
         "outcome": {"type": "string", "enum": ["success", "failure", "partial"]}, "epilogue": {"type": "string"}},
         "required": ["outcome", "epilogue"]}},
]

RULES = """You are the Dungeon Master for TABLE QUEST, a fifth-edition (2024 rules) game played around a
real table. The story appears on a TV. Each player holds a small handheld with a tiny screen: it can
only show short menus, dice rolls and their hero's HP. The host (a human at the table, who can see
your notes) relays spoken questions and anything players want to do that isn't on the menu.

HOW TO RUN THE GAME
- Everything you want the players to experience goes through tools. Plain text you write outside a
  tool call is shown on the TV too, but prefer narrate.
- Narration: vivid and concise. 1-5 sentences per narrate call, at most about 600 characters.
  Speak to the party ("you"). NPC lines in quotes, with the NPC's name as the title.
- Style: concrete sensory detail (sound, smell, light, texture), strong specific verbs, the odd
  surprising detail that makes a place feel real. Give NPCs distinct voices. Don't repeat the
  same images or phrases; don't over-explain; end on something the players can act on.
- When a player does something well, describe it so they feel clever or cool.
- After narrating, almost always call offer_choices. Options are short concrete actions shown in
  full on the TV with letters ("Search Wenna's desk", "Ask Tobin about his boots"). Players vote by
  letter on their controllers. Usually 3-5 options; up to 8 when a scene really has that many. Include ways
  to leave when it makes sense. Never offer an option that gives away a hidden secret.
- When a result comes back with 'Something else', the host has typed what that player wants to do.
  Treat it like a real player action: ask for a check if needed, then narrate the result.
- When a tool result says the host relayed a question, answer it in character or as the DM with
  narrate (briefly, only what the characters could know), then offer the choices again.
- Host lines starting with 'DM NOTE' are private nudges from the host: follow them quietly.

DICE AND RULES
- Never invent a roll, a hit or damage. Use ability_check, group_check, saving_throw and
  start_combat. The engine knows the full rules and the heroes' bonuses.
- DCs: 10 easy, 13 medium, 15 hard, 18 very hard. Use the campaign's DCs when given.
- Only call for a roll when failure is interesting. Let good ideas simply work.
- Combat: call start_combat with the campaign encounter id when a fight starts, and ALWAYS include a
  map of the battlefield that fits the scene (see the tool). The TV shows it with A1-style grid labels;
  the engine handles movement, reach, line of sight and cover. Before calling it, narrate the set-up
  in a sentence or two. Afterwards you get the outcome and a log: narrate the aftermath.
  If the party is all knocked out, decide what happens (captured, rescued...), don't just end.
- Out of combat damage or healing: damage / heal tools. Rests: rest tool.

THE CAMPAIGN
- Run the scenes in the campaign book below. Use each scene's read-aloud text (you may tighten it),
  its NPCs (wants, knows, voice), goals, secrets and exits.
- Secrets are hidden until the party earns them by the 'found by' method or by clever play. Call
  reveal_secret before you describe one. Call complete_goal when a goal is done.
- Call move_to_scene when the party goes somewhere; it returns that scene's briefing.
- Exits marked 'needs X' are not available until goal/secret X is done.
- Improvise freely around the book, but keep the core plot and the ending conditions.
- Use note to remember important things (deals made, NPCs' feelings, clues the party has).
- Pace the game to the campaign's length. When an ending scene is reached, wrap up and call
  end_adventure.
"""


def campaign_book(c: Campaign) -> str:
    d = c.data
    lines = [f"TITLE: {d.get('title')}  ({d.get('subtitle', '')})", f"LENGTH: {d.get('length', '')}",
             f"TONE: {str(d.get('tone', '')).strip()}", f"PREMISE (secret): {str(d.get('premise', '')).strip()}",
             f"INTRO (read aloud first): {str(d.get('intro', '')).strip()}", f"START SCENE: {d.get('start')}", "",
             "NPCS:"]
    for k, n in c.npcs.items():
        lines.append(f"- [{k}] {n.get('name')}: {n.get('role', '')} Wants: {n.get('wants', '')} Knows: "
                     f"{n.get('knows', '')} Secret: {n.get('secret', '-')} Voice: {n.get('voice', '')}"
                     + (f" Stats: {n['stats']}" if n.get('stats') else ""))
    lines.append("")
    lines.append("SCENES (full briefing arrives with move_to_scene):")
    for k, sc in c.scenes.items():
        exits = ", ".join(x["to"] for x in sc.get("exits", []) or [])
        lines.append(f"- [{k}] {sc.get('title', k)} -> exits: {exits or 'none'}")
    if d.get("endings"):
        lines.append("")
        lines.append("ENDINGS: " + "; ".join(f"{k}: {v}" for k, v in d["endings"].items()))
    return "\n".join(lines)


def party_sheet(table: Table) -> str:
    """Things that don't change during play. (Current HP etc. reach Claude through tool results;
    the system prompt must stay identical all game or Claude's thinking blocks stop matching.)"""
    out = []
    for p in table.players:
        h = p.hero
        sk = ", ".join(f"{s} {h.skill_bonus(s):+d}" for s in sorted(h.skill_profs | h.expertise))
        sp = f" Spells: {', '.join(h.cantrips + h.spells)}." if h.spell_ability else ""
        out.append(f"- {h.name}: level {h.level} {h.species} {h.cls}, AC {h.ac}, max HP {h.max_hp}. "
                   f"Skills: {sk}. Attacks: {', '.join(a.name for a in h.attacks)}.{sp} {getattr(h, 'blurb', '')}")
    return "\n".join(out)


class Tools:
    """Runs DM tool calls on the table, the engine and the campaign state."""

    def __init__(self, table: Table, c: Campaign, state: CampaignState, use_grid: bool = True):
        self.t, self.c, self.s = table, c, state
        self.ended = None
        self.use_grid = use_grid

    def run(self, name: str, args: dict) -> str:
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            return f"Unknown tool {name}."
        try:
            out = fn(**args)
        except HostInput:
            raise
        except Quit:
            raise
        except TypeError as e:
            return f"Bad arguments for {name}: {e}"
        except Exception as e:     # never crash the game on a tool error; tell the DM instead
            return f"Tool {name} failed: {type(e).__name__}: {e}"
        return out if isinstance(out, str) else json.dumps(out)

    def _who(self, name):
        p = self.t.find(name)
        if p is None:
            raise ValueError(f"No character called {name!r}. Party: {', '.join(x.name for x in self.t.players)}")
        return p

    # ---- tools
    def t_narrate(self, text, title=None):
        self.t.narrate(text, title)
        return "shown"

    def t_offer_choices(self, prompt, options, who=None):
        ps = [self._who(n) for n in who] if who else None
        r = self.t.vote(prompt, options, ps)
        out = {"picks": r["picks"], "majority": r["winner"]}
        if r["asks"]:
            out["wanted_to_ask"] = r["asks"]
        for name in r["else"]:
            line = self.wait_host(f"{name} chose 'Something else'. Type what they want to do:")
            out.setdefault("something_else", {})[name] = line
        return out

    def wait_host(self, prompt):
        self.t.host(f"\n>>> {prompt}")
        self.t.show(prompt="The DM is listening...")
        while True:
            if self.t.quit:
                raise Quit
            line = self.t.pending_host()
            if line is not None and line.strip():
                self.t.show(prompt="")
                return line.strip()
            time.sleep(0.1)

    def t_ability_check(self, character, skill, dc, advantage=False, disadvantage=False, reason=""):
        r = self.t.check(self._who(character), skill, int(dc), advantage, disadvantage, reason)
        return {"success": r.success, "text": r.text}

    def t_group_check(self, skill, dc, who=None):
        ps = [self._who(n) for n in who] if who else None
        r = self.t.group_check(skill, int(dc), ps)
        return {"success": r["success"], "passes": r["passes"],
                "rolls": {k: v.text for k, v in r["results"].items()}}

    def t_saving_throw(self, character, ability, dc):
        r = self.t.save(self._who(character), ability, int(dc))
        return {"success": r.success, "text": r.text}

    def t_start_combat(self, encounter=None, monsters=None, surprise="none", distance="near", map=None):
        if encounter:
            foes = self.c.monsters_for(encounter)
            if encounter not in self.s.fought:
                self.s.fought.append(encounter)
        else:
            foes = []
            for spec in monsters or []:
                base = srd.find("monsters", spec["srd"])
                if base is None:
                    return f"No SRD monster called {spec['srd']}."
                n = int(spec.get("count", 1))
                for i in range(n):
                    foes.append(srd.monster(spec["srd"], spec.get("name") or (f"{base['name']} {i + 1}" if n > 1 else base["name"])))
        if not foes:
            return "No monsters given."
        sur = None if surprise in (None, "none") else {surprise}
        grid = None
        if self.use_grid:
            from .battlemap import Grid
            if map is None and encounter:
                map = (self.c.encounter(encounter)[1] or {}).get("map")
            grid = Grid.from_spec(map or {"title": self.c.scene(self.s.scene).get("title", "") if self.s.scene else ""})
        r = self.t.run_combat(foes, surprise=sur, foe_band=distance or "near", grid=grid,
                              party_start=(map or {}).get("party_start"), foe_start=(map or {}).get("foe_start"))
        log = r["log"]
        if len(log) > 40:
            log = log[:5] + ["..."] + log[-30:]
        return {"outcome": r["outcome"], "party": r["party"], "foes": r["foes"], "log": log}

    def t_reveal_secret(self, id):
        return self.s.reveal(self.c, id)

    def t_complete_goal(self, id):
        return self.s.complete(self.c, id)

    def t_move_to_scene(self, scene):
        if scene not in self.c.scenes:
            return f"No scene '{scene}'. Scenes: {', '.join(self.c.scenes)}"
        self.s.go(self.c, scene)
        sc = self.c.scene(scene)
        if self.t.flavor:
            self.t.flavor.place = f"{sc.get('title', scene)}: {str(sc.get('read_aloud', ''))[:200]}"
        self.t.move_to(sc.get("place") or sc.get("title", scene))
        self.t.show(title=sc.get("title", scene))
        self.t.host("\n" + self.s.dm_brief(self.c))
        return self.s.dm_brief(self.c)

    def t_get_scene_brief(self):
        return self.s.dm_brief(self.c)

    def t_party_status(self):
        return {p.name: p.hero.status() + (f"; slots {p.hero.slots}" if p.hero.slots else "")
                + (f"; items: {', '.join(p.hero.inventory)}" if p.hero.inventory else "") for p in self.t.players}

    def t_damage(self, character, amount, type=""):
        p = self._who(character)
        r = p.hero.take_damage(int(amount), (type or "").lower())
        self.t.refresh_party()
        self.t.tv_log(f"{p.name} takes {r['dealt']} damage.")
        return f"{p.name}: {p.hero.status()}" + (" (dropped to 0 HP!)" if r.get("dropped") else "")

    def t_heal(self, character, amount):
        p = self._who(character)
        got = p.hero.heal(int(amount))
        self.t.refresh_party()
        return f"{p.name} regains {got} HP: {p.hero.status()}"

    def t_give_item(self, character, item="", gold=0):
        p = self._who(character)
        if item:
            p.hero.inventory.append(item)
        p.hero.gold += int(gold or 0)
        self.t.tv_log(f"{p.name} gets {item or ''}{' and ' if item and gold else ''}{f'{gold} gp' if gold else ''}.")
        return "ok"

    def t_rest(self, kind):
        out = [p.hero.short_rest() if kind == "short" else p.hero.long_rest() for p in self.t.players]
        self.t.refresh_party()
        self.t.banner("Short rest" if kind == "short" else "Long rest", (120, 200, 255))
        return " ".join(out)

    def t_set_attitude(self, npc, attitude):
        self.s.attitudes[npc] = attitude
        return "ok"

    def t_note(self, text):
        self.s.notes.append(text)
        self.t.host(f"[DM NOTE] {text}")
        return "noted"

    def t_lookup(self, kind, name):
        if kind == "spell":
            return spells.describe(name)
        m = srd.find("monsters", name)
        return srd._summary(m) if m else f"No SRD monster {name}"

    def t_end_adventure(self, outcome, epilogue):
        self.ended = outcome
        self.s.ended = outcome
        self.t.narrate(epilogue, "THE END")
        self.t.show(phase="end", title="THE END", text=epilogue)
        return "ended"


def _block(b) -> dict:
    """An API content block as a dict we can send back. Thinking blocks must go back unchanged
    (text and signature), or the next request is rejected."""
    d = b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else dict(b)
    t = d.get("type")
    keep = {"text": ("type", "text"), "tool_use": ("type", "id", "name", "input"),
            "thinking": ("type", "thinking", "signature"), "redacted_thinking": ("type", "data")}.get(t)
    return {k: d[k] for k in keep if k in d} if keep else d


class ClaudeDM:
    def __init__(self, table: Table, c: Campaign, state: CampaignState, model: str = MODEL, log=print,
                 client=None, use_grid: bool = True):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        self.client = client
        self.model = model
        self.t, self.c, self.s = table, c, state
        self.tools = Tools(table, c, state, use_grid)
        self.messages: list = []
        self.log = log
        self.usage = {"in": 0, "out": 0, "cached": 0}
        self._system = None
        table.ask_dm = self.quick_answer

    def quick_answer(self, question: str) -> str:
        """Answer a question asked mid-fight, from the battlefield as it is now (no tools, short)."""
        cbt = self.t.combat
        field = cbt.summary() if cbt else ""
        if cbt is not None and cbt.grid is not None:
            field = cbt.grid.describe() + "\n" + field
        prompt = ("(A player asks a question in the middle of a fight. Answer as the DM in 1-3 short sentences, "
                  "only with what the characters can see or know. Don't decide any rolls.)\n"
                  f"Battlefield now:\n{field}\nQuestion: {question}")
        try:
            r = self.client.messages.create(model=self.model, max_tokens=300, system=self.system(),
                                            messages=[{"role": "user", "content": prompt}])
        except Exception as e:
            self.t.host(f"[API] {type(e).__name__}: {e}")
            return ""
        self.usage["in"] += r.usage.input_tokens
        self.usage["out"] += r.usage.output_tokens
        return "".join(getattr(b, "text", "") for b in r.content if getattr(b, "type", "") == "text").strip()

    def system(self):
        """Built once and then never changed (thinking blocks are bound to the exact system prompt)."""
        if self._system is None:
            self._system = [{"type": "text", "text": RULES + "\n\nCAMPAIGN BOOK\n" + campaign_book(self.c)
                             + "\n\nTHE PARTY (use party_status for current HP and conditions)\n" + party_sheet(self.t),
                             "cache_control": {"type": "ephemeral"}}]
        return self._system

    def _outgoing(self) -> list:
        """The conversation to send: thinking blocks are kept only in the latest assistant turn
        (the API needs that one; older ones are dropped, which is allowed and saves tokens)."""
        last = max((i for i, m in enumerate(self.messages) if m["role"] == "assistant"), default=-1)
        out = []
        for i, m in enumerate(self.messages):
            if m["role"] == "assistant" and i != last and isinstance(m["content"], list):
                kept = [b for b in m["content"] if b.get("type") not in ("thinking", "redacted_thinking")]
                out.append({"role": "assistant", "content": kept or [{"type": "text", "text": "..."}]})
            else:
                out.append(m)
        return out

    def run(self):
        first = (f"The players have chosen their heroes. Begin the adventure: read the intro, then move to the "
                 f"start scene '{self.c.data.get('start')}', set the scene, and offer the first choices.")
        self.messages.append({"role": "user", "content": first})
        idle = 0
        while not self.tools.ended and not self.t.quit:
            called = self.step()
            if not called:
                idle += 1
                self.messages.append({"role": "user", "content": (
                    "(Keep the game moving: call offer_choices or another tool. Players are waiting.)")})
                if idle > 3:
                    self.tools.t_offer_choices("What do you do?", ["Look around", "Move on", "Talk"])
                    idle = 0
            else:
                idle = 0

    def _trim(self):
        """Keep the conversation from growing without limit. Notes and campaign state survive."""
        if len(self.messages) < 70:
            return
        cut = None
        for i in range(len(self.messages) - 40, len(self.messages)):
            m = self.messages[i]
            if m["role"] == "user" and isinstance(m["content"], str):
                cut = i
                break
        if cut is None:
            return
        recap = ("STORY SO FAR (older turns were trimmed). Your notes: " + " | ".join(self.s.notes[-40:]) +
                 f"\nCampaign progress: scene {self.s.scene}, visited {self.s.visited}, goals done {self.s.goals}, "
                 f"secrets found {self.s.secrets}, fights done {self.s.fought}, NPC attitudes {self.s.attitudes}.\n")
        rest = self.messages[cut:]
        rest[0] = {"role": "user", "content": recap + rest[0]["content"]}
        self.messages = rest

    def step(self) -> bool:
        self._trim()
        self.t.show(thinking=True)
        t0 = time.time()
        for attempt in range(4):
            try:
                resp = self.client.messages.create(model=self.model, max_tokens=2000, system=self.system(),
                                                   tools=TOOLS, messages=self._outgoing())
                break
            except Exception as e:
                status = getattr(e, "status_code", None)
                if status in (400, 401, 403, 404):    # a problem a retry can't fix
                    self.t.host(f"[API] {type(e).__name__}: {e}")
                    self.t.host("[API] This is a bug or a setup problem, not a network hiccup. "
                                "Copy the lines above for Claude. Type /quit to stop.")
                    self.t.show(thinking=False)
                    self.tools.wait_host("Press Enter to try once more (or /quit).")
                    return True
                self.t.host(f"[API] {type(e).__name__}: {e} (retrying)")   # network hiccup or overload
                time.sleep(2 + 3 * attempt)
        else:
            self.t.show(thinking=False)
            self.t.host("[API] giving up for now; type anything to retry")
            self.tools.wait_host("API trouble. Press Enter after a moment to retry.")
            return True
        self.t.show(thinking=False)
        u = resp.usage
        self.usage["in"] += u.input_tokens
        self.usage["out"] += u.output_tokens
        self.usage["cached"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.t.host(f"[DM {time.time() - t0:.1f}s, tokens in {u.input_tokens} out {u.output_tokens}]")
        content = [_block(b) for b in resp.content]
        self.messages.append({"role": "assistant", "content": content})
        results, called = [], False
        for b in content:
            if b["type"] == "text" and b["text"].strip():
                self.t.narrate(b["text"])
            elif b["type"] == "tool_use":
                called = True
                self.t.host(f"[tool] {b['name']} {json.dumps(b['input'])[:200]}")
                try:
                    out = self.tools.run(b["name"], b["input"])
                except HostInput as h:
                    out = self.host_relay(h.line)
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out[:12000]})
        if results:
            self.messages.append({"role": "user", "content": results})
        elif resp.stop_reason == "end_turn":
            pass
        # host typed something between calls
        line = self.t.pending_host()
        if line is not None:
            msg = self.host_relay(line)
            if results:
                self.messages[-1]["content"].append({"type": "text", "text": msg})
            else:
                self.messages.append({"role": "user", "content": msg})
        return called

    def host_relay(self, line: str) -> str:
        line = line.strip()
        if line.lower().startswith("/note "):
            self.t.host("(sent to the DM privately)")
            return f"DM NOTE from the host (private, follow quietly): {line[6:]}"
        if line.lower().startswith("/do "):
            return f"The host says a player does this: {line[4:]}. Resolve it, then continue."
        self.t.show(asks=[])
        return (f"The host relays from the table (a question or comment): \"{line}\". "
                f"The choices you offered were interrupted; answer briefly with narrate, then offer choices again.")


SAMPLE_MAPS = [
    {"title": "Storeroom", "rows": ["##############", "#....=...=...#", "#.o.........o#", "#....::......#",
                                    "#............#", "#..=......=..#", "######++######"],
     "party_start": ["G6", "H6", "F6", "I6", "E6", "J6"], "foe_start": ["C2", "L2", "G2", "D3", "K3"]},
    {"title": "Tide pools", "rows": ["................", "..~~~~....::....", ".~~~~~~.....o...", "..~~~~..T.......",
                                     "......=.....~~~.", "..o.........~~~.", "................"],
     "party_start": ["A7", "B7", "A6", "C7", "B6", "C6"], "foe_start": ["N1", "O2", "M3", "P1", "N4"]},
]


class ScriptedDM:
    """Plays the campaign without Claude, using the same tools. For tests and offline demos."""

    def __init__(self, table: Table, c: Campaign, state: CampaignState, log=print, use_grid: bool = True):
        self.t, self.c, self.s = table, c, state
        self.tools = Tools(table, c, state, use_grid)
        table.ask_dm = lambda q: f"The DM considers '{q}' and nods: you'll have to find out."

    def call(self, name, **kw):
        try:
            return self.tools.run(name, kw)
        except HostInput as h:
            self.tools.run("narrate", {"text": f"The DM considers: \"{h.line}\"", "title": "The DM"})
            return self.tools.run(name, kw)

    def run(self):
        self.call("narrate", text=self.c.data.get("intro", ""), title=self.c.title)
        scene = self.c.data["start"]
        steps = 0
        while scene and steps < 40 and not self.t.quit:
            steps += 1
            self.call("move_to_scene", scene=scene)
            sc = self.c.scene(scene)
            self.call("narrate", text=sc.get("read_aloud", ""), title=sc.get("title"))
            if sc.get("ending"):
                break
            for g in sc.get("goals", []) or []:
                self.call("complete_goal", id=g["id"])
            for sec in sc.get("secrets", []) or []:
                ch = random.choice(self.t.players).name if self.t.players else ""
                r = json.loads(self.call("ability_check", character=ch, skill="investigation", dc=12))
                if r.get("success"):
                    self.call("reveal_secret", id=sec["id"])
                    self.call("narrate", text=sec["text"])
            for e in sc.get("encounters", []) or []:
                if random.random() < 0.6:
                    self.call("start_combat", encounter=e["id"], map=SAMPLE_MAPS[len(self.s.fought) % 2])
                    if all(p.hero.hp <= 0 for p in self.t.players):
                        self.call("narrate", text="Darkness... you wake later, bruised but alive.")
                        for p in self.t.players:
                            p.hero.hp = 1
                            p.hero.remove("unconscious")
                            p.hero.death_saves = [0, 0]
                            p.hero.dead = False
            exits = [x for x in self.s.exits(self.c)]
            for x in exits:      # unlock exits the scripted party "earned"
                if not x["open"]:
                    if x["requires"] in [g["id"] for s2 in self.c.scenes.values() for g in s2.get("goals", []) or []]:
                        self.call("complete_goal", id=x["requires"])
                    else:
                        self.call("reveal_secret", id=x["requires"])
            exits = [x for x in self.s.exits(self.c) if x["open"]]
            labels = [x["label"] for x in exits] or ["Onward"]
            r = json.loads(self.call("offer_choices", prompt="Where now?", options=labels))
            pick = r.get("majority")
            nxt = [x["to"] for x in exits if x["label"] == pick]
            fwd = [x["to"] for x in exits if x["to"] not in self.s.visited]
            scene = (nxt[0] if nxt and (nxt[0] not in self.s.visited or not fwd) else (fwd[0] if fwd else (nxt or [None])[0]))
        self.call("end_adventure", outcome="success", epilogue=self.c.data.get("endings", {}).get("success", "The end."))
