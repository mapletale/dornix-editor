"""Color themes. Colors are given in the xterm-256 palette and reduced to 8 colors when needed."""

import curses

# role -> (foreground, background, attributes). -1 = terminal default color
THEMES = {
    "modern": {
        "title": "Modern dark",
        "border": "single",
        "syntax": {"kw": (176, ""), "type": (80, ""), "str": (150, ""), "com": (244, ""), "num": (215, ""), "key": (117, ""), "tag": (75, "b"), "op": (180, ""), "err": (203, "u")},
        "colors": {
            "text": (252, 235, ""), "curline": (255, 236, ""), "sel": (255, 24, ""),
            "linenum": (240, 235, ""), "linenum_cur": (214, 236, "b"),
            "special": (66, 235, ""), "special_cur": (66, 236, ""),
            "margin": (237, 235, ""), "eof": (238, 235, ""),
            "menu": (250, 237, ""), "menu_hot": (214, 237, "b"),
            "menu_sel": (255, 31, ""), "menu_sel_hot": (226, 31, "b"),
            "menu_dis": (243, 237, ""),
            "status": (250, 238, ""), "status_hi": (255, 238, "b"),
            "status_acc": (16, 214, "b"), "status_mod": (16, 167, "b"),
            "fkey_num": (214, 235, "b"), "fkey_label": (250, 237, ""),
            "tabs": (245, 236, ""), "tab_active": (255, 235, "b"), "tab_mod": (214, 236, "b"),
            "dialog": (252, 238, ""), "dialog_border": (39, 238, ""),
            "dialog_title": (214, 238, "b"), "dialog_hot": (214, 238, "b"),
            "input": (255, 235, ""), "input_focus": (255, 24, ""),
            "button": (252, 240, ""), "button_sel": (255, 31, "b"),
            "list_sel": (255, 31, ""), "list_dir": (117, 238, "b"),
            "list_sel_dir": (255, 31, "b"),
            "shadow": (242, 233, ""), "error": (255, 124, "b"),
            "draw_cursor": (16, 214, ""), "match": (16, 179, ""),
            "diff_add": (252, 22, ""), "diff_del": (252, 52, ""), "diff_chg": (255, 239, ""),
            "calc_num": (255, 242, ""), "calc_op": (214, 235, ""), "calc_eq": (16, 214, ""),
        },
    },
    "lexicon": {
        "title": "Classic (Lexicon)",
        "border": "double",
        "syntax": {"kw": (15, "b"), "type": (14, ""), "str": (10, ""), "com": (7, ""), "num": (13, ""), "key": (11, ""), "tag": (11, "b"), "op": (14, ""), "err": (9, "bu")},
        "colors": {
            "text": (15, 4, ""), "curline": (15, 4, "b"), "sel": (0, 6, ""),
            "linenum": (6, 4, ""), "linenum_cur": (11, 4, "b"),
            "special": (6, 4, ""), "special_cur": (6, 4, ""),
            "margin": (6, 4, ""), "eof": (6, 4, ""),
            "menu": (0, 6, ""), "menu_hot": (15, 6, "b"),
            "menu_sel": (15, 0, ""), "menu_sel_hot": (11, 0, "b"),
            "menu_dis": (8, 6, ""),
            "status": (0, 6, ""), "status_hi": (15, 6, "b"),
            "status_acc": (15, 1, "b"), "status_mod": (11, 1, "b"),
            "fkey_num": (15, 0, "b"), "fkey_label": (0, 6, ""),
            "tabs": (0, 6, ""), "tab_active": (11, 4, "b"), "tab_mod": (1, 6, "b"),
            "dialog": (0, 7, ""), "dialog_border": (15, 7, "b"),
            "dialog_title": (1, 7, "b"), "dialog_hot": (1, 7, "b"),
            "input": (15, 4, ""), "input_focus": (11, 4, "b"),
            "button": (0, 6, ""), "button_sel": (15, 2, "b"),
            "list_sel": (15, 0, ""), "list_dir": (4, 7, "b"),
            "list_sel_dir": (11, 0, "b"),
            "shadow": (8, 0, ""), "error": (15, 1, "b"),
            "draw_cursor": (0, 11, ""), "match": (0, 3, ""),
            "diff_add": (15, 2, ""), "diff_del": (15, 1, ""), "diff_chg": (11, 4, ""),
            "calc_num": (15, 4, ""), "calc_op": (0, 6, ""), "calc_eq": (15, 1, ""),
        },
    },
    "light": {
        "title": "Light",
        "border": "single",
        "syntax": {"kw": (90, ""), "type": (24, ""), "str": (28, ""), "com": (245, ""), "num": (130, ""), "key": (25, ""), "tag": (25, "b"), "op": (94, ""), "err": (160, "u")},
        "colors": {
            "text": (236, 255, ""), "curline": (232, 254, ""), "sel": (232, 153, ""),
            "linenum": (247, 255, ""), "linenum_cur": (25, 254, "b"),
            "special": (110, 255, ""), "special_cur": (110, 254, ""),
            "margin": (253, 255, ""), "eof": (252, 255, ""),
            "menu": (236, 252, ""), "menu_hot": (25, 252, "b"),
            "menu_sel": (255, 25, ""), "menu_sel_hot": (229, 25, "b"),
            "menu_dis": (246, 252, ""),
            "status": (236, 252, ""), "status_hi": (232, 252, "b"),
            "status_acc": (255, 25, "b"), "status_mod": (255, 160, "b"),
            "fkey_num": (25, 255, "b"), "fkey_label": (236, 252, ""),
            "tabs": (242, 253, ""), "tab_active": (232, 255, "b"), "tab_mod": (160, 253, "b"),
            "dialog": (236, 254, ""), "dialog_border": (25, 254, ""),
            "dialog_title": (25, 254, "b"), "dialog_hot": (25, 254, "b"),
            "input": (232, 255, ""), "input_focus": (232, 153, ""),
            "button": (236, 251, ""), "button_sel": (255, 25, "b"),
            "list_sel": (255, 25, ""), "list_dir": (25, 254, "b"),
            "list_sel_dir": (255, 25, "b"),
            "shadow": (245, 250, ""), "error": (255, 160, "b"),
            "draw_cursor": (255, 166, ""), "match": (232, 222, ""),
            "diff_add": (232, 194, ""), "diff_del": (232, 224, ""), "diff_chg": (232, 230, ""),
            "calc_num": (232, 231, ""), "calc_op": (25, 250, ""), "calc_eq": (255, 166, ""),
        },
    },
    "terminal": {
        "title": "Terminal colors",
        "border": "single",
        "syntax": {"kw": (5, ""), "type": (6, ""), "str": (2, ""), "com": (8, ""), "num": (3, ""), "key": (4, ""), "tag": (4, "b"), "op": (3, ""), "err": (1, "u")},
        "colors": {
            "text": (-1, -1, ""), "curline": (-1, -1, "b"), "sel": (0, 7, ""),
            "linenum": (8, -1, ""), "linenum_cur": (3, -1, "b"),
            "special": (6, -1, ""), "special_cur": (6, -1, ""),
            "margin": (8, -1, ""), "eof": (8, -1, ""),
            "menu": (0, 7, ""), "menu_hot": (1, 7, "b"),
            "menu_sel": (7, 4, ""), "menu_sel_hot": (3, 4, "b"),
            "menu_dis": (8, 7, ""),
            "status": (0, 7, ""), "status_hi": (0, 7, "b"),
            "status_acc": (0, 3, "b"), "status_mod": (7, 1, "b"),
            "fkey_num": (-1, -1, "b"), "fkey_label": (0, 6, ""),
            "tabs": (0, 7, ""), "tab_active": (-1, -1, "b"), "tab_mod": (1, 7, "b"),
            "dialog": (0, 7, ""), "dialog_border": (4, 7, "b"),
            "dialog_title": (1, 7, "b"), "dialog_hot": (1, 7, "b"),
            "input": (7, 0, ""), "input_focus": (7, 4, "b"),
            "button": (0, 6, ""), "button_sel": (7, 4, "b"),
            "list_sel": (7, 4, ""), "list_dir": (4, 7, "b"),
            "list_sel_dir": (3, 4, "b"),
            "shadow": (8, 0, ""), "error": (7, 1, "b"),
            "draw_cursor": (0, 3, ""), "match": (0, 3, ""),
            "diff_add": (0, 2, ""), "diff_del": (7, 1, ""), "diff_chg": (3, -1, ""),
            "calc_num": (7, 0, ""), "calc_op": (0, 6, ""), "calc_eq": (0, 3, ""),
        },
    },
}
THEME_ORDER = ["modern", "lexicon", "light", "terminal"]

BORDERS = {
    "round": "╭╮╰╯─│├┤",
    "double": "╔╗╚╝═║╟╢",
    "single": "┌┐└┘─│├┤",
}

_BASIC_RGB = [(0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238),
              (205, 0, 205), (0, 205, 205), (229, 229, 229)]


def _rgb256(n):
    if n < 16:
        table = [(0, 0, 0), (128, 0, 0), (0, 128, 0), (128, 128, 0), (0, 0, 128),
                 (128, 0, 128), (0, 128, 128), (192, 192, 192), (128, 128, 128),
                 (255, 0, 0), (0, 255, 0), (255, 255, 0), (92, 92, 255), (255, 0, 255),
                 (0, 255, 255), (255, 255, 255)]
        return table[n]
    if n < 232:
        n -= 16
        steps = [0, 95, 135, 175, 215, 255]
        return steps[n // 36], steps[(n // 6) % 6], steps[n % 6]
    v = 8 + (n - 232) * 10
    return v, v, v


def to8(n, is_bg):
    """Reduce a 256-palette color to the 8 basic ones. Returns (color, bold)."""
    if n < 0:
        return n, False
    if n < 8:
        return n, False
    if n < 16:
        return n - 8, not is_bg
    r, g, b = _rgb256(n)
    if n >= 232:
        lvl = r
        if lvl < 60:
            return 0, False
        if lvl < 140:
            return (0, True) if not is_bg else (0, False)
        if lvl < 200:
            return 7, False
        return 7, not is_bg
    best, bd = 0, None
    for i, (R, G, B) in enumerate(_BASIC_RGB):
        d = (R - r) ** 2 + (G - g) ** 2 + (B - b) ** 2
        if bd is None or d < bd:
            best, bd = i, d
    bright = max(r, g, b) > 200 and not is_bg
    return best, bright


_R, _B, _U = curses.A_REVERSE, curses.A_BOLD, curses.A_UNDERLINE
# monochrome terminal: reverse video for panels and selection, bold for accents
MONO = {
    "curline": 0, "linenum_cur": _B, "special": _B, "special_cur": _B,
    "menu": _R, "menu_hot": _R | _B | _U, "menu_sel": 0, "menu_sel_hot": _B | _U, "menu_dis": _R,
    "status": _R, "status_hi": _R | _B, "status_acc": _B, "status_mod": _B,
    "fkey_num": _B, "fkey_label": _R, "tabs": _R, "tab_active": _B, "tab_mod": _R | _B,
    "dialog": 0, "dialog_border": _B, "dialog_title": _B, "dialog_hot": _B | _U,
    "input": _U, "input_focus": _R, "button": 0, "button_sel": _R | _B,
    "sel": _R, "list_sel": _R, "list_dir": _B, "list_sel_dir": _R | _B,
    "error": _R | _B, "draw_cursor": _R, "match": _U,
    "diff_add": _R, "diff_del": _R, "diff_chg": _B,
    "calc_num": 0, "calc_op": _B, "calc_eq": _R,
}


class Palette:
    def __init__(self):
        self.attrs = {}
        self.border = BORDERS["round"]
        self.name = None
        self.tiles = False      # buttons can be drawn as colored tiles

    def apply(self, name, bold=False):
        """Bold is off by default: many terminals draw it as a wider or smeared font
        and the letters run together. Accents are shown with brighter colors instead."""
        if name not in THEMES:
            name = "modern"
        theme = THEMES[name]
        self.name = name
        self.border = BORDERS[theme["border"]]
        has_color = curses.has_colors()
        ncolors = curses.COLORS if has_color else 0
        pairs = {}          # the same two colors share one pair: 8-color terminals have only 64

        def color(fg, bg, attr):
            """Attribute with these colors, or None if the terminal has no more pairs."""
            if ncolors < 256:
                fg, fb = to8(fg, False)
                bg, _x = to8(bg, True)
                if fb:
                    attr |= curses.A_BOLD
                if fg == bg and fg >= 0:
                    fg = 7 if bg == 0 else 0
            n = pairs.get((fg, bg))
            if n is None:
                n = len(pairs) + 1
                if n >= curses.COLOR_PAIRS:
                    return None
                try:
                    curses.init_pair(n, fg, bg)
                except curses.error:
                    return attr
                pairs[fg, bg] = n
            return attr | curses.color_pair(n)

        for role, (fg, bg, flags) in theme["colors"].items():
            attr = curses.A_BOLD if "b" in flags and bold else 0
            full = color(fg, bg, attr) if has_color else None
            self.attrs[role] = MONO.get(role, 0) if full is None else full
        # syntax highlighting: the role's text color on the normal and current line background
        for role, (fg, flags) in theme.get("syntax", {}).items():
            for suffix, base in (("", "text"), ("_cur", "curline")):
                attr = curses.A_BOLD if "b" in flags and bold else 0
                if "u" in flags:
                    attr |= curses.A_UNDERLINE
                full = color(fg, theme["colors"][base][1], attr) if has_color else None
                self.attrs["syn_" + role + suffix] = attr | self.attrs.get(base, 0) if full is None else full
        # upper and lower edges of calculator buttons: half blocks in the button's color
        self.tiles = has_color
        panel = theme["colors"]["dialog"][1]
        for role in ("calc_num", "calc_op", "calc_eq", "button_sel"):
            bg = theme["colors"][role][1]
            edge = None
            if has_color and (ncolors >= 256 or to8(bg, True)[0] != to8(panel, True)[0]):
                edge = color(to8(bg, True)[0] if ncolors < 256 else bg, panel, 0)
            self.attrs[role + "_edge"] = edge or 0
            self.tiles = self.tiles and edge is not None

    def __getitem__(self, role):
        return self.attrs.get(role, 0)
