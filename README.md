# SGE

A really simple game engine, written in Python. You write games in SGE's own small scripting language, and the engine runs them in an 800x800 window.

## Running it

You need Python 3.11 or newer, and a graphics card that supports OpenGL 3.3 (nearly all do).

```
pip install -r requirements.txt
python engine.py
```

This runs every `.gs` file in a folder named `scripts/`, next to `engine.py`. The folder isn't included, so create it and add your own scripts. The example below is a good first one.

Games run at 60 FPS. To see how fast one could go without that limit, run `python engine.py --uncapped`.

## Example

Save this as `scripts/ball.gs`:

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

The language also has rectangles, lines, colliders, collision checks, variables, functions, and loading objects from other scripts. See [grammar.txt](grammar.txt) for the full reference.

## VS Code extension

`vscode-sge/` has an extension that adds syntax highlighting and autocomplete for `.gs` files. To install it, open the Extensions view in VS Code, choose **Install from VSIX...** from the `...` menu, and pick `vscode-sge/sge-language-0.14.0.vsix`.
