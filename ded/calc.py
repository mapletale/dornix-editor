"""Expression calculator and sum of numbers in a block. No eval: parsed with ast."""

import ast
import math
import operator
import re
import warnings
from decimal import Decimal, InvalidOperation

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod, ast.Pow: operator.pow}
_UN = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "asin": math.asin, "acos": math.acos, "atan": math.atan,
          "ln": math.log, "log": math.log10, "log2": math.log2, "exp": math.exp,
          "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil,
          "min": min, "max": max, "deg": math.degrees, "rad": math.radians}
_CONST = {"pi": math.pi, "e": math.e, "π": math.pi}


MAX_EXPR = 500          # longest expression, characters
MAX_BITS = 13000        # largest whole number, about 3900 digits
PERCENT = "_p"          # how normalize() writes the percent sign for the parser


def _round(x, n=0):
    if abs(n) > 400:        # round(5, -10**9) would build a number with a billion digits
        raise ValueError("too many digits")
    return round(x, n) if n else round(x)


_FUNCS["round"] = _round


class CalcError(ValueError):
    pass


def normalize(expr):
    """Turn "human" notation into Python syntax. Return (text, decimal_comma)."""
    s = expr.strip().rstrip("=").strip()
    s = (s.replace("×", "*").replace("·", "*").replace("÷", "/").replace("−", "-")
          .replace("–", "-").replace("^", "**").replace("\u00a0", " ").replace("\u202f", " "))
    s = re.sub(r"(?<=\d) (?=\d{3}\b)", "", s)          # 1 000 000
    s = re.sub(r"(?<![\w.,])0+(?=\d)", "", s)           # 007
    comma = False
    if "." not in s and re.search(r"\d,\d", s) and not re.search(r"[a-z]\(", s):
        s = re.sub(r"(?<=\d),(?=\d)", ".", s)
        comma = True
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%", PERCENT + r"(\1)", s)     # 15% -> _p(15)
    return _percent_of_brackets(s), comma


def _percent_of_brackets(s):
    """(5+5)% -> _p((5+5)), sqrt(4)% -> _p(sqrt(4))"""
    while True:
        m = re.search(r"\)\s*%", s)
        if not m:
            return s
        depth, i = 0, m.start()
        while i >= 0:
            depth += {")": 1, "(": -1}.get(s[i], 0)
            if not depth:
                break
            i -= 1
        else:
            return s                    # no opening bracket: an error for the parser
        while i and (s[i - 1].isalnum() or s[i - 1] == "_"):
            i -= 1
        s = "%s%s(%s)%s" % (s[:i], PERCENT, s[i:m.start() + 1], s[m.end():])


def _is_call(node, name):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name \
        and len(node.args) == 1 and not node.keywords


def _only_percents(node):
    """10% or 10% + 5%"""
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        return _only_percents(node.left) and _only_percents(node.right)
    return _is_call(node, PERCENT)


def _ev(node):
    if isinstance(node, ast.Expression):
        return _ev(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        if (isinstance(node.op, (ast.Add, ast.Sub)) and _is_call(node.right, PERCENT)
                and not _only_percents(node.left)):
            a = _ev(node.left)          # 200 + 10% is 220, as on any pocket calculator
            return _BIN[type(node.op)](a, a * _ev(node.right.args[0]) / 100)
        a, b = _ev(node.left), _ev(node.right)
        if (isinstance(node.op, ast.Pow) and isinstance(a, int) and isinstance(b, int) and abs(a) > 1
                and a.bit_length() * abs(b) > MAX_BITS):
            raise CalcError("too big")
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_ev(node.operand))
    if isinstance(node, ast.Name) and node.id.lower() in _CONST:
        return _CONST[node.id.lower()]
    if _is_call(node, PERCENT):
        return _ev(node.args[0]) / 100
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id.lower() in _FUNCS and not node.keywords):
        return _FUNCS[node.func.id.lower()](*[_ev(a) for a in node.args])
    raise CalcError("bad expression")


def evaluate(expr):
    """Evaluate an expression; return (number, decimal_comma). Raises CalcError."""
    s, comma = normalize(expr)
    if not s or len(s) > MAX_EXPR:
        raise CalcError("empty")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")     # "5 (3)": a warning would be printed over the screen
            tree = ast.parse(s, mode="eval")
        v = _ev(tree)
    except CalcError:
        raise
    except (SyntaxError, TypeError, ValueError, ArithmeticError, MemoryError, RecursionError) as e:
        raise CalcError(str(e)) from None
    if isinstance(v, complex):
        raise CalcError("complex")
    return v, comma


def fmt(v, comma=False):
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise CalcError("not a number")
        if v == int(v) and abs(v) < 1e15:
            v = int(v)
        else:
            out = format(v, ".12g")
            return out.replace(".", ",") if comma else out
    try:
        return str(v)
    except ValueError:      # Python limits how long a printed number may be
        raise CalcError("too big") from None


def eval_tail(text):
    """The longest computable expression at the end of the line (before "=").

    "Total: 12*3 + 4 =" -> ("12*3 + 4", 40, comma). None if nothing was found.
    """
    t = text.rstrip()
    if t.endswith("="):
        t = t[:-1]
    for i in range(max(0, len(t) - MAX_EXPR), len(t)):
        if i and (t[i - 1].isalnum() or t[i - 1] in "._"):
            continue
        part = t[i:].strip()
        if not part or not (part[0].isdigit() or part[0] in "(-+.π" or part[:2].isalpha()):
            continue
        if not re.search(r"\d|pi|π", part):
            continue
        try:
            v, comma = evaluate(part)
            return part, v, comma
        except CalcError:
            continue
    return None


_NUM_RE = re.compile(r"(?<![\w.,])[-−]?\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?(?![\w])")


def numbers(text):
    """All numbers in the text as Decimal (understands "1 234,56" and "-7.5")."""
    out = []
    for m in _NUM_RE.finditer(text):
        s = m.group(0).replace("−", "-")
        s = re.sub(r"[ \u00a0\u202f]", "", s).replace(",", ".")
        try:
            out.append(Decimal(s))
        except InvalidOperation:
            pass
    return out


def dec_fmt(d, comma=False):
    s = format(d, "f")
    return s.replace(".", ",") if comma else s
