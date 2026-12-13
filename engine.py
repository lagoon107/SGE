"""SGE - a really simple game engine.

Runs every .gs file in scripts/ and draws the result on an 800x800 grid.
A file that another one imports objects from doesn't run by itself; only what's imported runs.
Coordinates: (0,0) is the top-left, x goes right, y goes down. 'middle' is (400,400).

Run it with --uncapped to remove the frame rate limit and see how fast it can go.

The code is in this order: settings and state, splitting text, expressions, parsing
statements, shapes, colliders and conditions, objects, commands, running scripts,
the main loop. The window, keyboard and drawing are in renderer.py.
"""
import functools
import math
import operator
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from renderer import Renderer, parse_color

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
TEXT_COLOR = "white"  # text is visible right away, unlike shapes
TARGET_FPS = 60
MAX_FRAME_TIME = 0.1  # seconds; after a pause, like dragging the window, objects don't leap ahead
FPS_PERIOD = 0.5  # seconds to average the fps over, so the number is readable
SCRIPTS = Path(__file__).parent / "scripts"

STATS = {"fps": 0}  # measured by the main loop; 0 until the first half second has passed
# Built-in functions that give a value. Usable anywhere a number goes.
FUNCTIONS = {"get_fps": lambda: STATS["fps"]}

PRESSED = set()  # lowercased names of the keys currently held down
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
    """Reads an expression. Each method reads one part of the grammar and returns a function
    that works out its value, so the text is only read once however often it's needed."""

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

    def whole(self):
        """The entire text: one sum with nothing left over."""
        value = self.sum()
        if self.peek() is not None:
            raise ValueError(f"unexpected {self.peek()!r} in {self.text!r}")
        return value

    def sum(self):  # product (('+'|'-') product)*
        value = self.product()
        while self.peek() in ("+", "-"):
            combine = self.add if self.take() == "+" else self.subtract
            value = functools.partial(combine, value, self.product())
        return value

    def product(self):  # factor (('*'|'/') factor)*
        value = self.factor()
        while self.peek() in ("*", "/"):
            combine = self.multiply if self.take() == "*" else self.divide
            value = functools.partial(combine, value, self.factor())
        return value

    def factor(self):  # number | "text" | CONSTANT | function '(' ')' | '-' factor | '(' sum ')'
        if self.peek() is None:
            raise ValueError(f"incomplete expression: {self.text!r}")
        token = self.take()
        if token == "-":
            return functools.partial(self.negate, self.factor())
        if token == "(":
            value = self.sum()
            if self.peek() != ")":
                raise ValueError(f"missing ')' in {self.text!r}")
            self.take()
            return value
        if token[0].isdigit():
            number = float(token)
            return lambda: number
        if len(token) > 1 and token[0] == '"':
            return lambda: token[1:-1]
        if self.peek() == "(" and re.match(r"[A-Za-z_]", token):
            return self.call(token)
        if token.isupper():
            if token not in CONSTANTS:
                raise ValueError(f"unknown constant: {token}")
            return lambda: CONSTANTS[token]  # looked up each time, since DELTA changes
        raise ValueError(f"unexpected {token!r} in {self.text!r}")

    def call(self, name):  # the '(' ')' after a function's name
        if name not in FUNCTIONS:
            raise ValueError(f"unknown function: {name}")
        self.take()
        if self.peek() != ")":
            raise ValueError(f"{name} doesn't take any arguments")
        self.take()
        return FUNCTIONS[name]

    # These work out a value. left, right and value are functions returned by the methods above.

    def add(self, left, right):
        a, b = left(), right()
        if isinstance(a, str) or isinstance(b, str):
            return as_text(a) + as_text(b)
        return a + b

    def subtract(self, left, right):
        a, b = left(), right()
        return self.number(a) - self.number(b)

    def multiply(self, left, right):
        return self.number(left()) * self.number(right())

    def divide(self, left, right):
        a, b = self.number(left()), self.number(right())
        if b == 0:
            raise ValueError(f"division by zero in {self.text!r}")
        return a / b

    def negate(self, value):
        return -self.number(value())


@functools.lru_cache(maxsize=None)
def read_expression(text):
    """The function that works out an expression's value."""
    return Expression(text).whole()


def compute(text):
    """Evaluate an expression: numbers, CONSTANTS, functions(), "text", + - * /, parentheses.
    Normal precedence (* and / before + and -). '+' joins if either side is text."""
    return read_expression(text)()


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


@functools.lru_cache(maxsize=None)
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

# The start of a command without an object: [condition]command, or a command by itself.
NO_OBJECT = re.compile(r"\[|(?:print|move|create_collider|set_text)\s*\(")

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
        action = stmt if NO_OBJECT.match(stmt) else m.group(2) if m else ""
        if BLOCK_START.match(action):
            depth = bracket_depth(action)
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
    if NO_OBJECT.match(line):
        return None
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


def is_empty(definition):
    """True for location:: - an object with nothing to draw."""
    parts = split_outside_quotes(definition, ":")
    return len(parts) == 3 and not parts[1].strip() and not parts[2].strip()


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


# ---- Shapes ----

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


# ---- Colliders and conditions ----

# Directions from 0 to 90 degrees, used to look for a gap between two colliders. Straight
# across and straight down come first, since most gaps show up there.
DIRECTIONS = [(math.cos(math.radians(a)), math.sin(math.radians(a)))
              for a in (0, 90, *range(1, 90))]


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
    if (dx >= a.collider.half_w + b.collider.half_w
            or dy >= a.collider.half_h + b.collider.half_h):
        return False
    if a.collider.kind == b.collider.kind == "BOX":
        return True
    return all(dx * ux + dy * uy < a.collider.reach(ux, uy) + b.collider.reach(ux, uy)
               for ux, uy in DIRECTIONS)


class ColliderGrid:
    """Sorts objects with colliders into squares, so each is only checked against nearby ones.

    An object's squares are updated when it gets a collider and at the end of its update.
    """

    SQUARE = 64  # pixels
    MOST_SQUARES = 64  # anything covering more than this is checked against everything instead

    def __init__(self):
        self.clear()

    def clear(self):
        self.squares = {}  # (column, row) -> objects there
        self.big = set()  # objects that cover too many squares
        self.places = {}  # object -> its area in squares, or None if it's in big

    def area(self, obj):
        """The squares an object covers: (left, top, right, bottom), or None if too many."""
        x, y = obj.center()
        half_w, half_h = obj.collider.half_w, obj.collider.half_h
        left, right = int((x - half_w) // self.SQUARE), int((x + half_w) // self.SQUARE)
        top, bottom = int((y - half_h) // self.SQUARE), int((y + half_h) // self.SQUARE)
        if (right - left + 1) * (bottom - top + 1) > self.MOST_SQUARES:
            return None
        return left, top, right, bottom

    @staticmethod
    def squares_in(area):
        left, top, right, bottom = area
        return [(column, row) for column in range(left, right + 1)
                for row in range(top, bottom + 1)]

    def place(self, obj):
        """Put an object in the squares it covers now."""
        area = self.area(obj)
        if obj in self.places:
            if self.places[obj] == area:
                return
            self.remove(obj)
        self.places[obj] = area
        if area is None:
            self.big.add(obj)
        else:
            for square in self.squares_in(area):
                self.squares.setdefault(square, set()).add(obj)

    def remove(self, obj):
        if obj not in self.places:
            return
        area = self.places.pop(obj)
        if area is None:
            self.big.discard(obj)
            return
        for square in self.squares_in(area):
            self.squares[square].discard(obj)
            if not self.squares[square]:
                del self.squares[square]

    def near(self, obj):
        """Every object close enough that it might touch this one."""
        area = self.area(obj)
        if area is None:
            return list(self.places)
        return self.big.union(*(self.squares.get(square, ()) for square in self.squares_in(area)))


GRID = ColliderGrid()


def is_collided_with(obj, target):
    """Check obj against one named object, or against every object if target is empty."""
    if target:
        other = OBJECTS.get(target.lower())
        return other is not None and collides(obj, other)
    if obj.collider is None:
        return False
    return any(collides(obj, other) for other in GRID.near(obj))


@dataclass
class Condition:
    """A check in the [ ] before a command, like is_pressed(F)."""
    name: str
    arg: str  # the key for is_pressed, the object name (or "") for is_collided_with


# What each comparison does, and whether it only works on numbers.
COMPARISONS = {
    "==": (operator.eq, False), "!=": (operator.ne, False),
    "<": (operator.lt, True), ">": (operator.gt, True),
    "<=": (operator.le, True), ">=": (operator.ge, True),
}


@dataclass
class Comparison:
    """Two expressions compared in the [ ] before a command, like get_fps() < 30."""
    left: str
    symbol: str
    right: str

    def is_true(self):
        compare, numbers_only = COMPARISONS[self.symbol]
        left, right = compute(self.left), compute(self.right)
        if numbers_only:
            require_number(left, self.left)
            require_number(right, self.right)
        return compare(left, right)


def parse_comparison(text):
    """Read left symbol right, or return None if there's nothing being compared."""
    masked = mask_quotes(text)
    found = list(re.finditer(r"[=!]=|[<>]=?", masked))
    if not found:
        if "=" in masked:
            raise ValueError(f"use == to compare, not =, in {text!r}")
        return None
    if len(found) > 1:
        raise ValueError(f"a condition can only have one comparison: {text!r}")
    start, end = found[0].span()
    comparison = Comparison(text[:start].strip(), text[start:end], text[end:].strip())
    comparison.is_true()  # worked out here just so its errors show at load
    return comparison


def parse_condition(text):
    # Names can have symbols in them, so checks like is_collided_with(a<b) are ruled out first.
    if not re.fullmatch(r"\s*(is_pressed|is_collided_with)\s*\([^()]*\)\s*", mask_quotes(text)):
        comparison = parse_comparison(text)
        if comparison:
            return comparison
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
    if isinstance(condition, Comparison):
        return condition.is_true()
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


class CommandRunner:
    """Runs commands every frame. Used as it is for commands without an object."""

    def __init__(self):
        self.prints = []  # Print
        self.reported = set()  # errors already shown, so they don't repeat every frame

    def attempt(self, where, condition, action, *args):
        """Do something if its condition holds. An error is shown once, and the rest keeps running.

        Expressions are checked at load, but can still fail later, like 1 / (get_fps() - 4).
        """
        try:
            if is_true(condition, self):
                action(*args)
        except ValueError as e:
            message = f"{where}: {e}"
            if message not in self.reported:
                self.reported.add(message)
                print(message, file=sys.stderr, flush=True)

    def update_prints(self):
        for entry in self.prints:
            self.attempt(entry.where, None, self.update_print, entry)

    def update_print(self, entry):
        """Print once each time the condition becomes true, not every frame."""
        was_true = entry.was_true
        entry.was_true = is_true(entry.condition, self)
        if entry.was_true and not was_true:
            print(text_value(entry.message), flush=True)


NO_OBJECT_COMMANDS = CommandRunner()  # the commands that aren't about any object


class SceneObject(CommandRunner):
    """What every object has in common: a name, a position and commands.

    Subclasses set self.size (width, height).
    """

    def __init__(self, renderer, sprite, x, y):
        super().__init__()
        self.renderer, self.sprite = renderer, sprite  # the sprite is None for an EmptyObject
        self.x, self.y = x, y
        self.drawn_at = (x, y)
        self.color = None
        self.collider = None
        # Commands that are checked every frame, besides prints:
        self.colliders = []  # (where, condition, collider) - put on once the condition holds
        self.colors = []  # (where, condition, color) - applied each frame while the condition holds
        self.texts = []  # (where, condition or None, text expr) - only a TextObject gets these
        self.moves = []  # Move; all add together

    def center(self):
        return self.x + self.size[0] / 2, self.y + self.size[1] / 2

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.sprite.set_color(parse_color(color))

    def set_collider(self, collider):
        self.collider = collider
        GRID.place(self)

    def can_collide(self):
        """True if the object has a collider, or a command that could give it one."""
        return self.collider is not None or bool(self.colliders)

    def take_over(self, old):
        """Keep the collider and commands of the object this one replaces."""
        if old.collider:
            self.set_collider(old.collider)
        self.colliders = old.colliders
        self.prints = old.prints
        if not isinstance(self, EmptyObject):
            self.colors = old.colors
        self.moves = old.moves
        if isinstance(self, TextObject):
            self.texts = old.texts
        if type(self) is type(old) and old.color:
            self.set_color(old.color)

    def update(self, dt):
        """Run one frame of every command."""
        for where, condition, collider in self.colliders:
            self.attempt(where, condition, self.set_collider, collider)
        self.update_prints()
        for where, condition, color in self.colors:
            self.attempt(where, condition, self.set_color, color)
        for where, condition, text in self.texts:
            self.attempt(where, condition, self.update_text, text)
        for move in self.moves:
            self.attempt(move.where, move.condition, self.update_move, move, dt)
        if self.collider:
            GRID.place(self)
        self.redraw()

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
        position = getattr(self, move.axis) + speed * step
        if not math.isfinite(position):
            raise ValueError("the object moved too far away")
        setattr(self, move.axis, position)

    def redraw(self):
        """Move the sprite to where the object is now, on whole pixels so it stays sharp."""
        pos = (round(self.x), round(self.y))
        if pos != self.drawn_at:
            self.drawn_at = pos
            if self.sprite:
                self.sprite.move(*pos)


class GameObject(SceneObject):
    """An object with a shape, made of a set of cells."""

    def __init__(self, renderer, shape):
        xs = [x for x, _ in shape]
        ys = [y for _, y in shape]
        x, y = min(xs), min(ys)  # the shape's top-left cell
        self.size = (max(xs) - x, max(ys) - y)
        sprite = renderer.add_shape(shape, x, y, self.size[0] + 1, self.size[1] + 1)
        super().__init__(renderer, sprite, x, y)


class TextObject(SceneObject):
    """An object that shows text instead of a shape."""

    def __init__(self, renderer, loc, text):
        super().__init__(renderer, renderer.add_text(text, *loc, TEXT_COLOR), *loc)
        self.color = TEXT_COLOR
        self.text = text
        self.measure()

    def measure(self):
        self.size = (self.sprite.width, self.sprite.height)

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.renderer.set_text(self.sprite, text)
            self.measure()


class EmptyObject(SceneObject):
    """An object with nothing to draw, just a point that can move, collide and run commands."""

    size = (0, 0)

    def __init__(self, renderer, loc):
        super().__init__(renderer, None, *loc)


# ---- Commands ----
# Each command_ function runs a command now, or stores it on the object to be checked every
# frame. Stored expressions are worked out here too, just so their errors show at load.

def command_color(obj, where, condition, color):
    parse_color(color)  # raises an error for unknown colors
    if isinstance(obj, EmptyObject):
        raise ValueError("an empty object has nothing to color")
    if condition:
        obj.colors.append((where, condition, color))
    else:
        obj.set_color(color)


def command_move(obj, where, condition, args):
    if len(args) != 3 or args[1] not in ("x", "y"):
        raise ValueError("move needs (speed, x|y, time)")
    speed, axis, seconds = args
    evaluate(speed)
    total = evaluate(seconds, whole=False)
    obj.moves.append(Move(where, condition, speed, axis, seconds, total))


def command_create_collider(obj, where, condition, args):
    collider = parse_collider(args)
    if condition:
        obj.colliders.append((where, condition, collider))
    else:
        obj.set_collider(collider)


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
        command_color(obj, where, condition, unquote(command))
        return
    name, args = parse_modifier(command, raw_args=True)
    if name == "move":
        command_move(obj, where, condition, args)
    elif name == "create_collider":
        command_create_collider(obj, where, condition, args)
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

    def __init__(self, renderer):
        self.renderer = renderer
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
            except ValueError as e:
                print(f"{self.where}: {e}", file=sys.stderr)
        self.where, self.current = outer  # after an import, carry on in the script that did it

    def run_statement(self, line):
        if m := IMPORT.fullmatch(line):
            self.import_object(unquote(m.group(1)), unquote(m.group(2)))
        elif IMPORT_ATTEMPT.match(line):
            raise ValueError("import needs: import name from file")
        elif m := OBJ_DEF.fullmatch(line):
            self.define_object(unquote(m.group(1)), m.group(2))
        elif NO_OBJECT.match(line):
            self.command_without_object(line)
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
            parse_color(color)  # check it before anything is created or replaced
        text = text_of(mods)
        if is_empty(definition):
            obj = EmptyObject(self.renderer, loc)
        elif text is None:
            # Keep off-screen parts; it may move on screen.
            obj = GameObject(self.renderer, cells(loc, mods, clip=False))
        else:
            obj = TextObject(self.renderer, loc, text)
        old = OBJECTS.get(key)
        OBJECTS[key] = obj
        if old:
            obj.take_over(old)
            GRID.remove(old)
            if old.sprite:
                self.renderer.remove(old.sprite)
        if color:
            obj.set_color(color)
        if old and old.texts and not isinstance(obj, TextObject):
            kind = "empty" if isinstance(obj, EmptyObject) else "a shape"
            raise ValueError(f'"{name}" is now {kind}, so its set_text commands were removed')
        if old and old.colors and isinstance(obj, EmptyObject):
            raise ValueError(f'"{name}" is now empty, so its color commands were removed')

    def command_object(self, name, action_text):
        obj = OBJECTS.get(name.lower())
        if obj is None:
            raise ValueError(f'no object named "{name}"')
        if ":" in mask_quotes(action_text):
            raise ValueError("modifiers aren't applicable to objects")
        for cond_text, command in parse_actions(action_text):
            condition = None if cond_text is None else parse_condition(cond_text)
            if isinstance(condition, Condition) and condition.name == "is_collided_with":
                self.collision_checks.append((self.where, name.lower(), condition.arg))
            run_command(obj, self.where, condition, command)

    def command_without_object(self, action_text):
        """Run a command that isn't about an object. Only print makes sense without one."""
        for cond_text, command in parse_actions(action_text):
            condition = None if cond_text is None else parse_condition(cond_text)
            if isinstance(condition, Condition) and condition.name == "is_collided_with":
                raise ValueError("is_collided_with needs an object: name:[is_collided_with()]...")
            if not command:
                raise ValueError(f"[{cond_text}] has no command")
            if command.startswith("["):
                raise ValueError("missing ']' at the end of the condition")
            name = command.split("(")[0].strip()
            if name != "print":
                raise ValueError(f"{name!r} needs an object: name:{command}")
            run_command(NO_OBJECT_COMMANDS, self.where, condition, command)

    def paint(self, line):
        loc, mods, color = parse_stmt(line)
        parse_color(color)  # raises an error for unknown colors
        text = text_of(mods)
        if text is None:
            self.renderer.paint(color, cells(loc, mods))
        else:
            self.renderer.add_text(text, *loc, color, painted=True)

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
    """Updates and draws everything TARGET_FPS times a second, and measures the fps."""

    def __init__(self, renderer, uncapped=False):
        self.renderer = renderer
        self.uncapped = uncapped
        self.last = self.counted_from = self.due = time.perf_counter()
        self.frames = 0  # frames since counted_from
        self.update_time = self.draw_time = 0.0  # total seconds since counted_from

    def run(self):
        """Run frames until the window is closed."""
        while self.renderer.read_events(PRESSED):
            self.frame()
            if not self.uncapped:
                self.wait()

    def frame(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, MAX_FRAME_TIME), now
        CONSTANTS["DELTA"] = dt
        self.count_frame(now)
        for obj in OBJECTS.values():
            obj.update(dt)
        NO_OBJECT_COMMANDS.update_prints()
        updated = time.perf_counter()
        self.renderer.draw()
        self.renderer.show()
        if self.uncapped:
            self.renderer.finish()
        self.update_time += updated - now
        self.draw_time += time.perf_counter() - updated

    def wait(self):
        """Sleep until the next frame is due. After a slow frame, don't rush to catch up."""
        now = time.perf_counter()
        self.due = max(self.due + 1 / TARGET_FPS, now)
        time.sleep(self.due - now)

    def count_frame(self, now):
        elapsed = now - self.counted_from
        if elapsed >= FPS_PERIOD and self.frames:
            STATS["fps"] = max(1, round(self.frames / elapsed))
            if self.uncapped:
                print(f"{STATS['fps']} fps | update {self.update_time / self.frames * 1000:.2f} ms"
                      f" | draw {self.draw_time / self.frames * 1000:.2f} ms", flush=True)
            self.counted_from, self.frames = now, 0
            self.update_time = self.draw_time = 0.0
        self.frames += 1


def main():
    renderer = Renderer(SIZE, "SGE", BACKGROUND)
    ScriptRunner(renderer).run_all()
    GameLoop(renderer, uncapped="--uncapped" in sys.argv[1:]).run()
    renderer.close()


if __name__ == "__main__":
    main()
