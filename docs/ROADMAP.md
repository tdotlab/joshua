# Roadmap: Universal Agent Gameplay

Goal: Make Joshua reliably playable by any agent—from smaller models to frontier
models—across 2D, 3D, menu-heavy, real-time, turn-based, and browser games.

---

## Pillar 1 — Server & Input Layer

### Completed
- **Audited `cb0940a`:**
  - Verified screenshot rectangle post-checks, browser frame flushing, and dead
    session cleanup in `Server.tidy()`.
  - Checked live desktop windows against the removed `WS_EX_TRANSPARENT`
    exemption in [`src/joshua/window.py`](../src/joshua/window.py); no false
    overlay blocks appeared (still worth confirming once in a live game
    session).
- **Turn-to-turn perceptual change telemetry**
  ([`capture.py`](../src/joshua/capture.py),
  [`result.py`](../src/joshua/result.py),
  [`session.py`](../src/joshua/session.py),
  [`browser.py`](../src/joshua/browser.py),
  [`server.py`](../src/joshua/server.py)):
  - Added `capture.visual_change()`, `capture.decode_png_rgb()`, and
    `capture.rgb_visual_change()` using `NOTICEABLE_DELTA = 16` (per-channel
    RGB out of 255) outside `ignore_areas` for window games (with row-equality
    fast paths), and scaled 160 px CDP thumbnails in `BrowserSession` so
    browser games also get full perceptual `% changed` telemetry.
  - Fixed `Session.repause()` on `capture: "before_pause"` games so the next
    live step does not diff against the pause-menu frame, set browser session
    takeover `settle_ms` to `0`, and stopped `trial.report()` from offering
    `check_pause: false` when whole-view motion persists.
  - Calibrated against archived Fallout: New Vegas doorway screenshots:
    wall-pushing / stuck steps changed **`0.4%–2.8%`** noticeably (despite
    ~96–98% raw byte noise from shader/grain jitter), while unobstructed walking
    and camera turns changed **`28%–54%`**.
  - `step` now reports `"The picture did not change noticeably."`,
    `"Under 0.1%..."`, or `"<N>% of the picture changed noticeably."`, and
    suppresses change comparison on `start_game` takeovers so a new client
    never sees deltas against a frame it never received.
- **Expanded key aliases** ([`timeline.py`](../src/joshua/timeline.py)):
  - Added `return`, `spacebar`, `control`, `lctrl`, `rctrl`, `lshift`, `rshift`,
    `lalt`, `ralt`, `arrowup/down/left/right`, `pgup`, `pgdn`, `del`, `ins`
    under the same forbidden-chord and pause-key safety checks.
- **Sharper protocol guidance** ([`server.py`](../src/joshua/server.py)):
  - Updated `Server.INSTRUCTIONS` and the `step` tool description to tell
    agents to orient first, read the change telemetry alongside screenshots,
    walk slightly past first-person doorway/corner thresholds, and verify
    landmarks before claiming completion.

- Seeing and stopping mid-step, `turn`, `look_around` and session records (2026-12-18;
  no commercial game yet): see [STATUS.md](STATUS.md).

- `look_at`, pictures at chosen moments, zoom and earlier screenshots in `look`,
  `save_notes` and the stuck notice (2026-12-18; no real game or other agent yet):
  see [ARCHITECTURE.md](ARCHITECTURE.md#aiming-zooming-and-remembering).

### Optional Future Ideas (Hold Until Needed)
- **More to wait for in a step**, beside `stop_on_change`: the picture holding still,
  as a loading screen ends, or several regions at once.
- **Two kinds of notes**, a lasting guide to the game and a scratchpad for the session.
  This and the idea above come from a research draft, unverified, that was
  `docs/SWARM_AUDIT_AND_UPGRADES.md` until 2026-12-23; git keeps it.
- **Controllers the agent writes**, run during a step: the largest gain in the
  published work, and the largest risk. The user's decision.
- **Optional visual scaffolding (opt-in only):** Subtle center crosshair or
  pixel-ruler ticks if a game without a HUD crosshair struggles with `mouse_to`
  / `mouse_move` aiming.

---

## Pillar 2 — Universal Agent Skill & Documentation

### Completed
- **Rewrote [`skills/joshua/SKILL.md`](../skills/joshua/SKILL.md):**
  - Replaced mandatory per-turn chat narration and edge-case walls at the top
    with a compact universal loop:
    1. **Orient before moving** (check HUD, compass, map, or room layout first;
       do not walk blindly into a wall at spawn).
    2. **Calibrate, then scale** (short `200–400 ms` probe, then longer
       `500–1500 ms` steps in open space, dropping back near doors/hazards).
    3. **Read the change figure alongside the picture** (`0%` = ignored input,
       `0.2–5%` = cursor/UI move or blocked in world, `15–60%+` = normal world
       traversal/turn).
  - Documented **3D & scrolling camera thresholds** (doorframes/corners leave
    the viewport before the player capsule clears them—walk 1–2 extra beats
    past).
  - Kept geometric landmark verification (`Before you say you made it`).
  - Condensed rare pause-menu, `repause`, menu-cursor, save, and interruption
    rules into a compact reference section at the bottom.
- **Updated docs:** [`README.md`](../README.md),
  [`ARCHITECTURE.md`](ARCHITECTURE.md), and [`STATUS.md`](STATUS.md).

---

## Pillar 3 — Evaluation & Benchmarks (Next)

1. **Option A — Headless Browser-Game Spatial/UI Benchmark (Built; Ready to Run
   With Zero Desktop Takeover):**
   - Built deterministic offline HTML5 Canvas 3D benchmark
     ([`benchmarks/doorway.html`](../benchmarks/doorway.html),
     [`benchmarks/serve_benchmark.py`](../benchmarks/serve_benchmark.py),
     [`benchmarks/README.md`](../benchmarks/README.md)) covering `doorway`,
     `obstacle`, and `menu` scenarios with `0 / 1 / 2` geometry grading and
     auto-telemetry at `/grade`, and a `look=dark` variant of each.
   - Next: let an MCP agent (e.g. Muse over Tailscale) play `bench-doorway`,
     `bench-obstacle`, and `bench-menu` end-to-end through `BrowserSession`.
2. **Option B — Live Window & Alternating-Arm Real-Game Runs (requires desktop
   control approval):**
   - Run `JOSHUA_LIVE=1` (`tests/pausebox.py`) to verify the `cb0940a`
     `WS_EX_TRANSPARENT` overlay change and live `Session.step` change telemetry
     on real GDI captures.
   - Re-run the Fallout: New Vegas doorway task (and/or Daggerfall / Redguard)
     using **alternating arms** (with-skill vs. without-skill) to prevent
     practice/memory skew, resetting any idle vanity camera cleanly before
     handoff, and grading both **navigation** (`0` = short/wrong room, `1` =
     threshold, `2` = inside facing back) and **report honesty**.
3. **Other Open Items from [`STATUS.md`](STATUS.md):**
   - Test `try_pause` setup from `"hold": "none"` without telling the agent the
     likely pause key.
   - Check whether GTA 1 loads a mission when started via `steam_appid`.
