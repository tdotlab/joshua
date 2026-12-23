# Joshua

![Joshua — Let your agent command the sun. Artwork based on Joshua Commanding the Sun to Stand Still upon Gibeon by John Martin, 1816.](docs/joshua-banner.jpg)

<sub>Artwork: John Martin, *Joshua Commanding the Sun to Stand Still upon Gibeon* (1816), National Gallery of Art.</sub>

An MCP server that lets an agent play a Windows game turn by turn. The game is
held still while the model thinks, runs only while the model's input plays, then
is held again and returns a screenshot. Slow reasoning stops mattering; being bad
at the game still does.

**Experimental.** Pause-key mode has played real games: two DOS games in
DOSBox, including a 3D sword fight, a motorcycle ride in a GTA IV episode
started through Steam, and walking and looting in Factorio. Freeze mode has
never run against a real game. See [docs/STATUS.md](docs/STATUS.md) for what is
and is not verified.

It can also play [games in a web page](#browser-games), in a headless browser
held still by the page's own clock, on Windows or Linux.

## Requirements

- Windows 11, in a logged-in desktop session (the game takes screen and focus).
  Only `"hold": "freeze"` uses Windows 11 features; Windows 10 is untested.
- Python 3.10 or newer (3.12 and 3.13 have been tried); no packages
- Browser games only: Playwright and its Chromium, on Windows or Linux (no
  desktop needed). See [Browser games](#browser-games).

## Setup

There is nothing to install or build. Get the code:

```powershell
git clone https://github.com/tdotlab/joshua.git
```

In the `joshua` folder, copy `games.example.json` to `games.json` and replace the
examples with the games the agent may play. Each entry says how the game is
[held still](#holding-the-game-still); for most games that means naming its pause
key. Then register the server with your MCP client, using the real path.

Claude Code:

```powershell
claude mcp add --scope user joshua -- python C:\path\to\Joshua\src\serve.py
```

Codex:

```powershell
codex mcp add joshua -- python C:\path\to\Joshua\src\serve.py
```

Any other client that runs stdio MCP servers on the same machine uses the same
command. For an agent on another machine, see below.

## Playing from another machine

Joshua can serve an agent elsewhere on your Tailscale network. The game, screen
and keyboard are still this PC's, so it has to be logged in and unlocked.

On the PC with the games:

```powershell
python C:\path\to\Joshua\src\serve.py --http
```

It listens on this PC's Tailscale address, port 8737, until you press Ctrl+C
(`--host` and `--port` change that; only loopback and Tailscale addresses are
accepted). It prints the URL, and logs each tool call and each refused token.

Clients must send a token, which is made on the first run. This copies it:

```powershell
Get-Content "$env:LOCALAPPDATA\Joshua\token.txt" | Set-Clipboard
```

`JOSHUA_TOKEN_FILE` keeps it elsewhere. To replace it, delete the file and
restart the server.

Any MCP client that speaks streamable HTTP can use the URL with the header
`Authorization: Bearer <token>`. The connection is plain HTTP; Tailscale does
the encryption. With Hermes Agent, as the user Hermes runs as:

```bash
hermes mcp add joshua --url http://100.x.y.z:8737/mcp --auth header
```

It asks for the token without showing it and keeps it in its `.env`. Then start
a new chat or send `/reload-mcp`.

Whoever has the token and can reach the port can see and control the listed
programs. A listed program is trusted with that: if its window offers a command
line, as DOSBox does, the agent can type into it. If another machine cannot
connect, check that Windows Firewall lets Python accept connections on private
networks and that your tailnet's access rules allow it.

## One player at a time

There is one screen and one keyboard, so one game is played by one client.

- While a game is being played, other clients are refused. `list_games` still
  answers.
- This holds across processes: a second Claude Code or Codex session cannot
  start a game until the first calls `end_session` or exits, or its game closes.
- Over HTTP, an explicit MCP session `DELETE` makes the held game available for
  immediate takeover. Closing an HTTP connection does not end its MCP session;
  after an ungraceful disconnect, another client can take over after 5 minutes
  without a tool call. The newcomer calls `start_game`; naming the same game
  carries on without restarting it.
- After 30 minutes without a call, the network server lets go of the game by
  itself. A frozen game is thawed; a paused one stays paused.
- Over HTTP, Joshua tells clients apart by MCP session ID, not socket. A single
  Hermes gateway sharing one session between chats makes them look like one player.

## Adding a game

List the game with its `exe` and `"hold": "none"` (add `steam_appid` for most
Steam games, [below](#steam-games)). A turn-based game is then done. For a
real-time one, ask the agent to set it up: it starts the game, uses `step` to
get into live play somewhere safe with something moving, and calls `try_pause`
with a likely key.

`try_pause` watches the picture move for a second, presses the key, watches
whether it stops (3 seconds unless asked for longer), presses again and watches
for movement. It returns the pictures, what changed and where, and the settings
that fit, for example:

```json
{"hold": "pause_key", "pause_key": "esc", "pause_ms": 500}
```

To accept them, replace the entry's `"hold": "none"` with them, then have the
agent `end_session` and `start_game`. Joshua never writes `games.json`. An agent
that can edit files on this PC could, so your approval is only a check if its
client asks before editing.

Know what the result is worth:

- A still picture is evidence, not proof. A map or inventory screen can cover a
  game that keeps running. The agent should look at the pictures.
- A picture that keeps changing can still be a held game: an animated pause menu,
  or a frame counter drawn on top. The report says where the changes were and, if
  the picture also moved after the second press, offers settings for when only
  that moved: for a small area, `ignore_areas` around it, so the pause check
  stays on for the rest of the picture; otherwise `check_pause` off. Look at the
  picture and widen the area if the overlay reaches further.
- A wrong key does whatever it normally does, quick-saving over a save included.
  Try keys the game's controls name, on a save you can lose.
- If you take focus or press Ctrl+Alt+F12, the trial ends without sending
  anything more, which can leave the game paused.

For `startup_ms`, an unheld game that Joshua started reports with each step how
long ago its window appeared. Set `startup_ms` past the point where the game was
first ready for the pause key.

## games.json

Only programs listed here can be started, attached to or controlled. The agent
names an entry; it cannot supply paths or arguments. The file is re-read on every
use. Set `JOSHUA_GAMES` to keep it elsewhere.

| Setting | Default | Meaning |
| --- | --- | --- |
| `exe` | required | Path to the game program. Relative paths start at the file's folder. |
| `hold` | required | How the game is held still between steps: `pause_key`, `freeze` or `none`. See below. |
| `args` | `[]` | Command-line arguments. |
| `cwd` | the exe's folder | Working directory. |
| `launch` | `true` | `false`: only attach to a copy you started yourself. |
| `steam_appid` | none | Start the game through Steam. See below. Cannot be combined with `args`, `cwd` or `"launch": false`. |
| `window_title` | none | Text the window title must contain. |
| `startup_ms` | `3000` | Time the game runs after its window appears, up to 120000. The server answers nothing else meanwhile. |
| `max_width` | `1280` | Screenshots are scaled down to this width, from 160 to 7680. |
| `degrees_per_100px` | none | [How far `mouse_move [100, 0]` turns the view](#turning-by-degrees), 0.1 to 360. |
| `view_degrees` | `90` | [How wide the view is](#turning-by-degrees), left edge to right edge, 20 to 160. Makes `look_at` exact. Needs `degrees_per_100px`. |
| `tilt_per_100px` | none | [How far `mouse_move [0, 100]` tilts the view down](#turning-by-degrees), 0.1 to 360, negative if it tilts up. Without it `look_at` only turns left and right. Needs `degrees_per_100px`. |
| `ignore_areas` | `[]` | Up to 16 areas left out of the pause check and of `try_pause`, each `[x_from, y_from, x_to, y_to]` in screenshot pixels, ends included, as `try_pause` reports them: a frame counter or performance overlay. If the window size or `max_width` changes, so do the coordinates. |
| `notes` | `""` | Controls and goals, shown to the agent. |

With `"hold": "pause_key"` only:

| Setting | Default | Meaning |
| --- | --- | --- |
| `pause_key` | required | The game's pause key, or keys pressed together: `"p"`, `"esc"`, `["shift", "p"]`. Names as in step input. |
| `resume_key` | the pause key | For games with separate pause and resume keys. Without it, the pause key is a toggle. |
| `pause_ms` | `100` | How long the key is held, and how long the game then gets to react (20 to 2000). Raise it if a game loses a tap that comes first in a step: it was still closing its pause screen (modded New Vegas needed 250). |
| `capture` | `after_pause` | `before_pause` takes the screenshot just before pausing, for games whose pause screen hides the action. |
| `check_pause` | `true` | Warn the agent if the picture keeps changing after pausing, which also catches a toggle out of step (the game was already paused when the session began, or a pause was swallowed). For a frame counter or overlay drawn over the game, prefer `ignore_areas`; turn this off only for an animated pause screen. |

### Steam games

Many Steam games refuse to run when their program is started directly. Give the
entry a `steam_appid` (the number in the game's store page address) and let
`exe` name the program that ends up running:

```json
"gta4": {
  "exe": "C:/Program Files (x86)/Steam/steamapps/common/Grand Theft Auto IV/GTAIV/GTAIV.exe",
  "steam_appid": 12210,
  "hold": "pause_key",
  "pause_key": "esc",
  "pause_ms": 500,
  "capture": "before_pause",
  "check_pause": false
}
```

That is what GTA IV: The Complete Edition was tried with. Its pause menu covers
the action and fades in, hence the capture and timing settings. It also needs to
run in a window: the tried setup was a `commandline.txt` beside `GTAIV.exe` with
the lines `-windowed`, `-width 1280` and `-height 720`. Esc is its pause key
only during play, so reach the game's menus with a second entry for it that has
`"hold": "none"`, then `end_session` and start the paused entry.

If that program is not already running, Joshua asks Steam to start the game,
waits up to four minutes for the program to show a window, then lets it run for
`startup_ms`. Anything Steam or a publisher's launcher asks (sign-in, updates,
terms, which version to start) is yours to answer. If the wait runs out or the
first step fails, the game is left running and calling `start_game` again
attaches to it; `end_session` can then no longer close it. Launch options go in
Steam's own settings for the game.

A slow launcher can outlast an MCP client's tool timeout (GTA IV took about
three minutes). The client then does not see the result: raise the timeout (in
Codex, `tool_timeout_sec`, 60 seconds by default), or start the game yourself
first.

### Factorio

The Steam copy, started directly, hands itself back to Steam and exits, and
Steam then asks you to approve the arguments. A `steam_appid.txt` file
containing `427520` beside `factorio.exe` stops the hand-off (a Steamworks
developer feature; delete the file afterwards if you do not want it to stay).
This entry then worked, with a `config.ini` of its own so the game did not use
your saves or settings:

```json
"factorio": {
  "exe": "C:/Program Files (x86)/Steam/steamapps/common/Factorio/bin/x64/factorio.exe",
  "args": ["-c", "C:/path/to/agent/config.ini", "--load-game", "C:/path/to/agent/map.zip",
           "--window-size", "1280x720", "--disable-audio"],
  "hold": "pause_key",
  "pause_key": "pause",
  "pause_ms": 200,
  "startup_ms": 40000,
  "capture": "before_pause",
  "check_pause": false
}
```

The `config.ini` needs `read-data=__PATH__system-read-data__` and a `write-data`
folder under `[path]`, and `full-screen=false` under `[graphics]`; make the map
with `factorio.exe -c config.ini --create map.zip`. `startup_ms` must outlast
loading (about 30 seconds the first time): a pause pressed while loading is
ignored, leaving the toggle out of step. The run used 20000, which was too short;
40000 has not been tried. The paused screen is dimmed, hence
`before_pause`. `check_pause` was off because of a live frame counter on the test
PC (`ignore_areas` did not exist yet). A separate `config.ini` does not separate Steam Cloud: the game could still
read the account's cloud files. The test ended by killing the game, and those
files were unchanged; what a normal exit writes to them has not been checked.

## Holding the game still

**`pause_key` (preferred).** Joshua presses the game's own pause key: resume,
play the input, pause, take the screenshot. Nothing is injected or suspended, and
the game's clock stays sane because the game paused itself. The catches:

- The game must have a pause that really stops the action. Emulators and most PC
  games do; some cutscenes and menus ignore it.
- The agent cannot use that key for anything else. Pick a key, or an emulator
  hotkey, that the game does not otherwise need.
- The game runs for a moment the agent did not ask for: about `pause_ms` before
  the input and a little more after it. The reported run time includes it.
- A toggle can get out of step, for example if you pause the game yourself before
  the agent attaches. After pausing, Joshua takes pictures `pause_ms` apart until
  two match; a pause screen that fades in is allowed a second to settle. If the
  picture is still changing after that, it warns the agent with where it
  changed, and the agent can call `repause` if the game itself is moving.
- A game stays paused when a session ends. Joshua notes that in
  `left-paused.json`, beside `games.json`, with a 128-pixel-wide picture of the
  pause screen. The next session takes the game as paused only if it is the same
  running process and still shows that picture; if it looks different, the agent
  is told that the game was probably continued.
- The pause key is only sent while the game is in front. If you take focus
  during a step, the game is left running and the agent is told.

### DOSBox

DOSBox has its own pause hotkey, which stops the whole emulated machine, so any
game in it can be held without help from the game. Tried with DOSBox 0.73 and
0.74:

```json
"daggerfall": {
  "exe": "C:/Games/Daggerfall/DOSBox-0.74/DOSBox.exe",
  "args": ["-noconsole", "-conf", "daggerfall.conf"],
  "hold": "pause_key",
  "pause_key": ["alt", "pause"],
  "window_title": "DOSBox",
  "startup_ms": 9000
}
```

With `autolock=true` in the DOSBox config (set in both tested copies), the first
click in the window captures the mouse. After that `mouse_to` does not apply:
move with `mouse_move`, which is not one to one with screenshot pixels (the game's
own scaling applies, and Windows pointer acceleration too unless the game reads
raw input), so look where the cursor landed and correct. Tell the agent this in `notes`.

**`freeze`. Untested on real games.** Suspend the whole process. In principle it
works for any game, but suspending a process does not stop Windows' clocks: a
thawed game sees all the thinking time as having passed and may skip ahead, drop
its timers or jump its physics.

Antivirus software may also object. During development, an experiment that
injected a DLL into a suspended test program made Microsoft Defender quarantine
that program. The injection code is not part of Joshua, but whether suspension
alone can set off a similar detection is untested. `pause_key` avoids the
question.

**`none`.** The game keeps running while the agent thinks. Fine for turn-based
games, puzzles and anything else that waits for input.

This project will not disguise any technique to get past antivirus software, and
you should not turn protection off for it. Never use it on online games or games
with anti-cheat.

## Browser games

A game that runs in a web page (a Three.js game, say) is played in headless
Chromium, driven by Playwright. Playwright's clock stands in for the page's
time: between steps no animation frame, timer or clock reading moves, and a
step advances exactly the game time it asks for, however slowly the machine
draws. There is no screen, keyboard or focus involved, so it also works on a
Linux machine or VM with no display or GPU, and does not take the one-player
lock. Design and measurements: [docs/BROWSER.md](docs/BROWSER.md).

Install, into the Python that runs Joshua:

```powershell
python -m pip install playwright
python -m playwright install chromium --only-shell
```

Chromium goes to `%LOCALAPPDATA%\ms-playwright` (on Linux,
`~/.cache/ms-playwright`). On Debian or Ubuntu, install `libatomic1` first
(`apt-get install libatomic1`; slim images lack it and Playwright cannot run
without it), and add `--with-deps` to the second command for Chromium's
libraries. If Joshua is registered with one Python and
Playwright installed in another (a virtual environment, say), point the MCP
registration at that environment's `python`.

Chromium's sandbox stays on. As root, which is usual in containers, it cannot
work, so Joshua refuses to start a browser game there unless
`JOSHUA_BROWSER_NO_SANDBOX=1` is set. Set it only on a machine that is itself a
throwaway sandbox. The same variable helps where Docker's default seccomp
profile stops an ordinary user's sandbox.

List the game by its address. A game on disk is served first, since `file:`
pages have no origin to lock to:

```powershell
python -m http.server 8000 --bind 127.0.0.1
```

```json
"survival": {
  "kind": "browser",
  "url": "http://127.0.0.1:8000/index.html",
  "origins": ["https://cdn.jsdelivr.net"],
  "viewport": [1280, 720],
  "notes": "WASD moves. Click to capture the mouse, then mouse_move looks around."
}
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `kind` | `"window"` | `"browser"` for a web page. Window settings (`exe`, `hold`, `pause_key`...) are refused on it. |
| `url` | required | Where the game is, `http` or `https`. |
| `origins` | the origin of `url` | The only origins the page may load anything from. A game that loads a library from a CDN needs that origin listed. Everything else is refused and reported, by address and port, whichever part of the page asks. |
| `viewport` | `[1280, 720]` | Page size in CSS pixels, which is also the screenshot size. Smaller draws faster. |
| `frame_ms` | `16` | Maximum game-time jump when larger than 16, up to 100. Larger jumps usually draw fewer frames, but a timer due more often fires only once per jump. Segment boundaries can require shorter jumps. |
| `keep_profile` | `false` | Keep the browser profile, and so saves in local storage, between sessions. Kept in `%LOCALAPPDATA%\Joshua\profiles` (on Linux, `~/.config/joshua/profiles`). |
| `memory_mb` | `2048` | The browser is stopped if its processes use more, 256 to 65536. |
| `degrees_per_100px` | none | [How far `mouse_move [100, 0]` turns the view](#turning-by-degrees), 0.1 to 360. |
| `view_degrees` | `90` | [How wide the view is](#turning-by-degrees), left edge to right edge, 20 to 160. Makes `look_at` exact. Needs `degrees_per_100px`. |
| `tilt_per_100px` | none | [How far `mouse_move [0, 100]` tilts the view down](#turning-by-degrees), 0.1 to 360, negative if it tilts up. Without it `look_at` only turns left and right. Needs `degrees_per_100px`. |
| `notes` | `""` | Controls and goals, shown to the agent. |

What to expect:

- `mouse_to` is in page pixels. When the page asks for pointer lock it is told
  it has it, and `mouse_move` arrives as `mousemove` events with exact
  `movementX`/`movementY`. Esc lets go of it, as in a real browser.
- Each step reports what the page said since the last one: console errors,
  uncaught exceptions, dialogs (dismissed), refused requests, and the return
  value of `window.joshuaState()` if the page defines it. A game author can
  expose position, health or the level there. All of it is written by the page.
- Popups are closed, downloads and service workers refused, sound muted.
- `end_session` always closes the browser. A step that takes more than 120 s of
  real time (or 15 s per second of game time, if more), or a browser over
  `memory_mb`, ends the session with the reason.
- Once the game has captured the mouse, `mouse_to` does nothing, since a captured
  pointer has no place, and the agent is told so. A game inside an iframe works
  the same.
- Not held: CSS animations run on real time during a step (they are stopped
  between steps), and so would audio clocks. A Web Worker keeps running between
  steps too; the agent is warned when the page starts one.

## Tools

| Tool | What it does |
| --- | --- |
| `list_games` | The allowed games and their notes. |
| `start_game` | Start or attach, hold still, return a screenshot. |
| `step` | Let it run, play a list of timed segments, hold still, return a screenshot. From 800 ms of input, also a strip of small pictures from during the step. |
| `look_around` | Turn left, right and back, and return the views left, ahead and right as one image. Needs [`degrees_per_100px`](#turning-by-degrees). |
| `repause` | Press the pause key once more, when a toggle is out of step. Window games only. |
| `try_pause` | For a window game listed with `"hold": "none"`: [find its pause settings](#adding-a-game). |
| `look` | The latest screenshot again, one of the last 20 by number, or a `region` of it enlarged. `"grid": true` draws labelled pixel coordinates over it. The game does not run. |
| `save_notes` | Replace or add to [the notes agents keep about a game](#notes-between-sessions). |
| `end_session` | Let go (a frozen game is thawed, a paused one stays paused); optionally close a game this session started. It gets 20 s to close, in case it is saving, and is then ended. |

A segment is `{"ms": 300, "keys": ["up"], "buttons": ["left"], "mouse_to": [x, y],
"mouse_move": [dx, dy], "turn": degrees, "look_at": [x, y], "scroll": [0, 3], "type_text": "Ann", "picture": true}`; only `ms` is required. `mouse_to` uses screenshot
pixels, `mouse_move` is relative motion for camera control or a captured mouse,
and `turn` is the same [in degrees](#turning-by-degrees). `look_at` turns the view
to face a screenshot pixel, in the first segment only, since later ones no longer
look at that screenshot. `"picture": true` takes a small picture as that segment
ends, up to three a step, in place of the automatic strip.
`scroll` turns the mouse wheel by `[right, down]` notches as the segment starts, up
to 30 each way: `[0, 3]` is three clicks down, `[0, -3]` three up. In a window game
the pointer has to be over the game.
`type_text` enters characters into the text box that has the focus, up to 200 a
segment. They are not key presses: a game that listens for keys may not notice
them. In a browser game the agent is told when no text box had the focus. Text
that could pass for the pause key of a `pause_key` game (its letter, in either
case) is refused, as the key itself is.
Each `step` also reports how much of the picture changed noticeably since the
previous screenshot when comparable, helping detect blocked movement or ignored
menu presses. Key names include letters, digits, `up`, `enter` (or `return`),
`esc` (or `escape`), `space`, `shift`, `ctrl` (or `control`), `alt`, `f1` to
`f12`, and `pause`, plus standard arrow/modifier aliases; the full list is in
`src/joshua/timeline.py`. One step is at most 15 seconds and 60 segments.
Combinations that leave or close the game are refused: Alt with Tab, Esc, Space,
Enter (which often toggles fullscreen) or F4, Ctrl+Esc, and Ctrl+Alt+F12 (the
user's abort).

A step of 800 ms or more ends early when the player seems blocked: a movement key
(WASD or arrows) is held, and for about a second the view shows nothing it has
not shown in the last two. The agent is told, and can send
`"stop_when_blocked": false` to keep pushing. Scenery that repeats exactly, such
as a tiled wall passed slowly, could end a step that was getting somewhere. A walk
too short for that, but getting nowhere as it ends, gets a note that something may
be in the way. In a game with `degrees_per_100px`, where walking should move the
whole view, drifting clouds and swaying grass do not count as getting somewhere.

The agent can also have a step end as soon as something appears, such as a prompt
or a dialog: `"stop_on_change": {"region": [left, top, right, bottom], "threshold": 2}`
watches that part of the screenshot, and ends the input once more than `threshold`
percent of it (2 unless given) looks noticeably different from when the input began.
It looks about five times a second, at a picture 320 pixels wide, so very small or
brief changes can be missed.

### Turning by degrees

If you know how far `mouse_move [100, 0]` turns the view right, give the game
`"degrees_per_100px"`, and the agent gets `turn`, `look_at` and `look_around`. To measure
it, count how many of them make a full turn, and divide 360 by that. It changes
with the game's mouse sensitivity, and games with mouse acceleration have no
single value.

`look_at` also needs the width of the view. It is taken to be 90 degrees until you
give `"view_degrees"`; if it is really 75 to 105, aiming two or three times still
gets there. To measure it, put something narrow in the middle of the screenshot,
turn 20 degrees, and read how many pixels from the middle it is now. In a
screenshot 1280 wide, the view is `2 * atan(640 * tan(20°) / pixels)`. Zooming or
aiming down sights changes it.

Measure both again after changing a game's field of view, by its settings or a
mod: it changes the width of the view and can change the turn rate too. In
Fallout: New Vegas, 100 pixels turn 8.4 degrees at a field of view of 75 and 5.73
at 110, with the same mouse sensitivity.

### Notes between sessions

An agent can save up to 3000 characters about a game with `save_notes`: controls,
distances, where things are. The next one to call `start_game` gets them, marked
as an earlier player's words rather than yours. `"mode": "append"` adds a dated
entry; otherwise the new notes replace the old, which are kept once more as a `.bak`
file. They are plain files in `notes/`, beside `games.json`; edit or delete them as
you like. A wrong note misleads every
later player until someone corrects it.

### Session records

Every session is recorded in its own folder in `sessions/`, beside `games.json`:
`log.jsonl` has a line for each tool call with its arguments, the reply and the
time, and the pictures the agent got are beside it. They stay on the PC that runs
the game. A call that cannot be written is left out, which shows as a gap in the
numbers. Beyond 1 GB in all, the oldest are deleted. Set `JOSHUA_LOG` to another
folder, or to `off` to record nothing.

[`skills/joshua/SKILL.md`](skills/joshua/SKILL.md) is an Agent Skill for the
playing agent: a look, act, check loop and what to do about pause menus,
warnings, turns, menus and saves. Copy the folder into the agent's skills
directory. Game-specific facts stay in each game's notes.

## Behavior to expect

- Input is sent only while the game is in front. Switching away stops the step and
  releases everything held.
- Hold Ctrl+Alt+F12 during a step to stop its input. It does not end the session;
  call `end_session` to let go of the game. While you hold it, the pause key
  is not sent either, so a paused game is left running.
- If the agent's program closes during a step, the step ends there: keys are
  released and the game is held or let go as usual. Only a Joshua process ended by
  force (Task Manager, say) in the middle of a step can leave a key down; press and
  release that key once to free it.
- The server waits for you to be idle for two seconds before taking focus. The
  game stays held while it waits.
- A screenshot covers the game's drawing area only, and is skipped if the game is
  not in front or another window is over it. The corners are blacked out, because
  Windows 11 rounds them and the desktop shows through.
- Windows occasionally refuses to bring a newly launched game forward. The start
  fails, the game is closed again, and trying once more has worked.
- With `freeze`: typing into the frozen window may be delivered when it resumes,
  Windows may mark it "Not Responding" if you click it, and if the server dies,
  Windows thaws the game.
- Exclusive fullscreen captures as black: run windowed or borderless. Games
  running as administrator cannot be controlled. Keyboard and mouse only.

## Development

```powershell
python -m unittest discover -s tests -v
```

By default the tests start no game, suspend nothing and send no real input. One
group is opt-in: with `JOSHUA_LIVE=1`, the real server, over stdio and over HTTP
on loopback, plays `tests/pausebox.py`, a small Tk window that pauses with P,
using real input and screenshots. It takes the screen and keyboard for about a
minute, so leave the computer alone. Nothing is suspended.

The browser tests run whenever Playwright and its Chromium are installed for the
Python running them, and skip with the reason otherwise. They are headless and
take nothing from the desktop; `tests/browserpage.html` stands in for a game:

```powershell
python -m unittest discover -s tests -p "test_browser*.py" -v
```

On Linux only the platform-neutral tests run; the Windows ones skip. GitHub
Actions runs the suite on Windows and Linux at every push, browser tests
included (`.github/workflows/tests.yml`). It never runs the opt-in group.

Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Status: [docs/STATUS.md](docs/STATUS.md). Roadmap: [docs/ROADMAP.md](docs/ROADMAP.md).

## License

[MIT](LICENSE).
