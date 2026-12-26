"""
Combat flavour: turns engine results into narration with a fast Claude model.

"Kaela hits Giant Crab 2 with Scimitar: 17+5 = 22. 9 damage (9 slashing)."
  -> "Kaela's scimitar comes down in an arc of sea spray and cracks the crab's shell..."

The engine line stays on screen in small type, so the numbers are always visible.
"""
from __future__ import annotations

import re
import threading

MODEL = "claude-haiku-5-5"

SYSTEM = """You narrate single moments of a fifth-edition fantasy combat for players at a table.
You get one game result (with the dice numbers) and context. Rewrite it as vivid narration.
Rules:
- Never change what happened: who hit or missed, who fell, roughly how hard. Don't add new wounds
  to anyone except the target, don't invent extra attacks, don't mention dice or numbers.
- Use concrete sensory detail that fits the weapon or spell, the creature and the place.
- Match how hurt the target is now (barely scratched, bloodied, falling).
- {length}
- Present tense. Names as given. No quotation marks around the whole thing. Plain text only.
Tone of this game: {tone}"""

SHORT = "One short sentence, at most 25 words."
LONG = "Two or three sentences, at most 70 words. Make it cinematic."

KEY = re.compile(r"CRITS|drops to 0|defeated|dies|falls unconscious|casts [^.]*\..*damage|sneak attack|"
                 r"natural 20|Topple:|Relentless|undead fortitude", re.I)
ACTION = re.compile(r" (hits|CRITS|attacks|casts|hurls|takes the Dodge|disengages|catches a Second Wind|"
                    r"falls back|Opportunity attack|uses )", re.I)


class Flavor:
    def __init__(self, mode: str = "key", tone: str = "", place: str = "", client=None, model=MODEL, log=None):
        self.mode = mode
        self.tone = tone or "heroic fantasy"
        self.place = place
        self.model = model
        self.log = log or (lambda s: None)
        self.client = client
        if client is None and mode != "off":
            try:
                import anthropic
                self.client = anthropic.Anthropic()
            except Exception as e:
                self.log(f"[flavor off: {e}]")
                self.mode = "off"
        self.used = {"in": 0, "out": 0}

    def wants(self, line: str) -> bool:
        if self.mode == "off" or not ACTION.search(line):
            return False
        return self.mode == "all" or bool(KEY.search(line))

    def describe(self, line: str, context: str = "", timeout: float = 4.0) -> str | None:
        """Return flavoured text, or None if it takes too long or fails (the plain line is used)."""
        big = bool(KEY.search(line))
        system = SYSTEM.format(length=LONG if big else SHORT, tone=self.tone)
        prompt = f"Place: {self.place or 'unknown'}\nContext: {context}\nResult: {line}"
        box = {}

        def call():
            try:
                r = self.client.messages.create(model=self.model, max_tokens=200 if big else 80, system=system,
                                                messages=[{"role": "user", "content": prompt}])
                self.used["in"] += r.usage.input_tokens
                self.used["out"] += r.usage.output_tokens
                box["text"] = "".join(getattr(b, "text", "") for b in r.content).strip()
            except Exception as e:
                box["err"] = f"{type(e).__name__}: {e}"

        th = threading.Thread(target=call, daemon=True)
        th.start()
        th.join(timeout)
        if "err" in box:
            self.log(f"[flavor] {box['err']}")
        text = box.get("text")
        return text.strip('"') if text else None
