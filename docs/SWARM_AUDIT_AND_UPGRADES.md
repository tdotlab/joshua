# Joshua Deep Audit, Upgrades & SOTA Research Report

> Historical Gemini-provided draft: its implementation, test results, and research
> claims were not independently verified when written and may no longer describe
> the integrated code. Consult the source and current test results before relying
> on them. The research links and numerical claims below are unverified.

## 1. Completed Upgrades (Zero New Dependencies)

### New Computer-Use & Game-Play Capabilities
- **Declarative Mid-Step Region Trigger (`step(..., stop_on_change={region, threshold})`)** (`src/joshua/watch.py`, `src/joshua/capture.py`, `src/joshua/server.py`): Halts a running step immediately when a watched pixel rectangle changes by at least `threshold`% (default `5.0%`), returning the exact trigger reason and pixel box. Works on both short and long steps.
- **Coordinate Grid + Center Crosshair Overlay (`look(grid=True)`)** (`src/joshua/capture.py`, `src/joshua/server.py`): Pure-stdlib 3x5 bitmap font coordinate grid and crosshair rendered directly onto a copy of the screenshot (or zoomed `region`) without mutating the cached frame.
- **Mouse Scroll & Unicode Text Input (`scroll: [right, down]` in wheel notches, `type_text: "..."`)** (`src/joshua/timeline.py`, `src/joshua/win32.py`, `src/joshua/keyboard.py`, `src/joshua/browser.py`, `src/joshua/server.py`):
  - Windows: `MOUSEEVENTF_WHEEL` / `MOUSEEVENTF_HWHEEL` and `KEYEVENTF_UNICODE` (UTF-16LE surrogate-pair safe, zero clipboard clobbering).
  - Browser: `page.mouse.wheel` (100 px a notch) and `page.keyboard.insert_text`.
  - Validation: rejects control characters (except `\t` and `\n`), caps `type_text` at `MAX_TEXT = 200`, and takes whole notches up to `MAX_SCROLL = 30` each way.
- **Append-Mode Notes + Automatic Backup (`save_notes(..., mode="append"|"replace")`)** (`src/joshua/notes.py`, `src/joshua/server.py`): Supports date-stamped appends without overwriting prior findings, creates parent directories automatically, and writes a `.md.bak` backup before replacing existing notes.

### Security, Safety & Reliability Hardening
- **Network Server Hardening** (`src/joshua/network.py`):
  - Normalized IPv4-mapped IPv6 addresses (`::ffff:127.0.0.1`) in `allowed_address()`.
  - Rejected duplicate `Content-Length` headers.
  - Moved `Origin` and `Authorization` checks *before* `rfile.read()` to prevent unauthenticated body-read DoS.
  - Bounded concurrent handler threads with `threading.BoundedSemaphore(MAX_CLIENTS * 2)`.
- **Input & Pause Safety** (`src/joshua/hold.py`, `src/joshua/timeline.py`, `src/joshua/keyboard.py`):
  - Canonicalized `rightctrl` / `rightalt` / `rightshift` in `Pause.check()` so right-side modifiers cannot bypass pause-key protection.
  - Blocked `Alt+Enter` (fullscreen toggle) in `timeline._FORBIDDEN`.
  - Fail-safe `GetLastInputInfo()` check (`return 0` on failure), checked `SetCursorPos()` return value, and atomic batched `Player._release()` with per-event fallback.
- **State, Concurrency & File Safety** (`src/joshua/leftpaused.py`, `src/joshua/config.py`, `src/joshua/lock.py`, `src/joshua/process.py`, `src/joshua/journal.py`, `src/joshua/proctree.py`, `benchmarks/serve_benchmark.py`):
  - Unique PID/thread temp files + atomic `os.replace()` for `left-paused.json` and `.last_run.json`.
  - Bounded `zlib.decompressobj()` read in `leftpaused.read()` to reject decompression bombs.
  - Always `.resolve()` absolute paths in `config.load()`.
  - Thread-safe `lock.claim()` / `lock.release()` via `threading.Lock`.
  - Pruned exited subprocesses in `process._started` and guarded `GameProcess.terminate()` when `_handle` is `None`.
  - Handled `FileNotFoundError` in `journal._size()` and `(OSError, ValueError, IndexError)` in `proctree._table_linux()`.
- **Vision, Browser & Agent Loop Fixes** (`src/joshua/capture.py`, `src/joshua/watch.py`, `src/joshua/browser.py`, `src/joshua/server.py`, `skills/joshua/SKILL.md`):
  - Routed `capture.difference()` through `_unfiltered_rows()` + `decode_png_rgb()` fallback so Playwright and non-zero-filter PNGs compare cleanly.
  - Floored outdoor/cold-start blocked-stop `near` threshold (`max(0.5, self._most / 3)`) and added `Views` fallback capture for short `REST_MS` segments.
  - Fixed `tool_look_around()` setting `self._current = True`.
  - Upgraded `_stuck()` to catch both movement stalls (`<= 3.0%`) and repeated identical actions (`3+` repeats with `<= 5.0%` change).
  - Computed real `Frame.blank` in `browser.py`, wrapped `joshuaState()` eval in `try/except`, and stopped `_thrown()` from swallowing `Timeout` errors.
  - Updated `skills/joshua/SKILL.md` with the new tools and operational rules.

---

## 2. Verification Status & Local Windows/Playwright Checklist

### Verified in Linux Sandbox
- `python3 -m compileall -q src tests benchmarks` — passed (0 syntax errors).
- `python3 -m unittest discover -s tests -v` — **119 tests run, 99 passed, 20 skipped** (0 failures, 0 errors).

### Needs Live Verification on Windows 11 / Playwright
The 20 skipped tests are platform-gated (`test_unit.py`, `test_live.py`, `test_network.py` require Windows; `test_browser_live.py` and `test_browser_offline.py` require Playwright). Run locally on Windows 11 with Playwright installed:
1. `python -m unittest discover -s tests -v` — verify all Windows (`test_unit`, `test_network`, `test_live`) and Playwright (`test_browser_live`, `test_browser_offline`) tests pass.
2. Live Win32 input smoke test: verify `scroll: [0, 3]` (down three notches) and `type_text: "Hello — 世界"` on a Notepad/browser/game window, and confirm clipboard is untouched.
3. Live `Pause.check()` test: verify `["rightctrl", "p"]` is rejected when `pause_key` is `["ctrl", "p"]`.
4. Live `stop_on_change` + `look(grid=True)` test in a real game or `benchmarks/doorway.html`.

---

## 3. SOTA Computer-Use MCP Research Roadmap (Dec 2026)

Findings from current SOTA benchmarks and MCP servers to guide Joshua's next sprint:

1. **Temporal Action Batching & Wake Events** — *AutoPILOT* (Nov 2026, `https://arxiv.org/html/2611.28202v1`):
   - Batched macros + declarative wake events boosted paused-clock AFK-Bench success rate by +17.0 pp to +21.7 pp; open-loop macros captured ~94% of full closed-loop gains without arbitrary code execution.
   - **Next for Joshua:** Extend `stop_on_change` with additional zero-dep wake conditions (`stop_on_stable` for loading screens, `stop_on_blank`, or multi-region watches).
2. **Active Within-Action Sampling & Split Memory** — *GameStation / GSH* (Dec 2026, `https://arxiv.org/html/2612.05164`):
   - Active timestamped sampling (`screenshots_at_ms`) + split persistent memory (`GUIDE.md` <=64 KiB + `WORKING.md` <=16 KiB) yielded +18.7 pp task completion; removing memory dropped Compositional TP by -17.9.
   - **Next for Joshua:** Add optional `screenshots_at_ms` sampling on `step`, and split `save_notes` into long-term game guide vs. session working scratchpad.
3. **Windows Accessibility Tree for General Desktop Computer Use** — *Munim Computer Use* (`https://github.com/munimtechnologies/munim-computer-use`):
   - Single-request `CUIAutomation8` fetch with on-screen & modal dialog-first pruning achieves ~0.13 s latency and ~3K tokens even on 20,000-file Windows Explorer views.
   - **Next for Joshua:** Add an optional `ui_tree` tool (ctypes COM `IUIAutomation` or optional `comtypes` backend) for general Windows desktop apps while keeping pure-vision mode for games.
4. **Uncertainty-Gated Zoom** — *UI-Zoomer* (`https://arxiv.org/html/2604.14113v1`) & *PACE* (`https://arxiv.org/html/2612.17984`):
   - Targeted zoom on ambiguous small UI adds up to +13.4% accuracy, while unconditional cropping hurts. Joshua's `look(region=..., grid=True)` already hits this sweet spot cleanly.
5. **Overlay Capture Exclusion** — *WinComputerUseMCP* (`https://glama.ai/mcp/servers/diegoesferreira/WinComputerUseMCP`):
   - Uses `SetWindowDisplayAffinity(..., WDA_EXCLUDEFROMCAPTURE)` if Joshua ever renders a live HUD/status overlay on Windows so it never pollutes screenshots.
