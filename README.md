# Table Quest

A sit-down party game run by a computer, played with the Crash Landing handhelds.
The computer shows the story on the screen (and eventually lets Claude be the
Dungeon Master); each player answers on their own handheld: menus, dice, buzzer.

This repo is **step 1**: the hub and controller firmware, and the Python module
that drives them. The game itself comes next.

## Parts

| Folder | What | Board |
|---|---|---|
| `firmware/TQ_Hub` | Radio link between the computer (USB) and the handhelds | ESP32-S3 DevKit (the Crash Landing hub) |
| `firmware/TQ_Controller` | Handheld firmware: text, menus, dice, letters, numbers, buzzer | XIAO ESP32C3 (the scanners) |
| `python/handhelds.py` | Python module: `hub.choose(...)`, `hub.roll(...)` and so on | Windows / Mac / Linux |
| `python/demo.py` | Tries every screen on every handheld | |
| `tests/fake_hub_test.py` | Runs the demo against a simulated hub, no hardware | |

Flashing these replaces the Crash Landing firmware. To play Crash Landing again,
flash `CL_Hub` and `CL_Scanner` from the crash-landing repo.

## Flashing

**Hub:** open `firmware/TQ_Hub/TQ_Hub.ino` (two tabs). Board **ESP32S3 Dev Module**
(the plain one, not "Octal"), upload through the **left** USB port. No libraries.
The USB CDC On Boot setting doesn't matter for the hub.

**Handhelds:** open `firmware/TQ_Controller/TQ_Controller.ino` (two tabs). Board
**XIAO_ESP32C3**, **USB CDC On Boot: Enabled**. Library: **U8g2**. After the first
one, Sketch > Export Compiled Binary gives a .bin you can flash on the rest
without compiling.

A handheld shows **"Looking for hub..."** until the hub is powered, then
**"Ready... Waiting for the game"**.

## Running the test

```
pip install pyserial
cd python
python demo.py          # finds the hub by itself; or: python demo.py COM5
```

The hub must be plugged into the computer's USB (it's powered from there too).
Close the Arduino Serial Monitor first: only one program can use the port.

## Using it in Python

```python
import handhelds as hh
hub = hh.Hub()
players = hub.join("JOIN THE PARTY", "Press CENTER to join")
hub.message(players, "THE TAVERN", "A stranger waves you over.", wait=True)
pick  = hub.choose(players[0], "WHAT NOW?", ["Sneak", "Fight", "Talk"])
picks = hub.choose_all(players, "VOTE", ["Left door", "Right door"], timeout=20)
roll  = hub.roll(players[0], 20, title="STEALTH", prompt="Beat a 12")
first = hub.buzzer(players, "TREASURE!", "First to grab it!")
hub.buzz(players[1], hh.HEARTBEAT)    # "your turn"
```

Screen limits: title 17 characters, about 21 characters per text line, up to
219 characters of text; menus show 4 options at a time (scrolling).

## Radio protocol

See the top of `firmware/TQ_Hub/tq_protocol.h` (radio) and `TQ_Hub.ino` (USB).
Every message carries the full current state and the hub repeats each screen
until the handheld confirms it, so lost packets don't matter.

## Playing the 5e game with Claude as DM

```
cd python
python3 -m pip install -r requirements.txt anthropic
python3 play.py --sim 3 --scripted     # test: pretend players, scripted DM, no API use
python3 play.py --sim 3                # pretend players, real Claude DM
python3 play.py                        # the real thing: hub + controllers
python3 play.py --display 1 --full --voice
```

Needs `ANTHROPIC_API_KEY` set (see the setup notes). Default campaign: `campaigns/drowned_lantern.yaml`.

**The Terminal is the host console** (keep it on the laptop; the TV shows only the story):

| Type | What happens |
|---|---|
| a question, then Enter | relayed to Claude, who answers on the TV |
| `/note text` | a private nudge to the DM |
| `/do Pip picks the lock` | a player does something |
| Enter on an empty line | start the game / skip narration / close a vote |
| `/status`, `/scene`, `/usage`, `/quit` | party status, DM briefing, API tokens used, quit |

When a player picks **Something else...** on their controller, the Terminal asks you to type
what they want to do. **? Ask the DM** puts "NAME has a question!" on the TV.

**Battle maps:** when a fight starts, Claude draws the battlefield (walls, pillars, trees, low
walls, water, rubble, doors) and the TV shows it with A1-style grid labels. On a hero's turn the
controller offers **Move**: suggested spots ("Next to Bandit 2 (H6)", "Into cover (E4)",
"Back off (B9)") or **Pick a square...** by column letter and row number. Reach, range, cover
(+2 / +5 AC), difficult terrain and opportunity attacks are all worked out on the grid.
**? Ask the DM** is in the combat menu too. `--no-grid` plays fights without a map.

Tests: `python3 tests/dm_loop_test.py` (DM loop with a fake API), `tests/combat_test.py`,
`tests/grid_test.py` (300 random fights on maps).

## Playing the stage 1 game (Goblin King)

```
cd python
pip3 install -r requirements.txt
python3 game.py              # hub plugged in, controllers switched on
python3 game.py --sim 4      # no hardware: 4 pretend players
python3 game.py --voice      # read the story aloud (Mac: built-in voice)
python3 game.py --display 1 --full   # fullscreen on the TV (Displays set to extend)
```

Put the window on the TV. **F** fullscreen, **Space** skip narration, **Enter** start the
game / close a vote early, **Esc** quit.

**Host console (Tab):** type a player's question and press Enter. Commands:

| Command | What it does |
|---|---|
| `/say text` | the DM says something (shown on the TV, read aloud with --voice) |
| `/add text` | adds a new choice to the vote on everyone's controller (18 characters) |
| `/go place` | jump the story to a scene or place (`/go caves`) |
| `/continue` | after the party picks a choice you added: carry on with the same scene |
| `/note text` | secret note for the DM (used by Claude in stage 2) |
| `/heal NAME 3`, `/hurt all 2` | fix things by hand |
| Enter on an empty line | close the vote now |

Every vote on the controllers ends with **"? Ask"**. Picking it puts "NAME has a question!"
on the TV; the player can still vote afterwards.

**Writing an adventure:** copy `adventures/goblin_king.yaml`. The comments at the top list
every action. The program checks the file when it loads and tells you about typos.
The map is drawn from the places in your scenes; `map:` positions are optional.

Tests: `python3 tests/sim_game_test.py` plays the whole adventure 6 times with pretend
players, plus once with a pretend host using the console.

## Rules engine (5e, 2024 rules)

`python/tq/rules5e.py` (dice, checks, saves, attacks, conditions, death saves, weapon mastery,
exhaustion), `spells.py` (casting), `combat.py` (initiative, turns, engaged/near/far positions,
monster tactics) and `srd.py` (monsters, spells, weapons, six pre-made level 1-3 characters).
Rules data in `python/tq/srd/` is rebuilt with `python3 tools/build_srd.py <SRD json folder>`.

Tests: `python3 tests/combat_test.py` (400 random fights).

Try the rules yourself: `python3 python/fight.py` (you play the heroes; `--help` for options).

## Legal

This work includes material from the System Reference Document 5.2.1 ("SRD 5.2.1") by
Wizards of the Coast LLC, available at https://www.dndbeyond.com/srd. The SRD 5.2.1 is
licensed under the Creative Commons Attribution 4.0 International License, available at
https://creativecommons.org/licenses/by/4.0/legalcode. The data was converted from the
Markdown/JSON edition at https://github.com/JHerrin00/5.5e_SRD_5.2.1.

Table Quest is unofficial and is compatible with fifth edition.
