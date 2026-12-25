"""
Table Quest - talk to the handheld controllers through the hub.

    from handhelds import Hub
    hub = Hub()                      # finds the hub's USB port by itself
    players = hub.join("JOIN THE PARTY", "Press CENTER to join")
    hub.message(players[0], "HELLO", "Welcome, adventurer!", wait=True)
    pick = hub.choose(players[0], "WHAT NOW?", ["Sneak past", "Fight", "Talk"])
    roll = hub.roll(players[0], 20, title="STEALTH")
    answers = hub.choose_all(players, "VOTE", ["Left door", "Right door"], timeout=20)

Every method that asks a question waits for the answer (or a timeout) and
returns it. Controllers are identified by their MAC (12 hex digits).
Needs:  pip install pyserial
"""
from __future__ import annotations

import threading
import time
import unicodedata
from dataclasses import dataclass, field

import serial
import serial.tools.list_ports

# screen kinds (match tq_protocol.h)
WAIT, TEXT, CHOICE, DICE, LETTERS, NUMBER, BUZZER = range(7)
FLAG_ACK, FLAG_LOCK = 1, 2
# haptic patterns
NONE, BLIP, DOUBLE, LONG, TRIPLE, UP, DOWN, DICE_RATTLE, HEARTBEAT = range(9)

TITLE_MAX = 17      # characters in the top strip
TEXT_MAX = 219      # bytes of text per screen
LINE = 21           # characters per text line on the controller
ALL = "ALL"

_REPLACE = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-",
            "\u2014": "-", "\u2026": "...", "\u00d7": "x"}


def ascii_text(s: str) -> str:
    """The controller fonts are plain ASCII: swap curly quotes etc., drop the rest."""
    s = "".join(_REPLACE.get(c, c) for c in str(s))
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.replace("\t", " ")


@dataclass(eq=False)
class Controller:
    mac: str
    here: bool = False
    batt_mv: int = 0
    shown: int = 0
    name: str = ""
    last_seen: float = field(default_factory=time.time)

    @property
    def battery(self) -> int | None:
        return None if not self.batt_mv else max(0, min(100, (self.batt_mv - 3300) // 9))

    def __str__(self):
        return self.name or self.mac[-4:]


class Hub:
    def __init__(self, port: str | None = None, log=print):
        self.log = log
        self.controllers: dict[str, Controller] = {}
        self._lock = threading.Condition()
        self._seq_reply: list[tuple[str, int]] = []
        self._resp: dict[tuple[str, int], tuple[int, int]] = {}   # (mac, seq) -> (value, hub_ms)
        self._shown: set[tuple[str, int]] = set()
        self.hub_version = None
        self._stop = False
        candidates = [port] if port else self.candidate_ports()
        if not candidates:
            raise RuntimeError("No USB serial ports found. Is the hub plugged in?")
        tried = []
        for p in candidates:
            why = self._try_port(p)
            if why is None:
                break
            tried.append(f"{p}: {why}")
        else:
            raise RuntimeError("No Table Quest hub answered.\n  " + "\n  ".join(tried) +
                               "\nIs TQ_Hub flashed on it, and is the Arduino Serial Monitor closed?")
        self.port = p
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._send("HELLO")  # get the controller list
        self.log(f"Hub on {self.port}, firmware {self.hub_version}")

    def _try_port(self, port: str):
        """Open a port and ask HELLO a few times. None if a hub answered, else why not."""
        try:
            ser = serial.Serial(port, 115200, timeout=0.2)
        except (serial.SerialException, OSError) as e:
            return "busy" if "busy" in str(e).lower() else str(e)
        seen = []
        end = time.time() + 5
        last = 0.0
        buf = b""
        while time.time() < end:
            if time.time() - last > 0.7:  # the hub may still be starting up
                ser.write(b"HELLO\n")
                last = time.time()
            buf += ser.read(256)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("ascii", "ignore").strip()
                if line:
                    seen.append(line)
                if line.startswith("@HUB"):
                    self.ser = ser
                    self.hub_version = line.split("\t")[1] if "\t" in line else "?"
                    return None
        ser.close()
        if seen:
            return "answered, but not as a Table Quest hub (first line: %r)" % seen[0][:60]
        return "no answer"

    # ------------------------------------------------------------ connection
    @staticmethod
    def candidate_ports() -> list[str]:
        """Espressif USB devices first (the hub and the XIAOs), then any other USB serial."""
        ports = list(serial.tools.list_ports.comports())
        esp = [p.device for p in ports if p.vid == 0x303A]
        other = [p.device for p in ports if p.vid and p.vid != 0x303A]
        return esp + other

    def close(self):
        self._stop = True
        self.ser.close()

    def _send(self, *fields):
        line = "\t".join(str(f) for f in fields) + "\n"
        self.ser.write(line.encode("ascii", "ignore"))

    def _read_loop(self):
        buf = b""
        while not self._stop:
            try:
                chunk = self.ser.read(256)
            except (serial.SerialException, OSError):
                if not self._stop:
                    self.log("Lost the hub's USB connection")
                return
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                self._handle(raw.decode("ascii", "ignore").strip())

    def _handle(self, line: str):
        if not line.startswith("@"):
            return  # hub log text
        f = line.split("\t")
        kind = f[0]
        with self._lock:
            if kind == "@HUB":
                self.hub_version = f[1]
            elif kind == "@CTRL" and len(f) >= 5:
                c = self.controllers.get(f[1])
                if not c:
                    c = self.controllers[f[1]] = Controller(f[1])
                    self.log(f"Controller {f[1][-4:]} found")
                c.here, c.batt_mv, c.shown = f[2] == "1", int(f[3]), int(f[4])
                c.last_seen = time.time()
            elif kind == "@SEQ":
                self._seq_reply.append((f[1], int(f[2])))
            elif kind == "@SHOWN":
                self._shown.add((f[1], int(f[2])))
            elif kind == "@RESP":
                self._resp[(f[1], int(f[2]))] = (int(f[3]), int(f[4]))
            elif kind == "@ERR":
                self.log("Hub: " + " ".join(f[1:]))
            self._lock.notify_all()

    # ------------------------------------------------------------ low level
    def screen(self, mac: str | Controller, kind: int, title: str = "", text: str = "",
               buzz: int = NONE, flags: int = 0, a: int = 0, b: int = 0) -> int:
        """Put a screen on one controller (or ALL). Returns its sequence number."""
        mac = getattr(mac, "mac", mac)
        title = ascii_text(title)[:TITLE_MAX]
        text = ascii_text(text)
        body = text.encode()[:TEXT_MAX].decode().replace("\n", "\\n")
        with self._lock:
            self._seq_reply.clear()
            self._send("SCREEN", mac, kind, buzz, flags, a, b, title, body)
            ok = self._lock.wait_for(lambda: self._seq_reply, timeout=2)
            if not ok:
                raise RuntimeError("Hub didn't answer the SCREEN command")
            return self._seq_reply[-1][1]

    def answer(self, mac: str | Controller, seq: int):
        """Latest answer to a screen, or None."""
        r = self._resp.get((getattr(mac, "mac", mac), seq))
        return None if r is None else r[0]

    def answer_at(self, mac, seq):
        """Hub clock (ms) when the answer to a screen arrived, or None."""
        r = self._resp.get((getattr(mac, "mac", mac), seq))
        return None if r is None else r[1]

    def wait_answer(self, mac, seq, timeout=None):
        mac = getattr(mac, "mac", mac)
        with self._lock:
            self._lock.wait_for(lambda: (mac, seq) in self._resp, timeout=timeout)
            r = self._resp.get((mac, seq))
        return None if r is None else r[0]

    def buzz(self, mac: str | Controller, pattern: int = BLIP):
        self._send("BUZZ", getattr(mac, "mac", mac), pattern)

    def forget(self, mac):
        mac = getattr(mac, "mac", mac)
        self._send("FORGET", mac)
        self.controllers.pop(mac, None)

    def present(self) -> list[Controller]:
        return [c for c in self.controllers.values() if c.here]

    # ------------------------------------------------------------ friendly helpers
    def show(self, who, title, text="", buzz=NONE):
        """Show text with no answer expected. who = controller, list, or ALL."""
        for c in self._targets(who):
            self.screen(c, WAIT, title, text, buzz)

    def message(self, who, title, text, wait=False, buzz=NONE, timeout=None):
        """Show text; with wait=True, block until every target presses CENTER."""
        seqs = {c.mac: self.screen(c, TEXT, title, text, buzz, FLAG_ACK if wait else 0)
                for c in self._targets(who)}
        if wait:
            self._wait_all(seqs, timeout)

    def choose(self, who, title, options, timeout=None, lock=True, buzz=DOUBLE):
        """One player picks from a list. Returns the index, or None on timeout."""
        return self.choose_all([who], title, options, timeout, lock, buzz).get(self._mac(who))

    def choose_all(self, players, title, options, timeout=None, lock=False, buzz=DOUBLE,
                   wait_for_all=True):
        """Everyone picks at the same time. options = one list for all, or {player: list}.
        Players can change their minds until everyone has answered (lock=False).
        Returns {mac: index or None}."""
        seqs = {}
        for c in self._targets(players):
            opts = options.get(c.mac, options.get(c, [])) if isinstance(options, dict) else options
            text = "\n".join(ascii_text(o)[:LINE - 2] for o in opts)
            seqs[c.mac] = self.screen(c, CHOICE, title, text, buzz, FLAG_LOCK if lock else 0,
                                      a=timeout or 0)
        if wait_for_all:
            self._wait_all(seqs, timeout)
        return {m: self.answer(m, s) for m, s in seqs.items()}

    def roll(self, who, sides=20, count=1, title="ROLL", prompt="", timeout=None, buzz=HEARTBEAT):
        """The player pulls the trigger to roll. Returns the total (or None)."""
        seq = self.screen(who, DICE, title, prompt, buzz, FLAG_LOCK, a=sides, b=count)
        v = self.wait_answer(who, seq, timeout)
        if v is not None:
            time.sleep(0.2)
        return v

    def pick_letter(self, who, title, allowed="ABCDEFGHIJKLMNOPQRSTUVWXYZ", timeout=None,
                    buzz=DOUBLE):
        seq = self.screen(who, LETTERS, title, allowed, buzz, FLAG_LOCK)
        v = self.wait_answer(who, seq, timeout)
        return None if v is None else chr(v)

    def pick_number(self, who, title, prompt="", lo=0, hi=100, timeout=None, buzz=DOUBLE):
        seq = self.screen(who, NUMBER, title, prompt, buzz, FLAG_LOCK, a=lo, b=hi)
        return self.wait_answer(who, seq, timeout)

    def buzzer(self, players, title, text="", timeout=None):
        """Race: first trigger pull wins. Returns the winning mac (or None)."""
        seqs = {c.mac: self.screen(c, BUZZER, title, text, TRIPLE) for c in self._targets(players)}
        end = None if timeout is None else time.time() + timeout
        with self._lock:
            while True:
                hits = [(self._resp[(m, s)][1], m) for m, s in seqs.items() if (m, s) in self._resp]
                if hits:
                    return min(hits)[1]  # earliest by the hub's clock
                left = None if end is None else end - time.time()
                if left is not None and left <= 0:
                    return None
                self._lock.wait(timeout=left)

    def join(self, title="JOIN THE GAME", text="Press CENTER to join", count=None, timeout=None,
             wait_s=2.0):
        """Waits for controllers to appear, asks each to press CENTER, and returns
        the controllers in the order they joined (stops at `count`, a timeout,
        or once every present controller has joined)."""
        time.sleep(wait_s)  # let @CTRL reports arrive
        seqs = {c.mac: self.screen(c, TEXT, title, text, HEARTBEAT, FLAG_ACK) for c in self.present()}
        joined: list[str] = []
        end = None if timeout is None else time.time() + timeout
        with self._lock:
            while True:
                for c in list(self.controllers.values()):  # late arrivals
                    if c.here and c.mac not in seqs:
                        self._lock.release()
                        try:
                            seqs[c.mac] = self.screen(c, TEXT, title, text, HEARTBEAT, FLAG_ACK)
                        finally:
                            self._lock.acquire()
                order = sorted((self._resp[(m, s)][1], m) for m, s in seqs.items() if (m, s) in self._resp)
                joined = [m for _, m in order]
                if count and len(joined) >= count:
                    break
                if not count and seqs and len(joined) == len(seqs):
                    break
                left = None if end is None else end - time.time()
                if left is not None and left <= 0:
                    break
                self._lock.wait(timeout=0.5 if left is None else min(0.5, left))
        players = [self.controllers[m] for m in joined]
        for i, p in enumerate(players):
            if not p.name:
                p.name = f"P{i + 1}"
        return players

    # ------------------------------------------------------------ internals
    def _mac(self, who):
        return getattr(who, "mac", who)

    def _targets(self, who) -> list[Controller]:
        if who == ALL:
            return self.present()
        if isinstance(who, (list, tuple, set)):
            return [self._as_ctrl(w) for w in who]
        return [self._as_ctrl(who)]

    def _as_ctrl(self, w) -> Controller:
        if isinstance(w, Controller):
            return w
        return self.controllers.setdefault(w, Controller(w))

    def _wait_all(self, seqs: dict[str, int], timeout):
        with self._lock:
            self._lock.wait_for(lambda: all((m, s) in self._resp for m, s in seqs.items()),
                                timeout=timeout)
