"""Optional read-aloud narration. Mac: the built-in 'say'. Windows/Linux: pyttsx3 if installed."""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading


class Voice:
    def __init__(self, enabled: bool = False, rate: int = 175, name: str = ""):
        self.enabled = enabled
        self.rate = rate
        self.name = name
        self._proc = None
        self._thread = None
        self._engine = None
        if enabled and sys.platform != "darwin":
            try:
                import pyttsx3
                self._engine = pyttsx3.init()
                self._engine.setProperty("rate", rate)
            except Exception:
                print("Voice: install pyttsx3 for read-aloud on this computer (pip install pyttsx3)")
                self.enabled = False
        if enabled and sys.platform == "darwin" and not shutil.which("say"):
            self.enabled = False

    def say(self, text: str):
        if not self.enabled or not text:
            return
        self.stop()
        if sys.platform == "darwin":
            cmd = ["say", "-r", str(self.rate)] + (["-v", self.name] if self.name else []) + [text]
            self._proc = subprocess.Popen(cmd)
        elif self._engine:
            def run():
                self._engine.say(text)
                self._engine.runAndWait()
            self._thread = threading.Thread(target=run, daemon=True)
            self._thread.start()

    def busy(self) -> bool:
        if self._proc is not None:
            return self._proc.poll() is None
        if self._thread is not None:
            return self._thread.is_alive()
        return False

    def stop(self):
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None
