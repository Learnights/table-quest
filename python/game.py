#!/usr/bin/env python3
"""
TABLE QUEST - the sit-down adventure game for the handhelds.

    python3 game.py                       play with the hub plugged in
    python3 game.py --sim 4               try it without hardware (4 pretend players)
    python3 game.py adventures/other.yaml play a different adventure
    python3 game.py --voice               read the story aloud
    python3 game.py --full                start fullscreen (F toggles)
    python3 game.py --display 1 --full    fullscreen on the TV (Mac set to extend displays)

On the TV window:  Space skips narration, Enter starts / closes a vote,
Tab opens the host console for questions and DM commands (/help).
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from tq.adventure import load            # noqa: E402
from tq.runner import Game               # noqa: E402
from tq.state import State               # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Table Quest")
    ap.add_argument("adventure", nargs="?", default=os.path.join(HERE, "..", "adventures", "goblin_king.yaml"))
    ap.add_argument("--sim", type=int, metavar="N", help="pretend hub with N players")
    ap.add_argument("--port", help="serial port of the hub (normally found automatically)")
    ap.add_argument("--voice", action="store_true", help="read the story aloud")
    ap.add_argument("--full", action="store_true", help="start fullscreen")
    ap.add_argument("--display", type=int, default=0, help="which screen: 0 = main, 1 = the TV (extended)")
    ap.add_argument("--fast", type=float, default=1.0, help=argparse.SUPPRESS)  # test speed-up
    ap.add_argument("--shots", help=argparse.SUPPRESS)                          # test screenshots
    ap.add_argument("--quit-after", type=float, help=argparse.SUPPRESS)
    args = ap.parse_args()

    adv = load(args.adventure)
    st = State()
    log = lambda m: st.log(m) or print(m)

    if args.sim:
        from tq.simhub import SimHub
        hub = SimHub(args.sim, speed=args.fast, log=print)
    else:
        from handhelds import Hub
        hub = Hub(args.port, log=print)

    voice = None
    if args.voice:
        from tq.voice import Voice
        voice = Voice(True)

    from tq.screen import Screen
    screen = Screen(st, fullscreen=args.full, display=args.display)
    game = Game(hub, st, adv, voice=voice, pace=args.fast, log=log)
    errors = []

    def run():
        try:
            game.run()
        except Exception:
            errors.append(traceback.format_exc())
            st.quit = True

    t = threading.Thread(target=run, daemon=True)
    t.start()
    start, shot_n, last_shot = time.time(), 0, 0
    try:
        while not st.quit:
            screen.frame()
            if args.shots and time.time() - last_shot > 1.0:
                screen.save(os.path.join(args.shots, "shot_%03d.png" % shot_n))
                shot_n += 1
                last_shot = time.time()
            if args.quit_after and time.time() - start > args.quit_after:
                st.quit = True
            if args.sim and st.v.phase == "end" and args.quit_after:
                time.sleep(1.5)
                screen.frame()
                if args.shots:
                    screen.save(os.path.join(args.shots, "shot_end.png"))
                st.quit = True
    finally:
        st.quit = True
        if voice:
            voice.stop()
        hub.close()
    if errors:
        print(errors[0])
        sys.exit(1)


if __name__ == "__main__":
    main()
