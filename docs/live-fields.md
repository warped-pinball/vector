# Extra live fields for one game

Some games have one thing worth watching that no other game has: the clock on
Safe Cracker, the door panels on Twilight Zone. The game's config can add these
to the live scores page with a few lines of Python. Nothing in the firmware or
the web UI has to know about the game.

```json
"Live": [
  "if ram[1540]: show['Time left'] = ram[1540], 200",
  "elif any(ram[5792 + 6 * up:5797 + 6 * up]): show['Sudden death'] = True"
]
```

The lines are the body of a function, one line per string, indented as Python
needs. It runs four times a second while a game is on, with:

- `ram`: the game's RAM, read only by convention. `ram[1540]` is one byte.
- `up`: the player whose turn it is, 0 for the first.
- `show`: an empty dict. What the lines put in it is shown, under its name.

The type of a value decides how the page draws it. There is no other display
setting:

| In the config | Sent as JSON | Shown as |
|---|---|---|
| `show['Goals'] = 3` | `"Goals": 3` | the name and the number, with thousands separators |
| `show['Mode'] = 'Multiball'` | `"Mode": "Multiball"` | the name and the text |
| `show['Time left'] = 131, 200` | `"Time left": [131, 200]` | the name and a bar, 131 out of 200 |
| `show['RIVER'] = 'R V  '` | `"RIVER": "R V  "` | the whole word with no other label, and the letters still in the text lit. Text is taken as letters when it is as long as its name and each character is the name's own or a space. From bits: `''.join(c if bits >> i & 1 else ' ' for i, c in enumerate('RIVER'))` |
| `show['Sudden death'] = True` | `"Sudden death": true` | the name alone, highlighted |

A bar that keeps falling is a clock, and the page puts the time left beside it
as `0:26`. It needs no setting for that. It works out the pace from the values
it has been sent, so a clock that loses five a second and one that counts whole
seconds both come out in seconds. Between polls the clock runs on at that pace,
and stops if the value stops changing. It is never shown as out until the board
sends 0. A bar that stays put shows its count instead, such as `9 / 14`.

A name pops in when it is first sent and drops out when it stops being sent.

A name that is not set on a poll is not shown. Names are sorted. All of it goes
out as `Live` in
[`/api/game/live`](routes.md#api-game-live), which has no `Live` when there
is nothing to show. It is not sent to Origin, which keeps a
row for every state that changed, and a clock changes on every poll.

If the lines do not compile, or fail while running, the error goes in the log
and only these fields are lost.

## Finding an address

- Most counters are kept once per player, a fixed distance apart, so the line
  reads `ram[1818 + 63 * up]`. The distance differs between games and even
  between versions of one game. Check it with a two player game.
- Numbers stored as binary coded decimal need decoding:
  `(ram[a] >> 4) * 10 + (ram[a] & 15)`.
- Check the value against the game's own display, from the start of a game to
  the end. Bytes often read 0 for a moment as a game starts.
- Keep it to one or two things a person would look up to see.

`dev/tests/test_live_fields.py` runs every config's lines on empty, full and random
RAM for all four players. How each address was found is in ConfigTools,
`Doc/MODES.md`.

## The older `Modes` section

A config can still have the older `"Modes"` section, a dict of named
`Address` / `Length` / `Format` values. It goes out as `Modes` in
`/api/game/status`, exactly as before, for programs written against it. That
route is deprecated: it answers as it always did, with a `Deprecation` header
and a `Link` header naming `/api/game/live`, and its first use since the board
started goes in the log. The live page does not show `Modes`.
