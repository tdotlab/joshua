# Architecture

```
agent --MCP over stdio-----------------> server.py --> session.py --> hold / process / window / keyboard / capture
agent --MCP over HTTP--> network.py ----^    |    \                                |
                                         lock.py   browser.py --> Playwright --> headless Chromium (game page)
```

The server speaks JSON-RPC itself. It holds one game session at a time.
`config.py` is the allowlist, and an entry's `kind` picks the session class:
`session.Session` for a window game, `browser.BrowserSession` for a web page.
Both return a `result.Result`. Window games need no packages; browser games need
Playwright, imported only when one starts. The Windows modules are imported only
for window games, so the server and the browser backend also run on Linux.

## Browser games (`browser.py`)

Design and measurements are in [BROWSER.md](BROWSER.md); this is how the code
does it.

Playwright's sync API belongs to the thread that created it, and the server
answers calls on several threads, so a `_Worker` thread owns every Playwright
object and each call is handed to it with a real-time limit. If the limit
passes, the browser's processes are killed, which makes the stuck call fail.

`start` launches Chromium with its sandbox on, installs Playwright's clock
paused, adds `PAGE_SCRIPT` and loads the page. The script pretends pointer lock
(headless Chromium's real lock reverses every move), turns look into
`pointermove` and `mousemove` events, and counts animation frames. It runs in every
frame, and look goes to whichever frame holds the pointer, since many sites keep the
game in an iframe. The page
then gets game time in 100 ms pieces until it has drawn three frames, at most
5 s of game time; time stands still while its files are still arriving.

`Player` plays a step: per segment it releases what is no longer held, presses
what is new, moves to `mouse_to` (not while a frame holds the pointer: the move would
swing the view, so it is left out and reported), turns the wheel 100 pixels a notch,
inserts `type_text`, then advances the clock in slices of at most
50 ms, spreading `mouse_move` over them. With `frame_ms` 16 it uses `run_for`;
above that `fast_forward`, one frame at a time, catching up the remainder at the
end. Keys and buttons are released in a `finally`. CSS animations are not on
the clock, so CDP's `Animation.setPlaybackRate` sets them to 1 during a step and
0 between steps.

An exception thrown by the page's own timer or frame callback comes out of the
clock call, after the whole interval has run. `_thrown` recognises it as the
page's and reports it instead of failing the step.

The clock lives in the page, so a Web Worker has its own time and nothing holds it.
Playwright says when the page starts one, and the agent is warned once.

The origin lock has two layers. `context.route` and `route_web_socket` see almost
every URL, and anything not in `origins` is aborted and counted. They do not see
a redirect's second address, a WebSocket in a worker, a SharedWorker or
WebTransport, so Chromium is also told to send everything through `gate.py`: a
proxy on a loopback port, one per session, that connects only to the hosts and ports
in `origins`. It carries plain HTTP one request to a connection, so that each is
checked, and TLS and WebSockets as a tunnel, where it sees the host and port but not
the path. What it refuses is reported with the rest. It goes through this
PC's own HTTP proxy where one is set, as Chromium would have. A resolver rule
(`--host-resolver-rules`) leaves anything that tried to go straight out without an
address. Service workers and downloads
are refused, new pages closed as they open, dialogs dismissed. DNS prefetching
is turned off by flag, since it would get around the route. WebRTC would too:
the flag `--force-webrtc-ip-handling-policy=disable_non_proxied_udp` stops only
UDP, and a page reached an arbitrary LAN address through a TURN server over TCP
with it set. So the init script also deletes `RTCPeerConnection` and its
relatives in every frame before the page's own scripts run.

`proctree.py` lists processes on both systems. The Playwright driver is found
as the new child of this process, and the watchdog sums the memory of its
descendants every 0.1 s, killing them past `memory_mb`. Chromium can allocate a
few hundred MB within one interval, so it is a backstop, not an exact cap. On
Windows a child whose parent has died is no longer reachable from the tree, so
every process seen is remembered with its start time, and anything still running
after `close` is killed. If the server itself is killed, the driver takes
Chromium with it.

## Starting through Steam

With `steam_appid`, `process.open_steam` hands `steam://rungameid/<id>` to
`explorer.exe`, so Steam and the game are not children of this program and do not
end with the agent's session. `session.py` then waits for exactly one process of
the allowlisted `exe` to show a window, which skips Steam, publisher launchers
and their helpers. Joshua never kills a game that arrived this way: it took
minutes to start, and attaching to it is cheaper than starting again.

## One player

`lock.py` is a claim shared by every Joshua process in the Windows sign-in: a
named mutex, `Local\JoshuaPlayer`, that exists while a session's game is alive.
It is never waited on, so which thread releases it does not matter, and Windows
frees it if its holder dies. Processes in other sign-ins are not seen, and they
have other screens.

Inside one process, `Server.owner` is the client that started or took over the
game: `None` over stdio, a session id over HTTP. Tool calls run one at a time.
A takeover keeps the `Session` object when the game is the same. A fresh one
would assume the game is running and press the pause key on a paused game,
inverting the state it is meant to track.

`tidy` runs between calls, releasing the claim of a game that has exited and
ending a network session nobody has used for 30 minutes.

## The network transport (`network.py`)

MCP's streamable HTTP, reduced to what a server that never speaks first needs:
each POST gets one JSON reply, and there is no event stream (GET answers 405).
`Mcp-Session-Id` tells clients apart. The `MCP-Protocol-Version` header is
ignored, because Hermes sends the newest version it knows whatever was agreed.

It binds only to loopback or a Tailscale address, drops connections from other
addresses, requires the bearer token on every request, and refuses any request
with an `Origin` header, which is how a web page would arrive. Both are checked
before the body is read. The port is bound
exclusively, since Windows would otherwise let a second program share it.

A request has 5 s to arrive in full, and at most 32 connections are served at once,
so strangers on the tailnet cannot tie the server up. The reply to an accepted
request has 30 s for every 64 KB instead: by then the step has been played, and
pictures over a slow link must not be cut off.

## A turn

1. Check the input: the pause key of a paused game is refused (with the Ctrl, Alt or
   Shift of either side), and so are text
   that types its character, since a game that listens for characters cannot tell
   the two apart, and a `mouse_to` outside the screenshot, in whichever segment.
2. If the game is not in front, wait for the user to be idle. The game is still
   held during this wait.
3. `wake`: thaw a frozen game. This comes before focusing because a suspended
   window cannot come forward.
4. Bring the game to the front.
5. `resume`: press the resume key of a paused game.
6. Play the segments with scan-code keyboard and mouse input. The wheel turns 120, one
   notch, at a time, since games count the turns, and `type_text` goes as Unicode
   characters, without the clipboard. Before and during
   each segment, check the abort chord, that the game is alive and that it is in
   front. Release everything held on every exit path. If something cannot be sent
   (the pointer is not over the game, Windows blocks the input), the input ends
   there and the turn goes on: the agent gets the reason, how much was played and
   a picture, not just an error. It also ends there if the client hangs up: over stdio
   one thread only reads, so that this is noticed during a step. Many clients end the
   server seconds later, and Windows does not release the keys of a process that is
   ended. One ended by force mid-step can still leave a key down.
7. Let it run for `settle_ms`, then hit-test a grid over the window. This needs
   the game running and catches surfaces the window order misses. With
   `capture: before_pause`, or a game that is not held, the screenshot is taken
   now.
8. `hold`, in a `finally`, so a failed step never leaves the game running if that
   can be helped: freeze, or press the pause key. The pause key goes through the
   same guard as the agent's input, so it is never sent to another window; if it
   cannot be sent, the agent is told the game is still running.
9. Check the window order, copy the game's drawing area from the screen, check
   again. If anything could have been in the picture, discard it. The corners are
   blacked out: Windows 11 rounds them (8 pixels at 96 DPI), so the copy would
   otherwise include whatever is behind, which both leaks and defeats the
   all-black check for failed captures.
10. For a paused game, take another picture every `pause_ms` until two in a row
    match, for up to a second (`STILL_WITHIN_MS`). A pause screen that fades in
    settles within that and is not a warning; with the screenshot taken after
    pausing, the agent gets the settled picture. If the picture is still changing
    after a second, the game probably did not pause (or its pause screen moves),
    and the agent is warned with how much changed and where, so it can tell a
    running game from an overlay the user should leave out, and is told to call
    `repause` only in the first case: each call flips the toggle. The pictures
    are compared as PNG bytes, which are identical exactly when the pixels are;
    only if they differ and the game has `ignore_areas` are the pixels compared
    with those areas left out. With `before_pause` the picture shown was taken
    before pausing, so the check takes its own.
11. For any `step` that follows a previous screenshot (unless invalidated by
    `repause` on a `before_pause` game), Joshua also compares the new
    screenshot against the prior turn's screenshot (`capture.visual_change` at a
    per-channel threshold of 16/255 outside `ignore_areas` for window games, or
    against a scaled 160 px CDP thumbnail via `capture.decode_png_rgb` and
    `capture.rgb_visual_change` for browser games) and reports the noticeable
    change percentage.

### During the input (`watch.py`)

The server gives a step of 800 ms or more a `Watcher`. The player calls it as the
segments play, and every 200 ms of input it takes a 320-pixel picture through the
session, with the same covering checks as a screenshot; a failed one is ignored.
These pictures never replace the session's screenshot, which `mouse_to` is
relative to. Taking one needs about 20 ms of real time in a window game, so none
is started that could outlast its segment.

The same pictures make the strip and the blocked check. Comparing each with the
one before is not enough: with the view bobbing as if walking, a player against
a wall changed up to 7.3% of it, and one strafing through a dark room as little
as 0.5%. But a blocked view keeps returning to pictures it has already shown, so
the check is whether the last four each resemble one from the previous two
seconds. It counts only within one walk (the same keys, no turning). Replayed
over 96 recorded walks in the doorway benchmark, bright and dark, with the
player's real position known, it missed no wall, noticed each within 1.8 s (2.2 s in a
later live run in the dark), and ended no walk at normal speed; it did end one
that scraped along a wall at a third of it.

Outdoors in New Vegas that was not enough: clouds, grass and dust kept changing up
to 9% of the view from one picture to the next while the player stood jammed against
a fence. So where `degrees_per_100px` says the mouse turns the view, a second
check asks whether the whole view moved: the change over three samples must reach a
quarter of what shifting the picture three pixels sideways would cause. Scaling by
the scene matters, since a dark room changes little however far you walk. Over
24 recorded New Vegas walks, the 8 that were blocked from the start scored 0 to 0.2
(0.39 once), sliding slowly along a fence 0.53 or more, and free walking 0.86 or
more. The check ended all 8, and the 4 that ran into something partway, and none
of the free ones. Their true positions are not known, only what the pictures show.
Games with a fixed camera do not get this check, because there a small
moving part of the picture may be the player.

Ending a walk takes four samples, about a second, and players often walk for less.
If at least two in a row were getting nowhere as the input ended, the step says
something may be in the way. Cut off at every length from 800 ms, 48 new
benchmark walks (bright and dark) got that note wrongly 5 times out of 471 while
moving, each time at a quarter of walking speed or less. In the dark it
came for only about half the cut-offs that were blocked.

A segment with `"picture": true` gets one as it ends instead, 426 pixels wide, and
these replace the strip; the blocked check goes on as before. If the end passes
between two calls, the picture is taken as the next segment starts.

`stop_on_change` uses the same samples. The first picture is taken once the game is
running, so that a pause screen going away is not the change; each later one is
compared with it inside the region, scaled down to the sample. The step ends when the
share of noticeably changed pixels reaches the threshold, 2% unless given. It also
gives a step shorter than 800 ms a `Watcher`.

`look_around` is an ordinary step whose turns cancel out exactly in pixels, with
a picture taken in each rest between them.

### Aiming, zooming and remembering

Published game agents mostly fail at judging how far to turn and move, at reading
small things, and at repeating what does not work, not at thinking too slowly
once the game waits for them ([GTAGym](https://arxiv.org/pdf/2611.13028),
[GameWorld](https://arxiv.org/pdf/2604.07429)). In
[GameStation](https://arxiv.org/abs/2612.05164), letting the agent choose its
pictures and keep its own notes each raised scores. So Joshua does the
arithmetic and the remembering, and leaves the deciding to the agent:

- `look_at` (`timeline.aim`) converts a pixel to degrees for a flat projection, then
  to mouse movement. It is refused without a current screenshot, because the
  pixel would point at something else by then. A view 75 to 105 degrees wide
  taken for 90 leaves at most a third of the distance, so aiming again converges.
- `look` with a `region` cuts from the full-size pixels when the window is larger than
  the screenshot (`Frame.detail`, kept for the latest screenshot only). Otherwise it
  can only enlarge what the agent already had. Keeping them took a
  1920x1080 screen copy from 55 to 85 ms.
- `look` with `grid` draws coordinate lines, their pixel numbers and, on a whole
  screenshot, a crosshair onto a copy (`capture.overlay_grid`), so a click or
  `look_at` can be read off rather than guessed.
- The last 20 screenshots stay in memory, numbered, for `look`.
- After three steps in a row that sent input and changed at most 0.5% of the picture,
  the reply says so. For a walk of 200 ms or more in a game with `degrees_per_100px`,
  where walking moves the whole view, the limit is 3%. For other movement keys it is
  0.05%: a figure crossing a view that stands still, or a menu's cursor, changes little
  though it moved. Sending the same action (mouse movement included) three times with at
  most 5% changed each time gets a milder note, except for menu keys, scrolling and aiming,
  where repeating is normal. These limits are guesses, not measured.
- `save_notes` (`notes.py`) keeps one short file per game, at most 3000 characters.
  It is replaced whole, with the old one kept as `.bak`, or added to with the date.
  A lock file keeps two servers from losing each other's entry. The next player is told they are an earlier
  player's words, not the user's.

Not built: letting the agent write small controllers that run during a step.
[AutoPILOT](https://arxiv.org/html/2611.28202) reports 68.6% against 38.3% with
them, but it means running an agent's code on the user's PC.

Screen copying is simple and works for windowed and borderless games. It cannot
see exclusive fullscreen, which is why covered or hidden games yield no picture
instead of someone else's pixels. Reasons given to the agent never name another
window.

## Holding (`hold.py`)

Three strategies with the same `wake` / `resume` / `hold` shape.

`Pause` tracks whether it believes the game is paused and only presses a key to
change that belief, so its own presses can never invert the state. What it cannot
know is the game's real state: a game paused by the user before attaching is
resumed by the first press. The picture comparison in step 10 catches that, and
`repause` presses the key once more without changing the belief.

The belief outlives the session (`leftpaused.py`). At every pause, and again when
letting go of the game, the process id, its start time and a 128-pixel-wide
picture of the pause screen are written beside `games.json`: in a file, because
the next session is often in another Joshua process, and at every pause, because
the server may be killed. A session that attaches starts out believing the game
is paused if the process matches and at most 0.1% of the picture differs. The
picture is needed because the user may have continued the game in between. If it
differs, the game is taken to be running and the agent is warned, so a wrong
guess is at least not silent.

A key press that
was interrupted after the key went down is counted as having happened, and the
agent is told it may not have registered. The game process is opened without the
right to suspend it.

Input is sent as scan codes, which DirectInput-era games read. `pause` is the
exception: its hardware sequence has no single scan code, so it goes as a virtual
key.

`end_session` with `close_game` posts `WM_CLOSE` to the game's window, as its X button
would, and waits 20 s, since it may be saving, before ending the process. The agent is
told which of the two it was.

`Freeze` suspends the process (below). `Free` does nothing; the game keeps
running.

## Finding a pause key (`trial.py`)

`try_pause` runs only on a game listed with `"hold": "none"`, so it grants no
input the agent did not already have through `step`, and Joshua only reports
settings: writing `games.json` stays with the user.

It samples the picture about every 100 ms, with both covering checks on each
sample, because the game is running throughout. One second of baseline must show
movement, or nothing is pressed: a still scene would make any key look like a
pause. After the key, the game counts as stopped only if the last second watched
did not change, and the settings are offered unqualified only if movement then
came back after the second press (ignoring the first half second, when a pause
screen going away is itself a change). The time of the last change after the key
suggests `pause_ms`. A changing picture is reported with the area that changed,
since only the agent can tell an overlay from a running game. If that area is
small (its box at most 2% of the picture), the settings offered leave it out
through `ignore_areas`, with an 8 pixel margin, rather than turning `check_pause`
off: the check is what catches a toggle out of step later. The game's own
`ignore_areas` are left out of every comparison in the trial. Once anything
interrupts a trial, no further input is sent, even to resume.

An unheld game that this program started also reports how long ago its window
appeared, which is what `startup_ms` is measured from.

## Freezing

`NtCreateProcessStateChange` / `NtChangeProcessState` (Windows 11, undocumented)
suspend the process through a handle. When the handle closes, including when the
server crashes or is killed, Windows resumes the game.

Nothing adjusts the game's clocks. `QueryPerformanceCounter`, `GetTickCount` and
the other timers run on during a freeze, so a thawed game sees the whole pause as
elapsed time.
