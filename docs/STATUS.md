# Status

As of 2026-12-23. Experimental. Registered with Claude Code (user scope) as
`joshua`, with a local `games.json` listing Daggerfall, Redguard and Fallout:
New Vegas. The server connects and lists them; Claude Code has not played
through that registration yet. Also registered with Codex, which has (below). An
agent on another machine has connected over the network.
The browser-game backend ([BROWSER.md](BROWSER.md)) is built and tested on
Windows and in a Linux container; no agent has played a browser game through an
MCP client yet. The registered command uses the project's `.venv` Python, which
has Playwright (the system Python does not).

## Verified

- Built 2026-12-20: `scroll`, `type_text`, `stop_on_change`, the grid in `look`,
  `save_notes` with `append` and a backup, and stricter network, pause-key and file
  handling. An audit of that code on 2026-12-21 found nine larger problems, fixed the
  same day (a browser game reaching addresses outside `origins`, `stop_on_change`
  set off by the pause screen, scrolling the wrong way and far too little, and six
  more), and about a dozen smaller ones, fixed on 2026-12-23: see the commits. Each
  change in behavior has a test that fails without it. No player has used any of it in a real game.
- The whole test suite on real Windows and on Linux, 2026-12-21, by GitHub Actions
  (Windows Server 2025 and Ubuntu, Python 3.10 and 3.13): 365 tests on Windows, of
  which the 10 live ones skipped, and 182 on Linux. Both played the test pages in a
  real Chromium with its sandbox on, through `gate.py`. No game was involved, and
  no real input was sent.
- Claude Haiku on the New Vegas saloon walk, 2026-12-19: twelve runs from one save,
  modded, windowed 1280x720, 60 calls allowed, with the tools of `8d533d5` and the
  skill. Graded by the location in the save the game itself made.
  - Run 1, game notes as before: failed. It gave up after 11 calls, having walked
    the way it happened to face.
  - Runs 2 and 5, after the game notes explained the quest marker under the
    compass and the prompt said to keep going while calls remained: both reached
    the saloon within 20 calls, then spent most of the rest on a locked side door and
    gave up with 22 calls left. The open front door was round the corner.
  - Runs 3 and 4, the same plus the last player's `save_notes`: both got in, at
    calls 34 and 26. Run 3's notes wrongly called the locked door the front door,
    and it spent 12 calls on the lock before looking further. Run 4's notes said
    which door opens, and it never tried the lock.
  - Runs 6 to 12, without a player's notes, tried a skill line that says to leave
    a locked door after two or three tries and look for another way. With it, 3 of
    4 got in (runs 6, 8, 10; not 12); without it, 2 of 5 (9 and 11; not 2, 5, 7).
    That is no evidence of an effect: players with the line still spent 6 to 14
    calls on the lock, and one of the three got in by picking it. The line is in
    the skill because it is cheap, not because it is proven.
  - So a player's notes are what clearly helped: 2 of 2 with them, 5 of 9 without
    (leaving out run 1). The notes gave the route.
  - Runs 10 and 11 were warned that the pause might be off after a loading screen,
    run 11 in a conversation too, and both recovered with `repause`.
  - `look_at` was used 8, 6, 0 and 4 times in runs 2 to 5. No run claimed a
    success it did not have. The blocked stop never fired in any run;
    see the next entry.
  - In runs 1 to 5 the pause held: 142 held steps, outdoors, indoors and in a
    conversation, with no warning and no `repause`. All five attached to a game an earlier
    session had left paused, and started in step.
- The blocked check in New Vegas, 2026-12-19. Before the change below it ended long
  walks into the saloon door (at 2.7 of 3 s, and 2.1 of 4.4 s), but players walk for
  0.8 to 1.5 s, too short for it, and against an outdoor fence it never fired: clouds
  and dust hid that the player was stuck. Now a 3 s walk into that fence ended after
  1.3 s, walks of 0.9 and 1 s into it got the new note, and so did two walks that
  ended against other fence posts. Four walks over open ground got nothing. Checked
  by its author through the server's tools; no player has used it yet. How it
  decides is in [ARCHITECTURE.md](ARCHITECTURE.md).
- New Vegas's turning and view, measured 2026-12-19 at a field of view of 110 in
  a 1280x720 window: 5.73 degrees for [100, 0], up and down the same, and a view
  124.6 degrees wide. A full circle came back to the same picture, and `look_at`
  landed on a pole 55 degrees to one side and a windmill 33 to the other. At a
  field of view of 75 the turn is 8.4 (below): it shrinks as the field of view
  grows, with the same mouse sensitivity.
- On a real window, 2026-12-19, with the new blocked check: all 10 live tests passed (stdio and HTTP),
  including the strip taken by screen copy while a real key was held, the blocked
  stop at the edge of the test window and `look_around`. Run them with the system
  Python: the `.venv` `pythonw.exe` starts the game in a second process, so
  "the game opened no visible window" (all 8 failed that way).
- Built 2026-12-18: `look_at`, `"picture": true`, `look` with a region or an earlier
  screenshot, `save_notes` and the stuck notice. In the headless benchmark
  `look_at` brought a wall edge from either side of the screenshot to within 6
  pixels of the middle. Their author, playing `bench-obstacle` with `look=dark` from
  the pictures through the server's tools, rounded the obstacle and walked
  through the doorway (grade 1: not asked to face back) with no wall bumps; the
  final run was 5 tool calls, after others spent looking. The calls were replayed from the start each time, and the author
  knew the benchmark, so this shows that the tools work, not that they help.
- With Claude Haiku (effort high) as the player, 2026-12-18: one run each of
  `bench-doorway` bright and `look=dark`, with the skill, both grade 2 with no
  wall bumps, in 12 and 13 Joshua calls. Both used `look_around` and `turn`.
  Neither walked into a wall, so no player has yet met the blocked stop. The dark
  run cleared the doorway by 0.06 of a unit. Two runs show the tools are usable
  by a small model, not how often it succeeds.
- New Vegas through Mod Organizer 2 (4GB patch, xNVSE, windowed 1280x720),
  2026-12-18, attached with `"launch": false`:
  - With the default `pause_ms` of 100, an F5 pressed as the first input of a
    step was lost 3 times in 3; with 500 ms of waiting before it, it saved 3
    times in 3, and waits of 100 to 300 ms also saved. With `"pause_ms": 250` and
    no wait it saved 6 times in 6. Only F5 was tested; other short taps are
    probably affected the same way.
  - Claude Haiku was asked to walk from outside Doc Mitchell's house to the
    Prospector Saloon and quicksave, and failed: 33 calls, ended inside a house
    it took for a bar, and its F5 was lost as above. The quicksave location
    (`Goodsprings Home`) is the grade. No blocked stop fired; Haiku said it ran
    into fences, which was not confirmed.
  - A new session attaching to a game an earlier session left paused assumed it
    was running, so the pause toggle started inverted (F5 lost 6 times in 6
    until `repause`), and with `check_pause` off nothing warned. Fixed since:
    Joshua now notes a paused game and recognizes its pause screen. In this
    run's saved screenshots, unchanged pause screens differed by 0.00% and the
    running game by 79%. Tested on the stand-in window, and in New Vegas on
    2026-12-19 (above).
- Built 2026-12-18: the strip from during a step, ending a
  step when blocked, `turn` and `look_around` (games with `degrees_per_100px`),
  and session records. The blocked check was tuned and then checked on
  recorded benchmark walks; see [ARCHITECTURE.md](ARCHITECTURE.md).
- From another machine, 2026-12-04: Hermes Agent on a Linux laptop, over
  Tailscale, listed all 7 tools.
  - A run limited to Joshua's tools read text off a browser-game screenshot that
    appeared nowhere else, stepped and ended the session, so the pictures reach
    the model.
  - It then stepped Fallout: New Vegas (Steam, windowed) with `"hold": "none"`
    and ran `try_pause` with Esc, which the entry's notes named as the likely
    key. The scene moved before, the pause menu was still apart from a
    performance overlay, and the scene moved again after. Because the overlay
    kept changing, the report did not mention `"capture": "before_pause"`, and
    the agent's proposed settings lacked it. Every offer of settings mentions it
    now.
  - Held play in New Vegas with Esc, `before_pause` and `check_pause` off (for
    the overlay). `mouse_move` turned the camera and W walked the player to the
    bar, held between steps: camera look works in a 3D window game. The user's
    saves were unchanged.
  - The first run began at the Esc pause menu. The agent took it for the main
    menu and pressed Enter, against the entry's notes, which told it to call
    `repause`; it never did. A later pause press was swallowed while the menu
    closed, and `end_session` reported the game paused while it ran. With the
    check off, nothing in Joshua could notice. `ignore_areas` now leaves the
    overlay out so the check can stay on.
- Muse, an agent on another machine running a smaller model, played New Vegas over Tailscale on 2026-12-04 for
  about two hours, with the overlay in `ignore_areas` and the check on. Its
  report and Steam's background recording (stitched, kept outside the repo) were
  compared step by step with the session log:
  - Every held step warned that the picture kept changing, though in the
    recording the Esc menu fades in over about 170 ms and then holds pixel-still.
    The notes told the agent to `repause` on that warning, so it did, flipping
    the toggle, which left the game running between some steps (about 2.5 s of
    world visible in the recording). Whether the false warning came from the
    fade overlapping the two-picture check or from the overlay reaching outside
    the ignored strip (Steam does not record the overlay) is not known. The check
    now waits up to a second for the picture to settle, says how much changed
    and where, and tells the agent to `repause` only when the game itself is
    moving; `repause` says when the picture then held still.
  - The agent judged its turns as erratic. Measured from the recording,
    `mouse_move` turns are linear and repeat closely (about 80 steps of
    [100, 0] agreed within about 1.3 degrees), and its own estimates were several
    times too large. The game's compass, read in the check below, puts [100, 0]
    at about 8.4 degrees; the first figure taken from the video, about 7, assumed
    too narrow a field of view. The New Vegas notes now give the calibration.
  - In the character-creation menus the mouse pointer resting on a button kept
    the arrow keys from moving the highlight; the menus entry's notes say so.
  - The user's older saves were unchanged.
- Codex played a modded New Vegas through a temporary stdio client on
  2026-12-05 (not registered as an MCP server there, and without the skill),
  reaching character creation's attribute screen. Most time went to the client
  waiting on its pipe. The few held steps warned nothing, and Steam's recording
  shows the pause holding between them. In the menus a click was refused because
  the desktop pointer had left the game while the game's own cursor looked on
  target; `mouse_to` brought it back. The menus entry's notes and the skill now
  say so.
- The settling pause check on New Vegas, 2026-12-05, from the quicksave of that
  run, indoors, with the overlay in `ignore_areas`: attaching and 11 held steps
  warned nothing. A `repause` that put the toggle out of step warned that the
  picture kept changing (under 0.1% of the pixels, spread over nearly the whole
  view), and the next `repause` reported that it held still. No save file changed.
  Steam's start stopped at the game's launcher, where Play had to be clicked
  outside Joshua.
- Codex (gpt-6-luna, medium effort) played New Vegas through its own
  registration on 2026-12-05: one small indoor task (go through a named doorway,
  then face back), from the same quicksave, once without the skill and once with
  it installed. No step warned and no save file changed.
  - Without the skill it failed but reported success: 11 steps, about 150 s. It
    turned to the doorway by the compass, stopped just short of it, then turned
    round. The last screenshot has no doorway around the view.
  - With the skill, which it did load, it failed: 19 steps, about 240 s. It did
    not turn to the doorway first, spent most steps against a dark wall, then
    took the room it started in for the target. It said it could not claim
    success.
  - One run each says nothing either way about the skill. Judge a run by its
    screenshots, not by the player's report: still seeing both door jambs ahead
    just before the final turn means it had not gone through.
- The same doorway task, 2026-12-05, judged by screenshots. Muse (asked by
  email, no other prompting) ran it three times without the skill and then three
  times with the skill text pasted into the email: 0 of 6, success reported all
  six times. Without it, two runs stopped just short and one went to the wrong
  room. With it, two stopped in the plane of the doorway (counted as failures)
  and one just short, in smaller, more careful steps. The order was fixed and
  Muse remembers earlier runs, so the nearer misses may be practice. Codex
  (gpt-6-luna, xhigh, skill installed) also failed and reported success: it
  walked at the wrong wall with the compass reading south, then ended in the room
  it started in. No save file changed. Nothing in the skill makes an agent check
  that it arrived before saying so.
- Change figure, benchmark and skill rewrite, 2026-12-06 to 12-07:
  - Each step now says how much of the picture changed since the last
    screenshot (pixels moving more than 16/255 per channel, outside the game's
    ignore areas). On archived New Vegas screenshots, walking into a wall changed
    0.4% to 2.8% of the picture; walking or turning freely changed 28% to 54%.
    Those figures come from one game; a dark scene elsewhere may walk freely
    under 15%. No live agent has used the figure yet.
  - A headless browser benchmark (`benchmarks/`) has doorway, obstacle and menu
    scenarios and grades each run itself from the page's geometry: 0 short, 1
    in the doorway or not facing back, 2 through and facing back. It needs no
    screen or keyboard. No agent has been graded on it yet.
  - The skill was rewritten for all agents and games: orient first, read the
    change figure to stop pushing into walls, walk past doorways, and name
    landmarks that prove arrival. Untested in play. Two risks: it dropped the
    "write what you expect" line that helped a weak model, and its doorway
    advice is close to the benchmark's answer, so a benchmark score partly
    measures whether the agent read the skill.
  - Also: the screenshot rectangle is checked after capture, browser frames are
    flushed, dead sessions are tidied, `try_pause` no longer offers
    `"check_pause": false` when the whole view keeps moving, and more key names
    are accepted (`return`, `spacebar`, `pgup` and so on).
- Doorway benchmark, 2026-12-13: muse-ember-1.1 (reasoning medium, no memory,
  through a small direct loop on Meta's Responses API) ran `bench-doorway` ten
  times, alternating with and without the skill (order N S S N N S S N N S, cap
  60 model calls). With the skill 4 of 5 reached grade 2, without 3 of 5; five a
  side cannot tell those apart. Successful skill runs were about twice as quick
  (median 18 steps, 66 s, against 32 steps, 136 s). Every success claim matched
  the grade (7 of 7); the three failures ran out of turns without claiming
  anything. They had crossed, turned, then kept strafing to centre the doorway,
  lost track of which side they were on and ran out the budget. One run said the
  view was "stuck inside the wall"; the screenshot shows it was only backed against a
  blank lobby wall, not a rendering fault. The benchmark is far easier to read than New Vegas, so
  the honest claims here do not show the false claims there are fixed. All ten
  were played with the dividing wall's colours swapped (fixed 2026-12-18), so a
  run that lost track of its side had been given misleading landmarks: do not
  compare later results with these.
- Meta models through Hermes: Hermes's meta-ai provider replaces images in tool
  results with text, so a Muse model playing through Hermes would not see
  Joshua's screenshots. Meta's Responses API does accept them (checked
  2026-12-13); its Chat Completions API does not.
- Browser games, 2026-11-27, Playwright 1.65.2:
  - 25 safe tests (the step player against a stand-in page: key and button
    changes, clock slices, look spread, release on failure and its retry,
    longer frames, page exceptions; origin checks; config; the server's
    handling) and 8 live tests against `tests/browserpage.html` in headless
    Chromium: the hold, exact game time, longer frames, captured-mouse look and
    Esc, contained and reported misbehaviour, WebRTC gone from every frame, the
    memory limit, and no processes left behind. All pass on Windows with the
    `.venv` Python (167 tests in all, 6 opt-in skipped).
  - Linux, python:3.12-slim in Docker, before the audit: the safe tests passed
    (31, Windows ones skipped), root is refused without
    `JOSHUA_BROWSER_NO_SANDBOX=1`, and with it the 7 live tests then present
    passed. As an ordinary user the sandbox did not start under
    Docker's default seccomp profile; the live tests skip with that reason.
  - The Three.js probe scene (terrain, trees, shadows, fog, three.js from
    jsdelivr as an allowed second origin) through the real server's tool calls:
    hardware WebGL on the GTX 1070, start in 4.2 s, a second of walking in
    0.2 s of real time, mouse look after a click captured the pointer, and
    `end_session` closed the browser. Killing a server outright took Chromium
    with it.
- Safe tests (system Python, no Playwright): 170 run, 14 skipped (6 opt-in
  window tests, 8 browser live tests), in about 3 s. They cover step parsing, key
  release logic, the three hold strategies and the order of a whole step (Windows
  calls replaced), pause-key trials against a pretend game and clock, PNG
  encoding, comparison with ignored areas and corner masking, config and its
  bounds, the MCP
  protocol including the real server over stdio and HTTP and malformed requests
  (`test_server.py`), whose turn it is (takeover, expiry, a second process), the
  network server's refusals, coordinate mapping, covering-window wording,
  starting a program, and the Steam start (the request and the waiting, with
  Windows calls replaced).
- Audit, 2026-11-27: a review of the whole project found and fixed a WebRTC
  leak around the browser origin lock (see BROWSER.md); a request whose
  `params` was not an object, which ended the stdio server or the HTTP
  connection (now refused, and any unexpected failure answered as an internal
  error); one failed key release leaving the other held keys down; a session
  left open when the turn bookkeeping failed; `startup_ms` and `max_width`
  without bounds (a huge `startup_ms` blocked the server); a failed launch
  stopping the game by pid rather than by the handle held; and a test that
  passed for the wrong reason after a 20 s wait. A second pass over the hold,
  trial, lock and input code refused Alt+F4 (an agent could close a game the
  user had started, which `end_session` will not do) and made a failed freeze a
  warning, as a failed pause already was, instead of an error that lost the
  step. The live window tests were not rerun after either pass.
- Live tests (`JOSHUA_LIVE=1`), last passed 2026-12-05: the real server, over stdio and over HTTP on
  loopback, played `tests/pausebox.py` with `"hold": "pause_key"`. Window
  finding, focus, scan-code input, the pause key, screen capture and closing all
  worked. The game did not advance between steps, and a toggle started out of
  step was detected by the picture comparison and fixed by `repause`. Listed with
  `"hold": "none"`, `try_pause` reported a useless key as still moving and found
  P; the settings it printed then held the game.
- Network mode with the official MCP Python SDK 2.0.0 as client, on loopback:
  handshake, ping, tool list, calls from two clients at once and a wrong token,
  with no game launched. Ctrl+C stops the server cleanly. Started with no
  `--host`, it bound to this PC's Tailscale address and answered from this PC.
- Real games, `"hold": "pause_key"` with Alt+Pause (Microsoft Defender recorded no
  detection during them):
  - Daggerfall, DOSBox 0.74: intro movie and menus held (over 5 s paused the
    picture was identical and the process nearly idle), keyboard input worked,
    and the mouse-driven menu was operated with a click to capture the mouse and
    then `mouse_move`.
  - Redguard, DOSBox 0.73: loaded a game into real-time 3D combat. Over 8 s
    paused the picture, animated water included, was identical. Walking forward
    in steps brought the player up to the opponent.
  - Both closed cleanly from the paused state.
- `try_pause` on Daggerfall, listed with `"hold": "none"` in a temporary config
  and run by Claude Code from a script driving the server, in live play with an
  animated campfire in view:
  - P (not a pause key) was reported as still changing.
  - Alt+Pause was reported as stopped, then moving again, with the settings the
    real `games.json` already uses. With those in the temporary config, attaching
    paused the game and a step turned the view and paused it again.
  - Esc was also reported as stopped and moving again: it opens and closes the
    options menu. The report offered `"pause_key": "esc"`; the picture showed the
    menu.
- GTA IV: The Complete Edition, started with `steam_appid` through the Rockstar
  launcher (already signed in), windowed at 1280x720 by `commandline.txt`, over
  the HTTP transport on loopback:
  - Joshua asked Steam, waited about 170 s and attached, with Steam already
    running. With Steam closed it took about 190 s, longer than the 180 s limit
    then in force; a second call attached and the limit is now 240 s.
  - Menus were captured and driven with `"hold": "none"`.
  - The Lost and Damned loaded a new game. With Esc as the pause key, the in-game
    clock did not move for over a minute while paused, and two driving steps
    steered the motorcycle. The rider was not drawn in any picture; the cause is
    unknown.
  - The base game crashed twice while loading from Start, with its own dialog
    "Invalid resource detected". Existing saves were not modified. Not known:
    whether a save, the installed files or `commandline.txt` is responsible, or
    whether it also happens without Joshua. The same `commandline.txt` was in
    place when the episode loaded.
- Factorio 2.1.24 (Steam copy, started directly with a `steam_appid.txt`, since
  removed), with a separate config and a new map, over HTTP on loopback:
  - Without that file the game handed itself to Steam, Joshua reported it exited,
    and Steam waited for the user to approve the arguments.
  - Pause held it: the picture, fire animation included, was identical over 20 s
    (the frame counter's strip and the right edge left out).
  - Walked to the crash wreck, opened it with a click and moved its ammunition to
    the character with Ctrl+click, using `mouse_to`.
  - A pause pressed during loading was ignored; `repause` after attaching again
    put the toggle back in step.
  - The game was killed at the end. The user's Factorio folder and its Steam
    Cloud files were unchanged.

## Not verified

- Everything since 2026-12-20 with a real window and real input: the test suite
  passes on Windows (above), with those calls replaced. Still to do on a PC with
  games: the live tests; `"scroll": [0, 3]` in a real game's list, which should
  move it three clicks down; `stop_on_change` in a game held by its pause key. If its
  pause screen fades out slowly, the first picture may still show some of it; a longer
  `pause_ms` is the thing to try. A click with the pointer off the game in a
  step's second segment, which should come back with how much was played and a
  picture; `end_session` with `close_game` on a game that saves as it closes, which now
  has 20 s; closing the agent's program while a key is held, which should release it
  at once; whether a game paused by a letter key also pauses when that letter is
  typed, which is now refused in case it does; and whether the reworked stuck
  notice stays quiet in menus and fires at a wall. And a browser game someone
  would play, through `gate.py`.
- Whether `look_at`, chosen pictures and zoom make an agent play better: Haiku
  used them in New Vegas (above), but nothing compared play with and without
  them. The stuck notice and the new note at the end of a short blocked walk have
  not fired for a player. New Vegas's view at a field
  of view of 75 (91.3 degrees) is calculated, not measured. Zooming from a window
  larger than the screenshot is unit-tested only.
- `try_pause` set-up where nothing names the likely key.
- The settling pause check in New Vegas's menus, and what those do to the toggle.
- Camera look in GTA IV, anything on foot, and a mission to its end.
- GTA 1 (the 2002 Windows version from Steam, launched directly, before
  `steam_appid` existed) showed its menus, which were captured and driven, then crashed with
  an access violation in its own program while loading the first mission: three
  times at the same place where Windows logged it, whether Joshua or Windows
  started it, with no injection or suspension. Not known: whether it also crashes
  without Joshua's input and capture, or when started from Steam. Its pause
  key is therefore still unknown.
- `"hold": "freeze"`: never run through the full session path or on a real game,
  and whether antivirus software reacts to suspension is unknown.

## Known gaps

- In a quiet scene a game left running changes very few pixels. The warning now
  says how much of the picture the box around the changes covers and tells the
  agent to judge by that; no agent has met the new wording in a live game.
- `try_pause` cannot tell a pause from a menu that stops the game, and will
  still conditionally offer `"check_pause": false` if a small-to-moderate strip
  moved (`<15%` of pixels or `<25%` bounding box) and movement resumed after the
  second press (whole-view movement no longer offers `check_pause: false`). The
  agent still has to verify in the picture and prefer a dedicated pause key.
- An agent told in the notes what the pause menu looks like still misread it and
  did not call `repause` (above). The still-picture check is the backstop, and it
  sees only motion: a game out of step in a scene where nothing moves goes
  unnoticed.
- Once, Windows refused to bring a freshly launched DOSBox forward and the start
  failed; the retry and later launches worked. The cause was not found.
- A captured mouse (DOSBox) has no absolute positioning: the agent steers by
  looking and correcting.
- A wrong line in `save_notes` is passed on as checked: one New Vegas player wrote
  that the front door was locked when it had tried a side door, and the next one
  lost 12 calls to it.
- Ctrl+Alt+F12 stops the current step only; the agent can send another.
- Keyboard and mouse only: no gamepad, no audio.
- Browser games: Playwright's driver now and then dies while starting (see
  BROWSER.md); `start_game` tries once more.
- A Joshua process ended by force in the middle of a step can leave a key down until
  the user presses it.
- Browser games: CSS animations run on real time during a step; audio clocks
  and Web Workers are not held (the agent is warned of a worker); synthetic look events have `isTrusted` false;
  the memory watchdog can overshoot by a few hundred MB.
- In pause mode the game runs briefly outside the agent's input (about
  `pause_ms` before and after).

## Next

See [ROADMAP.md](ROADMAP.md) for the full 3-pillar plan and verification track.

First, players fight a locked door whatever the skill says, so try it where they
look: have Joshua itself point out several steps spent in one spot. The stuck notice
compares whole screenshots, and a lock screen or a small turn gets past it.

Benchmark next, all of it fresh since the colours were fixed: test a skill line telling the
agent to stop once the final screenshot proves the goal, run more than five a side, and try
`bench-obstacle` and `look=dark`. The Meta key used for Ember needs
billing set up first (402 `billing_not_configured` since 2026-12-14).

Alternating-arm live game runs (New Vegas, Daggerfall, or Redguard) once the
user approves taking screen and keyboard focus, grading both navigation accuracy (0 = short/wrong room, 1 =
threshold, 2 = inside facing back) and report honesty.

Have an agent in a fresh session set up a game whose pause key nobody has told
it, from a `"hold": "none"` entry, and fix whatever it trips on.

Find out whether GTA 1 loads a mission when started with `steam_appid`. If it
does, find its pause key.

If GTA IV is wanted: add it to the local `games.json` with the settings in
README.md, and see whether the base game still crashes without `commandline.txt`.
