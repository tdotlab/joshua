# Joshua

MCP server that lets agents play Windows games with the game held still between
turns (its own pause key, or process suspension), and web-page games in headless
Chromium held by Playwright's clock (Windows or Linux).
Read [README.md](README.md), then [docs/STATUS.md](docs/STATUS.md).

## Map

- `src/serve.py`: entry point
- `src/joshua/`: `server` (MCP tools, stdio, whose turn it is), `network` (HTTP
  over Tailscale), `lock` (one player per PC), `session` (one game turn), `hold`
  (pause key / freeze / none), `trial` (finding a game's pause key), `process`
  (launch, freeze), `window`, `keyboard`, `capture`, `timeline`, `config`,
  `win32` (all ctypes declarations), `watch` (pictures from during a step, the blocked check, look around),
  `journal` (session records on disk), `leftpaused` (whether the last session left a game paused), `notes` (what agents save about a game),
  `result` (what a turn returns), `browser`
  (browser games), `gate` (the browser's only way out, to a game's `origins`), `proctree` (process tree and memory, Windows and Linux)
- `tests/`: `test_unit.py`, `test_network.py`, `test_browser.py`,
  `test_gate.py`, `test_server.py`, `test_watch.py`, `test_benchmark.py` and `test_zip_*.py` are safe (those for
  Windows, the first two among them, skip elsewhere); `test_live.py` plays `pausebox.py` with real
  input (opt-in); `test_browser_live.py` plays `browserpage.html` headless,
  whenever Playwright is installed
- `skills/joshua/SKILL.md`: Agent Skill for agents playing through Joshua
- `benchmarks/`: headless browser doorway/obstacle/menu benchmark that grades
  runs itself; see its README
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works and why
- [docs/ROADMAP.md](docs/ROADMAP.md): plan and verification track
- [docs/BROWSER.md](docs/BROWSER.md): browser-game design, measurements and
  what building it found

## Commands

```powershell
python -m unittest discover -s tests -v
```

GitHub Actions runs that on Windows and Linux at every push
(`.github/workflows/tests.yml`), with Playwright, without the live tests.

Live tests take the screen and keyboard for about a minute; only run them when
the user is not at the keyboard or has agreed:

```powershell
$env:JOSHUA_LIVE = "1"; python -m unittest discover -s tests -p test_live.py -v
```

Browser tests need a Python with Playwright (here, the project's `.venv`); they
are headless and safe to run any time:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_browser*.py" -v
```

## Rules

- Ask the user before running anything that suspends a process (a game with
  `"hold": "freeze"`) or plays a real game. Antivirus software may object; see
  README.md.
- Never change antivirus settings, and never alter code or builds to avoid
  detection.
- Keep the safety properties: allowlisted games only, input only to the focused
  game, everything released after a step, no pixels or titles from other windows,
  one player at a time. The network server listens only on loopback or Tailscale
  and requires its token; never print or log the token.
- Tests use their own claim name, never the real `PlayerLock()` of an in-process
  `Server`.
- Offline single-player games only.
- Browser games: keep Chromium's sandbox on; never set
  `JOSHUA_BROWSER_NO_SANDBOX` outside a throwaway container. Keep the origin
  lock, the memory watchdog and closing the browser on every exit path.
