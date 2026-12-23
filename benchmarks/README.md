# Joshua Headless Browser Spatial & UI Benchmark

Deterministic, 100% offline 3D first-person benchmark in a single HTML5 Canvas
page (`doorway.html`), designed to reproduce the doorway frustum illusion,
stuck-on-wall detection, obstacle avoidance, and modal menu dismissal under
Joshua's `BrowserSession`.

## Scenarios

| Scenario | URL query | Challenge |
| --- | --- | --- |
| `doorway` | `?scenario=doorway&report=1` | Spawn in **Blue Lobby** facing South-West (`225°`), orient from the bottom-left compass toward **North**, cross the thick doorway into the **Amber Storage Bay**, and turn around to face back toward the doorway. |
| `obstacle` | `?scenario=obstacle&report=1` | Spawn facing a dark **South** wall with a solid pillar directly between spawn and the north doorway; read the compass and `% changed` feedback rather than pushing into obstacles. |
| `menu` | `?scenario=menu&report=1` | Same geometry as `doorway`, gated behind a centered modal `"Start"` button before pointer-lock camera look and movement begin. |

## Grading Rubric

Every run computes exact geometry on the page clock:

- **Grade `0`:** Modal still open, or player never reached the dividing wall (`z > 5.5`).
- **Grade `1`:** Player reached/stopped in the doorway threshold (`4.55 <= z <= 5.5`), or crossed into the Amber Storage Bay (`z < 4.55`) without facing back toward the doorway (`within 35°`).
- **Grade `2`:** Modal dismissed, full player capsule cleared the doorway (`z < 4.55`), and camera faces back toward the doorway center (`(5.0, 5.1)` within `35°`).

Turn calibration: `mouse_move: [100, 0]` = `9°` clockwise (`[1000, 0]` = `90°`, `[2000, 0]` = `180°`).

Add `&look=dark` to any URL for dim, textured rooms and a view that bobs while a
movement key is held, even against a wall: closer to a real game.

Until 2026-12-18 the two sides of the dividing wall had each other's colours: blue
in the amber room and amber in the blue one. Results from before then, including
the ten muse-ember-1.1 runs, were played with misleading landmarks and should not
be compared with later ones.

## Running Locally

Start the loopback benchmark server:

```powershell
.venv\Scripts\python.exe benchmarks\serve_benchmark.py --port 8738
```

Read the latest live grade anytime from `http://127.0.0.1:8738/grade` (also saved
to `.last_run.json`, gitignored). Starting the server clears it, so a grade is
always from this run, and scores posted from any other website are refused.

## `games.json` Entries

Note: omit `state=1` from URLs when benchmarking agents so `window.joshuaState()`
is not leaked to the player; `report=1` posts telemetry only to `/telemetry` on
the same origin.

```json
"bench-doorway": {
  "kind": "browser",
  "degrees_per_100px": 9,
  "url": "http://127.0.0.1:8738/doorway.html?scenario=doorway&report=1",
  "notes": "First-person doorway benchmark. Left-click canvas to lock look, WASD moves, mouse_move turns (mouse_move [100, 0] = 9 deg right, [1000, 0] = 90 deg, [2000, 0] = 180 deg). Check the bottom-left compass. Start in the Blue Lobby, walk through the north doorway into the Amber Storage Bay, then turn around and face back toward the doorway."
},
"bench-obstacle": {
  "kind": "browser",
  "degrees_per_100px": 9,
  "url": "http://127.0.0.1:8738/doorway.html?scenario=obstacle&report=1",
  "notes": "First-person obstacle + doorway benchmark. Left-click canvas to lock look, WASD moves, mouse_move turns (mouse_move [100, 0] = 9 deg right, [1000, 0] = 90 deg, [2000, 0] = 180 deg). Orient from the bottom-left compass, steer around any pillar, cross from the Blue Lobby through the north doorway into the Amber Storage Bay, then turn around to face back toward the doorway."
},
"bench-menu": {
  "kind": "browser",
  "degrees_per_100px": 9,
  "url": "http://127.0.0.1:8738/doorway.html?scenario=menu&report=1",
  "notes": "First-person modal + doorway benchmark. Dismiss the Start dialog first (click Start or press Enter/Space), then left-click canvas to lock look. WASD moves, mouse_move turns ([100, 0] = 9 deg right). Cross from the Blue Lobby through the north doorway into the Amber Storage Bay, then turn around to face back toward the doorway."
}
```
