"""SGE - a really simple game engine.

Runs every .gs file in scripts/ and draws the result on an 800x800 grid.
A file that another one imports objects from doesn't run by itself; only what's imported runs.
Coordinates: (0,0) is the top-left, x goes right, y goes down. 'middle' is (400,400).

The code is in this order: settings and state, splitting text, expressions, parsing
statements, drawing, colliders and conditions, objects, commands, running scripts,
the main loop.
"""
import math
import re
import sys
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path

SIZE = 800

# Built-in constants (full uppercase). Usable anywhere a number goes, e.g. line(100, x, THICK).
CONSTANTS = {
    "SMALL": 2,
    "MEDIUM": 5,
    "THICK": 20,   # a thick line
    "HUGE": 150,   # a huge radius
    "FOREVER": 10**9,  # a really long time (seconds)
    "DELTA": 0.0,  # seconds since the last frame; updated every frame (0 while scripts load)
}
BACKGROUND = "black"
DEFAULT_THICKNESS = CONSTANTS["MEDIUM"]
TEXT_FONT = ("Segoe UI", -24)  # negative means the size is in pixels
TEXT_COLOR = "white"  # text is visible right away, unlike shapes
FRAME_MS = 16  # ~60 fps
FPS_PERIOD = 0.5  # seconds to average the fps over, so the number is readable
SCRIPTS = Path(__file__).parent / "scripts"

STATS = {"fps": 0}  # measured by the main loop; 0 until the first half second has passed
# Built-in functions that give a value. Usable anywhere a number goes.
FUNCTIONS = {"get_fps": lambda: STATS["fps"]}

PRESSED = set()  # lowercased keysyms of keys currently held down
OBJECTS = {}  # lowercased name -> GameObject or TextObject (names are case-insensitive)


# ---- Splitting text ----

def unquote(text):
    """"F" and F mean the same thing; quotes only matter when there are spaces."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1]
    return text


def mask_quotes(text):
    """Blank out quoted text (keeping its length) so punctuation inside it is ignored."""
    return re.sub(r'"[^"]*"', lambda m: "_" * len(m.group()), text)


def split_at(text, cuts):
    """Split at the given positions, dropping the character at each one."""
    starts = [0] + [cut + 1 for cut in cuts]
    ends = cuts + [len(text)]
    return [text[start:end] for start, end in zip(starts, ends)]


def split_outside_quotes(text, sep):
    """Split on a one-character separator, ignoring any inside quotes."""
    return split_at(text, [i for i, ch in enumerate(mask_quotes(text)) if ch == sep])


def split_modifiers(text):
    """Split on commas that aren't inside parentheses or quotes."""
    cuts, depth = [], 0
    for i, ch in enumerate(mask_quotes(text)):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            cuts.append(i)
    parts = [part.strip() for part in split_at(text, cuts)]
    if not parts[-1]:  # no modifiers at all, or a comma at the end
        parts.pop()
    return parts


def strip_comment(line):
    """Drop everything from '//' to the end of the line, unless the '//' is inside quotes."""
    in_quotes = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == "/" and not in_quotes and line.startswith("//", i):
            return line[:i]
    return line


# ---- Expressions ----

def as_text(value):
    """Numbers are shown with at most 2 decimals, and none if they're whole."""
    if isinstance(value, str):
        return value
    return f"{value:.2f}".rstrip("0").rstrip(".")


def require_number(value, text):
    """Check that a value worked out from some text is a number, and return it."""
    if isinstance(value, str):
        raise ValueError(f"expected a number, not text, in {text!r}")
    if not math.isfinite(value):
        raise ValueError(f"the result is too big in {text!r}")
    return value


class Expression:
    """Works out the value of an expression. Each method reads one part of the grammar."""

    TOKEN = re.compile(r'"[^"]*"|\d+(?:\.\d+)?|[A-Za-z_]\w*|[-+*/()]|\S')

    def __init__(self, text):
        self.text = text
        self.tokens = self.TOKEN.findall(text)
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def number(self, value):
        return require_number(value, self.text)

    def result(self):
        """The value of the entire text: one sum with nothing left over."""
        value = self.sum()
        if self.peek() is not None:
            raise ValueError(f"unexpected {self.peek()!r} in {self.text!r}")
        return value

    def sum(self):  # product (('+'|'-') product)*
        value = self.product()
        while self.peek() in ("+", "-"):
            op = self.take()
            right = self.product()
            if op == "-":
                value = self.number(value) - self.number(right)
            elif isinstance(value, str) or isinstance(right, str):
                value = as_text(value) + as_text(right)
            else:
                value += right
        return value

    def product(self):  # factor (('*'|'/') factor)*
        value = self.factor()
        while self.peek() in ("*", "/"):
            op = self.take()
            value = self.number(value)
            right = self.number(self.factor())
            if op == "*":
                value *= right
            elif right == 0:
                raise ValueError(f"division by zero in {self.text!r}")
            else:
                value /= right
        return value

    def factor(self):  # number | "text" | CONSTANT | function '(' ')' | '-' factor | '(' sum ')'
        if self.peek() is None:
            raise ValueError(f"incomplete expression: {self.text!r}")
        token = self.take()
        if token == "-":
            return -self.number(self.factor())
        if token == "(":
            value = self.sum()
            if self.peek() != ")":
                raise ValueError(f"missing ')' in {self.text!r}")
            self.take()
            return value
        if token[0].isdigit():
            return float(token)
        if len(token) > 1 and token[0] == '"':
            return token[1:-1]
        if self.peek() == "(" and re.match(r"[A-Za-z_]", token):
            return self.call(token)
        if token.isupper():
            if token not in CONSTANTS:
                raise ValueError(f"unknown constant: {token}")
            return CONSTANTS[token]
        raise ValueError(f"unexpected {token!r} in {self.text!r}")

    def call(self, name):  # the '(' ')' after a function's name
        if name not in FUNCTIONS:
            raise ValueError(f"unknown function: {name}")
        self.take()
        if self.peek() != ")":
            raise ValueError(f"{name} doesn't take any arguments")
        self.take()
        return FUNCTIONS[name]()


def compute(text):
    """Evaluate an expression: numbers, CONSTANTS, functions(), "text", + - * /, parentheses.
    Normal precedence (* and / before + and -). '+' joins if either side is text."""
    return Expression(text).result()


def evaluate(text, whole=True):
    """Compute an expression that must be a number. Truncated to a whole one unless whole=False."""
    value = require_number(compute(text), text)
    return int(value) if whole else value


def text_value(source):
    """Work out a text argument like "FPS: " + get_fps(). Plain words don't need quotes."""
    try:
        return as_text(compute(source))
    except ValueError:
        if '"' in source or "(" in source:
            raise
        return source


def uses_delta(expr):
    """True if an expression depends on the frame time, so it means 'this frame' not 'in total'."""
    return re.search(r"\bDELTA\b", expr) is not None


# ---- Parsing statements ----

NAME = r'("[^"]+"|[^\s":=]+)'  # a quoted name, or an unquoted one without spaces
OBJ_DEF = re.compile(r"obj\s+" + NAME + r"\s*=\s*(.*)")   # obj Name = location:modifiers:[color]
IMPORT = re.compile(r"import\s+" + NAME + r"\s+from\s+" + NAME)  # import Name from file
IMPORT_ATTEMPT = re.compile(r"import\s+[^\s:]")  # the start of an import, even if the rest is wrong
OBJ_CMD = re.compile(NAME + r"\s*:\s*(.*)")  # name:action
TEXT = r'((?:"[^"]*"|[^\[\]"])*)'  # anything without brackets, except inside quotes
ACTION = re.compile(r"(?:\[" + TEXT + r"\])?\s*(.*)")  # [condition]command
BLOCK_START = re.compile(r"\[\s*(?:\[|$)")  # '[[', or a '[' that ends its line
BRANCH = re.compile(r"\s*\[" + TEXT + r"\]" + TEXT)  # one [condition]command inside a block

MIDDLE_NAMES = ("middle", "MIDDLE")


def bracket_depth(text):
    """How many more '[' than ']' there are, ignoring any inside quotes."""
    masked = mask_quotes(text)
    return masked.count("[") - masked.count("]")


def statements(text):
    """Yield (line number, statement), joining branch blocks that span several lines.

    Lines inside a block start with '[' or ']'. Anything else ends it, so a missing ']'
    is one error instead of swallowing the rest of the file.
    """
    lines = [strip_comment(line).strip() for line in text.splitlines()]
    i = 0
    while i < len(lines):
        start, stmt = i, lines[i]
        i += 1
        m = OBJ_CMD.fullmatch(stmt)
        if m and BLOCK_START.match(m.group(2)):
            depth = bracket_depth(m.group(2))
            while depth > 0 and i < len(lines) and (not lines[i] or lines[i][0] in "[]"):
                stmt += " " + lines[i]
                depth += bracket_depth(lines[i])
                i += 1
            stmt = stmt.strip()
        if stmt:
            yield start + 1, stmt


def is_location(text):
    text = unquote(text)
    return text in MIDDLE_NAMES or text.startswith("(")


def match_object_command(line):
    """Match name:action. A paint statement looks the same but starts with a location."""
    m = OBJ_CMD.fullmatch(line)
    return m if m and not is_location(m.group(1)) else None


def creates_object(line):
    return bool(OBJ_DEF.fullmatch(line) or IMPORT.fullmatch(line))


def subject(line):
    """The lowercased name of the object a statement defines, commands or imports, else None."""
    m = OBJ_DEF.fullmatch(line) or IMPORT.fullmatch(line) or match_object_command(line)
    return unquote(m.group(1)).lower() if m else None


def parse_location(text):
    text = unquote(text)
    if text in MIDDLE_NAMES:
        return SIZE // 2, SIZE // 2
    m = re.fullmatch(r"\(([^,]+),([^,]+)\)", text)
    if not m:
        raise ValueError(f"bad location: {text!r}")
    return evaluate(m.group(1)), evaluate(m.group(2))


def parse_call(text):
    """Split name(arg, arg, ...) into the name and the args exactly as written."""
    m = re.fullmatch(r"(\w+)\((.*)\)", text.strip())
    if not m:
        raise ValueError(f"bad modifier: {text!r}")
    return m.group(1), split_outside_quotes(m.group(2), ",")


def one_text(name, args):
    """Check that a function that takes text got exactly one argument, and return it."""
    if len(args) != 1:
        raise ValueError(f"{name} needs one message; put quotes around it if it has commas")
    return args[0].strip()


def resolve_arg(arg):
    """Axis names pass through; everything else is a number expression."""
    arg = unquote(arg)
    if arg in ("x", "y"):
        return arg
    return str(evaluate(arg))


def parse_modifier(text, raw_args=False):
    """Parse name(arg, arg, ...). Args are evaluated as numbers unless raw_args is set."""
    name, args = parse_call(text)
    if name == "text":
        return name, [text_value(one_text(name, args))]
    args = [unquote(arg) for arg in args]
    return name, args if raw_args else [resolve_arg(arg) for arg in args]


def parse_stmt(text):
    """Parse location:modifiers:color, where the modifiers can be left out."""
    parts = split_outside_quotes(text, ":")
    if len(parts) == 2:
        loc, mods, color = parts[0], "", parts[1]
    elif len(parts) == 3:
        loc, mods, color = parts
    else:
        raise ValueError(f"bad statement: {text!r}")
    return parse_location(loc), [parse_modifier(m) for m in split_modifiers(mods)], unquote(color)


def text_of(mods):
    """The string if a statement's shape is text(...), else None."""
    if not any(name == "text" for name, _ in mods):
        return None
    if len(mods) > 1:
        raise ValueError("text can't be combined with other modifiers")
    _, args = mods[0]
    return args[0]


def parse_actions(text):
    """Split what follows name: into (condition text or None, command) pairs.

    Either a single [condition]command, or a block of them: [[cond]command [cond]command ...]
    """
    text = text.strip()
    if not BLOCK_START.match(text):
        return [ACTION.fullmatch(text).groups()]
    if not text.endswith("]"):
        raise ValueError("missing ']' at the end of the branch block")
    inner = text[1:-1].rstrip()
    actions, pos = [], 0
    while pos < len(inner):
        m = BRANCH.match(inner, pos)
        if not m:
            raise ValueError(f"bad branch: {inner[pos:].strip()!r}")
        cond_text, command = m.group(1), m.group(2).strip()
        if not command:
            raise ValueError(f"branch [{cond_text}] has no command")
        actions.append((cond_text, command))
        pos = m.end()
    return actions


# ---- Drawing ----

def centered(size):
    """The offsets from a center that cover size cells."""
    return range(-(size // 2), size - size // 2)


def radius_cells(x, y, args):
    """radius(size[, axis]) - a filled circle, or a line both ways along one axis."""
    r = int(args[0])
    axis = args[1] if len(args) > 1 else None
    offsets = range(-r, r + 1)
    if axis == "x":
        return {(x + d, y) for d in offsets}
    if axis == "y":
        return {(x, y + d) for d in offsets}
    return {(x + dx, y + dy) for dx in offsets for dy in offsets if dx * dx + dy * dy <= r * r}


def rect_cells(x, y, args):
    """rect(width, height) - centered on the location."""
    if len(args) != 2 or "x" in args or "y" in args:
        raise ValueError("rect needs (width, height)")
    width, height = int(args[0]), int(args[1])
    if width <= 0 or height <= 0:
        raise ValueError("a rect's width and height must be more than 0")
    return {(x + dx, y + dy) for dx in centered(width) for dy in centered(height)}


def line_cells(x, y, args):
    """line(length, axis[, thickness]) - runs from the location in the + direction."""
    if len(args) < 2 or args[1] not in ("x", "y"):
        raise ValueError("line needs (length, x|y[, thickness])")
    along = range(0, int(args[0]) + 1)
    across = centered(int(args[2]) if len(args) > 2 else DEFAULT_THICKNESS)
    if args[1] == "x":
        return {(x + a, y + t) for a in along for t in across}
    return {(x + t, y + a) for a in along for t in across}


SHAPES = {"radius": radius_cells, "rect": rect_cells, "line": line_cells}


def cells(loc, mods, clip=True):
    """Return the set of grid cells a statement covers (clipped to the screen unless clip=False)."""
    x, y = loc
    shape = set() if mods else {(x, y)}  # a single pixel if there are no modifiers
    for name, args in mods:
        if name not in SHAPES:
            raise ValueError(f"unknown modifier: {name}")
        shape |= SHAPES[name](x, y, args)  # several shapes combine into one
    if not clip:
        return shape
    return {(cx, cy) for cx, cy in shape if 0 <= cx < SIZE and 0 <= cy < SIZE}


def row_runs(xs):
    """Group the x positions in one row into a set of (left, right) runs; right is exclusive."""
    runs = []
    for x in sorted(xs):
        if runs and runs[-1][1] == x:
            runs[-1][1] = x + 1
        else:
            runs.append([x, x + 1])
    return {tuple(run) for run in runs}


def fill(image, color, shape, x0=0, y0=0):
    """Color a set of cells on an image whose top-left cell is (x0, y0).

    Cells are grouped into rectangles first; coloring them one at a time is very slow.
    """
    def put_block(left, right, top, bottom):
        image.put(color, to=(left - x0, top - y0, right - x0, bottom - y0))

    rows = {}
    for x, y in shape:
        rows.setdefault(y, []).append(x)
    open_blocks = {}  # (left, right) -> top row, for blocks that reach the previous row
    bottom = None  # the row just below the previous one, where open blocks end
    for y in sorted(rows):
        runs = row_runs(rows[y])
        for (left, right), top in list(open_blocks.items()):
            if (left, right) not in runs or y != bottom:
                put_block(left, right, top, bottom)
                del open_blocks[left, right]
        for run in runs:
            open_blocks.setdefault(run, y)
        bottom = y + 1
    for (left, right), top in open_blocks.items():
        put_block(left, right, top, bottom)


def check_color(canvas, color):
    canvas.winfo_rgb(color)  # raises TclError for unknown colors


def draw_text(canvas, loc, text, color, tag):
    """Draw text with its top-left corner at a location."""
    return canvas.create_text(*loc, anchor="nw", text=text, fill=color, font=TEXT_FONT, tags=tag)


# ---- Colliders and conditions ----

# Directions from 0 to 90 degrees, used to look for a gap between two colliders.
DIRECTIONS = [(math.cos(math.radians(a)), math.sin(math.radians(a))) for a in range(91)]


class Collider:
    """A BOX or CIRCLE of a given width and height, centered on its object.
    A CIRCLE with different width and height is an oval."""

    def __init__(self, kind, width, height):
        self.kind = kind
        self.half_w = width / 2
        self.half_h = height / 2

    def reach(self, ux, uy):
        """How far the shape extends from its center in a direction (ux, uy >= 0)."""
        if self.kind == "BOX":
            return self.half_w * ux + self.half_h * uy
        return math.hypot(self.half_w * ux, self.half_h * uy)


def parse_collider(args):
    if len(args) != 3:
        raise ValueError("create_collider needs (CIRCLE|BOX, width, height)")
    kind = args[0].upper()
    if kind not in ("CIRCLE", "BOX"):
        raise ValueError(f"unknown collider type: {args[0]!r} (use CIRCLE or BOX)")
    width = evaluate(args[1], whole=False)
    height = evaluate(args[2], whole=False)
    if width <= 0 or height <= 0:
        raise ValueError("a collider's width and height must be more than 0")
    return Collider(kind, width, height)


def collides(a, b):
    """True if two objects' colliders overlap (just touching edges doesn't count).

    Two convex shapes are apart if, in some direction, the distance between their centers
    is at least their combined reach. The shapes are symmetric, so 0-90 degrees is enough.
    """
    if a is b or a.collider is None or b.collider is None:
        return False
    (ax, ay), (bx, by) = a.center(), b.center()
    dx, dy = abs(ax - bx), abs(ay - by)
    return all(dx * ux + dy * uy < a.collider.reach(ux, uy) + b.collider.reach(ux, uy)
               for ux, uy in DIRECTIONS)


def is_collided_with(obj, target):
    """Check obj against one named object, or against every object if target is empty."""
    if target:
        other = OBJECTS.get(target.lower())
        return other is not None and collides(obj, other)
    return any(collides(obj, other) for other in OBJECTS.values())


@dataclass
class Condition:
    """What goes in the [ ] before a command, like is_pressed(F)."""
    name: str
    arg: str  # the key for is_pressed, the object name (or "") for is_collided_with


def parse_condition(text):
    name, args = parse_modifier(text, raw_args=True)
    if name not in ("is_pressed", "is_collided_with"):
        raise ValueError(f"unknown condition: {name}")
    if name == "is_pressed" and (len(args) != 1 or not args[0]):
        raise ValueError("is_pressed needs (key)")
    if name == "is_collided_with" and len(args) != 1:
        raise ValueError("is_collided_with needs () or (object name)")
    return Condition(name, args[0])


def is_true(condition, obj):
    """Check a condition for an object. A command without one (None) always runs."""
    if condition is None:
        return True
    if condition.name == "is_pressed":
        return condition.arg.lower() in PRESSED
    return is_collided_with(obj, condition.arg)


# ---- Objects ----

@dataclass
class Move:
    where: str  # file:line of the command, for error messages
    condition: Condition  # or None
    speed: str  # speed and time are expressions, worked out again every frame
    axis: str
    time: str
    time_left: float  # counts down, unless the time uses DELTA


@dataclass
class Print:
    where: str  # file:line of the command, for error messages
    condition: Condition
    message: str  # an expression
    was_true: bool = False  # was the condition true last frame


class SceneObject:
    """What shapes and text have in common: a named canvas item that commands act on.

    Subclasses set self.size (width, height) and have a set_color method.
    """

    def __init__(self, canvas, item, x, y):
        self.canvas, self.item = canvas, item
        self.x, self.y = x, y
        self.drawn_at = (x, y)
        self.color = None
        self.collider = None
        # Commands that are checked every frame:
        self.colliders = []  # (condition, collider) - put on once the condition holds
        self.prints = []  # Print
        self.colors = []  # (condition, color) - applied each frame while the condition holds
        self.texts = []  # (where, condition or None, text expr) - only a TextObject gets these
        self.moves = []  # Move; all add together
        self.reported = set()  # errors already shown, so they don't repeat every frame

    def center(self):
        return self.x + self.size[0] / 2, self.y + self.size[1] / 2

    def can_collide(self):
        """True if the object has a collider, or a command that could give it one."""
        return self.collider is not None or bool(self.colliders)

    def take_over(self, old):
        """Keep the collider and commands of the object this one replaces."""
        self.collider = old.collider
        self.colliders = old.colliders
        self.prints = old.prints
        self.colors = old.colors
        self.moves = old.moves
        if isinstance(self, TextObject):
            self.texts = old.texts
        if type(self) is type(old) and old.color:
            self.set_color(old.color)

    def attempt(self, where, action, *args):
        """Do part of a frame. An error is shown once, and everything else keeps running.

        Expressions are checked at load, but can still fail later, like 1 / (get_fps() - 4).
        """
        try:
            action(*args)
        except (ValueError, tk.TclError) as e:
            message = f"{where}: {e}"
            if message not in self.reported:
                self.reported.add(message)
                print(message, file=sys.stderr, flush=True)

    def update(self, dt):
        """Run one frame of every command."""
        for condition, collider in self.colliders:
            if is_true(condition, self):
                self.collider = collider
        for entry in self.prints:
            self.attempt(entry.where, self.update_print, entry)
        for condition, color in self.colors:
            if is_true(condition, self):
                self.set_color(color)
        for where, condition, text in self.texts:
            if is_true(condition, self):
                self.attempt(where, self.update_text, text)
        for move in self.moves:
            if is_true(move.condition, self):
                self.attempt(move.where, self.update_move, move, dt)
        self.redraw()

    def update_print(self, entry):
        """Print once each time the condition becomes true, not every frame."""
        was_true = entry.was_true
        entry.was_true = is_true(entry.condition, self)
        if entry.was_true and not was_true:
            print(text_value(entry.message), flush=True)

    def update_text(self, text):
        self.set_text(text_value(text))

    def update_move(self, move, dt):
        # Speed and time are re-evaluated every frame so DELTA stays current.
        speed = evaluate(move.speed, whole=False)
        if uses_delta(move.time):
            # A per-frame time: move for up to this long this frame.
            step = min(dt, max(0.0, evaluate(move.time, whole=False)))
        else:
            # A fixed total: counts down, and only while the move is active.
            if move.time_left <= 0:
                return
            step = min(dt, move.time_left)
            move.time_left -= step
        if move.axis == "x":
            self.x += speed * step
        else:
            self.y += speed * step

    def redraw(self):
        """Move the canvas item to where the object is now."""
        # Place on whole pixels: fractional positions make Tk redraw the old spot
        # slightly wrong, which can leave a trail behind moving objects.
        pos = (round(self.x), round(self.y))
        if pos != self.drawn_at:
            self.drawn_at = pos
            self.canvas.coords(self.item, *pos)


class GameObject(SceneObject):
    """An object with a shape, made of a set of cells."""

    def __init__(self, canvas, shape):
        xs = [x for x, _ in shape]
        ys = [y for _, y in shape]
        self.shape = shape
        self.x0, self.y0 = min(xs), min(ys)  # the shape's top-left cell; doesn't move with x and y
        self.size = (max(xs) - self.x0, max(ys) - self.y0)
        # A fresh PhotoImage is fully transparent, so the object is invisible until colored.
        self.image = tk.PhotoImage(width=self.size[0] + 1, height=self.size[1] + 1)
        item = canvas.create_image(self.x0, self.y0, anchor="nw", image=self.image)
        super().__init__(canvas, item, self.x0, self.y0)

    def set_color(self, color):
        if color != self.color:
            self.color = color
            fill(self.image, color, self.shape, self.x0, self.y0)


class TextObject(SceneObject):
    """An object that shows text instead of a shape."""

    def __init__(self, canvas, loc, text):
        super().__init__(canvas, draw_text(canvas, loc, text, TEXT_COLOR, "text"), *loc)
        self.color = TEXT_COLOR
        self.text = text
        self.measure()

    def measure(self):
        left, top, right, bottom = self.canvas.bbox(self.item) or (0, 0, 0, 0)
        self.size = (right - left, bottom - top)

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.canvas.itemconfigure(self.item, fill=color)

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.canvas.itemconfigure(self.item, text=text)
            self.measure()


# ---- Commands ----
# Each command_ function runs a command now, or stores it on the object to be checked every
# frame. Stored expressions are worked out here too, just so their errors show at load.

def command_color(obj, condition, color):
    check_color(obj.canvas, color)
    if condition:
        obj.colors.append((condition, color))
    else:
        obj.set_color(color)


def command_move(obj, where, condition, args):
    if len(args) != 3 or args[1] not in ("x", "y"):
        raise ValueError("move needs (speed, x|y, time)")
    speed, axis, seconds = args
    evaluate(speed)
    total = evaluate(seconds, whole=False)
    obj.moves.append(Move(where, condition, speed, axis, seconds, total))


def command_create_collider(obj, condition, args):
    collider = parse_collider(args)
    if condition:
        obj.colliders.append((condition, collider))
    else:
        obj.collider = collider


def command_print(obj, where, condition, message):
    text = text_value(message)
    if condition:
        obj.prints.append(Print(where, condition, message))
    else:
        print(text, flush=True)


def command_set_text(obj, where, condition, message):
    text_value(message)
    if not isinstance(obj, TextObject):
        raise ValueError("set_text only works on objects made with text()")
    obj.texts.append((where, condition, message))


def run_command(obj, where, condition, command):
    if "(" not in command:
        command_color(obj, condition, unquote(command))
        return
    name, args = parse_modifier(command, raw_args=True)
    if name == "move":
        command_move(obj, where, condition, args)
    elif name == "create_collider":
        command_create_collider(obj, condition, args)
    elif name in ("print", "set_text"):
        # parse_modifier removes quotes, but a message needs them to tell text from numbers.
        message = one_text(name, parse_call(command)[1])
        if name == "print":
            command_print(obj, where, condition, message)
        else:
            command_set_text(obj, where, condition, message)
    else:
        raise ValueError(f"unknown command: {name}")


# ---- Running scripts ----

def read_script(path):
    """Scripts are UTF-8. Bytes that aren't are shown as a replacement character, not an error."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


class ScriptRunner:
    """Runs the statements in the scripts, once each, when the game starts."""

    def __init__(self, canvas, background):
        self.canvas = canvas
        self.background = background  # the image that paint statements draw on
        # lowercased file name without .gs -> [(line number, statement)]
        self.scripts = {path.stem.lower(): list(statements(read_script(path)))
                        for path in sorted(SCRIPTS.glob("*.gs"))}
        self.where = ""  # file:line being run, for error messages
        self.current = ""  # the script being run
        self.used = set()  # scripts that have run, or had something imported from them
        self.imported = set()  # (script, object) pairs that have already been imported
        self.collision_checks = []  # (where, object name, target name), checked at the end

    def run_all(self):
        sources = self.imported_from()
        # Files nobody imports from run first. Any left unused after that only import from
        # each other, so run those too or they'd never start.
        first = [key for key in self.scripts if key not in sources]
        rest = [key for key in self.scripts if key in sources]
        for key in first + rest:
            if key not in self.used:
                self.used.add(key)
                self.run_lines(key, self.scripts[key])
        # Colliders can be created on a later line than the check, so this has to wait until now.
        self.report_missing_colliders()

    def imported_from(self):
        """The scripts that another script imports something from."""
        sources = set()
        for key, lines in self.scripts.items():
            for _, line in lines:
                if m := IMPORT.fullmatch(line):
                    source = unquote(m.group(2)).lower()
                    if source != key:
                        sources.add(source)
        return sources

    def run_lines(self, key, lines):
        """Run some lines of a script. A line with an error is reported and the rest still run."""
        outer = self.where, self.current
        for number, line in lines:
            self.where, self.current = f"{key}.gs:{number}", key
            try:
                self.run_statement(line)
            except (ValueError, tk.TclError) as e:
                print(f"{self.where}: {e}", file=sys.stderr)
        self.where, self.current = outer  # after an import, carry on in the script that did it

    def run_statement(self, line):
        if m := IMPORT.fullmatch(line):
            self.import_object(unquote(m.group(1)), unquote(m.group(2)))
        elif IMPORT_ATTEMPT.match(line):
            raise ValueError("import needs: import name from file")
        elif m := OBJ_DEF.fullmatch(line):
            self.define_object(unquote(m.group(1)), m.group(2))
        elif m := match_object_command(line):
            self.command_object(unquote(m.group(1)), m.group(2))
        else:
            self.paint(line)

    def import_object(self, name, file):
        """Run every statement about one object in another file, in order."""
        key = file.lower()
        if key not in self.scripts:
            hint = " (leave off the .gs)" if key.endswith(".gs") else ""
            raise ValueError(f'no script named "{file}"{hint}')
        if key == self.current:
            raise ValueError("a file can't import from itself")
        self.used.add(key)
        lines = [(number, line) for number, line in self.scripts[key]
                 if subject(line) == name.lower()]
        if not any(creates_object(line) for _, line in lines):
            raise ValueError(f'{file}.gs has no object named "{name}"')
        if (key, name.lower()) not in self.imported:  # importing it twice still runs it once
            self.imported.add((key, name.lower()))
            self.run_lines(key, lines)

    def define_object(self, name, definition):
        key = name.lower()
        loc, mods, color = parse_stmt(definition)
        if color:
            check_color(self.canvas, color)  # before anything is created or replaced
        text = text_of(mods)
        if text is None:
            # Keep off-screen parts; it may move on screen.
            obj = GameObject(self.canvas, cells(loc, mods, clip=False))
            self.canvas.tag_raise("text")  # text stays in front of shapes
        else:
            obj = TextObject(self.canvas, loc, text)
        old = OBJECTS.get(key)
        OBJECTS[key] = obj
        if old:
            obj.take_over(old)
            self.canvas.delete(old.item)
        if color:
            obj.set_color(color)
        if old and old.texts and not isinstance(obj, TextObject):
            raise ValueError(f'"{name}" is now a shape, so its set_text commands were removed')

    def command_object(self, name, action_text):
        obj = OBJECTS.get(name.lower())
        if obj is None:
            raise ValueError(f'no object named "{name}"')
        if ":" in mask_quotes(action_text):
            raise ValueError("modifiers aren't applicable to objects")
        for cond_text, command in parse_actions(action_text):
            condition = None if cond_text is None else parse_condition(cond_text)
            if condition and condition.name == "is_collided_with":
                self.collision_checks.append((self.where, name.lower(), condition.arg))
            run_command(obj, self.where, condition, command)

    def paint(self, line):
        loc, mods, color = parse_stmt(line)
        check_color(self.canvas, color)
        text = text_of(mods)
        if text is None:
            fill(self.background, color, cells(loc, mods))
        else:  # painted text goes behind every object
            item = draw_text(self.canvas, loc, text, color, "painted")
            self.canvas.tag_raise(item, "background")

    def report_missing_colliders(self):
        for where, name, target in self.collision_checks:
            if not OBJECTS[name].can_collide():
                print(f"{where}: is_collided_with needs a collider on this object; "
                      "add one with create_collider", file=sys.stderr)
            if target and target.lower() not in OBJECTS:
                print(f'{where}: no object named "{target}"', file=sys.stderr)
            elif target and not OBJECTS[target.lower()].can_collide():
                print(f'{where}: "{target}" has no collider', file=sys.stderr)


# ---- The main loop ----

class GameLoop:
    """Updates every object about 60 times a second, and measures the fps."""

    def __init__(self, root):
        self.root = root
        self.last = self.counted_from = time.perf_counter()
        self.frames = 0  # frames since counted_from

    def tick(self):
        now = time.perf_counter()
        dt, self.last = now - self.last, now
        CONSTANTS["DELTA"] = dt
        self.count_frame(now)
        for obj in OBJECTS.values():
            obj.update(dt)
        self.root.after(FRAME_MS, self.tick)

    def count_frame(self, now):
        self.frames += 1
        elapsed = now - self.counted_from
        if elapsed >= FPS_PERIOD:
            STATS["fps"] = max(1, round(self.frames / elapsed))
            self.counted_from, self.frames = now, 0


def open_window():
    """Create the window. Returns it, its canvas, and the image behind everything."""
    root = tk.Tk()
    root.title("SGE")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=SIZE, height=SIZE, bg=BACKGROUND, highlightthickness=0)
    canvas.pack()
    background = tk.PhotoImage(width=SIZE, height=SIZE)
    background.put(BACKGROUND, to=(0, 0, SIZE, SIZE))
    canvas.create_image(0, 0, anchor="nw", image=background, tags="background")

    root.bind("<KeyPress>", lambda e: PRESSED.add(e.keysym.lower()))
    root.bind("<KeyRelease>", lambda e: PRESSED.discard(e.keysym.lower()))
    root.bind("<FocusOut>", lambda e: PRESSED.clear())  # don't leave keys stuck down
    return root, canvas, background


def main():
    # The canvas doesn't keep its images alive: background would disappear from the window
    # if this variable didn't last until the main loop ends.
    root, canvas, background = open_window()
    ScriptRunner(canvas, background).run_all()
    GameLoop(root).tick()
    root.mainloop()


if __name__ == "__main__":
    main()
