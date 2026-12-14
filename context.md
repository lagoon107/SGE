# SGE: project context

Where the project stands as of 2026-12-13, for picking the work back up in a new session.

SGE is a small game engine written in Python. It uses pygame-ce for the window, keys and fonts, and ModernGL to draw on the GPU. It runs `.gs` scripts and draws them in an 800x800 window. Scripts use SGE's own language, which has a matching VS Code extension.

## Files

| Path | What it is |
|---|---|
| `engine.py` | The language and game logic. Run it with `python engine.py`; add `--uncapped` to remove the 60 FPS limit and print timings. |
| `renderer.py` | The window, keyboard and drawing. The only file that uses pygame or ModernGL. Lighting should go here. |
| `requirements.txt` | The libraries to install. |
| `tests/` | The engine checks. |
| `grammar.txt` | The language reference: grammar first, then the rules in plain English. |
| `scripts/` | The game scripts. Every `.gs` file here runs, except files that another script imports from. |
| `scripts/starter.gs` | A blue player moved with WASD, and a red box that prints when the player hits it. |
| `scripts/fps_counter.gs` | An FPS counter in the top-left corner. |
| `vscode-sge/` | VS Code extension source and its packaged `.vsix`. Version 0.16.1 is installed. |

The project is a git repo. `scripts/` is ignored on purpose, so the scripts exist only on this computer.

## The language

```
obj "box" = MIDDLE:rect(40, 40):
"box":red
"box":create_collider(BOX, 40, 40)
"box":[is_collided_with("player")]print("Player collision!")

"player":[
    [is_pressed(W)]move(-150, y, DELTA)
    [is_pressed(D)]move(150, x, DELTA)
]

import "fps_counter" from fps_counter
```

| Feature | Syntax | Worth knowing |
|---|---|---|
| Objects | `obj Name = location:modifiers:color` | The color is optional, but the colon before it isn't. Shapes are invisible until colored. |
| Empty object | `obj Name = location::` | A position with nothing to draw. Can move, collide and run commands, but not be colored. |
| Painting | `location:modifiers:color` | Draws on the background without making an object. |
| Circle | `radius(r)` | `r` is a radius, so `radius(20)` is about 40 pixels wide. With an axis it makes a line. |
| Rectangle | `rect(width, height)` | Full sizes, centered on the location. |
| Line | `line(length, axis, thickness)` | Thickness is optional. |
| Text | `text("...")` | The location is the top-left corner. Starts white, always in front of shapes, fixed font size. |
| Change text | `set_text(...)` | Text objects only. Worked out again every frame. |
| Movement | `move(speed, axis, time)` | Pixels per second. A time using `DELTA` means "this frame". |
| Key check | `[is_pressed(key)]` | Checked every frame. |
| Mouse button check | `[is_mb_pressed(LMB)]` | `LMB`, `MMB` or `RMB`, with or without quotes. |
| Position | `x("player")`, `y("player")` | Where the object is now, measured like its location. |
| Comparison | `[get_fps() < 30]` | `==`, `!=`, `<`, `>`, `<=`, `>=`. Text only works with `==` and `!=`. |
| No object | `:every(2, spawn())`, `:print("Hey!")` | The user wants the `:`; it also works without it. Works for anything that isn't about an object: `print`, timers, changing variables and your own functions. |
| Variable | `var pressed:is_pressed(A)` | Worked out each time it's used, so it's always current. |
| Change a variable | `[is_pressed(A)]score:score + 1` | Once each time the condition becomes true; every frame if the value uses `DELTA`. |
| Function | `func add(a, b)` / `ret a + b` / `endfunc` | With `ret` it gives a value; without, it only runs commands. The body can have anything a script can, including `obj`. |
| Timers | `:every(2, spawn())`, `"player":after(0.5, fire())` | Repeating and one-time. Can be used on an object and with a condition. |
| Branch block | `name:[[cond]command [cond]command]` | One line or several. Branches are independent, not if/else. |
| Colliders | `create_collider(BOX or CIRCLE, width, height)` | Full sizes, all required. Different width and height make a `CIRCLE` an oval. |
| Collision check | `[is_collided_with()]` or `[is_collided_with("name")]` | Both objects need a collider. Detects only; objects still pass through each other. |
| Debugging | `print(...)` | Goes to the terminal. With a condition, prints once each time it becomes true. |
| Frame rate | `get_fps()` | Updates every half second. Works anywhere a number goes. |
| Joining text | `"FPS: " + get_fps()` | Joins if either side is text, otherwise adds. |
| Loading | `import name from file` | No `.gs`. Runs every line about that object in the other file. |

## What happened, in order

1. **VS Code extension setup.** It had been linked into the extensions folder, which VS Code ignored. It is now packaged as a `.vsix` and installed properly.
2. **Branch blocks**, first on one line, then across several.
3. **Colliders, `is_collided_with()` and `print()`.** `MIDDLE` was also accepted as a spelling of `middle`.
4. **`rect()`**, along with much faster drawing.
5. **Separator changed from `\` to `:`** everywhere. `\` no longer works.
6. **Removing the trailing colon from `obj` lines was started, then cancelled by the user and undone.** `obj "player" = (0,0):radius(20):` is still the correct form.
7. **Text, `set_text()`, `get_fps()` and joining with `+`.**
8. **`bring`** (later renamed, see step 11).
9. **Refactor of `engine.py`** with the code-simplifier agent, with no intended behavior change. `main()` is now tiny, and the file is split into labeled sections.
10. **Major bug fixes** in `engine.py` and `grammar.txt` (see Bugs). The extension didn't need changes.
11. **`bring` renamed to `import`** in the engine, grammar and extension (0.9.0). `bring` no longer works.
12. **Moved from tkinter to the GPU** (`renderer.py`), to make room for lighting and physics. Expressions are now read once instead of every frame, and collisions only check nearby objects (`ColliderGrid`). The language didn't change.
13. **Empty objects, comparisons in conditions, and `print` without an object** (extension 0.10.0).
14. **All functions unified** in one list, `FUNCTIONS`, and conditions became ordinary expressions (extension 0.11.0).
15. **`var` and `func`** (extension 0.12.0). The user wrote the syntax in `scripts/test_fandv.gs`.
16. **Changing variables** with `name:value` (extension 0.13.0). The user approved the syntax.
17. **Functions that give a value can be called as commands and have side effects** (extension 0.13.1), at the user's request. While a command is only being checked at load (`checking()`), they skip their commands.
18. **`is_mb_pressed()`** for mouse buttons (extension 0.14.0).
19. **`x()` and `y()`** give an object's position (extension 0.15.0).
20. **Functions can contain any statement, and timers** `:every()` and `:after()` (extension 0.16.0). Objects made by functions are kept in `SPAWNED`, so several can share a name. The user chose separate objects per call, removed once off screen.

## Decisions to keep in mind

**All functions are the same kind of thing (the user's rule).** `move()`, `is_pressed()` and the rest differ only in whether they give a value, and a value can be used anywhere it fits. Add new ones to `FUNCTIONS` in `engine.py`; don't make special cases for conditions or commands.

The user specified the syntax. These behaviors were chosen while building it and explained to the user, who hasn't objected, but they weren't explicitly requested:

- Variables are live: `var pressed:is_pressed(A)` would be useless if it were only worked out at load.
- Variables and functions are shared by every script, like objects, and all are defined before anything runs.
- A conditional `print` or variable change fires once each time its condition becomes true, instead of about 60 times a second. A change that uses `DELTA` runs every frame, for timers.
- A file that something is imported from stops running by itself. Otherwise `import` would do almost nothing, since every script runs automatically.
- A frame never counts as more than 0.1 seconds (`MAX_FRAME_TIME`), so objects don't leap after a pause. Dragging the window may pause the game.
- Text starts white and stays in front of shapes. `fps_counter.gs` sets no color, and the player starts on top of it.

The user set `THICK` to 20 (it was 12).

## Bugs

### Fixed

- The extension wasn't really installed (see step 1).
- Painting an 800x800 rectangle took 60 seconds because pixels were drawn one at a time. `fill()` was changed to draw whole rectangles. `blocks()` in `renderer.py` does this now. Keep it that way.
- **Mid-game freeze.** An error in a command during a frame is now printed once with its line number. That command is skipped for the frame and everything else keeps running (`SceneObject.attempt`).
- **Redefining an object** keeps its collider and commands, and its color unless the new line gives one (`take_over`). Switching between text and a shape resets the color. Turning text into a shape also removes its `set_text` commands, with a message.
- **Combining shapes** draws all of them: `radius(3), line(9, x)`.
- **`"middle"` in quotes** works as a location.
- **An `obj` line with a bad color** no longer creates or replaces anything.
- **Scripts are read as UTF-8**, with or without a BOM. Invalid bytes become a replacement character.
- **Low frame rate** (43 to 54 FPS). Windows' default timer only wakes about every 15.6 ms, so a 16 ms wait often took 31. The loop now sleeps until each frame is due, and holds 60.
- **Colors with spaces** (`sky blue`) failed on shapes. They work now.
- **Colliders exactly touching** sometimes counted as a collision because of rounding. They never do now.
- **The top of the window was off screen** at 150% display scaling, hiding the FPS counter and title bar. Windows had enlarged the window to 1200 pixels. It's now exactly 800 pixels, whatever the scaling, and its top always stays on screen (`window_position`).

### Open

Both are minor.

1. **Confusing or wrong error messages** for `radius(x)`, an object with a negative radius, and `p:text(a,b)`.
2. **Extra `radius` arguments** are ignored.

### Worth a look

- In `starter.gs`, the player is about 40 pixels wide but its collider is `CIRCLE, 20, 20`, half that size. Collisions register only once the shapes visibly overlap. This may be intentional.

## Speed

Measured uncapped on this PC (RTX 2070 SUPER), with objects moving a normal 1/60 s per frame:

| Scene | tkinter (before) | GPU (now) |
|---|---|---|
| The scripts in `scripts/` | 4133 FPS | 2318 FPS |
| 200 moving objects | 66 | 1375 |
| 500 moving objects | 27 | 705 |
| 1000 moving objects | not comparable | 364 |
| 200 moving, all checking collisions | 20 | 539 |
| 1000 moving, all checking collisions | not tested | 85 |

Tiny scenes are slower than before because the GPU redraws the whole screen every frame. With many objects, the Python updates are now the limit, not the drawing.

A prototype drew 1000 sprites plus a full-screen pass with 16 simple lights in 0.88 ms.

## Testing

- The user doesn't want every check run after a small language change. Run the tests that cover it, and skip benchmarks and full comparisons.
- Run `python -m unittest discover tests`. It uses a hidden window and takes about 10 seconds.
- The GPU version was compared with the tkinter one: shapes matched on every pixel, and expressions and simulated games gave the same results. Text looks nearly the same. Letter joining in Hindi, and slightly in Arabic, isn't as good as before.
- Not tested: physical key presses (tests send simulated ones), other computers, and the extension's highlighting inside VS Code.

## Working on it

- **Changing the language** means updating `engine.py`, `grammar.txt`, and the extension (`extension.js` for suggestions, `syntaxes/sge.tmLanguage.json` for highlighting).
- **Changing the extension** means raising the version in `package.json`, repackaging and reinstalling, then running **Developer: Reload Window**. VS Code uses its own copy, so editing `vscode-sge/` alone does nothing.
- Node isn't available on the command line here, so `vsce` won't run. The `.vsix` is a zip file and has been built with a Python script (`C:\Users\garro\AppData\Local\Temp\claude\s\074722268304\scratchpad\pack.py`, which may be cleared). The version in its `extension.vsixmanifest` must match `package.json`.
- `engine.py` uses Windows (CRLF) line endings.

## Possible next steps

Discussed but not asked for:

- Lighting and physics (the user plans to add both).
- Make colliders block movement.
- Let scripts remove an object, like a projectile that hits something. Leaving the screen is the only way now.
- Add a font size option for text.
- Speed up updates further if games need more than about 1000 moving objects.
