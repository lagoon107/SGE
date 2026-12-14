"""Checks for the engine. Run them from the project folder with: python -m unittest discover tests

Each test writes its own scripts to a temporary folder and runs them in a hidden window.
"""
import contextlib
import io
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import engine
import renderer as drawing

W = engine.SIZE
PLAYER = 'obj "Player" = middle:radius(5):red\n'
TEXT = 'obj t = (5,6):text("a: (b), c"):red\n'


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.renderer = None

    def tearDown(self):
        if self.renderer:
            self.renderer.close()

    def load(self, scripts):
        """Run some scripts: {file name: text}, or just the text of one. Returns the errors."""
        self.tearDown()
        engine.OBJECTS.clear()
        engine.PRESSED.clear()
        engine.GRID.clear()
        engine.NO_OBJECT_COMMANDS.__init__()
        engine.CONSTANTS["DELTA"] = 0.0
        engine.STATS["fps"] = 0
        if isinstance(scripts, (str, bytes)):
            scripts = {"a": scripts}
        self.renderer = engine.Renderer(engine.SIZE, "SGE", engine.BACKGROUND, visible=False)
        self.out, errors = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            for name, text in scripts.items():
                data = text if isinstance(text, bytes) else text.encode("utf-8")
                (Path(folder) / f"{name}.gs").write_bytes(data)
            real, engine.SCRIPTS = engine.SCRIPTS, Path(folder)
            try:
                with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(self.out):
                    engine.ScriptRunner(self.renderer).run_all()
            finally:
                engine.SCRIPTS = real
        return errors.getvalue().strip()

    def frames(self, count=1, dt=0.0):
        """Update every object. Returns the errors; what was printed is added to self.out."""
        errors = io.StringIO()
        engine.CONSTANTS["DELTA"] = dt
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(self.out):
            for _ in range(count):
                engine.update_objects(dt)
        return errors.getvalue().strip()

    def obj(self, name):
        return engine.OBJECTS[name]

    def pixel(self, x, y):
        self.renderer.draw()
        data, start = self.renderer.pixels(), (y * W + x) * 3
        return tuple(data[start:start + 3])

    def assertLoadError(self, text, expected):
        self.assertEqual(self.load(text), expected)


class Commands(EngineTest):
    def play(self, script, keys):
        """How far the player moved in 0.1 seconds with some keys held, and its color."""
        self.assertEqual(self.load(PLAYER + script), "")
        player = self.obj("player")
        x, y = player.x, player.y
        engine.PRESSED.update(keys)
        self.frames(dt=0.1)
        return round(player.x - x), round(player.y - y), player.color

    def test_branches(self):
        both_up = ('"player":[[is_pressed(W)]move(-150, y, DELTA) '
                   '[is_pressed(D)]move(-150, y, DELTA)]')
        self.assertEqual(self.play(both_up, []), (0, 0, "red"))
        self.assertEqual(self.play(both_up, ["w"]), (0, -15, "red"))
        self.assertEqual(self.play(both_up, ["w", "d"]), (0, -30, "red"))
        up_right = ('"player":[[is_pressed(W)]move(-150, y, DELTA) '
                    '[is_pressed(D)]move(150, x, DELTA)] // c')
        self.assertEqual(self.play(up_right, ["w", "d"]), (15, -15, "red"))
        self.assertEqual(self.play(up_right, ["d"]), (15, 0, "red"))
        mixed = "player:[ [is_pressed(W)]blue [is_pressed(D)]move(150, x, DELTA) ]"
        self.assertEqual(self.play(mixed, ["w", "d"]), (15, 0, "blue"))

    def test_single_commands(self):
        self.assertEqual(self.play("player:[is_pressed(W)]move(-150, y, DELTA)", ["w"]),
                         (0, -15, "red"))
        self.assertEqual(self.play("player:blue", []), (0, 0, "blue"))

    def test_blocks_over_several_lines(self):
        block = ('"player":[ // c\n    [is_pressed(W)]move(-150, y, DELTA) // up\n\n    // note\n'
                 "    [is_pressed(D)]move(150, x, DELTA)\n]\n")
        self.assertEqual(self.play(block, ["w", "d"]), (15, -15, "red"))
        self.assertEqual(self.play(block + "player:blue", ["w"]), (0, -15, "blue"))
        self.assertEqual(self.play("player:[[is_pressed(W)]move(-150, y, DELTA)\n"
                                   "[is_pressed(D)]blue]", ["w", "d"]), (0, -15, "blue"))

    def test_unfinished_block_is_one_error(self):
        self.assertLoadError(PLAYER + "player:[\n[is_pressed(W)]red\nplayer:blue",
                             "a.gs:2: missing ']' at the end of the branch block")
        self.assertEqual(self.obj("player").color, "blue")

    def test_bad_commands(self):
        for command, message in {
            "player:[[is_pressed(W)]move(1,y,DELTA)": "missing ']' at the end of the branch block",
            "player:[[is_pressed(W)] [is_pressed(D)]red]": "branch [is_pressed(W)] has no command",
            "player:[[nope(W)]red]": "unknown function: nope",
            "player:create_collider(BOX, 1)": "create_collider needs (CIRCLE|BOX, width, height)",
            "player:create_collider(TRI,1,1)":
                "unknown collider type: 'TRI' (use CIRCLE or BOX)",
            "player:create_collider(BOX,0,1)":
                "a collider's width and height must be more than 0",
            "player:print(a, b)": "print needs one message; put quotes around it if it has commas",
            "player:[is_collided_with(a,b)]red": "is_collided_with needs () or (object name)",
            "player:[is_collided_with()]red": "is_collided_with needs a collider on this object; "
                                              "add one with create_collider",
            "player:blu": 'unknown color name "blu"',
            "player:nope(1)": "unknown function: nope",
            "middle:rect(5):red": "rect needs (width, height)",
            "middle:rect(0, 5):red": "a rect's width and height must be more than 0",
        }.items():
            with self.subTest(command):
                self.assertLoadError(PLAYER + command, "a.gs:2: " + message)

    def test_fixed_time_runs_out(self):
        self.assertEqual(self.load(PLAYER + "player:move(100, x, 0.25)"), "")
        x = self.obj("player").x
        self.frames(10, dt=0.1)
        self.assertAlmostEqual(self.obj("player").x - x, 25)


class Expressions(EngineTest):
    def test_values(self):
        engine.STATS["fps"] = 61
        for text, value in {
            "1 + 2 * 3": 7, "(1 + 2) * 3": 9, "10 - 4 - 3": 3, "12 / 3 / 2": 2, "-(2 + 3)": -5,
            "--2": 2, "THICK * 2": 40, "get_fps() + 1": 62, '"a" + 1 + 2': "a12",
            '1 + 2 + "a"': "3a", '"x" + 5 / 2': "x2.5", '"x" + (1 + 2) + -4': "x3-4",
        }.items():
            with self.subTest(text):
                self.assertEqual(engine.compute(text), value)

    def test_errors(self):
        for text, message in {
            "1 +": "incomplete expression: '1 +'", "(1": "missing ')' in '(1'",
            "1 2": "unexpected '2' in '1 2'", "NOPE": "unknown constant: NOPE",
            "get_fsp()": "unknown function: get_fsp",
            "get_fps(1)": "get_fps doesn't take any arguments",
            "1 / 0": "division by zero in '1 / 0'",
            '"a" * 2': "expected a number, not text, in '\"a\" * 2'",
            '"a" - 1': "expected a number, not text, in '\"a\" - 1'",
        }.items():
            with self.subTest(text), self.assertRaises(ValueError) as caught:
                engine.compute(text)
            self.assertEqual(str(caught.exception), message)

    def test_constants_stay_current(self):
        engine.CONSTANTS["DELTA"] = 0.5
        self.assertEqual(engine.compute("DELTA * 2"), 1)
        engine.CONSTANTS["DELTA"] = 2
        self.assertEqual(engine.compute("DELTA * 2"), 4)


class Conditions(EngineTest):
    def printed(self, script, frames=2):
        self.assertEqual(self.load(script), "")
        self.assertEqual(self.frames(frames), "")
        return self.out.getvalue()

    def test_comparisons(self):
        for condition, true in {
            "2 == 2": True, "2 == 3": False, "2 != 3": True, "2 != 2": False, "1 < 2": True,
            "2 < 2": False, "3 > 2": True, "2 > 2": False, "2 <= 2": True, "3 <= 2": False,
            "2 >= 2": True, "1 >= 2": False, "2==2": True, "1 + 1 == 4 / 2": True,
            "-1 < (2 - 1) * 3": True, "THICK > SMALL": True, '"a" == "a"': True,
            '"a" != "b"': True, '"2" == 2': False, '"a" + 1 == "a1"': True,
            '"<]:=" == "<]:="': True,
        }.items():
            with self.subTest(condition):
                self.assertEqual(self.printed(f'[{condition}]print("Hey!")'),
                                 "Hey!\n" if true else "")

    def test_changes_while_running(self):
        self.assertEqual(self.load('[get_fps() >= 30]print("fast")\n'
                                   "obj p = (0,0):red\np:[get_fps() >= 30]blue\n"
                                   "p:[get_fps() >= 30]move(10, x, DELTA)"), "")
        for fps in (0, 30, 60, 10, 30):
            engine.STATS["fps"] = fps
            self.frames(dt=0.1)
        self.assertEqual(self.out.getvalue(), "fast\nfast\n")
        self.assertEqual((self.obj("p").color, round(self.obj("p").x)), ("blue", 3))

    def test_without_an_object(self):
        self.assertEqual(self.printed('print("a: (b), c")'), "a: (b), c\n")
        self.assertEqual(self.printed('[[1 == 1]print("a") [1 == 2]print("b")]'), "a\n")
        self.assertEqual(self.printed('[ // c\n  [1 == 1]print("a")\n\n  [2 > 1]print("b")\n]\n'
                                      'print("c")'), "c\na\nb\n")
        self.assertEqual(self.load("[is_pressed(W)]print(up: now)"), "")
        engine.PRESSED.add("w")
        self.frames()
        self.assertEqual(self.out.getvalue(), "up: now\n")

    def test_not_imported(self):
        self.assertEqual(self.load({"lib": 'obj a = (0,0):red\nprint("lib")\n[1 == 1]print("lib")',
                                    "main": "import a from lib"}), "")
        self.frames()
        self.assertEqual(self.out.getvalue(), "")

    def test_errors(self):
        for line, message in {
            "[2 = 2]print(a)": "use == to compare, not =, in '2 = 2'",
            "[1 < 2 < 3]print(a)": "only one comparison at a time in '1 < 2 < 3'",
            '["a" < 2]print(a)': "expected a number, not text, in '\"a\" < 2'",
            "[1 == ]print(a)": "incomplete expression: '1 == '",
            "[1 / 0 == 1]print(a)": "division by zero in '1 / 0 == 1'",
            "[2 == 2]": "there's no command to run",
            "[5]print(a)": "a condition has to be true or false, like 1 < 2, not '5'",
            "[is_pressed(W) < 2]print(a)":
                "expected a number, not true or false, in 'is_pressed(W) < 2'",
            "[move(1, x, 1)]print(a)":
                "move doesn't give a value, so it can't be used in 'move(1, x, 1)'",
            "[is_pressed(W]print(a)": "missing ')' in 'is_pressed(W'",
            "print(1 + is_collided_with())":
                "is_collided_with() needs an object, like name:is_collided_with()",
            "[2 == 2 print(a)": "missing ']' at the end of the condition",
            "[2 == 2]red": "red needs an object, like name:red",
            "[2 == 2]move(1, x, 1)": "move() needs an object, like name:move()",
            "move(1, x, 1)": "move() needs an object, like name:move()",
            "[is_collided_with()]print(a)":
                "is_collided_with() needs an object, like name:is_collided_with()",
        }.items():
            with self.subTest(line):
                self.assertLoadError(line, "a.gs:1: " + message)

    def test_error_during_a_frame(self):
        for command in ("print(a)", "p:red", "p:move(1, x, 1)", "p:create_collider(BOX, 1, 1)"):
            with self.subTest(command):
                name, _, action = command.rpartition(":")
                line = (name + ":" if name else "") + "[1 / (get_fps() - 4) > 0]" + action
                self.assertEqual(self.load("obj p = (0,0):blue\n" + line), "")
                engine.STATS["fps"] = 4
                self.assertEqual(self.frames(3), "a.gs:2: division by zero in '1 / (get_fps() - 4) > 0'")

    def test_functions_work_anywhere_their_value_does(self):
        self.assertEqual(self.printed("print(is_pressed(W))"), "false\n")
        self.assertEqual(self.printed('print("W: " + is_pressed("W"))'), "W: false\n")
        self.assertEqual(self.printed("print(2 == 2)\nprint((1 < 2) == (2 < 1))\n"
                                      "print(is_pressed(W) == 0)"), "true\nfalse\nfalse\n")
        self.assertEqual(self.printed("is_pressed(W)\nget_fps()"), "")  # allowed, but does nothing
        self.assertEqual(self.load("[is_pressed(A) != is_pressed(D)]print(one)"), "")
        for keys in ({"a", "d"}, {"a"}, {"a", "d"}, {"d"}, set()):
            engine.PRESSED.clear()
            engine.PRESSED.update(keys)
            self.frames()
        self.assertEqual(self.out.getvalue(), "one\none\n")

    def test_collisions_as_a_value(self):
        scene = ("obj a = (0,0)::\na:create_collider(BOX, 9, 9)\nobj b = (0,0)::\n"
                 "b:create_collider(BOX, 9, 9)\nobj t = (0,-16):text(\"\"):\n")
        self.assertEqual(self.load(scene + "t:create_collider(BOX, 9, 9)\n"
                                           't:set_text("hit: " + is_collided_with(a))\n'
                                           "a:[is_collided_with(b) == is_collided_with()]print(same)"),
                         "")
        self.frames()
        self.assertEqual((self.obj("t").text, self.out.getvalue()), ("hit: true", "same\n"))
        self.assertIn('no object named "ghost"', self.load(
            scene + "a:[is_pressed(W)]print(is_collided_with(ghost))"))


class Definitions(EngineTest):
    ADD = "func add(a, b)\n    ret a + b\nendfunc\n"

    def printed(self, script, frames=0):
        self.assertEqual(self.load(script), "")
        self.assertEqual(self.frames(frames), "")
        return self.out.getvalue()

    def test_the_example(self):
        self.assertEqual(self.load("var pressed:is_pressed(A)\n\n" + self.ADD
                                   + '[pressed]print("A: " + add(1, 2))\nprint(add("a", 1))'), "")
        self.frames()
        self.assertEqual(self.out.getvalue(), "a1\n")
        engine.PRESSED.add("a")
        self.frames(2)
        self.assertEqual(self.out.getvalue(), "a1\nA: 3\n")

    def test_variables(self):
        for script, text in {
            "var speed:100 + 50\nprint(speed * 2)": "300",
            'var name:"Bob: [1]"\nprint("Hi " + name)': "Hi Bob: [1]",
            "print(later)\nvar later:other + 1\nvar other:1": "2",  # order doesn't matter
            "var SPEED:5\nprint(SPEED)": "5",
            "var on:1 < 2\n[on]print(yes)": "yes",
            'var key:"W"\nprint(is_pressed(key) == is_pressed(W))': "true",
        }.items():
            with self.subTest(script):
                self.assertEqual(self.printed(script, frames=1), text + "\n")

    def test_variables_in_objects(self):
        self.assertEqual(self.load(
            'var size:4\nvar left:100\nvar shade:"blue"\nvar go:DELTA\nvar dir:"x"\n' + self.ADD
            + "obj p = (left, add(left, 10)):rect(size, size * 2):red\np:shade\n"
            "p:create_collider(BOX, size, size)\np:move(left, dir, go)\n"
            "(add(1, 2), 5):rect(size, size):green"), "")
        p = self.obj("p")
        self.assertEqual((p.x, p.y, p.size, p.color), (98, 106, (3, 7), "blue"))
        self.assertEqual(self.pixel(3, 5), (0, 128, 0))
        self.frames(20, dt=0.1)  # DELTA is found through the variable, so it never runs out
        self.assertAlmostEqual(p.x, 298)

    def test_functions_that_give_a_value(self):
        for script, text in {
            "func five()\nret 5\nendfunc\nprint(five() + 1)": "6",
            "func big(n)\n[n > 10]ret \"big\"\nret \"small\"\nendfunc\n"
            "print(big(11) + big(1))": "bigsmall",
            "func sign(n)\n[\n[n < 0]ret -1 // c\n[n > 0]ret 1\n]\nret 0\nendfunc\n"
            "print(sign(-4) + sign(0))": "-1",
            "func f(x, y)\nvar sq:x * x\nret sq + y\nendfunc\nprint(f(3, f(1, 1)))": "11",
            "func fact(n)\n[n < 2]ret 1\nret n * fact(n - 1)\nendfunc\nprint(fact(10))": "3628800",
            "func sum(n, so_far)\n[n == 0]ret so_far\nret sum(n - 1, so_far + n)\nendfunc\n"
            "print(sum(40, 0))": "820",
            "func held(key)\nret is_pressed(key)\nendfunc\nprint(held(W))": "false",
            "var a:1\nfunc f(a)\nret a\nendfunc\nprint(f(2) + a)": "3",  # the parameter wins
            "func loud(word)\nret word + \"!\"\nendfunc\nprint(loud(\"a, (b)\"))": "a, (b)!",
        }.items():
            with self.subTest(script):
                self.assertEqual(self.printed(script), text + "\n")

    def test_key_names_as_arguments(self):
        self.assertEqual(self.load("func held(key)\nret is_pressed(key)\nendfunc\n"
                                   "[held(W)]print(w)\n[held(\"space\")]print(space)"), "")
        engine.PRESSED.add("w")
        self.frames()
        self.assertEqual(self.out.getvalue(), "w\n")

    FIRE = ('obj "player" = (100,100):radius(20):red\nfunc fire(speed)\n'
            '    obj "shot" = (x("player"), y("player")):radius(5):\n    "shot":red\n'
            '    "shot":create_collider(CIRCLE, 10, 10)\n    "shot":move(speed, x, FOREVER)\n'
            'endfunc\n"player":move(50, y, DELTA)\n')

    def test_functions_that_make_objects(self):
        self.assertEqual(self.load(
            self.FIRE + '"player":[is_mb_pressed(LMB)]fire(400)\nobj wall = (300,100)::\n'
            "wall:create_collider(BOX, 20, 2000)\nvar hits:0\n"
            "wall:[is_collided_with(shot)]hits:hits + 1"), "")
        self.assertEqual(engine.SPAWNED, {})
        for _ in range(2):
            engine.PRESSED.add("lmb")
            self.assertEqual(self.frames(5, dt=0.1), "")  # only one per click
            engine.PRESSED.clear()
            self.frames(1, dt=0.1)
        shots = engine.SPAWNED["shot"]
        self.assertEqual([s.color for s in shots], ["red", "red"])
        self.assertEqual(round(engine.position("x", None, [engine.Code("shot")])), 300)
        self.assertEqual([round(s.y) for s in shots], [95, 125])  # each starts at the player
        self.frames(30, dt=0.1)
        self.assertEqual((shots, len(self.renderer.shapes), engine.VARIABLES["hits"].code.value()),
                         ([], 1, 2))
        self.assertEqual(list(engine.GRID.places), [self.obj("wall")])

    def test_function_bodies_can_do_anything(self):
        self.assertEqual(self.load({
            "a": "var n:0\nobj p = (0,0):radius(3):\nfunc scene(left, shade, who)\n"
                 "var gap:10\n(left, 5):rect(4, 4):shade\n"
                 "obj w = (left + gap, 50):rect(4, 4):shade\n"
                 "w:[\n[x(w) > 60]blue\n]\nwho:green\n"
                 "obj p = (7,7):radius(3):\nimport q from b\nq:red\nn:n + 1\nendfunc\n"
                 "scene(20, red, p)\nscene(100, lime, p)\n",
            "b": "obj q = (9,9)::\nprint(no)"}),
            "a.gs:13: an empty object has nothing to color")
        self.assertEqual((self.pixel(20, 5), self.pixel(100, 5)), ((255, 0, 0), (0, 255, 0)))
        self.assertEqual(self.frames(), "")
        self.assertEqual([w.color for w in engine.SPAWNED["w"]], ["red", "blue"])
        self.assertEqual((self.obj("p").color, self.obj("p").x), ("green", 4))
        self.assertEqual((engine.VARIABLES["n"].code.value(), self.out.getvalue()), (2, ""))

    def test_functions_command_other_objects(self):
        self.assertEqual(self.load(
            "obj a = (0,0)::\nobj b = (0,50)::\nfunc go(who, speed)\nwho:move(speed, x, DELTA)\n"
            '"b":[x("b") > 15]print(far)\nendfunc\na:[is_pressed(W)]go(b, 100)'), "")
        self.frames(2, dt=0.1)
        self.assertEqual(self.obj("b").x, 0)
        engine.PRESSED.add("w")
        self.assertEqual(self.frames(3, dt=0.1), "")
        self.assertEqual((self.obj("a").x, round(self.obj("b").x)), (0, 30))
        self.assertEqual(self.out.getvalue(), "far\n")

    def test_redefining_the_caller(self):
        self.assertEqual(self.load(
            "obj p = (0,0):radius(3):red\nfunc reset()\nobj p = (50,50):radius(3):\nendfunc\n"
            "p:create_collider(BOX, 6, 6)\np:move(100, x, FOREVER)\np:[x(p) > 100]reset()"), "")
        self.assertEqual(self.frames(30, dt=0.1), "")
        self.assertEqual((len(self.renderer.shapes), len(engine.GRID.places), engine.SPAWNED),
                         (1, 1, {}))
        self.assertTrue(50 <= engine.position("x", None, [engine.Code("p")]) <= 110)

    def test_timers(self):
        self.assertEqual(self.load(
            "var n:0\nvar held:0\nfunc tick()\nn:n + 1\nendfunc\nfunc hold()\nheld:held + 1\n"
            'endfunc\nevery(0.5, tick())\nafter(1, print("once, yes"))\n'
            "obj p = (0,0):radius(3):\np:[is_pressed(A)]every(0.2, hold())\n"
            "p:[is_pressed(B)]after(0.3, move(10, x, 1))\np:after(0.2, red)\n"),
            "a.gs:14: after needs (seconds, function())")
        self.frames(21, dt=0.1)
        self.assertEqual((engine.VARIABLES["n"].code.value(), self.out.getvalue()),
                         (4, "once, yes\n"))
        engine.PRESSED.update({"a", "b"})
        self.assertEqual(self.frames(20, dt=0.1), "")
        self.assertEqual(engine.VARIABLES["held"].code.value(), 10)
        self.assertAlmostEqual(self.obj("p").x, 7)
        self.assertEqual(len(self.obj("p").timers), 1)
        for script, message in {"every(0, print(a))": "every needs at least 0.01 seconds",
                                "after(1, nope())": "unknown function: nope",
                                "after(1, move(1, x, 1))":
                                    "move() needs an object, like name:move()"}.items():
            self.assertLoadError(script, "a.gs:1: " + message)

    def test_commands_that_start_with_a_colon(self):
        self.assertEqual(self.load(
            "var n:0\nfunc tick()\n:n:n + 1\n:print(n)\nendfunc\n:every(0.5, tick())\n"
            ":[1 == 1]print(b)\n:[\n[2 == 2]print(c)\n]\n: print(a)"), "")
        self.frames(10, dt=0.1)
        self.assertEqual(self.out.getvalue(), "a\nb\nc\n1\n2\n")
        self.assertLoadError(":move(1, x, 1)", "a.gs:1: move() needs an object, like name:move()")

    def test_timers_that_make_objects(self):
        self.assertEqual(self.load(self.FIRE + "every(0.5, fire(100))"), "")
        self.assertEqual(self.frames(21, dt=0.1), "")
        self.assertEqual(len(engine.SPAWNED["shot"]), 4)

    def test_errors_in_functions_that_make_objects(self):
        self.assertEqual(self.load(
            "func f()\nobj s = (9,9):radius(5):\ns:move(0, 3, FOREVER)\ns:red\nendfunc\n"
            "every(0.1, f())"), "")
        self.assertEqual(self.frames(3, dt=0.1), "a.gs:3: move needs (speed, x|y, time)")
        self.assertEqual([s.color for s in engine.SPAWNED["s"]], ["red"] * 3)

    def test_positions(self):
        self.assertEqual(self.load(
            'obj t = (0,0):text(""):\nt:set_text(x("late") + "," + y(late))\n'
            "obj late = (100, 50):radius(20), line(60, x):\nlate:move(10, x, 1)\n"
            'obj "Big Guy" = (x(late) + 5, y(late)):rect(4, 4):\nvar who:"Big Guy"\n'
            'print(x(who) + "," + y("big guy"))\nfunc right_of(x, y)\nret x(x) > x(y)\nendfunc\n'
            "[right_of(late, who)]print(passed)"), "")
        self.assertEqual(self.out.getvalue(), "105,50\n")
        self.assertEqual(self.frames(20, dt=0.1), "")
        self.assertEqual((self.obj("t").text, self.out.getvalue()), ("110,50", "105,50\npassed\n"))
        self.assertLoadError("print(x())", "a.gs:1: x needs (object name)")
        self.assertLoadError("print(y(nope))", 'a.gs:1: no object named "nope"')
        self.assertEqual(self.load("[x(nope) > 5]print(a)"), "")
        self.assertEqual(self.frames(2), 'a.gs:1: no object named "nope"')

    def test_mouse_buttons(self):
        self.assertEqual(self.load(
            'var fire:RMB\nfunc held(b)\nret is_mb_pressed(b)\nendfunc\n'
            '[is_mb_pressed(LMB)]print(1)\n[is_mb_pressed("LMB")]print(2)\n'
            "[is_mb_pressed(fire)]print(3)\n[held(LMB)]print(4)\n[is_mb_pressed(MMB)]print(5)"), "")
        engine.PRESSED.update({"lmb", "rmb"})
        self.frames()
        self.assertEqual(self.out.getvalue(), "1\n2\n3\n4\n")
        for script, message in {
            "print(is_mb_pressed(W))": "is_mb_pressed needs (LMB), (MMB) or (RMB)",
            "print(is_mb_pressed())": "is_mb_pressed needs (LMB), (MMB) or (RMB)",
            "print(is_pressed(LMB))": "LMB is a mouse button, so use is_mb_pressed(LMB)",
        }.items():
            self.assertLoadError(script, "a.gs:1: " + message)

    def test_functions_that_run_commands(self):
        self.assertEqual(self.load(
            "func walk(speed, up, down)\n    [is_pressed(up)]move(-speed, y, DELTA)\n"
            "    [is_pressed(down)]move(speed, y, DELTA)\nendfunc\n"
            "func start(shade, word)\n    shade\n    print(word)\nendfunc\n"
            "obj a = (0,100):radius(3):\nobj b = (50,100):radius(3):\n"
            "a:walk(100, W, S)\nb:walk(200, Up, Down)\na:start(red, \"a: ok\")\nb:start(blue, hi)"), "")
        self.assertEqual(self.out.getvalue(), "a: ok\nhi\n")
        engine.PRESSED.update({"w", "down"})
        self.frames(dt=0.1)
        a, b = self.obj("a"), self.obj("b")
        self.assertEqual((round(a.y), round(b.y), a.color, b.color), (87, 117, "red", "blue"))

    def test_conditions_combine(self):
        self.assertEqual(self.load("func f()\n[is_pressed(A)]print(both)\nprint(one)\nendfunc\n"
                                   "[is_pressed(B)]f()"), "")
        for keys in ({"a"}, {"b"}, {"a", "b"}):
            engine.PRESSED.clear()
            engine.PRESSED.update(keys)
            self.frames()
        self.assertEqual(self.out.getvalue(), "one\nboth\n")

    def test_arguments_stay_current(self):
        self.assertEqual(self.load("func show(n)\nvar twice:n * 2\nset_text(twice)\nendfunc\n"
                                   'obj t = (0,0):text(""):\nt:show(get_fps())'), "")
        engine.STATS["fps"] = 30
        self.frames()
        self.assertEqual(self.obj("t").text, "60")

    def test_collisions_in_definitions(self):
        scene = "var hit:is_collided_with(b)\nobj a = (0,0)::\nobj b = (0,0)::\n"
        both = "a:create_collider(BOX, 9, 9)\nb:create_collider(BOX, 9, 9)\n"
        self.assertEqual(self.load(scene + both + "a:[hit]print(hit)"), "")
        self.frames()
        self.assertEqual(self.out.getvalue(), "true\n")
        self.assertIn('"b" has no collider', self.load(scene + "a:[hit]print(hit)"))

    def test_shared_by_every_script(self):
        lib = self.ADD + "var one:1\nobj o = (0,0):red\no:print(add(one, 5))\nprint(no)"
        self.assertEqual(self.load({"a": "print(add(one, 1))", "lib": self.ADD + "var one:1"}), "")
        self.assertEqual(self.out.getvalue(), "2\n")
        self.assertEqual(self.load({"a": "import o from lib\nimport add from lib\n"
                                         "import one from lib", "lib": lib}), "")
        self.assertEqual(self.out.getvalue(), "6\n")

    def test_definitions_are_forgotten(self):
        self.load(self.ADD + "var one:1\nprint(one)")
        self.assertEqual(self.load("print(add(1, 2))"), "a.gs:1: unknown function: add")
        self.assertEqual(self.printed("print(one)"), "one\n")  # just a word again

    def test_definition_errors(self):
        func = "func f(a)\n%s\nendfunc"
        for script, message in {
            "var a = 5": "1: var needs: var name:value",
            "var a:": "1: var needs: var name:value",
            "var a:1\nvar a:2": "2: a is already defined at a.gs:1",
            "var move:1": "1: move is already a built-in function",
            "var THICK:1": "1: THICK already means something else, so it can't be a name",
            "var x:1": "1: x is an axis, so it can't be a name here",
            "var 2a:1": "1: '2a' can't be a name; use letters, digits and _, "
                        "and don't start with a digit",
            "var a:nope": "1: unknown variable: nope (text needs quotes)",
            "var a:move(1, x, 1)":
                "1: move doesn't give a value, so it can't be used in 'move(1, x, 1)'",
            "func f": "1: this func has no endfunc",
            "func f\nendfunc": "1: func needs: func name(a, b)",
            "func f(a, a)\nendfunc": "1: two parameters have the same name",
            "endfunc": "1: endfunc without a func before it",
            "ret 5": "1: ret only works inside a func",
            func % "ret": "2: ret needs a value",
            func % "ret b": "2: unknown variable: b (text needs quotes)",
            func % "p:red" + "\nf(1)": '4: no object named "p"',
            self.ADD + "print(add(1))": "4: add needs (a, b)",
            self.ADD + "print(add())": "4: add needs (a, b)",
            self.ADD + "print(add(1, ))": "4: add needs (a, b)",
            self.ADD + "print(add(true - 1, 1))": "4: unknown variable: true (text needs quotes)",
            func % "[a > 1]ret 1" + "\nprint(f(0))": "4: f ended without reaching a ret",
            func % "move(a, x, 1)" + "\nf(1)": "4: move() needs an object, like name:move()",
            func % "print(a)" + "\nprint(1 + f(1))":
                "4: f doesn't give a value, so it can't be used in '1 + f(1)'",
            func % "f(a)" + "\nf(1)": "4: f calls itself; only a func with ret can do that",
        }.items():
            with self.subTest(script):
                self.assertLoadError(script, "a.gs:" + message)

    def test_missing_endfunc_keeps_what_follows(self):
        self.assertLoadError("func f(a)\nret a\nobj p = (0,0):red\np:blue",
                             "a.gs:1: this func has no endfunc")
        self.assertEqual(self.obj("p").color, "blue")

    def test_things_that_never_end(self):
        for script in ("var a:b\nvar b:a\nprint(a)", "var a:is_pressed(a)\nprint(a)",
                       "func f(n)\nret f(n + 1)\nendfunc\nprint(f(1))",
                       "func f(n)\nret f(f(n)) + f(n)\nendfunc\nprint(f(1))",
                       "func f(n)\nret g(n)\nendfunc\nfunc g(n)\nret f(n)\nendfunc\nprint(f(1))"):
            with self.subTest(script):
                self.assertIn("uses itself and never ends", self.load(script))

    def test_changing_variables(self):
        self.assertEqual(self.load(
            "var score:0\nvar timer:0\nvar lives:3\nlives:lives - 1\n"
            "func add_points(n)\nscore:score + n\nendfunc\n"
            "[is_pressed(A)]score:score + 1\ntimer:timer + DELTA\n"
            'obj a = (0,0)::\nobj b = (0,0)::\na:create_collider(BOX, 9, 9)\n'
            "b:create_collider(BOX, 9, 9)\na:[is_collided_with(b)]score:score + 10\n"
            "a:[[is_pressed(B)]add_points(100)]\n"
            'obj t = (0,0):text(""):\nt:set_text(score + "/" + lives)'), "")
        self.frames(3, dt=0.1)
        self.assertEqual(self.obj("t").text, "10/2")  # once per touch, not every frame
        self.assertAlmostEqual(engine.VARIABLES["timer"].code.value(), 0.3)
        for keys in ({"a", "b"}, set(), {"a"}):
            engine.PRESSED.clear()
            engine.PRESSED.update(keys)
            self.frames(2)
        self.assertEqual(engine.VARIABLES["score"].code.value(), 112)

    def test_functions_that_give_a_value_and_run_commands(self):
        self.assertEqual(self.load(
            "var n:0\nfunc hit(by)\nn:n + by\n[n > 10]print(big)\nret n\nendfunc\n"
            "func slide(speed)\nmove(speed, x, DELTA)\nret 1\nendfunc\n"
            "func dash()\nmove(10, y, 1)\nred\nret 1\nendfunc\n"
            "obj p = (0,0):radius(3):\nhit(1)\np:is_pressed(A)\n"
            "p:[is_pressed(A)]hit(10)\np:slide(100)\np:[is_pressed(A)]dash()\n"
            "[is_pressed(B)]print(hit(0) + hit(1))"), "")
        p, n = self.obj("p"), engine.VARIABLES["n"].code
        start = p.x, p.y
        self.assertEqual((n.value(), p.color), (1, None))  # checking the others at load did nothing
        self.assertEqual(self.frames(2, dt=0.1), "")
        self.assertAlmostEqual(p.x - start[0], 20)
        engine.PRESSED.add("a")
        self.assertEqual(self.frames(20, dt=0.1), "")
        self.assertAlmostEqual(p.y - start[1], 10)
        self.assertEqual((n.value(), p.color, self.out.getvalue()), (11, "red", "big\n"))
        engine.PRESSED.add("b")
        self.frames(3)
        self.assertEqual((n.value(), self.out.getvalue()), (12, "big\n" * 3 + "23\n"))

    def test_change_errors(self):
        for script, message in {
            "[1 == 1]score:1": "1: no variable named score",
            "var s:1\ns:": "2: s needs a value: s:value",
            "var s:1\ns:nope": "2: unknown variable: nope (text needs quotes)",
            "func f(n)\nn:1\nendfunc\nf(2)":
                "4: n only exists inside this func, so it can't be changed",
        }.items():
            with self.subTest(script):
                self.assertLoadError(script, "a.gs:" + message)

    def test_error_during_a_frame(self):
        self.assertEqual(self.load("func f(n)\nret 1 / (n - 4)\nendfunc\n"
                                   "obj p = (0,0):red\np:move(f(get_fps()), x, 9)"), "")
        engine.STATS["fps"] = 4
        self.assertEqual(self.frames(3, dt=0.1), "a.gs:5: division by zero in '1 / (n - 4)'")


class Collisions(EngineTest):
    SCENE = ('obj "player" = (0,400):radius(20):red\nplayer:create_collider(BOX, 40, 40)\n'
             'obj "box" = MIDDLE:radius(20):\n"box":red\n\n"box":create_collider(BOX, 200, 200)\n')
    MESSAGE = "Hey, [you] (a) : // b"

    def slide(self, script, steps):
        """Move the player by each step, one per frame. Returns what was printed."""
        self.assertEqual(self.load(self.SCENE + script), "")
        self.colors = []
        for step in steps:
            self.obj("player").x += step
            self.frames()
            self.colors.append(self.obj("player").color)
        return self.out.getvalue()

    def test_print_once_per_collision(self):
        # The box starts at x=300 and the player reaches 20 to the right.
        hit = f'"player":[is_collided_with(%s)]print("{self.MESSAGE}")\n'
        line = self.MESSAGE + "\n"
        self.assertEqual(self.slide(hit % "", [279, 0, 1, 1, 0, 0]), line)
        self.assertEqual(self.slide(hit % "", [280]), "")  # only touching
        self.assertEqual(self.slide(hit % "", [281, -100, 100]), line * 2)
        self.assertEqual(self.slide(hit % '"BOX"', [300]), line)
        far = "obj far = (0,0):radius(2):red\nfar:create_collider(CIRCLE, 4, 4)\n"
        self.assertEqual(self.slide(far + hit % "far", [300]), "")

    def test_several_branches(self):
        block = 'player:[\n[is_collided_with()]blue\n[is_collided_with("box")]print("a]b")\n]'
        self.assertEqual(self.slide(block, [0, 300]), "a]b\n")
        self.assertEqual(self.colors, ["red", "blue"])

    def test_print_without_condition_runs_once(self):
        self.assertEqual(self.slide('player:print("load")', [0, 0]), "load\n")

    def test_shapes(self):
        class Thing:
            def __init__(self, collider, x, y):
                self.collider, self.center = collider, lambda: (x, y)

        def hit(a, b, x, y):
            return engine.collides(Thing(a, 0, 0), Thing(b, x, y))

        circle, box = engine.Collider("CIRCLE", 100, 100), engine.Collider("BOX", 100, 100)
        oval = engine.Collider("CIRCLE", 200, 50)
        for a, b, x, y, expected in [
            (circle, circle, 99, 0, True), (circle, circle, 100, 0, False),
            (circle, circle, 70, 70, True), (circle, circle, 71, 71, False),
            (box, circle, 85, 85, True), (box, circle, 86, 86, False),
            (box, box, 99, 99, True), (box, box, 100, 0, False),
            (oval, box, 149, 0, True), (oval, box, 0, 74, True),
            (oval, box, 0, 76, False), (oval, box, 140, 70, False),
        ]:
            with self.subTest(a=a.kind, b=b.kind, x=x, y=y):
                self.assertEqual(hit(a, b, x, y), expected)

    def test_grid_matches_checking_everything(self):
        rng = random.Random(1)
        lines = []
        for i in range(60):
            size = rng.choice([8, 30, 90, 900])
            lines += [f"obj o{i} = ({rng.randrange(-200, 1000)},{rng.randrange(-200, 1000)}):red",
                      f"o{i}:create_collider({rng.choice(['BOX', 'CIRCLE'])}, {size}, "
                      f"{rng.choice([8, 30, 90])})",
                      f"o{i}:move({rng.randrange(-900, 900)}, {rng.choice('xy')}, FOREVER)"]
        self.assertEqual(self.load("\n".join(lines)), "")
        hits = 0
        for _ in range(40):
            self.frames(dt=0.05)
            for obj in engine.OBJECTS.values():
                expected = any(engine.collides(obj, o) for o in engine.OBJECTS.values())
                self.assertEqual(engine.is_collided_with(obj, ""), expected)
                hits += expected
        self.assertGreater(hits, 100)


class Text(EngineTest):
    def final(self, script, keys=()):
        """The text object's text, color and x after one 0.1 second frame."""
        self.assertEqual(self.load(TEXT + script), "")
        engine.PRESSED.update(keys)
        self.frames(dt=0.1)
        t = self.obj("t")
        return t.text, t.color, t.x

    def test_set_text(self):
        for script, text in {
            "": "a: (b), c", 't:set_text("a" + "b")': "ab",
            't:set_text(1 + 2 * 3 + ": " + 5 / 2 + THICK)': "7: 2.520",
            't:set_text("1+1, [x] // :")': "1+1, [x] // :",
            "t:set_text(Hello there)": "Hello there",
            't:[is_pressed(W)]set_text("hi")': "a: (b), c",
        }.items():
            with self.subTest(script):
                self.assertEqual(self.final(script), (text, "red", 5))
        self.assertEqual(self.final('t:[is_pressed(W)]set_text("hi")\n'
                                    "t:[is_pressed(W)]move(100,x,1)\nt:blue", ["w"]),
                         ("hi", "blue", 15))

    def test_fps(self):
        self.assertEqual(self.load('obj f = (0,0):text("FPS: 0"):\nf:set_text("FPS: " + get_fps())'
                                   '\nobj g = (0,9):text(""):'), "")
        engine.STATS["fps"] = 58
        self.frames()
        f = self.obj("f")
        self.assertEqual((f.text, f.color), ("FPS: 58", "white"))
        self.assertTrue(f.size[0] > 40 and f.size[1] > 15)
        self.assertEqual(self.obj("g").size[0], 0)

    def test_text_is_in_front(self):
        self.assertEqual(self.load('obj t = (100,100):text("####"):\n'
                                   "obj s = (120,115):rect(80,80):red\n"
                                   '(100,200):text("####"):green\n(120,215):rect(80,80):blue\n'
                                   "obj u = (120,315):rect(80,80):red\n"
                                   '(100,300):text("####"):green'), "")
        self.renderer.draw()
        data = self.renderer.pixels()

        def colors(top):  # every color in an area inside one of the squares
            return {tuple(data[(y * W + x) * 3:(y * W + x) * 3 + 3])
                    for y in range(top + 5, top + 30) for x in range(100, 140)}
        self.assertIn((255, 255, 255), colors(100))  # object text over a shape
        self.assertIn((0, 128, 0), colors(200))  # painted text over a painted shape
        self.assertEqual(colors(300), {(255, 0, 0)})  # painted text behind an object

    def test_bad_text(self):
        for line in ['t:set_text("a" - 1)', 't:set_text("a" "b")', "t:set_text(get_fsp())",
                     't:set_text("a", "b")', 't:set_text("a" +)', 't:move("a" + 1, x, 1)',
                     '(0,0):text("a"), radius(2):red', 't:set_text("abc)',
                     "player:set_text(a)"]:
            with self.subTest(line):
                self.assertTrue(self.load(TEXT + PLAYER + line).startswith("a.gs:3: "))

    def test_other_languages(self):
        self.assertEqual(self.load('\ufeffobj t = (0,0):text("h\u00e9llo \u65e5\u672c"):'), "")
        self.assertEqual(self.obj("t").text, "h\u00e9llo \u65e5\u672c")
        self.assertGreater(self.obj("t").size[0], 60)
        self.load('obj t = (0,0):text("h\u00e9"):'.encode("cp1252"))  # not UTF-8
        self.assertIn("t", engine.OBJECTS)


class Imports(EngineTest):
    LIB = ('obj a = (1,1):radius(1):\na:red\na:print("a")\n'
           'obj b = (1,1):radius(1):red\nb:print("b")\n')

    def check(self, main, names, printed, **scripts):
        self.assertEqual(self.load({"lib": self.LIB, "main": main, **scripts}), "")
        self.assertEqual((sorted(engine.OBJECTS), self.out.getvalue()), (names, printed))

    def test_imports(self):
        self.check('import "A" from Lib\na:print("main")', ["a"], "a\nmain\n")
        self.check('import a from lib // c\nimport b from "lib"\nimport a from lib',
                   ["a", "b"], "a\nb\n")
        self.check("// import a from lib", ["a", "b"], "a\nb\n")
        self.check("import a from lib", ["a", "z"], "a\n", zz="obj z = MIDDLE:red")
        self.check("import a from mid", ["a"], "a\n", mid="import a from lib")

    def test_importing_each_other(self):
        self.assertEqual(self.load({"p": "import y from q\nobj x = MIDDLE:red",
                                    "q": "import x from p\nobj y = MIDDLE:red"}), "")
        self.assertEqual(sorted(engine.OBJECTS), ["x", "y"])

    def test_error_names_the_imported_file(self):
        self.assertEqual(self.load({"lib": "obj a = (1,1):red\na:[\n[is_pressed(W)]blue\n]\n"
                                           "a:nope(1)", "main": "\nimport a from lib"}),
                         "lib.gs:5: unknown function: nope")

    def test_bad_imports(self):
        for line, message in {
            "import c from lib": 'lib.gs has no object named "c"',
            "import a from nah": 'no script named "nah"',
            "import a from lib.gs": 'no script named "lib.gs" (leave off the .gs)',
            "import a": "import needs: import name from file",
            "import a from main": "a file can't import from itself",
        }.items():
            with self.subTest(line):
                self.assertEqual(self.load({"lib": "obj a = MIDDLE:red", "main": line}),
                                 "main.gs:1: " + message)


class Objects(EngineTest):
    def test_error_during_a_frame_is_shown_once(self):
        self.assertEqual(self.load("obj p = (0,0):red\np:move(1/(get_fps()-4), x, FOREVER)\n"
                                   "obj q = (0,0):red\nq:move(100, x, DELTA)"), "")
        engine.STATS["fps"] = 4
        self.assertEqual(self.frames(5, dt=0.1), "a.gs:2: division by zero in '1/(get_fps()-4)'")
        self.assertAlmostEqual(self.obj("q").x, 50)

    def test_numbers_too_big(self):
        big = "9" * 200
        self.assertIn("too big", self.load(f"obj p = (0,0):red\np:move({big}*{big}, x, 1)"))
        self.assertEqual(self.load(f"obj p = (0,0):red\np:move({big}, x, 9)"), "")
        self.frames(3, dt=1)
        self.renderer.draw()

    def test_redefining_keeps_commands(self):
        self.assertEqual(self.load(
            "obj b = (0,0):rect(9,9):blue\nb:create_collider(BOX,9,9)\n"
            "obj p = (300,300):radius(5):\np:red\np:create_collider(BOX,9,9)\n"
            'p:move(100,x,DELTA)\np:[is_collided_with()]print("hit")\nobj p = (0,0):radius(8):'), "")
        self.frames(2, dt=0.01)
        self.assertEqual((self.out.getvalue(), self.obj("p").color), ("hit\n", "red"))
        self.assertEqual(len(self.renderer.shapes), 2)
        self.assertEqual(len(engine.GRID.places), 2)

    def test_text_turned_into_shape(self):
        self.assertIn("removed", self.load('obj p = (0,0):text("a"):\np:set_text("b")\n'
                                           "obj p = (0,0):radius(5):red"))
        self.assertEqual((self.obj("p").color, self.renderer.texts), ("red", []))

    def test_empty_object(self):
        self.assertEqual(self.load(
            'obj "x" = (0, 0)::\nx:create_collider(BOX, 10, 10)\nx:move(100, x, DELTA)\n'
            "obj wall = (20,0):rect(10,10):red\nwall:create_collider(BOX, 10, 10)\n"
            'x:[is_collided_with("wall")]print("hit")\nobj far = MIDDLE : : // nothing'), "")
        self.assertEqual(self.obj("x").center(), (0, 0))
        self.assertEqual((self.obj("far").x, len(self.renderer.shapes)), (400, 1))
        self.assertEqual((self.pixel(0, 0), self.pixel(400, 400)), ((0, 0, 0), (0, 0, 0)))
        self.assertEqual(self.frames(3, dt=0.08), "")
        self.assertEqual((self.obj("x").x, self.out.getvalue()), (24, "hit\n"))

    def test_empty_object_errors(self):
        for line, message in {"x:red": "an empty object has nothing to color",
                              "x:[is_pressed(W)]red": "an empty object has nothing to color",
                              'x:set_text("a")': "set_text only works on objects made with text()",
                              }.items():
            self.assertLoadError("obj x = (0,0)::\n" + line, "a.gs:2: " + message)

    def test_redefining_empty_objects(self):
        self.assertEqual(self.load("obj x = (0,0)::\nx:move(10, x, DELTA)\n"
                                   "obj x = (5,5):radius(3):red"), "")
        self.assertEqual((len(self.obj("x").moves), self.pixel(5, 5)), (1, (255, 0, 0)))
        self.assertEqual(self.load("obj x = (5,5):radius(3):red\nobj x = (5,5)::"), "")
        self.assertEqual(self.pixel(5, 5), (0, 0, 0))
        self.assertIn("color commands were removed", self.load(
            "obj x = (5,5):red\nx:[is_pressed(W)]blue\nobj x = (5,5)::"))
        engine.PRESSED.add("w")
        self.assertEqual(self.frames(), "")

    def test_bad_color_creates_nothing(self):
        self.load("obj k = (0,0):red\nobj p = (0,0):blu\nobj k = (0,0):radius(9):blu")
        self.assertEqual((list(engine.OBJECTS), self.obj("k").size), (["k"], (0, 0)))


class Drawing(EngineTest):
    def test_shapes(self):
        """Every pixel of some overlapping shapes, against the engine's own list of cells."""
        shapes = [("(60,60)", "radius(20)", (255, 0, 0)), ("(70,70)", "rect(7, 12)", (0, 0, 255)),
                  ("(0,0)", "radius(9)", (0, 128, 0)), ("(200,90)", "radius(3), line(9, x)",
                                                        (135, 206, 235)),
                  ("(795,400)", "line(50, y, THICK)", (18, 171, 52)),
                  ("(400,400)", "radius(300, x)", (255, 255, 255))]
        names = ["red", "blue", "green", "sky blue", "#12ab34", "#fff"]
        for prefix in ("obj s{} = ", ""):  # as objects, then painted
            script, expected = [], {}
            for i, ((loc, mods, rgb), name) in enumerate(zip(shapes, names)):
                script.append(prefix.format(i) + f"{loc}:{mods}:{name}")
                parsed = [engine.parse_modifier(m) for m in engine.split_modifiers(mods)]
                for cell in engine.cells(engine.parse_location(loc), parsed):
                    expected[cell] = rgb
            self.assertEqual(self.load("\n".join(script)), "")
            self.renderer.draw()
            wanted = bytearray(W * W * 3)
            for (x, y), rgb in expected.items():
                wanted[(y * W + x) * 3:(y * W + x) * 3 + 3] = bytes(rgb)
            self.assertTrue(self.renderer.pixels() == bytes(wanted))

    def test_invisible_until_colored(self):
        self.load("obj s = middle:radius(9):\ns:[is_pressed(W)]red")
        self.assertEqual(self.pixel(400, 400), (0, 0, 0))
        engine.PRESSED.add("w")
        self.frames()
        self.assertEqual(self.pixel(400, 400), (255, 0, 0))

    def test_moves_on_screen(self):
        self.load("obj s = (-30,50):radius(9):red\ns:move(100, x, DELTA)")
        self.assertEqual(self.pixel(0, 50), (0, 0, 0))
        self.frames(dt=0.5)
        self.assertEqual((self.pixel(20, 50), self.pixel(30, 50)), ((255, 0, 0), (0, 0, 0)))

    def test_full_texture(self):
        """More and bigger masks than fit in the shared texture."""
        self.assertEqual(self.load("\n".join(
            [f"obj a{r} = (400,400):radius({r}):red" for r in range(100, 180)]
            + ["obj z = (400,400):radius(390):blue"])), "")
        self.assertEqual((self.pixel(400, 400), self.pixel(0, 0)), ((0, 0, 255), (0, 0, 0)))


class Window(EngineTest):
    def test_position(self):
        self.assertEqual(drawing.window_position(800, (1920, 1080)), (560, 140))
        self.assertEqual(drawing.window_position(800, (1366, 768)), (283, drawing.TITLE_BAR))
        self.assertEqual(drawing.window_position(800, (640, 480)), (0, drawing.TITLE_BAR))

    def test_no_drawing_errors(self):
        self.load(TEXT + PLAYER + "middle:rect(9, 9):blue")
        self.renderer.draw()
        self.assertEqual(self.renderer.gl.error, "GL_NO_ERROR")


class Keys(unittest.TestCase):
    def test_names(self):
        pg = drawing.pygame
        for (key, typed, num_lock), names in {
            (pg.K_w, "w", True): {"w"}, (pg.K_w, "W", True): {"w"}, (pg.K_w, "\x17", True): {"w"},
            (pg.K_1, "1", True): {"1"}, (pg.K_1, "!", True): {"1", "exclam"},
            (pg.K_SPACE, " ", True): {"space"}, (pg.K_RETURN, "\r", True): {"return"},
            (pg.K_UP, "", True): {"up"}, (pg.K_LSHIFT, "", True): {"shift_l"},
            (pg.K_COMMA, ",", True): {"comma"}, (pg.K_F5, "", True): {"f5"},
            (pg.K_KP7, "7", True): {"7"}, (pg.K_KP7, "", False): {"home"},
            (0xE9, "\u00e9", True): {"eacute"}, (0x40000000 + 5000, "", True): set(),
        }.items():
            with self.subTest(key=key, typed=typed):
                self.assertEqual(drawing.key_names(key, typed, num_lock), names)

    def test_events(self):
        pg = drawing.pygame
        window = engine.Renderer(engine.SIZE, "SGE", "black", visible=False)
        self.addCleanup(window.close)
        pressed = set()

        def send(kind, **values):
            pg.event.clear()
            pg.event.post(pg.event.Event(kind, **values))
            return window.read_events(pressed)
        send(pg.KEYDOWN, key=pg.K_w, unicode="w", mod=0)
        send(pg.KEYDOWN, key=pg.K_1, unicode="1", mod=0)
        self.assertEqual(pressed, {"w", "1"})
        send(pg.KEYUP, key=pg.K_w, mod=0)
        self.assertEqual(pressed, {"1"})
        for button in (1, 2, 3, 4):  # 4 is the wheel
            send(pg.MOUSEBUTTONDOWN, button=button, pos=(0, 0))
        self.assertEqual(pressed, {"1", "lmb", "mmb", "rmb"})
        send(pg.MOUSEBUTTONUP, button=1, pos=(0, 0))
        self.assertEqual(pressed, {"1", "mmb", "rmb"})
        send(pg.WINDOWFOCUSLOST)
        self.assertEqual(pressed, set())
        self.assertFalse(send(pg.QUIT))


if __name__ == "__main__":
    unittest.main()
