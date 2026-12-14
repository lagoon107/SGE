"""SGE - a really simple game engine.

Runs every .gs file in scripts/ and draws the result on an 800x800 grid.
A file that another one imports objects from doesn't run by itself; only what's imported runs.
Coordinates: (0,0) is the top-left, x goes right, y goes down. 'middle' is (400,400).

Run it with --uncapped to remove the frame rate limit and see how fast it can go.

The code is in this order: settings and state, splitting text, expressions, parsing
statements, shapes, colliders, objects, functions, defining variables
and functions, running scripts,
the main loop. The window, keyboard and drawing are in renderer.py.
"""
import contextlib
import functools
import math
import operator
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from renderer import Renderer, parse_color

SIZE = 800

# Built-in constants (full uppercase). Usable anywhere a number goes, e.g. line(100, x, THICK).
MOUSE_BUTTONS = ("LMB", "MMB", "RMB")  # left, middle and right
CONSTANTS = {
    "SMALL": 2,
    "MEDIUM": 5,
    "THICK": 20,   # a thick line
    "HUGE": 150,   # a huge radius
    "FOREVER": 10**9,  # a really long time (seconds)
    "DELTA": 0.0,  # seconds since the last frame; updated every frame (0 while scripts load)
    **{name: name for name in MOUSE_BUTTONS},
}
BACKGROUND = "black"
DEFAULT_THICKNESS = CONSTANTS["MEDIUM"]
TEXT_COLOR = "white"  # text is visible right away, unlike shapes
TARGET_FPS = 60
MAX_FRAME_TIME = 0.1  # seconds; after a pause, like dragging the window, objects don't leap ahead
FPS_PERIOD = 0.5  # seconds to average the fps over, so the number is readable
SCRIPTS = Path(__file__).parent / "scripts"

STATS = {"fps": 0}  # measured by the main loop; 0 until the first half second has passed


@dataclass
class Function:
    """Anything scripts call as name(...). They all work the same way; the only difference is
    that some give a value, which makes them usable in conditions and other expressions."""
    # run(obj, args) if it gives a value, else run(obj, where, conditions, args). The conditions
    # are None to do it right now, once, which is how a func with ret runs its commands.
    run: Callable
    gives_value: bool = False
    needs_object: bool = True
    where: str = ""  # file:line, for the ones defined in scripts
    body: str = ""  # their text


FUNCTIONS = {}  # name -> Function; the built-in ones are filled in under Functions
VARIABLES = {}  # name -> Variable

PRESSED = set()  # lowercased names of the keys and mouse buttons currently held down
COLLISION_TARGETS = None  # while a command loads, a list of the names it checks collisions with
CHECKING = False  # True while a command is only checked for errors, so nothing it calls has effects
OBJECTS = {}  # lowercased name -> the object scripts made with it (names are case-insensitive)
SPAWNED = {}  # lowercased name -> the objects functions made with it, oldest first
RUNNER = None  # the ScriptRunner, so functions can run any statement
REPORTED = set()  # errors in functions that were already shown, so they don't repeat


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


def split_arguments(text):
    """Split on commas that aren't inside parentheses or quotes."""
    cuts, depth = [], 0
    for i, ch in enumerate(mask_quotes(text)):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            cuts.append(i)
    return [part.strip() for part in split_at(text, cuts)]


def split_modifiers(text):
    parts = split_arguments(text)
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
    if isinstance(value, bool):
        return "true" if value else "false"
    return f"{value:.2f}".rstrip("0").rstrip(".")


def require_number(value, text):
    """Check that a value worked out from some text is a number, and return it."""
    if isinstance(value, str):
        raise ValueError(f"expected a number, not text, in {text!r}")
    if isinstance(value, bool):
        raise ValueError(f"expected a number, not true or false, in {text!r}")
    if not math.isfinite(value):
        raise ValueError(f"the result is too big in {text!r}")
    return value


def is_equal(a, b):
    """Values of different kinds are never equal, so true isn't the same as 1."""
    return isinstance(a, bool) == isinstance(b, bool) and a == b


# What each comparison does, and whether it only works on numbers.
COMPARISONS = {
    "==": (is_equal, False), "!=": (lambda a, b: not is_equal(a, b), False),
    "<": (operator.lt, True), ">": (operator.gt, True),
    "<=": (operator.le, True), ">=": (operator.ge, True),
}


def check_object(name, obj):
    """Raise an error if something that acts on an object was used without one."""
    if not isinstance(obj, SceneObject):
        raise ValueError(f"{name} needs an object, like name:{name}")


def named(name):
    """Every object with a name."""
    key = name.lower()
    return ([OBJECTS[key]] if key in OBJECTS else []) + SPAWNED.get(key, [])


def current(obj):
    """The object that has taken obj's place, if it was defined again. Otherwise obj."""
    while obj.replacement:
        obj = obj.replacement
    return obj


def find_object(code, obj):
    """The object some text names for a command about obj, or None. Also returns True if it was
    made by the function the text is in."""
    name = code.word(obj).lower()
    made = code.source().names.get(("obj", name))
    if made:
        return current(made), True
    if isinstance(obj, SceneObject) and obj.name == name:
        return current(obj), False  # several objects can share a name, so it means itself first
    if name in OBJECTS:
        return OBJECTS[name], False
    return (SPAWNED[name][-1] if SPAWNED.get(name) else None), False


@contextlib.contextmanager
def checking(on=True):
    """Work out values only to find errors. Functions defined in scripts skip their commands."""
    global CHECKING
    before, CHECKING = CHECKING, CHECKING or bool(on)
    try:
        yield
    finally:
        CHECKING = before


class TooDeep(ValueError):
    """Something uses itself and never ends."""


class Scope:
    """What an expression is worked out for."""
    __slots__ = "obj", "names"

    def __init__(self, obj, names):
        self.obj = obj  # a SceneObject, or anything else if there's no object
        # For the function it's in: name -> Code for its parameters and variables, and
        # ("obj", name) -> the object, for the ones it made.
        self.names = names


class Code:
    """Some script text that can be worked out whenever it's needed, like a function's argument."""

    def __init__(self, text, names=None):
        self.text = text
        self.names = names or {}  # as in Scope
        self.known = None  # the value, if it only has to be worked out once
        self.read = None  # what read_expression returns for it, once it's been needed
        self.owner = None  # the object it's always worked out for, or None for whichever uses it

    def copy(self, owner=None):
        """The same, but always worked out for owner, unless it already has one."""
        code = Code(self.text, self.names)
        code.known, code.owner = self.known, self.owner or owner
        return code

    def source(self):
        """What was passed to the function, if this is just the name of a parameter."""
        return self.names[self.text].source() if self.text in self.names else self

    def bare(self):
        """The same without quotes around it."""
        code = Code(unquote(self.text), self.names)
        code.owner = self.owner
        return code

    def value(self, obj=None):
        if self.known is not None:
            return self.known
        if self.owner:
            obj = current(self.owner)
        try:
            if self.read is None:
                self.read = read_expression(self.text, frozenset(self.names))
            return self.read(Scope(obj, self.names))
        except RecursionError:
            raise TooDeep(f"{self.text!r} uses itself and never ends") from None

    def number(self, obj=None):
        return require_number(self.value(obj), self.text)

    def message(self, obj=None):
        """The value as text, like "FPS: " + get_fps(). Plain words don't need quotes."""
        try:
            return as_text(self.value(obj))
        except TooDeep:
            raise
        except ValueError:
            if not self.is_plain():
                raise
            return self.names[self.text].message(obj) if self.text in self.names else self.text

    def word(self, obj=None):
        """A key, object or color name. Used as written, unless it's a variable or parameter."""
        if isinstance(self.known, str):
            return self.known
        if self.owner:
            obj = current(self.owner)
        if self.text in self.names:
            return self.names[self.text].word(obj)
        if self.text in VARIABLES:
            return as_text(VARIABLES[self.text].code.value(obj))
        return unquote(self.text)

    def choice(self, options, obj=None):
        """Like word, but the words in options always mean themselves."""
        text = unquote(self.text)
        return text if text in options else self.word(obj)

    def is_plain(self):
        """True if this could just be words: there's no quoted text and nothing is called."""
        return '"' not in self.text and "(" not in self.text

    def uses_delta(self, seen=frozenset()):
        """True if this depends on the frame time, so it means 'this frame' not 'in total'.
        seen has the texts already being checked, in case something uses itself."""
        for name in re.findall(r"[A-Za-z_]\w*", mask_quotes(self.text)):
            if name == "DELTA":
                return True
            if name in self.names:
                inner = self.names[name]
            elif name in VARIABLES:
                inner = VARIABLES[name].code
            elif name in FUNCTIONS:
                inner = Code(FUNCTIONS[name].body)
            else:
                continue
            if inner.text not in seen and inner.uses_delta(seen | {inner.text}):
                return True
        return False


@dataclass
class Variable:
    code: Code  # worked out each time it's used, until a script changes it to a known value
    where: str  # file:line


class Expression:
    """Reads an expression. Each method reads one part of the grammar and returns a function
    that works out its value, so the text is only read once however often it's needed.

    Those functions take a Scope. names are the parameters and variables the text can use,
    besides the ones every script shares."""

    TOKEN = re.compile(r'"[^"]*"|\d+(?:\.\d+)?|[A-Za-z_]\w*|[=!<>]=|\S')

    def __init__(self, text, names=()):
        self.text = text
        self.names = names
        found = list(self.TOKEN.finditer(text))
        self.tokens = [match.group() for match in found]
        self.spans = [match.span() for match in found]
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
        """The entire text: one comparison with nothing left over."""
        value = self.comparison()
        if self.peek() is not None:
            raise ValueError(f"unexpected {self.peek()!r} in {self.text!r}")
        return value

    def comparison(self):  # sum (('=='|'!='|'<'|'>'|'<='|'>=') sum)?
        value = self.sum()
        if self.peek() in COMPARISONS:
            value = functools.partial(self.compare, self.take(), value, self.sum())
            if self.peek() in COMPARISONS:
                raise ValueError(f"only one comparison at a time in {self.text!r}")
        if self.peek() == "=":
            raise ValueError(f"use == to compare, not =, in {self.text!r}")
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

    def factor(self):
        # number | "text" | CONSTANT | variable | function call | '-' factor | '(' comparison ')'
        if self.peek() is None:
            raise ValueError(f"incomplete expression: {self.text!r}")
        token = self.take()
        if token == "-":
            return functools.partial(self.negate, self.factor())
        if token == "(":
            value = self.comparison()
            if self.peek() != ")":
                raise ValueError(f"missing ')' in {self.text!r}")
            self.take()
            return value
        if token[0].isdigit():
            number = float(token)
            return lambda scope: number
        if len(token) > 1 and token[0] == '"':
            return lambda scope: token[1:-1]
        if self.peek() == "(" and re.match(r"[A-Za-z_]", token):
            return self.call(token)
        if token in self.names:
            return lambda scope: scope.names[token].value(scope.obj)
        if token in VARIABLES:
            return lambda scope: VARIABLES[token].code.value(scope.obj)
        if token.isupper():
            if token not in CONSTANTS:
                raise ValueError(f"unknown constant: {token}")
            return lambda scope: CONSTANTS[token]  # looked up each time, since DELTA changes
        if re.match(r"[A-Za-z_]", token):
            raise ValueError(f"unknown variable: {token} (text needs quotes)")
        raise ValueError(f"unexpected {token!r} in {self.text!r}")

    def call(self, name):  # the '(' arguments ')' after a function's name
        function = find_function(name)
        if not function.gives_value:
            raise ValueError(f"{name} doesn't give a value, so it can't be used in {self.text!r}")
        _, start = self.spans[self.pos]
        depth = 0
        while True:
            if self.peek() is None:
                raise ValueError(f"missing ')' in {self.text!r}")
            depth += {"(": 1, ")": -1}.get(self.take(), 0)
            if depth == 0:
                break
        end, _ = self.spans[self.pos - 1]
        args = split_arguments(self.text[start:end])

        def value(scope):
            if function.needs_object:
                check_object(f"{name}()", scope.obj)
            return function.run(scope.obj, [Code(arg, scope.names) for arg in args])
        return value

    # These work out a value. left, right and value are functions returned by the methods above.

    def add(self, left, right, scope):
        a, b = left(scope), right(scope)
        if isinstance(a, str) or isinstance(b, str):
            return as_text(a) + as_text(b)
        return self.number(a) + self.number(b)

    def subtract(self, left, right, scope):
        a, b = left(scope), right(scope)
        return self.number(a) - self.number(b)

    def multiply(self, left, right, scope):
        return self.number(left(scope)) * self.number(right(scope))

    def divide(self, left, right, scope):
        a, b = self.number(left(scope)), self.number(right(scope))
        if b == 0:
            raise ValueError(f"division by zero in {self.text!r}")
        return a / b

    def negate(self, value, scope):
        return -self.number(value(scope))

    def compare(self, symbol, left, right, scope):
        compare, numbers_only = COMPARISONS[symbol]
        a, b = left(scope), right(scope)
        if numbers_only:
            a, b = self.number(a), self.number(b)
        return compare(a, b)


@functools.lru_cache(maxsize=None)
def read_expression(text, names=frozenset()):
    """The function that works out an expression's value for a Scope."""
    return Expression(text, names).whole()


def compute(text):
    """Evaluate an expression: numbers, CONSTANTS, variables, functions(), "text", + - * /,
    parentheses and comparisons. Normal precedence (* and / before + and -). '+' joins if
    either side is text."""
    return Code(text).value()


def evaluate(text, names=None, obj=None):
    """Compute an expression that must be a number, as a whole one."""
    return int(Code(text, names).number(obj))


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

VAR_DEF = re.compile(r"var\s+(\w+)\s*:\s*(.+)")  # var name:value
VAR_ATTEMPT = re.compile(r"var\s+[^\s:]")
VAR_CHANGE = re.compile(r"([A-Za-z_]\w*)\s*:\s*(.*)")  # name:value, as a command
FUNC_DEF = re.compile(r"func\s+(\w+)\s*\((.*)\)")  # func name(parameter, ...)
FUNC_ATTEMPT = re.compile(r"func\s+[^\s:]")
RET = re.compile(r"ret\b\s*(.*)")  # ret value

NO_NAME = re.compile(r":\s*(?=\[|\w+\s*[(:])")  # the ':' in :command, which has no object
CALL_START = re.compile(r"(\w+)\s*\(")  # name(

MIDDLE_NAMES = ("middle", "MIDDLE")
KEYWORDS = {"var", "func", "ret", "endfunc", "obj", "import", "from", *MIDDLE_NAMES}


def has_no_object(line):
    """True for [condition]command, or a function call or a variable change by itself."""
    call, change = CALL_START.match(line), VAR_CHANGE.fullmatch(line)
    return bool(line.startswith("[") or call and call.group(1) in FUNCTIONS
                or change and change.group(1) in VARIABLES)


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
        start, stmt = i, NO_NAME.sub("", lines[i], count=1) if lines[i][:1] == ":" else lines[i]
        i += 1
        m = OBJ_CMD.fullmatch(stmt)
        action = stmt if has_no_object(stmt) else m.group(2) if m else ""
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
    if has_no_object(line):
        return None
    m = OBJ_CMD.fullmatch(line)
    return m if m and not is_location(m.group(1)) else None


def creates_object(line):
    return bool(OBJ_DEF.fullmatch(line) or IMPORT.fullmatch(line))


def subject(line):
    """The lowercased name of the object a statement defines, commands or imports, else None."""
    m = OBJ_DEF.fullmatch(line) or IMPORT.fullmatch(line) or match_object_command(line)
    return unquote(m.group(1)).lower() if m else None


def parse_location(text, names=None, obj=None):
    text = unquote(text)
    if text in MIDDLE_NAMES:
        return SIZE // 2, SIZE // 2
    parts = split_arguments(text[1:-1])
    if not (text.startswith("(") and text.endswith(")") and len(parts) == 2 and all(parts)):
        raise ValueError(f"bad location: {text!r}")
    return evaluate(parts[0], names, obj), evaluate(parts[1], names, obj)


def parse_call(text):
    """Split name(arg, arg, ...) into the name and the args exactly as written."""
    m = re.fullmatch(r"(\w+)\((.*)\)", text.strip())
    if not m:
        raise ValueError(f"bad modifier: {text!r}")
    return m.group(1), split_arguments(m.group(2))


def one_text(name, args):
    """Check that a function that takes text got exactly one argument, and return it."""
    if len(args) != 1:
        raise ValueError(f"{name} needs one message; put quotes around it if it has commas")
    return args[0]


def resolve_arg(arg, names=None, obj=None):
    """Axis names pass through; everything else is a number expression."""
    arg = unquote(arg)
    if arg in ("x", "y"):
        return arg
    return str(evaluate(arg, names, obj))


def parse_modifier(text, names=None, obj=None):
    """Parse name(arg, arg, ...) in a shape or text, working out the arguments."""
    name, args = parse_call(text)
    if name == "text":
        return name, [Code(one_text(name, args), names).message(obj)]
    return name, [resolve_arg(arg, names, obj) for arg in args]


def parse_stmt(text, names=None, obj=None):
    """Parse location:modifiers:color, where the modifiers can be left out. Inside a function,
    names and obj are as in Scope."""
    parts = split_outside_quotes(text, ":")
    if len(parts) == 2:
        loc, mods, color = parts[0], "", parts[1]
    elif len(parts) == 3:
        loc, mods, color = parts
    else:
        raise ValueError(f"bad statement: {text!r}")
    color = color.strip()
    return (parse_location(loc, names, obj),
            [parse_modifier(m, names, obj) for m in split_modifiers(mods)],
            color_name(Code(color, names), obj) if unquote(color) else "")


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
    """Split commands into (condition text or None, command) pairs.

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


def object_actions(text):
    """parse_actions for what follows an object's name."""
    actions = parse_actions(text)
    for _, command in actions:
        if ":" in mask_quotes(command) and not VAR_CHANGE.fullmatch(command):
            raise ValueError("modifiers aren't applicable to objects")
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


# ---- Colliders ----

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


def parse_collider(args, obj):
    if len(args) != 3:
        raise ValueError("create_collider needs (CIRCLE|BOX, width, height)")
    kind = args[0].choice(("CIRCLE", "BOX"), obj)
    if kind.upper() not in ("CIRCLE", "BOX"):
        raise ValueError(f"unknown collider type: {kind!r} (use CIRCLE or BOX)")
    width, height = args[1].number(obj), args[2].number(obj)
    if width <= 0 or height <= 0:
        raise ValueError("a collider's width and height must be more than 0")
    return Collider(kind.upper(), width, height)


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
    """Check obj against the objects with a name, or against every object if target is empty."""
    if target:
        return any(collides(obj, other) for other in named(target))
    if obj.collider is None:
        return False
    return any(collides(obj, other) for other in GRID.near(obj))


# ---- Objects ----

# A command's conditions are a tuple of Code, and all of them have to be true. There are none for
# a command without a condition, and several when a function with conditions is called with one.

@dataclass
class Move:
    where: str  # file:line of the command, for error messages
    conditions: tuple
    speed: Code  # speed and time are worked out again every frame
    axis: str
    time: Code
    per_frame: bool  # the time uses DELTA, so it means 'this frame'
    time_left: float  # counts down, unless per_frame


@dataclass
class Print:
    where: str  # file:line of the command, for error messages
    conditions: tuple
    message: Code
    was_true: bool = False  # were the conditions true last frame


@dataclass
class Change:
    """A command that does something once each time its conditions become true, like changing a
    variable or calling a function that gives a value or makes objects."""
    where: str  # file:line of the command, for error messages
    conditions: tuple
    action: Callable  # action(obj)
    per_frame: bool  # it uses DELTA, so it runs every frame the conditions hold
    was_true: bool = False  # were the conditions true last frame


@dataclass(eq=False)
class Timer:
    """Runs a command once the time is up. Only counts while its conditions hold."""
    where: str  # file:line of the command, for error messages
    conditions: tuple
    seconds: Code
    command: Code
    repeats: bool
    left: float = None  # seconds to go, or None if it has to start over


class CommandRunner:
    """Runs commands every frame. Used as it is for commands without an object."""

    replacement = None  # the object that took this one's place when it was defined again

    def __init__(self):
        self.changes = []  # Change
        self.timers = []  # Timer
        self.prints = []  # Print
        self.reported = set()  # errors already shown, so they don't repeat every frame

    def attempt(self, where, conditions, action, *args):
        """Do something if its conditions hold. An error is shown once, and the rest keeps running.

        Expressions are checked at load, but can still fail later, like 1 / (get_fps() - 4).
        """
        try:
            if self.all_true(conditions):
                action(*args)
        except ValueError as e:
            message = f"{where}: {e}"
            if message not in self.reported:
                self.reported.add(message)
                report(where, e)

    def all_true(self, conditions):
        for condition in conditions:  # a plain loop, since this runs for every command every frame
            if not condition.value(self):
                return False
        return True

    def update_shared(self):
        """Run the commands that work with or without an object."""
        for change in self.changes:
            self.attempt(change.where, (), self.update_change, change)
        for entry in self.prints:
            self.attempt(entry.where, (), self.update_print, entry)
        for timer in list(self.timers):
            self.attempt(timer.where, (), self.update_timer, timer)

    def update_timer(self, timer):
        if not self.all_true(timer.conditions):
            timer.left = None
            return
        if timer.left is None:
            timer.left = timer_seconds(timer.seconds, timer.repeats, self)
        timer.left -= CONSTANTS["DELTA"]
        while timer.left <= 1e-9:  # more than once if the frame was longer than the time
            if timer.repeats:
                timer.left += timer_seconds(timer.seconds, True, self)
            else:
                timer.left = math.inf
                self.timers.remove(timer)
            run_command(self, timer.where, None, timer.command.text, timer.command.names)

    def update_change(self, change):
        """Run once each time the condition becomes true, or every frame if it uses DELTA."""
        was_true = change.was_true
        change.was_true = self.all_true(change.conditions)
        if change.was_true and (change.per_frame or not was_true):
            change.action(self)

    def update_print(self, entry):
        """Print once each time the condition becomes true, not every frame."""
        was_true = entry.was_true
        entry.was_true = self.all_true(entry.conditions)
        if entry.was_true and not was_true:
            print(entry.message.message(self), flush=True)


NO_OBJECT_COMMANDS = CommandRunner()  # the commands that aren't about any object


class SceneObject(CommandRunner):
    """What every object has in common: a name, a position and commands.

    Subclasses set self.size (width, height).
    """

    def __init__(self, renderer, sprite, x, y):
        super().__init__()
        self.renderer, self.sprite = renderer, sprite  # the sprite is None for an EmptyObject
        self.x, self.y = x, y
        self.name = ""  # lowercased
        self.gone = False  # True once it's been removed or replaced
        self.temporary = False  # True if it goes away after leaving the screen
        self.seen = False  # has a temporary object been on the screen yet
        self.offset = {"x": 0, "y": 0}  # from x, y to the location scripts gave it
        self.drawn_at = (x, y)
        self.color = None
        self.collider = None
        # Commands that are checked every frame, besides prints:
        self.colliders = []  # (where, conditions, collider) - put on once they hold
        self.colors = []  # (where, conditions, Code) - applied each frame while they hold
        self.texts = []  # (where, conditions, Code) - only a TextObject gets these
        self.moves = []  # Move; all add together

    def center(self):
        return self.x + self.size[0] / 2, self.y + self.size[1] / 2

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.sprite.set_color(parse_color(color))

    def set_collider(self, collider):
        self.collider = collider
        if not self.gone:
            GRID.place(self)

    def can_collide(self):
        """True if the object has a collider, or a command that could give it one."""
        return self.collider is not None or bool(self.colliders)

    def take_over(self, old):
        """Keep the collider and commands of the object this one replaces."""
        if old.collider:
            self.set_collider(old.collider)
        self.colliders = old.colliders
        self.changes, self.timers = old.changes, old.timers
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
        for where, conditions, collider in self.colliders:
            self.attempt(where, conditions, self.set_collider, collider)
        self.update_shared()
        for where, conditions, color in self.colors:
            self.attempt(where, conditions, self.update_color, color)
        for where, conditions, text in self.texts:
            self.attempt(where, conditions, self.update_text, text)
        for move in self.moves:
            self.attempt(move.where, move.conditions, self.update_move, move, dt)
        if self.gone:  # one of its own commands replaced it
            return
        if self.collider:
            GRID.place(self)
        self.redraw()
        if self.temporary and self.has_left():
            self.remove()

    def has_left(self):
        """True once it's completely off the screen. If it was never on it, it can still be on
        its way there, so it has to be a whole screen away."""
        def is_outside(margin):
            return (self.x + self.size[0] < -margin or self.x > SIZE + margin
                    or self.y + self.size[1] < -margin or self.y > SIZE + margin)
        self.seen = self.seen or not is_outside(0)
        return is_outside(0 if self.seen else SIZE)

    def remove(self):
        self.gone = True
        GRID.remove(self)
        if self.sprite:
            self.renderer.remove(self.sprite)
        if self in SPAWNED.get(self.name, ()):
            SPAWNED[self.name].remove(self)

    def update_text(self, text):
        self.set_text(text.message(self))

    def update_color(self, color):
        self.set_color(color_name(color, self))

    def update_move(self, move, dt):
        # Speed and time are re-evaluated every frame so DELTA stays current.
        speed = move.speed.number(self)
        if move.per_frame:
            # A per-frame time: move for up to this long this frame.
            step = min(dt, max(0.0, move.time.number(self)))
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


def update_objects(dt):
    """Run one frame of everything."""
    for obj in [*OBJECTS.values(), *(obj for group in SPAWNED.values() for obj in group)]:
        if not obj.gone:
            obj.update(dt)
    NO_OBJECT_COMMANDS.update_shared()


# ---- Functions ----
# The ones that give a value work it out each time they're used. The others run now, or store
# what to do on the object so it's checked every frame. Stored expressions are worked out here
# too, just so their errors show at load.

def find_function(name):
    if name not in FUNCTIONS:
        raise ValueError(f"unknown function: {name}")
    return FUNCTIONS[name]


def get_fps(obj, args):
    if any(arg.text for arg in args):
        raise ValueError("get_fps doesn't take any arguments")
    return STATS["fps"]


def is_pressed(obj, args):
    if len(args) != 1 or not args[0].text:
        raise ValueError("is_pressed needs (key)")
    key = args[0].word(obj)
    if key.upper() in MOUSE_BUTTONS:
        raise ValueError(f"{key} is a mouse button, so use is_mb_pressed({key})")
    return key.lower() in PRESSED


def is_mb_pressed(obj, args):
    button = args[0].word(obj) if len(args) == 1 else ""
    if button.upper() not in MOUSE_BUTTONS:
        raise ValueError("is_mb_pressed needs (LMB), (MMB) or (RMB)")
    return button.lower() in PRESSED


def position(axis, obj, args):
    """Where an object is now, as a script would write its location."""
    if len(args) != 1 or not args[0].text:
        raise ValueError(f"{axis} needs (object name)")
    target, _ = find_object(args[0], obj)
    if target is None:
        if CHECKING:
            return 0  # it may be defined on a later line or in another script
        raise ValueError(f'no object named "{args[0].word(obj)}"')
    return getattr(target, axis) + target.offset[axis]


def check_collision(obj, args):
    if len(args) != 1:
        raise ValueError("is_collided_with needs () or (object name)")
    target = args[0].word(obj)
    if COLLISION_TARGETS is not None:
        COLLISION_TARGETS.append(target)
    return is_collided_with(obj, target)


def move(obj, where, conditions, args):
    axis = args[1].choice(("x", "y"), obj) if len(args) == 3 else None
    if axis not in ("x", "y"):
        raise ValueError("move needs (speed, x|y, time)")
    speed, seconds = args[0].bare(), args[2].bare()
    per_frame = seconds.uses_delta()
    if conditions is None and per_frame:
        obj.update_move(Move(where, (), speed, axis, seconds, True, 0), CONSTANTS["DELTA"])
        return
    with checking():
        speed.number(obj)
        total = seconds.number(obj)
    if conditions is None:  # this can happen many times, so don't keep the finished ones
        obj.moves = [m for m in obj.moves if m.conditions or m.per_frame or m.time_left > 0]
    obj.moves.append(Move(where, conditions or (), speed, axis, seconds, per_frame, total))


def create_collider(obj, where, conditions, args):
    with checking(conditions):
        collider = parse_collider([arg.bare() for arg in args], obj)
    if conditions:
        obj.colliders.append((where, conditions, collider))
    else:
        obj.set_collider(collider)


def print_message(obj, where, conditions, args):
    message = one_text("print", args)
    with checking(conditions):
        text = message.message(obj)
    if conditions:
        obj.prints.append(Print(where, conditions, message))
    else:
        print(text, flush=True)


def set_text(obj, where, conditions, args):
    message = one_text("set_text", args)
    if not isinstance(obj, TextObject):
        raise ValueError("set_text only works on objects made with text()")
    if conditions is None:
        obj.update_text(message)
        return
    with checking():
        message.message(obj)
    obj.texts.append((where, conditions, message))


def timer_seconds(code, repeats, obj):
    seconds = code.number(obj)
    if repeats and seconds < 0.01:
        raise ValueError("every needs at least 0.01 seconds")
    if seconds < 0:
        raise ValueError("after can't wait less than 0 seconds")
    return seconds


def start_timer(repeats, obj, where, conditions, args):
    name = "every" if repeats else "after"
    call = CALL_START.match(args[1].text) if len(args) == 2 else None
    if not call or not args[1].text.endswith(")"):
        raise ValueError(f"{name} needs (seconds, function())")
    if find_function(call.group(1)).needs_object:
        check_object(f"{call.group(1)}()", obj)
    seconds, command = args
    with checking():
        timer_seconds(seconds, repeats, obj)
    if conditions and not repeats:  # each time they become true, start waiting
        start = functools.partial(start_timer, False, where=where, conditions=None, args=args)
        obj.changes.append(Change(where, conditions, start, False))
        return
    if conditions is None and repeats and any(
            timer.where == where and timer.command.text == command.text for timer in obj.timers):
        return  # it's already going, so don't start a second one
    obj.timers.append(Timer(where, conditions or (), seconds, command, repeats))


FUNCTIONS.update({
    "every": Function(functools.partial(start_timer, True), needs_object=False),
    "after": Function(functools.partial(start_timer, False), needs_object=False),
    "get_fps": Function(get_fps, gives_value=True, needs_object=False),
    "is_pressed": Function(is_pressed, gives_value=True, needs_object=False),
    "is_mb_pressed": Function(is_mb_pressed, gives_value=True, needs_object=False),
    "is_collided_with": Function(check_collision, gives_value=True),
    "x": Function(functools.partial(position, "x"), gives_value=True, needs_object=False),
    "y": Function(functools.partial(position, "y"), gives_value=True, needs_object=False),
    "move": Function(move),
    "create_collider": Function(create_collider),
    "print": Function(print_message, needs_object=False),
    "set_text": Function(set_text),
})


def color_name(code, obj):
    """The color some text names, either itself or through a variable or parameter."""
    text = unquote(code.text)
    try:
        parse_color(text)
    except ValueError:
        if code.text not in code.names and code.text not in VARIABLES:
            raise
        text = code.word(obj)
        parse_color(text)
    return text


def set_color(obj, where, conditions, code):
    with checking(conditions):
        color = color_name(code, obj)  # raises an error for unknown colors
    check_object(color, obj)
    if isinstance(obj, EmptyObject):
        raise ValueError("an empty object has nothing to color")
    if conditions:
        obj.colors.append((where, conditions, code))
    else:
        obj.set_color(color)


def change_variable(obj, where, conditions, name, value):
    if name in value.names:
        raise ValueError(f"{name} only exists inside this func, so it can't be changed")
    if name not in VARIABLES:
        raise ValueError(f"no variable named {name}")
    if not value.text:
        raise ValueError(f"{name} needs a value: {name}:value")
    run_value(obj, where, conditions, name, value)


def run_value(obj, where, conditions, name, value):
    """Run a command that works out a value, for the variable called name if there is one."""
    per_frame = value.uses_delta()
    if conditions is not None and (conditions or per_frame):
        with checking():
            value.value(obj)
        action = functools.partial(change_now, name=name, value=value)
        obj.changes.append(Change(where, conditions, action, per_frame))
    else:
        change_now(obj, name, value)


def change_now(obj, name, value):
    result = value.value(obj)
    if name:
        VARIABLES[name].code.known = result


def check_condition(condition, obj):
    """Work out a condition once, so its errors show at load. Returns its value."""
    value = condition.value(obj)
    if not isinstance(value, bool):
        raise ValueError("a condition has to be true or false, like 1 < 2, "
                         f"not {condition.text!r}")
    return value


def run_command(obj, where, conditions, command, names=None):
    """Run a function call, a variable change or a color. names are as in Scope, if it's inside a function."""
    if not command:
        raise ValueError("there's no command to run")
    if command.startswith("["):
        raise ValueError("missing ']' at the end of the condition")
    if RET.fullmatch(command):
        raise ValueError("ret only works inside a func")
    if m := VAR_CHANGE.fullmatch(command):
        change_variable(obj, where, conditions, m.group(1), Code(m.group(2), names))
        return
    if "(" not in command:
        set_color(obj, where, conditions, Code(command, names))
        return
    name, args = parse_call(command)
    function = find_function(name)
    if function.gives_value:
        run_value(obj, where, conditions, None, Code(command, names))  # for what else it does
        return
    if function.needs_object:
        check_object(f"{name}()", obj)
    function.run(obj, where, conditions, [Code(arg, names) for arg in args])


# ---- Defining variables and functions ----

def report(where, error):
    print(f"{where}: {error}", file=sys.stderr, flush=True)


def forget_definitions():
    """Remove everything scripts have defined."""
    VARIABLES.clear()
    SPAWNED.clear()
    REPORTED.clear()
    for name in [name for name, function in FUNCTIONS.items() if function.where]:
        del FUNCTIONS[name]
    read_expression.cache_clear()  # what a name means may be different next time


def check_name(name):
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        raise ValueError(f"{name!r} can't be a name; use letters, digits and _, "
                         "and don't start with a digit")
    if name in KEYWORDS or name in CONSTANTS:
        raise ValueError(f"{name} already means something else, so it can't be a name")


def check_shared_name(name):
    """Check the name of a new variable or function that every script can use."""
    check_name(name)
    if name in ("x", "y"):
        raise ValueError(f"{name} is an axis, so it can't be a name here")
    old = VARIABLES.get(name) or FUNCTIONS.get(name)
    if old:
        raise ValueError(f"{name} is already " + (f"defined at {old.where}" if old.where
                                                  else "a built-in function"))


def define_variable(line, where):
    """Define a variable from its var line. Returns its name."""
    m = VAR_DEF.fullmatch(line)
    if not m:
        raise ValueError("var needs: var name:value")
    check_shared_name(m.group(1))
    VARIABLES[m.group(1)] = Variable(Code(m.group(2)), where)
    return m.group(1)


@dataclass
class Step:
    """One thing a function defined in a script does."""
    where: str
    # "var" or "ret" with a value, "command", or a whole statement: "obj" with what follows the
    # '=', "object command" with what follows the name, "import" or "paint".
    kind: str
    text: str
    name: str = ""  # for var, obj and object command
    condition: str = None


MAKES_THINGS = ("obj", "import", "paint")


def read_steps(line, where):
    """Turn a line in a function into steps. A branch block has several."""
    if VAR_ATTEMPT.match(line):
        m = VAR_DEF.fullmatch(line)
        if not m:
            raise ValueError("var needs: var name:value")
        check_name(m.group(1))
        return [Step(where, "var", m.group(2), name=m.group(1))]
    if m := OBJ_DEF.fullmatch(line):
        return [Step(where, "obj", m.group(2), name=m.group(1))]
    if IMPORT_ATTEMPT.match(line):
        return [Step(where, "import", line)]
    if not line.startswith("[") and not CALL_START.match(line):
        parts = split_outside_quotes(line, ":")
        if len(parts) > 1 and is_location(parts[0]):
            return [Step(where, "paint", line)]
        if m := OBJ_CMD.fullmatch(line):
            return [Step(where, "object command", m.group(2), name=m.group(1))]
    steps = []
    for condition, command in parse_actions(line):
        m = RET.fullmatch(command)
        if m and not m.group(1):
            raise ValueError("ret needs a value")
        steps.append(Step(where, "ret" if m else "command", m.group(1) if m else command,
                          condition=condition))
    return steps


def add_condition(conditions, text, names, obj):
    """The conditions with one more, if there is one. Returns False if the command shouldn't run:
    when conditions is None it runs right now, so the condition has to hold now."""
    if text is None:
        return conditions
    condition = Code(text, names)
    if conditions is None:
        return None if check_condition(condition, obj) else False
    with checking():
        check_condition(condition, obj)
    return (*conditions, condition)


def command_named(obj, where, conditions, name, action_text, names):
    """Run name:action inside a function that was called for obj."""
    global COLLISION_TARGETS
    target, is_new = None, False
    if name in names or name not in VARIABLES:
        target, is_new = find_object(Code(name, names), obj)
    if target is None:
        if name in names or name in VARIABLES:
            run_command(obj, where, conditions, f"{name}:{action_text}", names)
            return
        raise ValueError(f'no object named "{unquote(name)}"')
    if is_new:
        conditions = ()  # they're its own commands, so they keep running like outside a function
    if target is not obj:  # what came from the call is still about obj
        names = {key: value.copy(obj) if isinstance(value, Code) else value
                 for key, value in names.items()}
        conditions = conditions and tuple(code.copy(obj) for code in conditions)
    targets, COLLISION_TARGETS = COLLISION_TARGETS, None
    try:
        for text, command in object_actions(action_text):
            inner = add_condition(conditions, text, names, target)
            if inner is not False:
                run_command(target, where, inner, command, names)
    finally:
        COLLISION_TARGETS = targets


class ScriptFunction:
    """A function defined in a script. It can do anything a script can, and gives a value if it
    has a ret."""

    def __init__(self, name, parameters, steps):
        self.name, self.parameters, self.steps = name, parameters, steps
        self.gives_value = any(step.kind == "ret" for step in steps)
        self.makes_things = any(step.kind in MAKES_THINGS for step in steps)
        self.running = False  # only used by run_commands

    def check(self):
        """Yield (where, error) for the mistakes that can be found without calling it."""
        names = set(self.parameters)
        for step in list(self.steps):
            change = VAR_CHANGE.fullmatch(step.text) if step.kind == "command" else None
            if change and change.group(1) not in names and change.group(1) not in VARIABLES:
                yield step.where, f"no variable named {change.group(1)}"
                self.steps.remove(step)
                continue
            texts = [] if step.condition is None else [step.condition]
            if step.kind in ("var", "ret"):
                texts.append(step.text)
            for text in texts:
                try:
                    read_expression(text, frozenset(names))
                except ValueError as e:
                    yield step.where, e
            if step.kind == "var":
                names.add(step.name)

    def match(self, args):
        """Pair the parameters with the arguments."""
        if [arg.text for arg in args] == [""]:
            args = []
        if len(args) != len(self.parameters) or not all(arg.text for arg in args):
            raise ValueError(f"{self.name} needs ({', '.join(self.parameters)})")
        return dict(zip(self.parameters, args))

    def settle(self, code, obj):
        """Work out a value once for the whole call, however often it's used."""
        if self.makes_things and code.uses_delta():
            return code  # an object this makes may keep using it, and it has to stay current
        code = code.copy()
        try:
            code.known = code.value(obj)
        except TooDeep:
            raise
        except ValueError:
            if not code.is_plain():
                raise  # otherwise it may be a word, like the W in is_pressed(W)
        return code

    def run_now(self, obj, args):
        """Run everything once, right now. Returns the value, if it gives one."""
        names = {name: self.settle(arg, obj) for name, arg in self.match(args).items()}
        for step in self.steps:
            if step.kind == "var":
                code = self.settle(Code(step.text, names), obj)
                code.value(obj)  # unlike an argument, it can't be a plain word
                names = {**names, step.name: code}
            elif step.kind == "ret":
                if add_condition(None, step.condition, names, obj) is not False:
                    return Code(step.text, names).value(obj)
            elif not CHECKING:
                names = self.run_step(obj, step.where, None, step, names)
        if self.gives_value:
            raise ValueError(f"{self.name} ended without reaching a ret")

    def run_commands(self, obj, where, conditions, args):
        """Run the commands as if they were written where the function is called. If it makes
        things, they're made once each time the conditions become true."""
        if self.running:
            raise ValueError(f"{self.name} calls itself; only a func with ret can do that")
        names = self.match(args)
        if conditions and self.makes_things:
            action = functools.partial(self.run_commands, where=where, conditions=None, args=args)
            obj.changes.append(Change(where, conditions, action, False))
            return
        self.running = True
        try:
            if conditions is None:
                self.run_now(obj, args)
                return
            for step in self.steps:
                if step.kind == "var":
                    names = {**names, step.name: Code(step.text, names)}
                else:
                    names = self.run_step(obj, where, conditions, step, names)
        finally:
            self.running = False

    def run_step(self, obj, where, conditions, step, names):
        """Run a step that isn't a var or ret. Returns names, plus the object if it made one.

        If the function makes things, an error only stops its own line, like outside a function.
        """
        try:
            if step.kind == "command":
                inner = add_condition(conditions, step.condition, names, obj)
                if inner is not False:
                    run_command(obj, where, inner, step.text, names)
            elif step.kind == "object command":
                command_named(obj, where, conditions, step.name, step.text, names)
            elif step.kind == "obj":
                made = RUNNER.make_object(unquote(step.name), step.text, names, obj)
                if made:
                    names = {**names, ("obj", made.name): made}
            elif step.kind == "paint":
                RUNNER.paint(step.text, names, obj)
            else:
                file, _, number = step.where.rpartition(".gs:")
                RUNNER.run_lines(file, [(number, step.text)])
        except TooDeep:
            raise
        except ValueError as e:
            if not self.makes_things:
                raise
            if (step.where, str(e)) not in REPORTED:
                REPORTED.add((step.where, str(e)))
                report(step.where, e)
        return names


def function_end(lines, start):
    """Find the endfunc of the function whose lines begin at start. Returns the index after its
    last line, and True if the endfunc is there."""
    end = len(lines)
    for i in range(start, len(lines)):
        if lines[i][1] == "endfunc":
            return i, True
        if FUNC_ATTEMPT.match(lines[i][1]):
            end = i
            break
    # Without one, guess that the function ends where the next object starts, so one mistake
    # doesn't lose the rest of the script.
    return next((i for i in range(start, end) if creates_object(lines[i][1])), end), False


def define_function(line, where, body):
    """Define a function from its func line and the (where, line) pairs inside it."""
    m = FUNC_DEF.fullmatch(line)
    if not m:
        raise ValueError("func needs: func name(a, b)")
    name, parameters = m.group(1), split_modifiers(m.group(2))
    check_shared_name(name)
    for parameter in parameters:
        check_name(parameter)
    if len(set(parameters)) < len(parameters):
        raise ValueError("two parameters have the same name")
    steps = []
    for step_where, text in body:
        try:
            steps += read_steps(text, step_where)
        except ValueError as e:
            report(step_where, e)
    function = ScriptFunction(name, parameters, steps)
    FUNCTIONS[name] = Function(
        function.run_now if function.gives_value else function.run_commands,
        gives_value=function.gives_value, needs_object=False, where=where,
        # For uses_delta. If it makes things, the DELTA is about them, not how often to call it.
        body="" if function.makes_things else " ".join(text for _, text in body))
    return function


# ---- Running scripts ----

def read_script(path):
    """Scripts are UTF-8. Bytes that aren't are shown as a replacement character, not an error."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


class ScriptRunner:
    """Runs the statements in the scripts, once each, when the game starts."""

    def __init__(self, renderer):
        global RUNNER
        RUNNER = self
        self.renderer = renderer
        forget_definitions()
        # lowercased file name without .gs -> [(line number, statement)]
        self.scripts = {path.stem.lower(): list(statements(read_script(path)))
                        for path in sorted(SCRIPTS.glob("*.gs"))}
        self.where = ""  # file:line being run, for error messages
        self.current = ""  # the script being run
        self.used = set()  # scripts that have run, or had something imported from them
        self.imported = set()  # (script, object) pairs that have already been imported
        self.collision_checks = []  # (where, object name, target name), checked at the end
        self.defined = {}  # script -> the names of its variables and functions
        self.inside = {}  # script -> the (line number, statement) pairs inside its functions
        self.loading = True

    def run_all(self):
        self.read_all_definitions()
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
        self.loading = False

    def read_all_definitions(self):
        """Define every variable and function before anything runs, so their order doesn't matter."""
        functions = []
        for key, lines in self.scripts.items():
            self.scripts[key], found = self.read_definitions(key, lines)
            functions += found
        for function in functions:
            for where, error in function.check():
                report(where, error)
        for variable in VARIABLES.values():
            try:
                read_expression(variable.code.text)
            except ValueError as e:
                report(variable.where, e)

    def read_definitions(self, key, lines):
        """Define a script's variables and functions. Returns its other lines, and the functions."""
        others, functions = [], []
        self.defined[key], self.inside[key] = set(), []
        i = 0
        while i < len(lines):
            number, line = lines[i]
            where = f"{key}.gs:{number}"
            i += 1
            try:
                if VAR_ATTEMPT.match(line):
                    self.defined[key].add(define_variable(line, where))
                elif FUNC_ATTEMPT.match(line):
                    start = i
                    i, has_end = function_end(lines, start)
                    body = [(f"{key}.gs:{n}", text) for n, text in lines[start:i]]
                    if not has_end:
                        raise ValueError("this func has no endfunc")
                    i += 1
                    self.inside[key] += lines[start:i]
                    functions.append(define_function(line, where, body))
                    self.defined[key].add(functions[-1].name)
                elif line == "endfunc":
                    raise ValueError("endfunc without a func before it")
                else:
                    others.append((number, line))
            except ValueError as e:
                report(where, e)
        return others, functions

    def imported_from(self):
        """The scripts that another script imports something from."""
        sources = set()
        for key, lines in self.scripts.items():
            for _, line in lines + self.inside[key]:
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
                report(self.where, e)
        self.where, self.current = outer  # after an import, carry on in the script that did it

    def run_statement(self, line):
        if m := IMPORT.fullmatch(line):
            self.import_object(unquote(m.group(1)), unquote(m.group(2)))
        elif IMPORT_ATTEMPT.match(line):
            raise ValueError("import needs: import name from file")
        elif m := OBJ_DEF.fullmatch(line):
            self.define_object(unquote(m.group(1)), m.group(2))
        elif has_no_object(line) or RET.fullmatch(line):
            self.run_actions(NO_OBJECT_COMMANDS, line)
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
            if name in self.defined[key]:
                return  # every script can already use it
            raise ValueError(f'{file}.gs has no object named "{name}"')
        if (key, name.lower()) not in self.imported:  # importing it twice still runs it once
            self.imported.add((key, name.lower()))
            self.run_lines(key, lines)

    def make_object(self, name, definition, names, caller):
        """Run an obj line inside a function. Returns the object if it's a separate new one.

        An object that was defined outside of functions is replaced, as usual. Otherwise every
        call makes another one, and they go away once they leave the screen. Those made while
        loading are part of the scene, so they stay.
        """
        key = name.lower()
        if key in OBJECTS:
            self.define_object(name, definition, names, caller)
            return None
        obj, color = self.build_object(key, definition, names, caller)
        if color:
            obj.set_color(color)
        obj.temporary = not self.loading
        SPAWNED.setdefault(key, []).append(obj)
        return obj

    def build_object(self, key, definition, names=None, caller=None):
        """Create an object, without its color. Returns both."""
        loc, mods, color = parse_stmt(definition, names, caller)
        text = text_of(mods)
        if is_empty(definition):
            obj = EmptyObject(self.renderer, loc)
        elif text is None:
            # Keep off-screen parts; it may move on screen.
            obj = GameObject(self.renderer, cells(loc, mods, clip=False))
            obj.offset = {"x": loc[0] - obj.x, "y": loc[1] - obj.y}
        else:
            obj = TextObject(self.renderer, loc, text)
        obj.name = key
        return obj, color

    def define_object(self, name, definition, names=None, caller=None):
        key = name.lower()
        obj, color = self.build_object(key, definition, names, caller)
        old = OBJECTS.get(key)
        OBJECTS[key] = obj
        if old:
            obj.take_over(old)
            old.replacement = obj
            old.remove()
        if color:
            obj.set_color(color)
        if old and old.texts and not isinstance(obj, TextObject):
            kind = "empty" if isinstance(obj, EmptyObject) else "a shape"
            raise ValueError(f'"{name}" is now {kind}, so its set_text commands were removed')
        if old and old.colors and isinstance(obj, EmptyObject):
            raise ValueError(f'"{name}" is now empty, so its color commands were removed')

    def command_object(self, name, action_text):
        found = named(name)
        if not found:
            raise ValueError(f'no object named "{name}"')
        obj = OBJECTS.get(name.lower(), found[-1])
        self.run_actions(obj, action_text, name.lower())

    def run_actions(self, obj, action_text, name=None):
        """Run commands for an object, or for NO_OBJECT_COMMANDS."""
        global COLLISION_TARGETS
        for text, command in object_actions(action_text) if name else parse_actions(action_text):
            COLLISION_TARGETS = []
            try:
                conditions = ()
                if text is not None:
                    conditions = (Code(text),)
                    with checking():
                        check_condition(*conditions, obj)
                run_command(obj, self.where, conditions, command)
            finally:
                if name:
                    self.collision_checks += [(self.where, name, target)
                                              for target in dict.fromkeys(COLLISION_TARGETS)]
                COLLISION_TARGETS = None

    def paint(self, line, names=None, caller=None):
        loc, mods, color = parse_stmt(line, names, caller)
        parse_color(color)  # raises an error if there isn't one
        text = text_of(mods)
        if text is None:
            self.renderer.paint(color, cells(loc, mods))
        else:
            self.renderer.add_text(text, *loc, color, painted=True)

    def report_missing_colliders(self):
        # Objects that functions make may not exist yet.
        later = {subject(line) for lines in self.inside.values() for _, line in lines
                 if creates_object(line)}
        for where, name, target in self.collision_checks:
            if not any(obj.can_collide() for obj in named(name)):
                report(where, "is_collided_with needs a collider on this object; "
                              "add one with create_collider")
            if not target or target.lower() in later:
                continue
            if not named(target):
                report(where, f'no object named "{target}"')
            elif not any(obj.can_collide() for obj in named(target)):
                report(where, f'"{target}" has no collider')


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
        update_objects(dt)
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
