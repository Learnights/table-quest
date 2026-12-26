#!/usr/bin/env python3
"""
TABLE QUEST (5e) - Claude runs a campaign; players use the handhelds; the TV shows the story.

    python3 play.py                                   The Drowned Lantern, Claude as DM, hub plugged in
    python3 play.py ../campaigns/other.yaml --level 3
    python3 play.py --sim 4 --scripted                no hardware, no Claude: a test run
    python3 play.py --flavor all                      Claude narrates every combat action (slower)
    python3 play.py --sim 4                           pretend players, real Claude DM
    python3 play.py --display 1 --full --voice --voice-name "Zoe (Premium)"

THE TERMINAL IS THE HOST CONSOLE (keep it on your laptop screen):
    type a player's question and press Enter      Claude answers it on the TV
    /note text                                     a private nudge to the DM
    /do Pip tries to pick the lock                 a player does something
    Enter on an empty line                         start the game / skip ahead / close a vote
    /status   /scene   /usage   /quit
The Terminal also shows what only the DM knows: secrets, monster HP, Claude's notes.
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

from tq import campaign as cp          # noqa: E402
from tq.table import Quit, Table       # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Table Quest 5e")
    ap.add_argument("campaign", nargs="?", default=os.path.join(HERE, "..", "campaigns", "drowned_lantern.yaml"))
    ap.add_argument("--level", type=int, help="hero level 1-3 (default: the campaign's level)")
    ap.add_argument("--sim", type=int, metavar="N", help="pretend hub with N players")
    ap.add_argument("--scripted", action="store_true", help="scripted DM instead of Claude (testing)")
    ap.add_argument("--model", default=None, help="Claude model (default claude-sonnet-5-5)")
    ap.add_argument("--flavor", choices=["key", "all", "off"], default="key",
                    help="Claude-written combat narration: key moments (default), every action, or off")
    ap.add_argument("--no-grid", action="store_true", help="fights without a battle map (quicker)")
    ap.add_argument("--port")
    ap.add_argument("--voice", action="store_true", help="read narration aloud (Mac voice)")
    ap.add_argument("--voice-name", default="", help='Mac voice, e.g. "Zoe (Premium)" (list them: say -v ?)')
    ap.add_argument("--voice-rate", type=int, default=175, help="words per minute")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--display", type=int, default=0)
    ap.add_argument("--fast", type=float, default=1.0, help=argparse.SUPPRESS)
    ap.add_argument("--shots", help=argparse.SUPPRESS)
    ap.add_argument("--quit-after", type=float, help=argparse.SUPPRESS)
    ap.add_argument("--no-stdin", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    camp = cp.load(args.campaign)
    level = args.level or int(camp.data.get("level", 1))
    state = cp.CampaignState()

    if not args.scripted and not os.environ.get("ANTHROPIC_API_KEY"):
        print("No ANTHROPIC_API_KEY found. Run 'source ~/.zshrc' or use --scripted to test without Claude.")
        sys.exit(1)

    if args.sim:
        from tq.simhub import SimHub
        hub = SimHub(args.sim, speed=args.fast, log=print)
    else:
        from handhelds import Hub
        hub = Hub(args.port, log=print)

    voice = None
    if args.voice:
        from tq.voice import Voice
        voice = Voice(True, rate=args.voice_rate, name=args.voice_name)

    host_print = lambda s: print(s, flush=True)
    table = Table(hub, voice=voice, pace=args.fast, log=lambda s: None, host_log=host_print)
    if args.flavor != "off" and os.environ.get("ANTHROPIC_API_KEY"):
        from tq.flavor import Flavor
        table.flavor = Flavor(args.flavor, tone=str(camp.data.get("tone", "")).strip(), log=host_print)
    places, paths = cp.layout(camp)
    table.set_map(places, paths)
    table.show(phase="title", title=camp.title, subtitle=camp.data.get("subtitle", ""))

    dm_box = {}

    def game():
        try:
            time.sleep(2.5 * args.fast)
            print("\nHOST: switch the controllers on and press CENTER on each. Press Enter here when everyone is in.")
            table.join(level)
            if args.scripted:
                from tq.dm import ScriptedDM
                dm = ScriptedDM(table, camp, state, use_grid=not args.no_grid)
            else:
                from tq.dm import ClaudeDM, MODEL
                dm = ClaudeDM(table, camp, state, model=args.model or MODEL, use_grid=not args.no_grid)
            dm_box["dm"] = dm
            dm.run()
            print("\nThe adventure is over. Press Esc on the TV window (or type /quit) to close.")
        except Quit:
            pass
        except Exception:
            dm_box["error"] = traceback.format_exc()
            table.quit = True

    def console():
        for raw in sys.stdin:
            line = raw.rstrip("\n")
            cmd = line.strip().lower()
            if cmd == "/quit":
                table.quit = True
                return
            if cmd == "/status":
                for p in table.players:
                    print(f"  {p.name}: {p.hero.status()}" + (f" slots {p.hero.slots}" if p.hero.slots else ""))
                continue
            if cmd == "/scene":
                print(state.dm_brief(camp) if state.scene else "(no scene yet)")
                continue
            if cmd == "/usage":
                dm = dm_box.get("dm")
                print(f"  tokens: {getattr(dm, 'usage', 'n/a')}")
                continue
            if not line.strip():
                table.go.set()
                continue
            table.commands.put(line)

    if not args.no_stdin:
        threading.Thread(target=console, daemon=True).start()
    threading.Thread(target=game, daemon=True).start()

    from tq.screen5e import Screen5e
    screen = Screen5e(table, fullscreen=args.full, display=args.display)
    start, shot, last = time.time(), 0, 0
    try:
        while not table.quit:
            screen.frame()
            if args.shots and time.time() - last > 1.0:
                screen.save(os.path.join(args.shots, f"s{shot:03d}.png"))
                shot += 1
                last = time.time()
            if args.quit_after and time.time() - start > args.quit_after:
                table.quit = True
            if args.quit_after and state.ended:
                for _ in range(20):
                    screen.frame()
                if args.shots:
                    screen.save(os.path.join(args.shots, "end.png"))
                table.quit = True
    finally:
        table.quit = True
        if voice:
            voice.stop()
        hub.close()
    if "error" in dm_box:
        print(dm_box["error"])
        sys.exit(1)
    dm = dm_box.get("dm")
    if dm is not None and hasattr(dm, "usage"):
        print(f"Claude usage this game: {dm.usage}")
    if table.flavor:
        print(f"Combat narration usage: {table.flavor.used}")


if __name__ == "__main__":
    main()
