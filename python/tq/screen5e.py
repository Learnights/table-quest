"""
TV screen for the 5e game. Reads the Table's view; the host console lives in the Terminal.

Keys on the TV window: F fullscreen, Space or Enter skip / continue, Esc quit.
"""
from __future__ import annotations

import math
import time

import pygame

from .screen import (BG, BLUE, DIM, GOLD, GREEN, INK, PANEL, RED, W, H, Screen)

CLASS_COL = {"Fighter": (120, 170, 255), "Rogue": (170, 120, 230), "Wizard": (255, 170, 80),
             "Cleric": (110, 220, 150)}
STATUS = {"thinking": ("...", DIM), "ready": ("READY", GREEN), "asking": ("? ASK", BLUE),
          "dying": ("DYING", RED), "stable": ("STABLE", GOLD), "dead": ("DEAD", RED)}
HEALTH_COL = {"unhurt": GREEN, "lightly hurt": (190, 230, 120), "bloodied": GOLD, "badly hurt": RED, "down": DIM}


class _Shim:
    """Lets the stage-1 Screen helpers run against the Table."""
    CPS = 45

    def __init__(self, table):
        self.t = table

    @property
    def quit(self):
        return self.t.quit

    @quit.setter
    def quit(self, v):
        self.t.quit = v


class Screen5e(Screen):
    def __init__(self, table, fullscreen=False, display=0):
        super().__init__(_Shim(table), fullscreen, display)
        self.t = table

    def frame(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.t.quit = True
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    self.t.quit = True
                elif e.key in (pygame.K_SPACE, pygame.K_RETURN, pygame.K_KP_ENTER):
                    self.t.go.set()
                elif e.key == pygame.K_f:
                    self.full = not self.full
                    try:
                        pygame.display.toggle_fullscreen()
                    except pygame.error:
                        pass
                    self.win = pygame.display.get_surface()
        self.draw5(self.t.snapshot())
        sw, sh = self.win.get_size()
        scale = min(sw / W, sh / H)
        out = pygame.transform.smoothscale(self.canvas, (int(W * scale), int(H * scale))) if scale != 1 else self.canvas
        self.win.fill((0, 0, 0))
        self.win.blit(out, ((sw - out.get_width()) // 2, (sh - out.get_height()) // 2))
        pygame.display.flip()
        self.clock.tick(30)

    # ------------------------------------------------------------ layout
    def draw5(self, v):
        c = self.canvas
        c.fill(BG)
        now = time.time()
        for x, y, b in self.stars:
            a = int(30 + 30 * b * (0.6 + 0.4 * math.sin(now * (0.5 + b) + x)))
            c.set_at((x, y), (a, a, a + 20))
        phase = v["phase"]
        if phase == "title":
            self.centered(v["title"], self.f_big, GOLD, 280)
            self.centered(v["subtitle"], self.f_text, INK, 350)
            self.centered("TABLE QUEST", self.f_small, DIM, 640)
            return
        if phase == "join":
            self.centered(v["title"], self.f_big, GOLD, 120)
            self.centered(v["text"], self.f_text, INK, 200)
            self.cards_row(v["party"], 300)
            self.centered(v["prompt"], self.f_small, DIM, 640)
            return
        if phase == "end":
            self.centered("THE END", self.f_huge, GOLD, 130)
            self.wrap_center(v["text"], self.f_text, INK, 240, 1000)
            self.cards_row(v["party"], 520)
            return
        gridmode = phase == "combat" and v.get("grid")
        top = pygame.Rect(16, 16, 808, 440 if gridmode else 300)
        pygame.draw.rect(c, PANEL, top, border_radius=14)
        if gridmode:
            self.grid_panel(v, top, now)
        elif phase == "combat" and v["foes"]:
            self.combat_panel(v, top, now)
        else:
            self.map5(v, top, now)
        # story
        box = pygame.Rect(16, 468, 808, 182) if gridmode else pygame.Rect(16, 328, 808, 322)
        pygame.draw.rect(c, PANEL, box, border_radius=14)
        self.text(v["title"], self.f_med if gridmode else self.f_title, GOLD, box.x + 20, box.y + 12)
        shown = v["text"]
        n = int((now - v["text_at"]) * 45)
        if n < len(shown):
            shown = shown[:n]
        y = box.y + 60
        if v["choices"]:
            y = self.wrap(shown, self.f_small, INK, box.x + 20, y, box.w - 40, max_lines=5)
            cy = y + 10
            self.choices_v(v, box.x + 20, cy, box.w - 40, box.bottom - 8 - cy)
        elif gridmode:
            self.wrap(shown, self.f_small, INK, box.x + 20, y - 6, box.w - 40, max_lines=4 if v.get("mech") else 5)
        else:
            self.wrap(shown, self.f_text, INK, box.x + 20, y, box.w - 40, max_lines=6 if v.get("mech") else 7)
        if v.get("mech"):     # the engine's plain result under the flavoured narration
            self.wrap(v["mech"], self.f_tiny, DIM, box.x + 20, box.bottom - 46, box.w - 40, max_lines=2)
        # prompt bar
        p = v["prompt"]
        if v["thinking"]:
            p = "The DM is thinking" + "." * (1 + int(now * 2) % 3)
        if v["timer_end"]:
            p += "   %d" % max(0, math.ceil(v["timer_end"] - now))
        self.text(p, self.f_med, BLUE if v["thinking"] else GOLD, 24, 664)
        if v["asks"]:
            self.text(", ".join(v["asks"]) + (" has" if len(v["asks"]) == 1 else " have") + " a question!",
                      self.f_med, BLUE, 520, 664)
        # right column
        self.party5(v["party"], pygame.Rect(840, 16, 424, 470))
        side = pygame.Rect(840, 498, 424, 152)
        pygame.draw.rect(c, PANEL, side, border_radius=14)
        yy = side.y + 10
        for line in v["log"][-6:]:
            yy = self.wrap(line, self.f_tiny, DIM, side.x + 12, yy, side.w - 24, max_lines=2)
            if yy > side.bottom - 18:
                break
        self.overlays5(v, now)

    def map5(self, v, r, now):
        m = v["map"]
        fake = type("V", (), {})()
        fake.places, fake.paths, fake.visited = m["places"], m["paths"], m["visited"]
        fake.place, fake.place_from, fake.moved_at = m["place"], m["from"], m["at"]
        self.map(fake, r, now)

    TERRAIN = {".": (44, 48, 62), "#": (16, 16, 24), "o": (44, 48, 62), "T": (40, 58, 44), "=": (44, 48, 62),
               "~": (40, 70, 110), ":": (70, 60, 48), "+": (90, 72, 50)}

    def grid_panel(self, v, r, now):
        """Battle map with A1 labels, terrain, tokens and the current hero's movement range."""
        c = self.canvas
        g = v["grid"]
        rows = g["rows"]
        h, w = len(rows), len(rows[0]) if rows else 0
        side = 230                                   # monster list on the right
        area = pygame.Rect(r.x + 30, r.y + 48, r.w - side - 44, r.h - 60)
        cell = max(12, min(area.w // max(1, w), area.h // max(1, h)))
        ox, oy = area.x, area.y
        self.text(f"{g.get('title') or 'Battle'}  -  round {v['round']}", self.f_small, RED, r.x + 14, r.y + 6)
        reach = {tuple(p) for p in g.get("reach", [])}
        for y, row in enumerate(rows):
            for x, t in enumerate(row):
                rc = pygame.Rect(ox + x * cell, oy + y * cell, cell, cell)
                pygame.draw.rect(c, self.TERRAIN.get(t, (44, 48, 62)), rc)
                if (x, y) in reach:
                    tint = pygame.Surface((cell, cell), pygame.SRCALPHA)
                    tint.fill((140, 220, 255, 34))
                    c.blit(tint, rc.topleft)
                if t == "#":
                    pygame.draw.rect(c, (70, 72, 90), rc, 1)
                elif t == "o":
                    pygame.draw.circle(c, (120, 120, 135), rc.center, cell * 0.38)
                elif t == "T":
                    pygame.draw.circle(c, (60, 120, 70), rc.center, cell * 0.42)
                    pygame.draw.circle(c, (90, 60, 40), rc.center, cell * 0.12)
                elif t == "=":
                    pygame.draw.rect(c, (150, 110, 70), (rc.x + 2, rc.centery - cell // 6, cell - 4, cell // 3))
                elif t == "~":
                    pygame.draw.arc(c, (110, 160, 220), (rc.x + 3, rc.y + cell // 3, cell - 6, cell // 3), 0.2, 2.9, 1)
                elif t == ":":
                    for k in range(3):
                        pygame.draw.circle(c, (120, 100, 80), (rc.x + 4 + k * cell // 3, rc.y + 4 + (k * 7) % (cell - 6)), 2)
                elif t == "+":
                    pygame.draw.rect(c, (140, 110, 70), rc, 2)
                pygame.draw.rect(c, (60, 64, 82), rc, 1)
        for x in range(w):
            s_ = self.f_tiny.render("ABCDEFGHIJKLMNOPQRSTUVWXYZ"[x], True, DIM)
            c.blit(s_, s_.get_rect(center=(ox + x * cell + cell // 2, oy - 10)))
        for y in range(h):
            s_ = self.f_tiny.render(str(y + 1), True, DIM)
            c.blit(s_, s_.get_rect(midright=(ox - 5, oy + y * cell + cell // 2)))
        for t in g["tokens"]:
            cx, cy = ox + t["x"] * cell + cell // 2, oy + t["y"] * cell + cell // 2
            rad = int(cell * 0.4)
            if t["side"] == "party":
                col = CLASS_COL.get(t["cls"], (200, 200, 220))
            else:
                col = (215, 80, 70)
            if t["down"]:
                col = (90, 90, 100)
            if t["turn"]:
                pulse = 2 + int(2 * (1 + math.sin(now * 6)))
                pygame.draw.circle(c, GOLD, (cx, cy), rad + pulse, 3)
            pygame.draw.circle(c, col, (cx, cy), rad)
            if t.get("hidden"):
                pygame.draw.circle(c, (230, 230, 240), (cx, cy), rad, 1)
            lab = self.f_tiny.render(t["label"], True, (15, 15, 25))
            c.blit(lab, lab.get_rect(center=(cx, cy)))
            if t["down"]:
                pygame.draw.line(c, RED, (cx - rad // 2, cy - rad // 2), (cx + rad // 2, cy + rad // 2), 2)
                pygame.draw.line(c, RED, (cx + rad // 2, cy - rad // 2), (cx - rad // 2, cy + rad // 2), 2)
        # monster list
        lx = r.right - side
        y = r.y + 34
        for f in v["foes"]:
            row = pygame.Rect(lx, y, side - 12, 28)
            pygame.draw.rect(c, (70, 50, 60) if f["turn"] else (48, 44, 62), row, border_radius=7)
            col = HEALTH_COL.get(f["health"], INK)
            self.text(f["name"][:16], self.f_small, INK if f["health"] != "down" else DIM, row.x + 8, row.y + 5)
            hw = self.f_tiny.render(f["health"], True, col)
            c.blit(hw, (row.right - hw.get_width() - 8, row.y + 8))
            y += 32
            if y > r.bottom - 60:
                break
        yy = r.bottom - 78
        self.text("ORDER", self.f_tiny, DIM, lx, yy)
        names = [n.split()[0] if len(n) > 10 else n for n in v["order"]]
        line, x0 = "", lx
        for i, n in enumerate(v["order"]):
            s_ = self.f_tiny.render(names[i], True, GOLD if n == v["turn"] else DIM)
            if x0 + s_.get_width() > r.right - 8:
                yy += 16
                x0 = lx
                if yy > r.bottom - 10:
                    break
            if x0 == lx:
                yy2 = yy + 16
            c.blit(s_, (x0, yy + 16))
            x0 += s_.get_width() + 8

    def combat_panel(self, v, r, now):
        c = self.canvas
        self.text(f"COMBAT  -  round {v['round']}", self.f_small, RED, r.x + 14, r.y + 10)
        foes = v["foes"]
        cols = 2 if len(foes) > 4 else 1
        w = (r.w - 28) // cols
        for i, f in enumerate(foes):
            x = r.x + 14 + (i // 6) * w if cols > 1 else r.x + 14
            y = r.y + 40 + (i % 6) * 40
            row = pygame.Rect(x, y, w - 10, 34)
            pygame.draw.rect(c, (70, 50, 60) if f["turn"] else (48, 44, 62), row, border_radius=8)
            col = HEALTH_COL.get(f["health"], INK)
            self.text(f["name"], self.f_med, INK if f["health"] != "down" else DIM, row.x + 10, row.y + 5)
            label = f["health"] + (("  " + ", ".join(f["conds"])) if f["conds"] else "")
            s = self.f_small.render(label, True, col)
            c.blit(s, (row.right - s.get_width() - 10, row.y + 8))
        # initiative strip
        x = r.x + 14
        y = r.bottom - 28
        self.text("ORDER:", self.f_tiny, DIM, x, y + 3)
        x += 66
        for n in v["order"]:
            col = GOLD if n == v["turn"] else DIM
            s = self.f_small.render(n.split()[0] if len(n) > 12 else n, True, col)
            if x + s.get_width() > r.right - 10:
                break
            c.blit(s, (x, y))
            x += s.get_width() + 14

    def choices_v(self, v, x, y, w, room):
        c = self.canvas
        n = max(1, len(v["choices"]))
        step = max(24, min(40, room // n))
        total = sum(v["votes"]) if v["votes"] else 0
        for i, label in enumerate(v["choices"]):
            row = pygame.Rect(x, y + i * step, w, step - 6)
            win = v["winner"] == i
            pygame.draw.rect(c, (60, 70, 100) if not win else (90, 120, 70), row, border_radius=8)
            if total and i < len(v["votes"]):
                pygame.draw.rect(c, (110, 140, 200) if not win else GREEN,
                                 (row.x, row.y, int(row.w * v["votes"][i] / total), row.h), border_radius=8)
            f = self.f_med if step >= 36 else self.f_small
            self.text(f"{'ABCDEFGH'[i]}.  {label}", f, INK, row.x + 12, row.y + (step - 30) // 2 + 3)
            if total and i < len(v["votes"]):
                self.text(str(v["votes"][i]), f, INK, row.right - 30, row.y + (step - 30) // 2 + 3)

    def party5(self, party, r):
        c = self.canvas
        pygame.draw.rect(c, PANEL, r, border_radius=14)
        self.text("THE PARTY", self.f_small, DIM, r.x + 14, r.y + 10)
        n = max(1, len(party))
        hh = min(72, (r.h - 44) // n)
        y = r.y + 38
        for h in party:
            self.card5(h, pygame.Rect(r.x + 10, y, r.w - 20, hh - 6))
            y += hh

    def card5(self, h, r):
        c = self.canvas
        cls = h["cls"].split()[1] if len(h["cls"].split()) > 1 else ""
        col = CLASS_COL.get(cls, (90, 90, 110))
        pygame.draw.rect(c, (64, 58, 40) if h["turn"] else (44, 48, 70), r, border_radius=10)
        pygame.draw.rect(c, col, (r.x, r.y, 8, r.h), border_radius=4)
        down = h["max_hp"] and h["hp"] <= 0
        room = r.w - 190
        name = h["name"]
        if self.f_med.size(name)[0] > room:
            name = name.split()[0]
        self.text(name, self.f_med, DIM if down else INK, r.x + 18, r.y + 5)
        sub = h["cls"] or ("controller " + h["tag"])
        if h["conds"]:
            sub += "   " + ", ".join(h["conds"])
        while self.f_tiny.size(sub)[0] > room and len(sub) > 4:
            sub = sub[:-2]
        self.text(sub, self.f_tiny, col if not h["conds"] else GOLD, r.x + 18, r.y + 31)
        if h["max_hp"]:
            self.bar(r.right - 150, r.y + 10, 100, 12, h["hp"], h["max_hp"], GREEN)
            self.text(f"{h['hp']}/{h['max_hp']}", self.f_tiny, DIM, r.right - 150, r.y + 26)
            self.text(f"AC {h['ac']}", self.f_small, INK, r.right - 44, r.y + 7)
            if h["slots"] and r.h > 52:
                self.text("slots " + " ".join(f"{k}:{v}" for k, v in sorted(h["slots"].items())),
                          self.f_tiny, DIM, r.right - 150, r.y + 44)
        st = STATUS.get(h["status"])
        if st:
            s = self.f_small.render(st[0], True, st[1])
            c.blit(s, (r.right - s.get_width() - 8, r.y + 28))

    def cards_row(self, party, y):
        n = len(party)
        if not n:
            return
        w = min(300, (W - 60) // n)
        x0 = (W - w * n) // 2
        for i, h in enumerate(party):
            self.card5(h, pygame.Rect(x0 + i * w + 5, y, w - 10, 64))

    def overlays5(self, v, now):
        fake = type("V", (), {})()
        fake.dice, fake.banner = v["dice"], v["banner"]
        if v["phase"] == "combat" and v.get("grid") and v["dice"] and now - v["dice"][3] < 2.2:
            # on the map screen the dice go in the story box, clear of the map and monster list
            who, val, sides, at, label = v["dice"]
            fake.dice = None
            box = pygame.Rect(0, 0, 200, 150)
            box.center = (705, 562)
            c = self.canvas
            age = now - at
            import random as _r
            shown = val if age > 0.6 else _r.randint(1, sides)
            col = GOLD if val == sides and age > 0.6 else (RED if val == 1 and age > 0.6 and sides == 20 else INK)
            pygame.draw.rect(c, (20, 22, 34), box, border_radius=18)
            pygame.draw.rect(c, col, box, 3, border_radius=18)
            self.centered_at(who, self.f_tiny, DIM, box.centerx, box.y + 16)
            self.centered_at(str(shown), self.f_big, col, box.centerx, box.centery + 2)
            if age > 0.6 and label:
                self.centered_at(label[:24], self.f_tiny, DIM, box.centerx, box.bottom - 16)
        self.overlays(fake, now)
