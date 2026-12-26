"""
The TV screen (pygame). Draws whatever the game thread put in State.

Keys:  F fullscreen   Space skip narration   Enter start / close a vote
       Tab open the host console (type, Enter sends; Esc closes)   Esc quit
"""
from __future__ import annotations

import math
import random
import time

import pygame

W, H = 1280, 720
BG = (18, 20, 32)
PANEL = (30, 34, 52)
INK = (236, 232, 220)
DIM = (140, 140, 160)
GOLD = (255, 214, 102)
GREEN = (120, 230, 140)
RED = (255, 120, 110)
BLUE = (120, 200, 255)
CLASS_COL = {"Knight": (120, 170, 255), "Rogue": (170, 120, 230), "Wizard": (255, 170, 80),
             "Healer": (110, 220, 150)}
STATUS = {"thinking": ("...", DIM), "ready": ("READY", GREEN), "turn": ("TURN", GOLD),
          "ko": ("KO", RED), "rolling": ("ROLL!", GOLD), "asking": ("? ASK", BLUE)}


class Screen:
    def __init__(self, state, fullscreen=False, display=0):
        pygame.init()
        pygame.display.set_caption("Table Quest")
        flags = pygame.RESIZABLE | (pygame.FULLSCREEN if fullscreen else 0)
        n = pygame.display.get_num_displays()
        self.display = display if 0 <= display < n else 0
        if display >= n:
            print(f"Only {n} display(s) found - using display 0. Is the TV plugged in and set to extend?"
                  " (Or drag the window onto the TV and press F.)")
        self.win = pygame.display.set_mode((W, H) if not fullscreen else (0, 0), flags,
                                           display=self.display)
        self.canvas = pygame.Surface((W, H))
        self.st = state
        self.full = fullscreen
        f = lambda s, b=False: pygame.font.Font(None, s) if not b else _bold(s)
        self.f_huge, self.f_big, self.f_title = f(110), f(64), f(48)
        self.f_text, self.f_med, self.f_small, self.f_tiny = f(36), f(30), f(24), f(20)
        self.clock = pygame.time.Clock()
        rnd = random.Random(7)
        self.stars = [(rnd.randrange(W), rnd.randrange(H), rnd.random()) for _ in range(120)]
        self.fog = [(rnd.randrange(820), rnd.randrange(360), rnd.randrange(30, 80)) for _ in range(60)]

    # ------------------------------------------------------------ main loop (main thread)
    def frame(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.st.quit = True
            elif e.type == pygame.KEYDOWN:
                self.key(e)
        v = self.st.snapshot()
        self.draw(v)
        sw, sh = self.win.get_size()
        scale = min(sw / W, sh / H)
        out = pygame.transform.smoothscale(self.canvas, (int(W * scale), int(H * scale))) \
            if scale != 1 else self.canvas
        self.win.fill((0, 0, 0))
        self.win.blit(out, ((sw - out.get_width()) // 2, (sh - out.get_height()) // 2))
        pygame.display.flip()
        self.clock.tick(30)

    def key(self, e):
        st = self.st
        if st.v.console_open:
            if e.key == pygame.K_ESCAPE or e.key == pygame.K_TAB:
                st.update(console_open=False)
            elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                line = st.v.console_text.strip()
                st.update(console_text="")
                if line:
                    st.commands.put(line)
                else:
                    st.go.set()
            elif e.key == pygame.K_BACKSPACE:
                st.update(console_text=st.v.console_text[:-1])
            elif e.unicode and e.unicode.isprintable():
                st.update(console_text=(st.v.console_text + e.unicode)[:140])
            return
        if e.key == pygame.K_ESCAPE:
            st.quit = True
        elif e.key == pygame.K_TAB:
            st.update(console_open=True)
        elif e.key == pygame.K_f:
            # fullscreen on whichever screen the window is on now (drag it to the TV first)
            self.full = not self.full
            try:
                pygame.display.toggle_fullscreen()
            except pygame.error:
                pygame.display.set_mode((0, 0) if self.full else (W, H),
                                        pygame.RESIZABLE | (pygame.FULLSCREEN if self.full else 0),
                                        display=self.display)
            self.win = pygame.display.get_surface()
        elif e.key == pygame.K_SPACE:
            st.skip.set()
        elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            st.go.set()

    # ------------------------------------------------------------ drawing
    def draw(self, v):
        c = self.canvas
        c.fill(BG)
        now = time.time()
        for x, y, b in self.stars:
            a = int(40 + 40 * b * (0.6 + 0.4 * math.sin(now * (0.5 + b) + x)))
            c.set_at((x, y), (a, a, a + 20))
        if v.phase == "title":
            self.centered(v.title, self.f_big, GOLD, 260)
            self.centered(v.subtitle, self.f_text, INK, 340)
            self.centered("TABLE QUEST", self.f_small, DIM, 640)
        elif v.phase == "join":
            self.centered(v.title, self.f_big, GOLD, 120)
            self.centered(v.text, self.f_text, INK, 200)
            self.party_row(v.heroes, 300)
            self.centered(v.prompt, self.f_small, DIM, 640)
        elif v.phase == "end":
            self.centered(v.title, self.f_huge, GOLD, 110)
            y = self.wrap_center(v.text, self.f_text, INK, 210, 1000)
            for i, line in enumerate(v.summary):
                self.centered(line, self.f_med, BLUE, y + 40 + i * 40)
            self.party_row(v.heroes, 520)
        else:
            self.play(v, now)
        self.overlays(v, now)
        self.console(v)

    def play(self, v, now):
        c = self.canvas
        top = pygame.Rect(16, 16, 808, 340)
        pygame.draw.rect(c, PANEL, top, border_radius=14)
        if v.mode == "battle" and v.monster:
            self.battle(v, top, now)
        else:
            self.map(v, top, now)
        # story panel
        box = pygame.Rect(16, 368, 808, 280)
        pygame.draw.rect(c, PANEL, box, border_radius=14)
        self.text(v.title, self.f_title, GOLD, box.x + 20, box.y + 14)
        shown = v.text
        n = int((now - v.text_at) * self.st.CPS)
        if n < len(shown):
            shown = shown[:n]
        y = box.y + 62
        if v.choices:
            y = self.wrap(shown, self.f_small, INK, box.x + 20, y, box.w - 40, max_lines=4)
            cy = max(y + 8, box.y + 150)
            self.choices(v, box.x + 20, cy, box.w - 40, box.bottom - 8 - cy)
        else:
            self.wrap(shown, self.f_text, INK, box.x + 20, y, box.w - 40, max_lines=6)
        # prompt bar
        if v.prompt:
            p = v.prompt
            if v.timer_end:
                p += "   %d" % max(0, math.ceil(v.timer_end - now))
            self.text(p, self.f_med, GOLD, 24, 662)
        # right column
        self.party_column(v, pygame.Rect(840, 16, 424, 420))
        side = pygame.Rect(840, 448, 424, 200)
        pygame.draw.rect(c, PANEL, side, border_radius=14)
        y = side.y + 10
        for line in v.questions:
            col = BLUE if line.startswith(("Q:", "DM:")) or "question" in line else DIM
            y = self.wrap(line, self.f_small, col, side.x + 14, y, side.w - 28, max_lines=2) + 2
        y = max(y + 4, side.y + 10)
        for line in list(v.log)[-max(1, (side.bottom - y) // 22):]:
            if y > side.bottom - 22:
                break
            self.text(line[:52], self.f_tiny, DIM, side.x + 14, y)
            y += 22
        self.text("Tab: host console", self.f_tiny, (90, 90, 110), 1110, 690)

    # ------------------------------------------------------------ map
    def map(self, v, r, now):
        c = self.canvas
        places = v.places or {}
        if not places:
            return

        def pos(name):
            x, y = places.get(name, (50, 50))
            return (r.x + 50 + (r.w - 100) * x / 100, r.y + 40 + (r.h - 80) * y / 100)

        visited = set(v.visited)
        known = set(visited)
        for a, b in v.paths:
            if a in visited or b in visited:
                known.update((a, b))
        # fog
        fog = pygame.Surface((r.w, r.h), pygame.SRCALPHA)
        for fx, fy, fr in self.fog:
            fog_col = (60, 64, 90, 40)
            pygame.draw.circle(fog, fog_col, (fx, int(fy + 4 * math.sin(now * 0.3 + fx))), fr)
        c.blit(fog, r.topleft)
        # paths
        for a, b in v.paths:
            if a in known and b in known:
                pa, pb = pos(a), pos(b)
                lit = a in visited and b in visited
                self.dotted(pa, pb, (200, 180, 120) if lit else (80, 80, 100), 3 if lit else 2)
        # places
        for name in places:
            if name not in known:
                continue
            p = pos(name)
            if name in visited:
                pygame.draw.circle(c, (70, 110, 80) if name != v.place else (110, 160, 90), p, 22)
                pygame.draw.circle(c, (200, 220, 160), p, 22, 2)
                lab = self.f_small.render(name, True, INK)
            else:
                pygame.draw.circle(c, (50, 52, 70), p, 18)
                q = self.f_med.render("?", True, DIM)
                c.blit(q, q.get_rect(center=p))
                lab = self.f_tiny.render("???", True, DIM)
            c.blit(lab, lab.get_rect(midtop=(p[0], p[1] + 26)))
        # party token
        if v.place:
            t = min(1.0, (now - v.moved_at) / 1.8) if v.place_from else 1.0
            t = t * t * (3 - 2 * t)
            a = pos(v.place_from) if v.place_from else pos(v.place)
            b = pos(v.place)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            bob = 4 * math.sin(now * 4) if t >= 1 else -10 * math.sin(t * math.pi)
            pygame.draw.ellipse(c, (25, 30, 25), (int(x) - 10, int(y) - 4, 20, 8))
            pygame.draw.circle(c, GOLD, (int(x), int(y + bob) - 30), 13)
            pygame.draw.polygon(c, GOLD, [(x - 10, y + bob - 22), (x + 10, y + bob - 22), (x, y + bob - 4)])
            star = self.f_tiny.render("PARTY", True, (40, 30, 10))
            c.blit(star, star.get_rect(center=(x, y + bob - 30)))
        self.text(v.place, self.f_small, DIM, r.x + 14, r.y + 10)

    def dotted(self, a, b, col, w):
        dist = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(dist / 14))
        for i in range(n):
            if i % 2:
                continue
            t0, t1 = i / n, (i + 1) / n
            pygame.draw.line(self.canvas, col, (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0),
                             (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1), w)

    # ------------------------------------------------------------ battle
    def battle(self, v, r, now):
        c = self.canvas
        name, hp, mx = v.monster
        hit = v.hit if v.hit and now - v.hit[1] < 0.6 else None
        # ground
        pygame.draw.ellipse(c, (40, 46, 40), (r.x + 30, r.y + 220, r.w - 60, 100))
        # monster
        mx_, my_ = r.x + r.w * 0.72, r.y + 170
        shake = 8 * math.sin(now * 60) if hit and hit[0] == "monster" else 0
        col = (255, 255, 255) if hit and hit[0] == "monster" and int(now * 20) % 2 else (150, 90, 160)
        if hp <= 0:
            col = (70, 60, 70)
        breathe = 4 * math.sin(now * 2)
        body = pygame.Rect(0, 0, 170, 150 + breathe)
        body.center = (mx_ + shake, my_)
        pygame.draw.ellipse(c, col, body)
        for ex in (-35, 35):
            pygame.draw.circle(c, (255, 255, 230), (int(mx_ + ex + shake), int(my_ - 25)), 16)
            pygame.draw.circle(c, (20, 20, 20), (int(mx_ + ex + shake - 4), int(my_ - 22)), 7)
        pygame.draw.arc(c, (40, 20, 40), (mx_ - 40 + shake, my_ + 5, 80, 40), math.pi, 2 * math.pi, 4)
        self.bar(r.x + r.w * 0.72 - 120, r.y + 18, 240, 18, hp, mx, RED)
        lab = self.f_med.render(name, True, INK)
        c.blit(lab, lab.get_rect(midtop=(mx_, r.y + 42)))
        # heroes in a line on the left
        heroes = v.heroes
        for i, h in enumerate(heroes):
            hx = r.x + 60 + (i % 3) * 95
            hy = r.y + 120 + (i // 3) * 110
            hs = 6 * math.sin(now * 60) if hit and hit[0] == h.name else 0
            colh = CLASS_COL.get(h.cls, INK) if h.hp > 0 else (70, 70, 80)
            if h.status == "turn":
                pygame.draw.circle(c, GOLD, (int(hx + hs), int(hy)), 34, 3)
            pygame.draw.circle(c, colh, (int(hx + hs), int(hy)), 28)
            ini = self.f_med.render(h.name[:1], True, (20, 20, 30))
            c.blit(ini, ini.get_rect(center=(hx + hs, hy)))
            nm = self.f_tiny.render(h.name, True, INK)
            c.blit(nm, nm.get_rect(midtop=(hx, hy + 32)))
            self.bar(hx - 30, hy + 52, 60, 6, h.hp, h.max_hp, GREEN)
        # initiative strip
        if v.initiative:
            x = r.x + 14
            self.text("ORDER:", self.f_tiny, DIM, x, r.bottom - 26)
            x += 70
            for n in v.initiative:
                col = GOLD if n == v.turn else DIM
                s = self.f_small.render(n, True, col)
                if x + s.get_width() > r.right - 10:
                    break
                c.blit(s, (x, r.bottom - 28))
                x += s.get_width() + 16

    # ------------------------------------------------------------ pieces
    def choices(self, v, x, y, w, room=999):
        c = self.canvas
        step = max(26, min(40, room // max(1, len(v.choices))))
        total = max(1, sum(v.votes)) if v.votes else 0
        for i, label in enumerate(v.choices):
            row = pygame.Rect(x, y + i * step, w, step - 6)
            win = v.winner == i
            pygame.draw.rect(c, (60, 70, 100) if not win else (90, 120, 70), row, border_radius=8)
            if v.votes and i < len(v.votes) and total:
                frac = v.votes[i] / total
                pygame.draw.rect(c, (110, 140, 200) if not win else GREEN,
                                 (row.x, row.y, int(row.w * frac), row.h), border_radius=8)
            self.text(f"{i + 1}. {label}", self.f_med if step >= 36 else self.f_small, INK, row.x + 12, row.y + (step - 30) // 2 + 3)
            if v.votes and i < len(v.votes):
                self.text(str(v.votes[i]), self.f_med, INK, row.right - 34, row.y + 6)

    def party_column(self, v, r):
        c = self.canvas
        pygame.draw.rect(c, PANEL, r, border_radius=14)
        self.text("THE PARTY", self.f_small, DIM, r.x + 14, r.y + 10)
        y = r.y + 38
        hh = min(62, (r.h - 44) // max(1, len(v.heroes)))
        for h in v.heroes:
            self.hero_card(h, pygame.Rect(r.x + 10, y, r.w - 20, hh - 6))
            y += hh

    def hero_card(self, h, r):
        c = self.canvas
        col = CLASS_COL.get(h.cls, (90, 90, 110))
        pygame.draw.rect(c, (44, 48, 70), r, border_radius=10)
        pygame.draw.rect(c, col, (r.x, r.y, 8, r.h), border_radius=4)
        self.text(h.name, self.f_med, INK if h.hp or not h.max_hp else DIM, r.x + 18, r.y + 6)
        if h.cls:
            self.text(h.cls + ("  *%d" % h.items if h.items else ""), self.f_tiny, col, r.x + 18, r.y + 32)
        elif h.tag:
            self.text("controller " + h.tag, self.f_tiny, DIM, r.x + 18, r.y + 32)
        if h.max_hp and r.w >= 340:
            self.bar(r.x + 190, r.y + 14, 120, 14, h.hp, h.max_hp, GREEN)
            self.text(f"{h.hp}/{h.max_hp}", self.f_tiny, DIM, r.x + 190, r.y + 32)
        elif h.max_hp:
            self.bar(r.x + 18, r.bottom - 9, r.w - 36, 5, h.hp, h.max_hp, GREEN)
        if h.status in STATUS:
            t, col2 = STATUS[h.status]
            s = self.f_small.render(t, True, col2)
            c.blit(s, (r.right - s.get_width() - 10, r.y + 10))

    def party_row(self, heroes, y):
        n = len(heroes)
        if not n:
            return
        w = min(260, (W - 80) // n)
        x0 = (W - w * n) // 2
        for i, h in enumerate(heroes):
            self.hero_card(h, pygame.Rect(x0 + i * w + 6, y, w - 12, 60))

    def bar(self, x, y, w, h, val, mx, col):
        pygame.draw.rect(self.canvas, (60, 30, 30), (x, y, w, h), border_radius=h // 2)
        if mx:
            frac = max(0.0, min(1.0, val / mx))
            if frac < 0.34:
                col = RED
            pygame.draw.rect(self.canvas, col, (x, y, int(w * frac), h), border_radius=h // 2)

    def overlays(self, v, now):
        c = self.canvas
        if v.dice and now - v.dice[3] < 2.2:
            who, val, sides, at, label = v.dice
            age = now - at
            shown = val if age > 0.6 else random.randint(1, sides)
            box = pygame.Rect(0, 0, 260, 200)
            box.center = (690, 520)
            pygame.draw.rect(c, (20, 22, 34), box, border_radius=20)
            col = GOLD if val == sides and age > 0.6 else (RED if val == 1 and age > 0.6 and sides == 20 else INK)
            pygame.draw.rect(c, col, box, 3, border_radius=20)
            self.centered_at(who, self.f_small, DIM, box.centerx, box.y + 22)
            self.centered_at(str(shown), self.f_huge, col, box.centerx, box.centery + 4)
            if age > 0.6 and label:
                self.centered_at(label, self.f_tiny, DIM, box.centerx, box.bottom - 24)
        if v.banner and now - v.banner[1] < 2.6:
            text, at, col = v.banner
            age = now - at
            pop = min(1.0, age * 6)
            s = self.f_title.render(text, True, col)
            s = pygame.transform.rotozoom(s, 0, 0.6 + 0.4 * pop)
            back = pygame.Rect(0, 0, s.get_width() + 50, s.get_height() + 24)
            back.center = (416, 330)
            pygame.draw.rect(c, (12, 12, 20), back, border_radius=16)
            pygame.draw.rect(c, col, back, 3, border_radius=16)
            c.blit(s, s.get_rect(center=back.center))

    def console(self, v):
        if not v.console_open:
            return
        c = self.canvas
        r = pygame.Rect(16, 610, W - 32, 96)
        pygame.draw.rect(c, (8, 8, 14), r, border_radius=10)
        pygame.draw.rect(c, BLUE, r, 2, border_radius=10)
        self.text("HOST CONSOLE  - type a player's question, or /say /add /go /note /continue /help."
                  "  Enter on empty = close vote.  Esc = hide", self.f_tiny, DIM, r.x + 12, r.y + 10)
        cursor = "_" if int(time.time() * 2) % 2 else " "
        self.text("> " + v.console_text + cursor, self.f_text, INK, r.x + 12, r.y + 44)

    # ------------------------------------------------------------ text helpers
    def text(self, s, font, col, x, y):
        if s:
            self.canvas.blit(font.render(s, True, col), (x, y))

    def centered(self, s, font, col, y):
        self.centered_at(s, font, col, W // 2, y)

    def centered_at(self, s, font, col, x, y):
        if s:
            img = font.render(s, True, col)
            self.canvas.blit(img, img.get_rect(center=(x, y)))

    def lines(self, s, font, w):
        out = []
        for para in (s or "").split("\n"):
            line = ""
            for word in para.split():
                t = (line + " " + word).strip()
                if font.size(t)[0] > w and line:
                    out.append(line)
                    line = word
                else:
                    line = t
            out.append(line)
        return out

    def wrap(self, s, font, col, x, y, w, max_lines=99):
        ls = self.lines(s, font, w)
        if len(ls) > max_lines:      # keep the newest lines while it types
            ls = ls[-max_lines:]
        for line in ls:
            self.text(line, font, col, x, y)
            y += font.get_linesize()
        return y

    def wrap_center(self, s, font, col, y, w):
        for line in self.lines(s, font, w):
            self.centered(line, font, col, y)
            y += font.get_linesize()
        return y

    def save(self, path):
        pygame.image.save(self.canvas, path)


def _bold(size):
    f = pygame.font.Font(None, size)
    f.set_bold(True)
    return f
