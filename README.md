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
