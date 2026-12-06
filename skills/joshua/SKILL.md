---
name: joshua
description: How to play a game through the Joshua MCP server (start_game, step, repause, look, end_session) without getting lost, fighting the pause, or misjudging turns. Use whenever you play, or are about to play, a game with Joshua's tools.
---

# Playing a game with Joshua

Joshua holds the game still between your steps. You have as much time to think
as you want. Slow and careful wins; fast and confident gets lost.

## Before you start

Use one connection for the whole game. If your client opens a new MCP session
partway through, Joshua sees a second player and turns you away.

Read the notes that start_game returns. They hold this game's own facts: keys,
how far a mouse movement turns the camera, what is safe to touch. Where the
notes and this skill disagree, the notes win.

## Every turn, the same loop

1. Look at the screenshot. Write one line: what you see.
2. Write one line: what you will do, and what the next screenshot should show.
3. Send one small step: 200 to 500 ms of movement, or about 100 ms for a tap.
4. Compare the new screenshot with what you expected. Did it happen?

If the same action changed nothing twice in a row, do not send it a third
time. Try something different, or tell the user. Put several actions in one
step only after you have seen each one work on its own.

## If you see this, do that

**A step's screenshot shows the game's pause menu** (Continue, Save, Load,
Quit and so on). The pause is out of step. Call repause once, then read its
reply. Do not press Enter, click, or choose anything in that menu. It is not
the main menu, and nothing in it needs doing. A repause screenshot may show the
menu anyway; the repause reply says whether that is expected.

**A step says "Warning: the picture kept changing".** Read the part in
brackets. It ends with how much of the picture the box around the changes
covers; judge by that, not by the share of pixels. Then decide:
- The box covers much of the picture, even if very few pixels changed: the game
  is probably still running. Call repause once.
- The box is one small area, such as a corner with numbers or a clock: the game
  is paused. Do not call repause. Mention it to the user once and carry on.

Never call repause twice in a row without reading the reply in between: each
call flips the pause. When a repause reply says the picture held still, the
game is paused. Stop there. If the repause reply warns too, that repause
probably un-paused a game that was already paused: call repause one more time,
then stop and tell the user.

**You need to turn.** Do not judge a turn by how the screenshot looks; small
turns look big. Use the turn figure in the game's notes and do the arithmetic,
then check against something fixed, such as a compass on screen. If the notes
give no figure, measure one: repeat the same mouse_move, for example [100, 0],
and count how many it takes to come back to the same view. 360 degrees divided
by that count is the size of one.

**You are walking indoors.** Use short steps. If a step of walking barely
changes the picture, you are against a wall or a closed door: turn or use it,
do not keep walking.

**A menu is open.** Before you confirm anything (Enter, e, a click), find the
highlighted item in the screenshot and name it. If it is not the one you want,
move the highlight first. If the arrow keys stop moving the highlight, the mouse
pointer may be resting on an item: move it away with mouse_move, for example
[0, 400].

**A click is refused because the mouse pointer is not over the game.** Some
games draw their own cursor, which can look on target while the real pointer is
outside the window. Send mouse_to with the middle of the screenshot, aim again,
then click.

**Anything to do with saves.** Never overwrite, delete or load a save, and stay
out of save and load menus, unless the user or the game's notes say otherwise.

**A step stopped early, or has no screenshot.** The user is probably using the
computer. Do not retry. Tell the user and wait for them.

**"Another player is using Joshua".** Do not retry in a loop. Tell the user.

## When to stop and report

Stop and tell the user what you see, in plain words, when you are lost, when a
screen you do not recognize is up, when the pause still seems wrong after two
repauses, or when three different tries at the same thing all failed. A short report is
worth more than a long loop.

## Before you say you made it

Do not report success because the last step should have worked. Look at the
last screenshot and name what in it proves you reached the goal: the doorway
behind you, the room you were sent to, the object you were meant to face. If
the goal asks you to stand somewhere, check with a turn or a look that you are
past it, not on it or short of it. If nothing in the picture proves it, say you
are not sure and describe what you see. "I think I made it, here is what I see"
is a good report; "Succeeded" with no proof is a bad one.

## Finishing

Call end_session when you are done. Leave the game open unless the user asked
you to close it.
