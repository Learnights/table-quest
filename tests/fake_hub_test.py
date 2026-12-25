"""Runs python/demo.py against a simulated hub with 3 controllers (no hardware)."""
import queue, random, runpy, sys, threading, time, types, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import serial, serial.tools.list_ports

MACS = ["AABBCC000001", "AABBCC000002", "AABBCC000003"]

class FakeHub:
    def __init__(self, *a, **k):
        self.out = queue.Queue(); self.t0 = time.time(); self.lines = []
    def ms(self): return int((time.time() - self.t0) * 1000)
    def emit(self, s, delay=0):
        threading.Timer(delay, lambda: self.out.put((s + "\n").encode())).start()
    def write(self, data):
        for line in data.decode().splitlines():
            self.lines.append(line); f = line.split("\t")
            if f[0] == "HELLO":
                self.emit("[log] not a machine line")
                self.emit("@HUB\t1\t1")
                for m in MACS: self.emit(f"@CTRL\t{m}\t1\t3900\t0")
            elif f[0] == "SCREEN":
                seq = random.randint(1, 60000); targets = MACS if f[1] == "ALL" else [f[1]]
                self.emit(f"@SEQ\t{f[1]}\t{seq}")
                kind, flags, a, b, text = int(f[2]), int(f[4]), int(f[5]), int(f[6]), f[8].replace("\\n", "\n")
                assert "\t" not in text and len(f[7]) <= 17, line
                for m in targets:
                    d = random.uniform(0.05, 0.3)
                    self.emit(f"@SHOWN\t{m}\t{seq}", d)
                    v = None
                    if kind == 1 and flags & 1: v = 1
                    elif kind == 2: v = random.randrange(len(text.split("\n")))
                    elif kind == 3: v = sum(random.randint(1, a) for _ in range(max(1, b)))
                    elif kind == 4: v = ord(random.choice(text))
                    elif kind == 5: v = random.randint(a, b)
                    elif kind == 6: v = 1
                    if v is not None:
                        dd = d + random.uniform(0.1, 0.5)
                        threading.Timer(dd, lambda m=m, v=v, s=seq: self.out.put(f"@RESP\t{m}\t{s}\t{v}\t{self.ms()}\n".encode())).start()
    def read(self, n):
        try: return self.out.get(timeout=0.2)
        except queue.Empty: return b""
    def close(self): pass

serial.Serial = FakeHub
serial.tools.list_ports.comports = lambda: [types.SimpleNamespace(vid=0x303A, device="FAKE0")]
_sleep = time.sleep
time.sleep = lambda s: _sleep(min(s, 0.2))
runpy.run_path(os.path.join(os.path.dirname(__file__), "..", "python", "demo.py"), run_name="__main__")
