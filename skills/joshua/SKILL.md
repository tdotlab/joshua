---
name: joshua
description: How to play a game through the Joshua MCP server (start_game, step, look_around, repause, look, save_notes, end_session) without getting lost, fighting the pause, misjudging turns, or claiming unfinished goals. Use whenever you play, or are about to play, a game with Joshua's tools.
---

# Playing a game with Joshua

Joshua holds the game still between steps, so take your time to read the screen
and plan. Do not write step-by-step narration unless helpful—orient first, move
deliberately, and verify outcomes visually.

## Before you start

Use one MCP connection for the whole session; opening a second looks like
another player and gets refused. Read the game's notes returned by `start_game`:
they hold game-specific controls, turn calibration, and safe-play rules, and
override this skill wherever they disagree.

## Every turn

1. **Orient before moving.** Read the HUD, compass, map, coordinates, or room
   layout before pressing movement keys. If the task names a direction or target,
   turn to face or locate it first—never walk toward a dark wall just because it
   is what you happen to face at spawn.
2. **Calibrate, then scale.** Start with a short probe (`200-400 ms` of movement,
   `~80-100 ms` for a tap) to see how far one step goes. Once clear, use longer
   (`500-1500 ms`) or multi-segment steps on open paths, and drop back to short
   steps near doors, ledges, hazards, or tight turns.
3. **Read the change figure alongside the picture.** `step` reports how much of
   the picture changed noticeably since the previous screenshot:
   - `"The picture did not change noticeably"` (`0%`) means the input did nothing
     (wrong focus, a hovered pointer overriding arrow keys, or a limit reached).
   - `~0.2-5%` fits a cursor or menu highlight moving, **not** walking or
     turning in a world.
   - Where the whole view moves with you (first person, or a camera that scrolls
     along), unobstructed movement or turning normally changes **`15-60%+`** of the
     picture. If you walked there and **under ~5%** changed, you are probably
     **blocked** by a wall, obstacle, or closed door: stop pushing forward, back
     up or turn wide (`>= 45°`), and never shuffle slightly left/right into the
     same surface more than twice.
   - Where the view stands still and only your character moves, walking changes
     very little (a 32-pixel character crossing the screen, about `0.3%`). The
     figure says nothing about being blocked: compare where the character is.

4. **Use the middle of the step and reactive stops.** Steps of 800 ms or more add
   a strip of small pictures from along the way: check it for doorways and turnings
   you passed. If the step says you are probably blocked, that something may be in
   the way, or that repeating this will not help, do not repeat it: back up, turn,
   or change approach. If it only says that you sent the same action several times,
   check that each one did what you meant. Set `stop_when_blocked: false` only if you were
   still getting somewhere. To choose the moments yourself, put `picture: true` on
   up to three segments. For reactive
   stops (waiting for a loading screen, dialogue box, enemy, or HUD alert), pass
   `stop_on_change: {"region": [x1, y1, x2, y2], "threshold": 5}` on `step` so
   input halts the instant that region changes.
5. **Zoom and grid instead of guessing.** Small text, a distant sign, a dark
   corner: call `look` with a `region`. Before clicking small UI buttons or aiming
   `look_at`, call `look(grid=true)` to overlay pixel coordinates and a center
   crosshair. `look` costs no game time; `look` with a `screenshot` number shows
   an earlier view again.
6. **Typing and scrolling.** Use `type_text` in a segment to enter text (chat,
   names, search bars) into the text box that has the focus, without fighting
   keyboard layouts or clobbering the clipboard. It is not key presses: use `keys`
   for anything the game does on a key. Use `scroll: [right, down]` in notches of
   the mouse wheel (`[0, 3]` down three notches, `[0, -3]` up) for lists,
   inventories, and zoomable maps.

## 3D & scrolling camera thresholds

- **Doorways and corners:** In first-person and close views, doorframes, corners,
  and ledges leave the edges of the screen **before** your body clears them, so
  the space beyond fills the whole viewport while you are still short of or
  standing inside the opening. Walk **1-2 extra steps past** where the frame
  leaves view before stopping or turning.
- **Looking around:** If `start_game` says turning is measured, use `look_around`
  when you enter a place or lose your bearings, instead of several turning steps,
  and `turn` (degrees, right positive) instead of `mouse_move`. Not in danger: the
  game runs for about 2 s.
- **Aiming:** To face something you can see, use `look_at` with its pixel instead
  of estimating an angle, then walk in the same step. If it lands off centre, use
  it again from the new screenshot.
- **Turning:** Small turns look big in one frame. Otherwise use the turn calibration in the
  game's notes and verify against a compass or fixed landmark; if the notes give
  none, measure one by repeating the same `mouse_move` (e.g. `[100, 0]`) until a
  landmark returns (`360° / count`).
- **Locked or blocked:** Do not fight it. If two or three tries do not open a door or
  clear a route, leave it and look for another way. A sign or quest marker points at
  a place, not at the door in front of you: go round every side of the place, with
  `look_around` at each corner, before you say there is no other way in. Return to
  the first way only after that.

## Before you say you made it

Never claim success from dead reckoning ("those steps should have got me
there"). Name concrete landmarks in the **final** screenshot that **cannot
appear if you stopped short**—for example, after crossing a doorway and turning
around, *both* doorposts and the new room's interior walls frame the old room in
the middle. If the view is dark or ambiguous, take one check step or turn, or
tell the user `"I'm not sure — here is what I see"`.

## Menus, pause & safety reference

- **Menus & pointers:** Name the highlighted item before confirming (`enter`,
  `e`, or click). If arrow keys report no change, move a hovered mouse pointer
  away (`mouse_move: [0, 400]`). If a click is refused because the OS pointer
  left the window while the game's drawn cursor looks on target, send `mouse_to`
  to the center of the screenshot, re-aim with `mouse_move`, and click. In a
  browser game that has captured the mouse, `mouse_to` does nothing: press `esc`
  to get the pointer back.
- **Pause menu & warnings (`pause_key` games):** If a step's screenshot shows
  the pause menu (Continue, Save, Load, Quit), call `repause` once—never click
  or press Enter in it. On `"Warning: the picture kept changing"`, check the
  bounding-box share in brackets: a wide box means the game is still running
  (call `repause` once and read its reply); a small corner box is an overlay (do
  not `repause`, mention once). Never call `repause` twice without reading the
  reply; if `repause` warns too, call `repause` once more so the game stays
  paused, then stop and tell the user.
- **Saves, interruptions & finishing:** Never overwrite, delete, or load saves
  unless the user or notes allow it. Stop and tell the user if a step stops
  early, has no screenshot, says another player is using Joshua, or three
  different tries fail. Call `end_session` when done, leaving the game open
  unless asked to close it. Closing does not save.
- **Notes for the next player:** Before `end_session`, use `save_notes` for what you
  confirmed and would want to know next time: controls, distances, the way
  somewhere, what did not work. Use `mode: "append"` to add a dated note without
  overwriting prior findings, or `mode: "replace"` (default, which keeps a `.bak`
  backup) when consolidating. Leave out guesses.
