// Autocompletion for SGE (.gs) scripts. Plain JavaScript, no build step needed.
const vscode = require("vscode");

const CONSTANTS = {
  SMALL: "2",
  MEDIUM: "5 (the default line thickness)",
  THICK: "20, a thick line",
  HUGE: "150, a huge radius",
  FOREVER: "10^9 seconds, a really long time",
  DELTA: "Seconds since the last frame. 0 in anything that runs once at load.\n\n" +
    "As a move's time it means \"move for this long this frame\".",
};

const COLORS = [
  "red", "green", "blue", "yellow", "orange", "purple", "pink", "white", "black",
  "gray", "grey", "brown", "cyan", "magenta", "gold", "silver", "navy", "maroon",
  "olive", "lime", "teal", "violet", "indigo", "turquoise", "coral", "salmon",
  "khaki", "tan", "beige", "crimson", "orchid", "plum", "lavender", "skyblue",
  "darkgreen", "darkblue", "darkred", "lightblue", "lightgreen", "lightgray",
  "darkgray", "forestgreen", "royalblue", "steelblue", "firebrick", "chocolate",
  "tomato", "hotpink", "deeppink", "seagreen", "springgreen", "chartreuse",
];

const KEYS = [
  ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ".split(""),
  ..."0123456789".split(""),
  "Up", "Down", "Left", "Right", "space", "Return", "Escape", "Tab", "BackSpace",
  "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
  "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
];

// Functions and the argument positions that take an axis (x or y).
const AXIS_ARG = { radius: 1, line: 1, move: 1 };

const K = vscode.CompletionItemKind;

function item(label, kind, { insert, detail, doc, sort, command } = {}) {
  const it = new vscode.CompletionItem(label, kind);
  if (insert !== undefined) {
    it.insertText = typeof insert === "string" && insert.includes("$")
      ? new vscode.SnippetString(insert) : insert;
  }
  if (detail) it.detail = detail;
  if (doc) it.documentation = new vscode.MarkdownString(doc);
  if (sort) it.sortText = sort;
  if (command) it.command = command;
  return it;
}

const RETRIGGER = { command: "editor.action.triggerSuggest", title: "Suggest" };

const modifierItems = () => [
  item("radius", K.Function, {
    insert: "radius(${1:20})",
    detail: "radius(r[, x|y])",
    doc: "A filled circle of radius `r` around the location.\n\n" +
      "With an axis, a straight line of length `2r` centered on the location instead.",
  }),
  item("rect", K.Function, {
    insert: "rect(${1:40}, ${2:40})",
    detail: "rect(width, height)",
    doc: "A filled rectangle centered on the location. Sizes are full sizes in pixels.",
  }),
  item("text", K.Function, {
    insert: 'text("${1:Hello}")',
    detail: "text(message)",
    doc: "Text with its top-left corner at the location. White until given another color.",
  }),
  item("line", K.Function, {
    insert: "line(${1:100}, ${2|x,y|}${3:, ${4:THICK}})",
    detail: "line(length, x|y[, thickness])",
    doc: "A line from the location in the + direction of the axis. " +
      "Thickness defaults to `MEDIUM` (5).",
  }),
];

const printItem = () => item("print", K.Method, {
  insert: 'print("${1:Hey}")',
  detail: "print(message)",
  doc: "Write a message to the terminal. With a condition, it prints once each time " +
    "the condition becomes true. Works with or without an object.",
});

const timerItems = () => [
  item("every", K.Method, {
    insert: "every(${1:1}, ${2:name()})",
    detail: "every(seconds, function())",
    doc: "Call a function again and again. With a condition, it only counts while that's true.",
  }),
  item("after", K.Method, {
    insert: "after(${1:1}, ${2:name()})",
    detail: "after(seconds, function())",
    doc: "Call a function once, when the time is up. With a condition, it starts each time " +
      "that becomes true.",
  }),
];

const varItem = () => item("var", K.Keyword, {
  insert: "var ${1:name}:${2:value}",
  detail: "define a variable",
  doc: "Worked out again each time it's used, so `var pressed:is_pressed(A)` stays current.",
  sort: "0",
});

const retItem = () => item("ret", K.Keyword, {
  insert: "ret ",
  detail: "give a value back",
  doc: "Ends the function and gives back a value.",
  sort: "0",
  command: RETRIGGER,
});

const commandItems = () => [
  item("move", K.Method, {
    insert: "move(${1:150}, ${2|x,y|}, ${3:DELTA})",
    detail: "move(speed, x|y, time)",
    doc: "Slide the object. `speed` is pixels per second (negative goes the other way), " +
      "`time` in seconds.\n\nA time that uses `DELTA` means \"this frame\"; " +
      "any other time is a total that counts down.",
  }),
  item("create_collider", K.Method, {
    insert: "create_collider(${1|BOX,CIRCLE|}, ${2:40}, ${3:40})",
    detail: "create_collider(CIRCLE|BOX, width, height)",
    doc: "Give the object a collider, centered on it. Unlocks `is_collided_with()`.",
  }),
  item("set_text", K.Method, {
    insert: "set_text($1)",
    detail: "set_text(message)",
    doc: "Change the text of an object made with `text()`. Worked out again every frame.\n\n" +
      'Join pieces with `+`: `set_text("FPS: " + get_fps())`',
    command: RETRIGGER,
  }),
  printItem(),
  ...timerItems(),
];

const COMPARISONS = "==,!=,<,>,<=,>=";

/** Conditions with their brackets. Without an object there's nothing to collide. */
const guardItems = (hasObject = true) => [
  item("[is_pressed(...)]", K.Keyword, {
    insert: "[is_pressed(${1:W})]",
    detail: "condition",
    doc: "Run the command after it only while the key is held. Checked every frame.",
    sort: "0",
  }),
  item("[is_mb_pressed(...)]", K.Keyword, {
    insert: "[is_mb_pressed(${1|LMB,MMB,RMB|})]",
    detail: "condition",
    doc: "Run the command after it only while the mouse button is held. Checked every frame.",
    sort: "0",
  }),
  item("[... == ...]", K.Keyword, {
    insert: "[${1:get_fps()} ${2|" + COMPARISONS + "|} ${3:60}]",
    detail: "condition",
    doc: "Run the command after it only while the comparison is true: " +
      "`==` `!=` `<` `>` `<=` `>=`. Text needs quotes.",
    sort: "0",
  }),
  ...(!hasObject ? [] : [item("[is_collided_with(...)]", K.Keyword, {
    insert: "[is_collided_with($1)]",
    detail: "condition",
    doc: "Run the command after it only while the object's collider overlaps another. " +
      "Give an object name to check only that one.",
    sort: "0",
  })]),
];

const valueItems = () => [
  ...["x", "y"].map(axis => item(axis, K.Function, {
    insert: axis + '("$1")',
    detail: axis + "(object)",
    doc: `The ${axis} coordinate of where an object is now.`,
    command: RETRIGGER,
  })),
  item("get_fps", K.Function, {
    insert: "get_fps()",
    detail: "get_fps()",
    doc: "Frames per second, updated every half second.",
    sort: "0",
  }),
  ...constantItems(),
];

const colliderTypeItems = () => [
  item("BOX", K.EnumMember, { detail: "collider type" }),
  item("CIRCLE", K.EnumMember, { detail: "collider type; an oval if width and height differ" }),
];

const mouseItems = () => [
  item("LMB", K.Constant, { detail: "left mouse button" }),
  item("MMB", K.Constant, { detail: "middle mouse button" }),
  item("RMB", K.Constant, { detail: "right mouse button" }),
];

const blockItem = () => item("[[is_pressed(...)]... [is_pressed(...)]...]", K.Snippet, {
  insert: "[\n\t[is_pressed(${1:W})]${2:move(-150, y, DELTA)}\n" +
    "\t[is_pressed(${3:S})]${4:move(150, y, DELTA)}\n]",
  detail: "branch block",
  doc: "Several `[condition]command` branches in one block. " +
    "Each is checked on its own every frame.",
  sort: "1",
});

/** Every function that gives a value, and constants. */
const conditionItems = (hasObject = true) => [
  item("is_pressed", K.Function, {
    insert: "is_pressed(${1:W})",
    detail: "is_pressed(key)",
    doc: "True while the key is held down. Key names are case-insensitive.",
  }),
  item("is_mb_pressed", K.Function, {
    insert: "is_mb_pressed(${1|LMB,MMB,RMB|})",
    detail: "is_mb_pressed(LMB|MMB|RMB)",
    doc: "True while the left, middle or right mouse button is held down.",
  }),
  ...(!hasObject ? [] : [item("is_collided_with", K.Function, {
    insert: "is_collided_with($1)",
    detail: "is_collided_with([object])",
    doc: "True while this object's collider overlaps another object's. " +
      "With a name, only that object counts. Both need `create_collider`.",
  })]),
  ...valueItems(), // to compare
];

const colorItems = () => COLORS.map((c, i) =>
  item(c, K.Color, { detail: "color", sort: "z" + String(i).padStart(3, "0") }));

const constantItems = () => Object.entries(CONSTANTS).map(([name, doc]) =>
  item(name, K.Constant, { detail: "constant", doc }));

const axisItems = () => [
  item("x", K.EnumMember, { detail: "axis: right (+) / left (-)", sort: "0" }),
  item("y", K.EnumMember, { detail: "axis: down (+) / up (-)", sort: "1" }),
];

const keyItems = () => KEYS.map((k, i) =>
  item(k, K.Value, { detail: "key", sort: String(i).padStart(3, "0") }));

/** Text before the cursor, or null if the cursor is inside a // comment. */
function codeBefore(text) {
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === '"') inQuotes = !inQuotes;
    else if (!inQuotes && text.startsWith("//", i)) return null;
  }
  return text;
}

/** The line without its // comment. */
function stripComment(text) {
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === '"') inQuotes = !inQuotes;
    else if (!inQuotes && text.startsWith("//", i)) return text.slice(0, i);
  }
  return text;
}

/** If this line continues a branch block opened above, the block's text so far; else "". */
function openBlockAbove(document, lineNumber) {
  const lines = []; // the lines above that start with [ or ], and the one before them
  for (let n = lineNumber - 1; n >= 0; n--) {
    const line = stripComment(document.lineAt(n).text).trim();
    if (line) lines.unshift(line);
    if (line && !/^[\[\]]/.test(line)) break;
  }
  let open = "";
  for (const line of lines) {
    if (open) open += " " + line;
    else if (/^(?:(?:"[^"]+"|[^\s":=\[]+)\s*:\s*)?\[\s*(?:\[|$)/.test(line)) open = line;
    const masked = maskQuotes(open);
    if (masked.split("[").length <= masked.split("]").length) open = ""; // closed again
  }
  return open && open + " ";
}

/** Split on colons outside quotes. */
function segments(text) {
  const parts = [""];
  let inQuotes = false;
  for (const ch of text) {
    if (ch === '"') inQuotes = !inQuotes;
    if (ch === ":" && !inQuotes) parts.push("");
    else parts[parts.length - 1] += ch;
  }
  return { parts, inQuotes };
}

/** Blank out quoted text (even if still unclosed) so punctuation inside it is ignored. */
function maskQuotes(text) {
  return text.replace(/"[^"]*("|$)/g, m => "_".repeat(m.length));
}

/** If the cursor is inside name(...), return { name, argIndex }. */
function openCall(rawText) {
  const text = maskQuotes(rawText);
  let depth = 0, commas = 0;
  for (let i = text.length - 1; i >= 0; i--) {
    const ch = text[i];
    if (ch === ")") depth++;
    else if (ch === "(") {
      if (depth === 0) {
        const m = /(\w+)\s*$/.exec(text.slice(0, i));
        return { name: m ? m[1] : "", argIndex: commas };
      }
      depth--;
    } else if (ch === "," && depth === 0) commas++;
  }
  return null;
}

function isLocation(text) {
  const t = text.trim().replace(/^"(.*)"$/, "$1");
  return t === "middle" || t === "MIDDLE" || t.startsWith("(");
}

/** The text of every .gs file in the workspace (plus this one). */
async function scriptTexts(document) {
  const texts = [document.getText()];
  const uris = await vscode.workspace.findFiles("**/*.gs", "**/node_modules/**", 500);
  for (const uri of uris) {
    if (uri.toString() === document.uri.toString()) continue;
    try {
      const open = vscode.workspace.textDocuments.find(d => d.uri.toString() === uri.toString());
      texts.push(open ? open.getText()
        : Buffer.from(await vscode.workspace.fs.readFile(uri)).toString("utf8"));
    } catch { /* unreadable file; skip */ }
  }
  return texts;
}

/** Suggestions for the variables and functions scripts define. With wantValues,
 *  only what gives a value; otherwise every function, since any can be called as a command. */
async function definedItems(document, wantValues) {
  const items = new Map();
  for (const text of await scriptTexts(document)) {
    let func = null; // the function the line is in
    for (const line of text.split(/\r?\n/).map(stripComment)) {
      const start = /^\s*func\s+(\w+)\s*\((.*)\)\s*$/.exec(line);
      const variable = /^\s*var\s+(\w+)\s*:\s*(.+)$/.exec(line);
      if (start) {
        const params = start[2].split(",").map(p => p.trim()).filter(Boolean);
        func = { name: start[1], params, givesValue: false };
      } else if (/^\s*endfunc\s*$/.test(line) && func) {
        if (func.givesValue || !wantValues) {
          const slots = func.params.map((p, i) => "${" + (i + 1) + ":" + p + "}").join(", ");
          items.set(func.name, item(func.name, K.Function, {
            insert: func.name + "(" + slots + ")",
            detail: func.name + "(" + func.params.join(", ") + ")",
            doc: "A function defined in a script.",
            sort: "0",
          }));
        }
        func = null;
      } else if (func && /(^|\])\s*ret\b/.test(maskQuotes(line))) {
        func.givesValue = true;
      } else if (variable && !func && wantValues) {
        items.set(variable[1], item(variable[1], K.Variable, {
          detail: "variable: " + variable[2].trim(), sort: "0",
        }));
      }
    }
  }
  return [...items.values()];
}

/** Suggestions for changing a variable: name:value. */
async function changeItems(document) {
  const variables = (await definedItems(document, true)).filter(i => i.kind === K.Variable);
  return variables.map(v => item(v.label, K.Variable, {
    insert: v.label + ":", detail: "change this variable", sort: "1", command: RETRIGGER,
  }));
}

/** The parameters and variables of the function a line is in, or null outside of one. */
function functionNames(document, lineNumber) {
  const names = [];
  for (let n = lineNumber - 1; n >= 0; n--) {
    const line = stripComment(document.lineAt(n).text);
    if (/^\s*endfunc\s*$/.test(line)) return null;
    const variable = /^\s*var\s+(\w+)\s*:/.exec(line);
    if (variable) names.push(variable[1]);
    const start = /^\s*func\s+\w+\s*\((.*)\)/.exec(line);
    if (start) return [...start[1].split(",").map(p => p.trim()).filter(Boolean), ...names];
  }
  return null;
}

/** Object names defined with `obj` in every .gs file in the workspace (plus this one). */
async function objectNames(document) {
  const texts = await scriptTexts(document);
  const names = new Map(); // lowercase -> name as written
  const re = /^\s*obj\s+("([^"]+)"|[^\s":=]+)\s*=/gm;
  for (const text of texts) {
    for (const m of text.matchAll(re)) {
      const name = m[2] !== undefined ? m[2] : m[1];
      if (!names.has(name.toLowerCase())) names.set(name.toLowerCase(), name);
    }
  }
  return [...names.values()];
}

/** Names of the other .gs files in the workspace, without the ending. */
async function scriptNames(document) {
  const stem = uri => uri.path.split("/").pop().replace(/\.gs$/i, "");
  const uris = await vscode.workspace.findFiles("**/*.gs", "**/node_modules/**", 500);
  return [...new Set(uris.filter(u => u.toString() !== document.uri.toString()).map(stem))].sort();
}

/** Suggestions inside `import name from file`, or null if the line isn't an import. */
async function importItems(document, before) {
  const quote = (n, quoted) => !quoted && /\s/.test(n) ? `"${n}"` : n;
  let m = /^\s*import\s+(?:"[^"]*"|[^\s":]+)\s+from\s+("?)[^"]*$/.exec(before);
  if (m) {
    return (await scriptNames(document)).map(n =>
      item(n, K.File, { insert: quote(n, m[1]), detail: "script" }));
  }
  if (/^\s*import\s+(?:"[^"]*"|[^\s":]+)\s+\w*$/.test(before)) {
    return [item("from", K.Keyword, { insert: "from ", command: RETRIGGER })];
  }
  m = /^\s*import\s+("?)[^":]*$/.exec(before);
  if (m) {
    return (await objectNames(document)).map(n =>
      item(n, K.Class, { insert: m[1] ? n : `"${n}"`, detail: "object" }));
  }
  return null;
}

async function provide(document, position) {
  let before = codeBefore(document.lineAt(position).text.slice(0, position.character));
  if (before === null) return [];
  if (/^\s*($|[\[\]])/.test(before)) {
    const block = openBlockAbove(document, position.line);
    if (block && !before.trim()) return guardItems(!/^\[/.test(block)); // a fresh line inside a block
    before = block + before;
  }

  const imports = await importItems(document, before);
  if (imports) return imports;

  if (/^\s*func\s/.test(before)) return []; // naming things
  if (/^\s*var\s+\w*$/.test(before)) return [];
  const local = functionNames(document, position.line);
  const values = async hasObject => [
    ...(local || []).map(n => item(n, K.Variable, { detail: "in this function", sort: "0" })),
    ...await definedItems(document, true),
    ...conditionItems(hasObject),
  ];
  const colon = /^\s*:/.test(before); // :command, which has no object
  if (colon) {
    before = before.replace(":", "");
    if (/^\s*\w*$/.test(before)) {
      return local ? [...guardItems(), ...await definedItems(document, false), ...commandItems()]
        : [...guardItems(false), ...await definedItems(document, false), printItem(), ...timerItems()];
    }
  }
  const commands = async () => [...await definedItems(document, false),
    ...await changeItems(document), ...commandItems()];

  const { parts, inQuotes } = segments(before);
  const seg = parts.length - 1;          // which colon-separated section the cursor is in
  const current = parts[seg];
  const first = parts[0];
  const isDef = /^\s*obj\s/.test(first);
  // Like [2 == 2]print("Hey!"). In a function it's fine: there's an object when it's called.
  const alone = /^\s*(\[|\w+\s*\()/.test(before);
  const noObject = alone && !local;

  // Inside an argument list: axes, constants, or key names.
  const call = openCall(current);
  if (call) {
    if (call.name === "is_pressed") return keyItems();
    if (call.name === "is_mb_pressed") return mouseItems();
    if (call.name === "get_fps") return [];
    if (["print", "set_text", "text"].includes(call.name)) {
      return inQuotes ? [] : values(!noObject && call.name !== "text");
    }
    if (["is_collided_with", "x", "y"].includes(call.name)) {
      return (await objectNames(document)).map(n =>
        item(n, K.Class, { insert: inQuotes ? n : `"${n}"`, detail: "object" }));
    }
    if (call.name === "create_collider" && call.argIndex === 0) return colliderTypeItems();
    if (["every", "after"].includes(call.name) && call.argIndex === 1) {
      return [...await definedItems(document, false), ...commandItems()];
    }
    if (AXIS_ARG[call.name] === call.argIndex) return axisItems();
    return inQuotes ? [] : values(!noObject && !isDef); // numbers, locations, other arguments
  }

  // A value: var name:value or ret value.
  if (/^\s*var\s+\w+\s*:/.test(before) || /(^|\])\s*ret\s[^\[\]]*$/.test(maskQuotes(before))) {
    return inQuotes ? [] : values(true);
  }

  // A variable's new value: name:value, by itself or after a condition.
  const change = /(^|\])\s*([A-Za-z_]\w*)\s*:[^:\[\]]*$/.exec(maskQuotes(before));
  if (change && (change[1] || (await changeItems(document)).some(i => i.label === change[2]))) {
    return inQuotes ? [] : values(!noObject);
  }

  // Inside [ ] before the command: conditions.
  const bare = maskQuotes(current);
  if (/\[[^\[\]]+$/.test(bare) || /\[$/.test(bare)) {
    return inQuotes ? [] : values(!noObject);
  }

  if (alone) {
    if (!/\]\s*\w*$/.test(bare)) return [];
    const inBlock = /^\s*\[\s*\[/.test(bare);
    const closed = bare.split("[").length <= bare.split("]").length;
    if (inBlock && closed) return [];
    return local ? [retItem(), ...await commands(), ...colorItems()]
      : [...await definedItems(document, false), ...await changeItems(document), printItem(), ...timerItems()];
  }

  // Start of a line.
  if (seg === 0) {
    if (isDef) return [];
    if (inQuotes || /^\s*"?[^\s"(]*$/.test(current)) {
      const quoted = /^\s*"/.test(current);
      const names = (await objectNames(document)).map(n => {
        const needsQuotes = !quoted && /\s/.test(n);
        return item(n, K.Class, {
          insert: needsQuotes ? `"${n}":` : (quoted ? n : n + ":"),
          detail: "object",
          sort: "1" + n,
          command: RETRIGGER,
        });
      });
      if (quoted) return names;
      return [
        item("obj", K.Keyword, {
          insert: 'obj "${1:Name}" = ${2:middle}:${3:radius(20)}:${4:red}',
          detail: "define an object",
          doc: "`obj Name = location:modifiers:color`\n\n" +
            "An object is invisible until it is given a color.",
          sort: "0",
        }),
        item("import", K.Keyword, {
          insert: "import ",
          detail: "import name from file",
          doc: "Load an object, with all its commands, from another script.\n\n" +
            "`import \"fps_counter\" from fps_counter`",
          sort: "0",
          command: RETRIGGER,
        }),
        item("middle", K.Constant, {
          insert: "middle:",
          detail: "location (400, 400)",
          sort: "0",
          command: RETRIGGER,
        }),
        item("(x, y)", K.Snippet, {
          insert: "(${1:0}, ${2:0}):",
          detail: "location; (0,0) is the top-left",
          sort: "0",
        }),
        varItem(),
        item("func", K.Keyword, {
          insert: "func ${1:name}(${2:a, b})\n\t${3:ret ${4:a + b}}\nendfunc",
          detail: "define a function",
          doc: "It can run commands, and gives a value if it has a `ret`.",
          sort: "0",
        }),
        ...(local ? [retItem(), item("endfunc", K.Keyword, { sort: "0" }), ...guardItems(),
          ...commandItems()] : [printItem(), ...timerItems()]),
        ...await definedItems(document, false),
        ...await changeItems(document),
        ...names,
      ];
    }
    return [];
  }

  // After the first colon.
  const isCommand = !isDef && !isLocation(first);
  if (isCommand) {
    if (seg > 1) return []; // modifiers aren't allowed on object commands
    const afterCondition = /\]\s*\w*$/.test(bare);
    if (/^\s*\[\s*\[/.test(bare)) { // in a block: [[cond]command [cond]command]
      const depth = bare.split("[").length - bare.split("]").length;
      if (depth <= 0) return []; // the block is closed
      return afterCondition ? [...await commands(), ...colorItems()] : guardItems();
    }
    return afterCondition ? [...await commands(), ...colorItems()]
      : [...guardItems(), ...await commands(), blockItem(), ...colorItems()];
  }
  if (seg === 1) return [...modifierItems(), ...colorItems()]; // modifiers, or straight to a color
  if (seg === 2) return colorItems();
  return [];
}

function activate(context) {
  context.subscriptions.push(
    vscode.languages.registerCompletionItemProvider(
      { language: "sge" },
      { provideCompletionItems: provide },
      ":", "[", "(", ",", '"',
    ),
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
