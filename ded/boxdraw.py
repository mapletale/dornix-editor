"""Box drawing with line-art characters that join lines automatically."""

# Connections: (up, down, left, right); 0 none, 1 single, 2 double
TABLE = {
    (0, 0, 1, 1): "─", (1, 1, 0, 0): "│", (0, 1, 0, 1): "┌", (0, 1, 1, 0): "┐",
    (1, 0, 0, 1): "└", (1, 0, 1, 0): "┘", (1, 1, 0, 1): "├", (1, 1, 1, 0): "┤",
    (0, 1, 1, 1): "┬", (1, 0, 1, 1): "┴", (1, 1, 1, 1): "┼",
    (0, 0, 2, 2): "═", (2, 2, 0, 0): "║", (0, 2, 0, 2): "╔", (0, 2, 2, 0): "╗",
    (2, 0, 0, 2): "╚", (2, 0, 2, 0): "╝", (2, 2, 0, 2): "╠", (2, 2, 2, 0): "╣",
    (0, 2, 2, 2): "╦", (2, 0, 2, 2): "╩", (2, 2, 2, 2): "╬",
    (0, 1, 0, 2): "╒", (0, 2, 0, 1): "╓", (0, 1, 2, 0): "╕", (0, 2, 1, 0): "╖",
    (1, 0, 0, 2): "╘", (2, 0, 0, 1): "╙", (1, 0, 2, 0): "╛", (2, 0, 1, 0): "╜",
    (1, 1, 0, 2): "╞", (2, 2, 0, 1): "╟", (1, 1, 2, 0): "╡", (2, 2, 1, 0): "╢",
    (0, 1, 2, 2): "╤", (0, 2, 1, 1): "╥", (1, 0, 2, 2): "╧", (2, 0, 1, 1): "╨",
    (1, 1, 2, 2): "╪", (2, 2, 1, 1): "╫",
}
REV = {v: k for k, v in TABLE.items()}
# rounded corners and half lines are recognized too
REV.update({"╭": (0, 1, 0, 1), "╮": (0, 1, 1, 0), "╰": (1, 0, 0, 1), "╯": (1, 0, 1, 0),
            "╴": (0, 0, 1, 0), "╵": (1, 0, 0, 0), "╶": (0, 0, 0, 1), "╷": (0, 1, 0, 0)})

UP, DOWN, LEFT, RIGHT = 0, 1, 2, 3
OPPOSITE = {UP: DOWN, DOWN: UP, LEFT: RIGHT, RIGHT: LEFT}


def connections(ch):
    return REV.get(ch, (0, 0, 0, 0))


def is_box(ch):
    return ch in REV


def char_for(c, prefer=1):
    """Character for the set of connections c; picks the closest one if there is no exact match."""
    c = tuple(c)
    if c in TABLE:
        return TABLE[c]
    u, d, l, r = c
    if not any(c):
        return " "
    # a lone end: continue the line
    if (u or d) and not (l or r):
        s = max(u, d) if prefer not in (u, d) else prefer
        return TABLE[(s, s, 0, 0)]
    if (l or r) and not (u or d):
        s = max(l, r) if prefer not in (l, r) else prefer
        return TABLE[(0, 0, s, s)]
    # mixed styles on one axis: make them equal
    def unify(a, b):
        if a and b and a != b:
            return prefer, prefer
        return a, b
    u, d = unify(u, d)
    l, r = unify(l, r)
    if (u, d, l, r) in TABLE:
        return TABLE[(u, d, l, r)]
    p = prefer
    return TABLE[tuple(p if x else 0 for x in (u, d, l, r))]
