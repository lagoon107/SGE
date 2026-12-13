# SGE

A really simple game engine, written in Python. You write games in SGE's own small scripting language, and the engine runs them in an 800x800 window.

## Running it

You need Python 3.8 or newer with tkinter, which most Python installs include. There's nothing else to install.

```
python engine.py
```

This runs every `.gs` file in `scripts/`. The included scripts give you a blue player to move with WASD, a red box to bump into, and an FPS counter.

## Example

Save this as a `.gs` file in `scripts/`:

```
// A green ball in the middle of the screen
obj "ball" = middle:radius(20):green

// Hold a key to move it, at 200 pixels per second
"ball":[
    [is_pressed(A)]move(-200, x, DELTA)
    [is_pressed(D)]move(200, x, DELTA)
]

// Text in the top-left corner
obj "title" = (10,40):text("Hold A or D"):
```

The language also has rectangles, lines, colliders, collision checks, and loading objects from other scripts. See [grammar.txt](grammar.txt) for the full reference.

## VS Code extension

`vscode-sge/` has an extension that adds syntax highlighting and autocomplete for `.gs` files. To install it, open the Extensions view in VS Code, choose **Install from VSIX...** from the `...` menu, and pick `vscode-sge/sge-language-0.8.0.vsix`.
