"""The window, the keyboard and everything drawn on screen.

This is the only file that uses pygame (window, keys, fonts) and ModernGL (drawing on the GPU).

Everything is drawn back to front: the painted background, painted text, shapes, text objects.
Each thing on screen is a Sprite: a mask (which pixels it covers) and a color. Masks stay on
the GPU, so moving or recoloring a sprite costs almost nothing.
"""
import functools
import html.entities
import itertools
import os
import re
import struct
import sys
import unicodedata

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
# One pixel in a script is one pixel on screen. Otherwise Windows enlarges the window to match
# the display scale, and at 150% it's taller than a 1080p screen.
os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
try:
    import moderngl
    import pygame
    from pygame.colordict import THECOLORS
except ImportError as e:
    sys.exit(f"SGE needs {e.name}. Install what it uses with: pip install -r requirements.txt")

FONT_SIZE = 24
FONT_FOLDER = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
# Segoe UI, then fonts for what it doesn't have: Chinese, Japanese, Korean, Indian languages,
# Thai, symbols and emoji.
FONT_FILES = ["segoeui.ttf", "msyh.ttc", "YuGothR.ttc", "malgun.ttf", "Nirmala.ttc",
              "Nirmala.ttf", "LeelawUI.ttf", "seguisym.ttf", "seguiemj.ttf"]

TITLE_BAR = 50  # pixels to leave above the window's contents, at least

ATLAS_SIZE = 2048  # width and height of the texture most masks share
ATLAS_MAX = 512  # masks bigger than this get a texture of their own


# ---- Colors ----

# Names where pygame's shade isn't the standard web one.
WEB_COLORS = {"gray": (128, 128, 128), "grey": (128, 128, 128), "green": (0, 128, 0),
              "maroon": (128, 0, 0), "purple": (128, 0, 128)}


@functools.lru_cache(maxsize=None)
def parse_color(text):
    """Turn a color name or #rrggbb into (red, green, blue), each 0 to 255."""
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) not in (3, 6, 9, 12) or not re.fullmatch(r"[0-9a-fA-F]+", digits):
            raise ValueError(f'invalid color name "{text}"')
        n = len(digits) // 3
        return tuple(int((digits[i:i + n] * 2)[:2], 16) for i in range(0, 3 * n, n))
    name = text.lower().replace(" ", "")
    if name in WEB_COLORS:
        return WEB_COLORS[name]
    if name not in THECOLORS:
        raise ValueError(f'unknown color name "{text}"')
    return tuple(THECOLORS[name][:3])


# ---- Keys ----

# The names scripts use for keys, in lowercase.
KEY_NAMES = {
    pygame.K_SPACE: "space", pygame.K_RETURN: "return", pygame.K_KP_ENTER: "return",
    pygame.K_ESCAPE: "escape", pygame.K_TAB: "tab", pygame.K_BACKSPACE: "backspace",
    pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
    pygame.K_INSERT: "insert", pygame.K_DELETE: "delete", pygame.K_HOME: "home",
    pygame.K_END: "end", pygame.K_PAGEUP: "prior", pygame.K_PAGEDOWN: "next",
    pygame.K_LSHIFT: "shift_l", pygame.K_RSHIFT: "shift_r",
    pygame.K_LCTRL: "control_l", pygame.K_RCTRL: "control_r",
    pygame.K_LALT: "alt_l", pygame.K_RALT: "alt_r",
    pygame.K_LGUI: "win_l", pygame.K_RGUI: "win_r", pygame.K_MENU: "app",
    pygame.K_CAPSLOCK: "caps_lock", pygame.K_NUMLOCK: "num_lock",
    pygame.K_SCROLLLOCK: "scroll_lock", pygame.K_PAUSE: "pause", pygame.K_PRINTSCREEN: "print",
    **{getattr(pygame, f"K_F{n}"): f"f{n}" for n in range(1, 16)},
}
# The number pad types characters with Num Lock on, and does these with it off.
KEYPAD = {
    pygame.K_KP0: ("0", "insert"), pygame.K_KP1: ("1", "end"), pygame.K_KP2: ("2", "down"),
    pygame.K_KP3: ("3", "next"), pygame.K_KP4: ("4", "left"), pygame.K_KP5: ("5", "clear"),
    pygame.K_KP6: ("6", "right"), pygame.K_KP7: ("7", "home"), pygame.K_KP8: ("8", "up"),
    pygame.K_KP9: ("9", "prior"), pygame.K_KP_PERIOD: ("period", "delete"),
    pygame.K_KP_PLUS: ("plus", "plus"), pygame.K_KP_MINUS: ("minus", "minus"),
    pygame.K_KP_MULTIPLY: ("asterisk", "asterisk"), pygame.K_KP_DIVIDE: ("slash", "slash"),
}
CHARACTER_NAMES = dict(zip(
    "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~",
    "exclam quotedbl numbersign dollar percent ampersand apostrophe parenleft parenright "
    "asterisk plus comma minus period slash colon semicolon less equal greater question at "
    "bracketleft backslash bracketright asciicircum underscore grave braceleft bar braceright "
    "asciitilde".split()))

MOUSE_BUTTONS = {1: "lmb", 2: "mmb", 3: "rmb"}  # pygame button -> name


def character_name(ch):
    """The key name for a typed character: a letter or digit is itself, ',' is comma."""
    if ch in CHARACTER_NAMES:
        return CHARACTER_NAMES[ch]
    if ch.isascii():
        return ch.lower() if ch.isalnum() else None
    name = html.entities.codepoint2name.get(ord(ch.lower()[0]))  # like eacute or ntilde
    return name.lower().replace("uml", "diaeresis").replace("szlig", "ssharp") if name else None


def key_names(key, typed="", num_lock=True):
    """Every name a key goes by. Shift+1 is both 1 and exclam."""
    if key in KEYPAD:
        return {KEYPAD[key][0 if num_lock else 1]}
    if key in KEY_NAMES:
        return {KEY_NAMES[key]}
    characters = [typed] if len(typed) == 1 else []
    if 32 < key < 0x110000:
        characters.append(chr(key))
    return {name for name in map(character_name, characters) if name}


# ---- Shapes ----

def row_runs(xs):
    """Group the x positions in one row into a set of (left, right) runs; right is exclusive."""
    runs = []
    for x in sorted(xs):
        if runs and runs[-1][1] == x:
            runs[-1][1] = x + 1
        else:
            runs.append([x, x + 1])
    return {tuple(run) for run in runs}


def blocks(shape):
    """Group a set of cells into rectangles: (left, right, top, bottom), right and bottom
    exclusive. Filling cells one at a time is very slow."""
    rows = {}
    for x, y in shape:
        rows.setdefault(y, []).append(x)
    open_blocks = {}  # (left, right) -> top row, for blocks that reach the previous row
    bottom = None  # the row just below the previous one, where open blocks end
    for y in sorted(rows):
        runs = row_runs(rows[y])
        for (left, right), top in list(open_blocks.items()):
            if (left, right) not in runs or y != bottom:
                yield left, right, top, bottom
                del open_blocks[left, right]
        for run in runs:
            open_blocks.setdefault(run, y)
        bottom = y + 1
    for (left, right), top in open_blocks.items():
        yield left, right, top, bottom


def make_mask(shape, x0, y0, width, height):
    """One byte per pixel, 255 where the shape is. (x0, y0) is its top-left cell."""
    mask = bytearray(width * height)
    for left, right, top, bottom in blocks(shape):
        row = b"\xff" * (right - left)
        for y in range(top - y0, bottom - y0):
            start = y * width + left - x0
            mask[start:start + len(row)] = row
    return bytes(mask)


# ---- Text ----

class TextMaker:
    """Turns text into masks, switching fonts for characters Segoe UI doesn't have."""

    def __init__(self):
        pygame.font.init()
        paths = [os.path.join(FONT_FOLDER, name) for name in FONT_FILES]
        self.fonts = [pygame.font.Font(path, FONT_SIZE) for path in paths if os.path.exists(path)]
        if not self.fonts:  # not on Windows
            self.fonts = [pygame.font.SysFont("dejavusans,arial,helvetica", FONT_SIZE)]
        self.font_for = functools.lru_cache(maxsize=None)(self.find_font)

    @staticmethod
    def picture(font, ch):
        return pygame.image.tobytes(font.render(ch, True, "white"), "RGBA")

    def find_font(self, ch):
        """The first font that has a character, or the main one if none do."""
        for font in self.fonts:
            # Fonts draw what they don't have as a box, the same as this never-used character.
            if self.picture(font, ch) != self.picture(font, "\uffff"):
                return font
        return self.fonts[0]

    def split(self, text):
        """Split into stretches that share a font and a direction: (font, right to left?, text)."""
        runs = []
        for ch in text:
            kind = unicodedata.bidirectional(ch)
            if runs and kind in ("WS", "NSM"):  # spaces and accents go with what's before them
                style = runs[-1][:2]
            else:
                style = [self.font_for(ch), kind in ("R", "AL")]
            if runs and runs[-1][:2] == style:
                runs[-1][2] += ch
            else:
                runs.append([*style, ch])
        return runs

    def make(self, text):
        """Return (width, height, mask)."""
        parts = []  # (font, image) from left to right
        for right_to_left, runs in itertools.groupby(self.split(text), key=lambda run: run[1]):
            images = []
            for font, _, run in runs:
                font.set_direction(pygame.DIRECTION_RTL if right_to_left else pygame.DIRECTION_LTR)
                images.append((font, font.render(run, True, "white")))
                font.set_direction(pygame.DIRECTION_LTR)
            parts += reversed(images) if right_to_left else images
        main = self.fonts[0]
        width = sum(image.get_width() for _, image in parts)
        height = main.get_linesize()
        if not width:
            return 0, height, b""
        whole = pygame.Surface((width, height), pygame.SRCALPHA)
        x = 0
        for font, image in parts:
            whole.blit(image, (x, main.get_ascent() - font.get_ascent()))  # line up the baselines
            x += image.get_width()
        return width, height, pygame.image.tobytes(whole, "RGBA")[3::4]


# ---- Drawing ----

SPRITE_VERTEX = """#version 330
uniform float size;
in vec4 rect;   // left, top, width, height in pixels
in vec4 area;   // the same, for the part of the texture to use (0 to 1)
in vec4 color;
out vec2 spot;
out vec4 tint;
void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec2 pixel = rect.xy + corner * rect.zw;
    spot = area.xy + corner * area.zw;
    tint = color;
    gl_Position = vec4(pixel.x / size * 2.0 - 1.0, 1.0 - pixel.y / size * 2.0, 0.0, 1.0);
}"""
SPRITE_FRAGMENT = """#version 330
uniform sampler2D masks;
in vec2 spot;
in vec4 tint;
out vec4 result;
void main() { result = vec4(tint.rgb, texture(masks, spot).r); }"""

BACKGROUND_VERTEX = """#version 330
out vec2 spot;
void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    spot = vec2(corner.x, 1.0 - corner.y);
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}"""
BACKGROUND_FRAGMENT = """#version 330
uniform sampler2D image;
in vec2 spot;
out vec4 result;
void main() { result = vec4(texture(image, spot).rgb, 1.0); }"""

PACK = struct.Struct("8f4B").pack  # one sprite: rect, area, color


class Sprite:
    """A mask at a position with a color. It's invisible while color is None."""

    def __init__(self, x, y, width, height, texture, area, color=None):
        self.x, self.y = x, y
        self.width, self.height = width, height
        self.texture, self.area = texture, area
        self.color = color
        self.packed = None  # what the GPU gets, kept until something changes

    def move(self, x, y):
        self.x, self.y = x, y
        self.packed = None

    def set_color(self, color):
        self.color = color
        self.packed = None

    def pack(self, size):
        """The bytes to send to the GPU; empty if there's nothing to see."""
        if (self.color is None or self.x >= size or self.y >= size
                or self.x + self.width <= 0 or self.y + self.height <= 0):
            self.packed = b""
        else:
            self.packed = PACK(self.x, self.y, self.width, self.height, *self.area,
                               *self.color, 255)
        return self.packed


def window_position(size, screen):
    """Center the window, but never put its top off the screen, even if the bottom won't fit."""
    return max(0, (screen[0] - size) // 2), max(TITLE_BAR, (screen[1] - size) // 2)


class Renderer:
    """The window, and everything drawn in it."""

    def __init__(self, size, title, background, visible=True):
        self.size = size
        self.gl = self.open_window(size, title, visible)
        self.gl.enable(moderngl.BLEND)
        self.gl.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA

        self.sprite_program = self.gl.program(SPRITE_VERTEX, SPRITE_FRAGMENT)
        self.sprite_program["size"] = size
        self.buffer = self.gl.buffer(reserve=36 * 1024, dynamic=True)
        self.connect_buffer()
        program = self.gl.program(BACKGROUND_VERTEX, BACKGROUND_FRAGMENT)
        self.background_quad = self.gl.vertex_array(program, [])

        self.background = pygame.Surface((size, size), 0, 24)  # what paint statements draw on
        self.background.fill(parse_color(background))
        self.background_texture = self.gl.texture((size, size), 3, alignment=1)
        self.background_changed = True

        self.atlas = self.new_texture(ATLAS_SIZE, ATLAS_SIZE)
        self.atlas.write(b"\xff", viewport=(0, 0, 1, 1))  # one filled pixel, for solid rectangles
        self.solid = (0.5 / ATLAS_SIZE, 0.5 / ATLAS_SIZE, 0.0, 0.0)
        self.shelf_x, self.shelf_y, self.shelf_height = 2, 0, 1  # where the next mask goes
        self.areas = {}  # (width, height, mask) -> area, so equal masks are stored once

        self.text_maker = TextMaker()
        self.painted_text, self.shapes, self.texts = [], [], []  # each is drawn in order
        self.held = {}  # key or ("mouse", button) -> the names it was pressed as

    @staticmethod
    def open_window(size, title, visible):
        pygame.display.init()
        for name, value in (("CONTEXT_MAJOR_VERSION", 3), ("CONTEXT_MINOR_VERSION", 3),
                            ("CONTEXT_PROFILE_MASK", pygame.GL_CONTEXT_PROFILE_CORE)):
            pygame.display.gl_set_attribute(getattr(pygame, "GL_" + name), value)
        flags = pygame.OPENGL | pygame.DOUBLEBUF | (0 if visible else pygame.HIDDEN)
        try:
            pygame.display.set_mode((size, size), flags, vsync=0)
            gl = moderngl.create_context(require=330)
        except Exception as e:  # each library has its own error types for this
            sys.exit(f"SGE needs a graphics card and driver with OpenGL 3.3: {e}")
        pygame.display.set_caption(title)
        left, top = window_position(size, pygame.display.get_desktop_sizes()[0])
        pygame.display.set_window_position((left, top))
        return gl

    def connect_buffer(self):
        self.sprites = self.gl.vertex_array(
            self.sprite_program, [(self.buffer, "4f 4f 4f1/i", "rect", "area", "color")])

    def new_texture(self, width, height, mask=None):
        texture = self.gl.texture((width, height), 1, mask, alignment=1)
        texture.filter = moderngl.NEAREST, moderngl.NEAREST
        return texture

    # -- Adding and changing things --

    def paint(self, color, shape):
        """Color cells on the background."""
        rgb = parse_color(color)
        for left, right, top, bottom in blocks(shape):
            self.background.fill(rgb, (left, top, right - left, bottom - top))
        self.background_changed = True

    def add_shape(self, shape, x, y, width, height):
        """Add a set of cells whose top-left one is (x, y). Invisible until it gets a color."""
        if len(shape) == width * height:
            texture, area = self.atlas, self.solid
        else:
            texture, area = self.store_mask(width, height, make_mask(shape, x, y, width, height))
        sprite = Sprite(x, y, width, height, texture, area)
        self.shapes.append(sprite)
        return sprite

    def add_text(self, text, x, y, color, painted=False):
        """Add text with its top-left corner at (x, y). Painted text goes behind every shape."""
        sprite = Sprite(x, y, 0, 0, None, (0.0, 0.0, 1.0, 1.0), parse_color(color))
        self.set_text(sprite, text)
        if painted:
            self.painted_text.insert(0, sprite)
        else:
            self.texts.append(sprite)
        return sprite

    def set_text(self, sprite, text):
        width, height, mask = self.text_maker.make(text)
        if width > self.gl.info["GL_MAX_TEXTURE_SIZE"]:
            raise ValueError("the text is too long to draw")
        if sprite.texture:
            sprite.texture.release()
        sprite.texture = self.new_texture(width, height, mask) if width else None
        sprite.width, sprite.height = width, height
        sprite.packed = None

    def remove(self, sprite):
        layer = self.shapes if sprite in self.shapes else self.texts
        layer.remove(sprite)
        if sprite.texture and sprite.texture is not self.atlas:
            sprite.texture.release()
            sprite.texture = None

    def store_mask(self, width, height, mask):
        """Put a mask on the GPU. Returns its texture and the area it takes up there."""
        key = width, height, mask
        if key in self.areas:
            return self.atlas, self.areas[key]
        if self.shelf_x + width > ATLAS_SIZE:  # this row is full, so start one below it
            self.shelf_x, self.shelf_y = 0, self.shelf_y + self.shelf_height + 1
            self.shelf_height = 0
        if max(width, height) > ATLAS_MAX or self.shelf_y + height > ATLAS_SIZE:
            if max(width, height) > self.gl.info["GL_MAX_TEXTURE_SIZE"]:
                raise ValueError("the shape is too big to draw")
            return self.new_texture(width, height, mask), (0.0, 0.0, 1.0, 1.0)
        self.atlas.write(mask, viewport=(self.shelf_x, self.shelf_y, width, height), alignment=1)
        area = (self.shelf_x / ATLAS_SIZE, self.shelf_y / ATLAS_SIZE,
                width / ATLAS_SIZE, height / ATLAS_SIZE)
        self.areas[key] = area
        self.shelf_x += width + 1
        self.shelf_height = max(self.shelf_height, height)
        return self.atlas, area

    # -- Every frame --

    def draw(self):
        """Draw a frame. Call show() to put it on screen."""
        self.gl.screen.use()
        if self.background_changed:
            self.background_texture.write(pygame.image.tobytes(self.background, "RGB"))
            self.background_changed = False
        self.background_texture.use()
        self.background_quad.render(moderngl.TRIANGLE_STRIP, 4)
        for layer in (self.painted_text, self.shapes, self.texts):
            self.draw_layer(layer)

    def draw_layer(self, layer):
        """Draw sprites in order, sending neighbors that share a texture together."""
        batch, texture = [], None
        for sprite in layer:
            packed = sprite.packed
            if packed is None:
                packed = sprite.pack(self.size)
            if packed:
                if sprite.texture is not texture:
                    self.draw_batch(batch, texture)
                    batch, texture = [], sprite.texture
                batch.append(packed)
        self.draw_batch(batch, texture)

    def draw_batch(self, batch, texture):
        if not batch:
            return
        data = b"".join(batch)
        if len(data) > self.buffer.size:
            self.sprites.release()
            self.buffer.release()
            self.buffer = self.gl.buffer(reserve=len(data) * 2, dynamic=True)
            self.connect_buffer()
        self.buffer.orphan()  # don't wait for the GPU to finish with the last batch
        self.buffer.write(data)
        texture.use()
        self.sprites.render(moderngl.TRIANGLE_STRIP, 4, instances=len(batch))

    def show(self):
        pygame.display.flip()

    def finish(self):
        """Wait until the GPU is done, so drawing can be timed."""
        self.gl.finish()

    def read_events(self, pressed):
        """Update the set of pressed key and mouse button names. Returns False once the window is closed."""
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN:
                num_lock = bool(event.mod & pygame.KMOD_NUM)
                self.held[event.key] = key_names(event.key, event.unicode, num_lock)
            elif event.type == pygame.KEYUP:
                self.held.pop(event.key, None)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button in MOUSE_BUTTONS:
                self.held["mouse", event.button] = {MOUSE_BUTTONS[event.button]}
            elif event.type == pygame.MOUSEBUTTONUP:
                self.held.pop(("mouse", event.button), None)
            elif event.type == pygame.WINDOWFOCUSLOST:
                self.held.clear()  # don't leave keys stuck down
            else:
                continue
            pressed.clear()
            pressed.update(*self.held.values())
        return True

    def pixels(self):
        """The drawn frame as rows of red, green, blue bytes from the top; used by the tests."""
        data = self.gl.screen.read(viewport=(0, 0, self.size, self.size), components=3, alignment=1)
        row = self.size * 3
        return b"".join(data[i:i + row] for i in range(len(data) - row, -1, -row))

    def close(self):
        pygame.quit()
