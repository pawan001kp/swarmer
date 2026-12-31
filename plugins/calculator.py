"""Exact arithmetic. Reads the sum itself instead of running it as code."""
import ast
import math
import operator

NAME = "calculator"
DESCRIPTION = "Work out arithmetic exactly. Supports + - * / // % **, brackets, sqrt, log, sin, cos, tan, pi, e, round, abs, min, max."
GOES_ONLINE = False  # it stays on this computer, so private chats may use it
PARAMETERS = {"type": "object", "properties": {"expression": {"type": "string", "description": "For example (1200*1.18)-50"}},
              "required": ["expression"]}

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
NAMES = {"pi": math.pi, "e": math.e}
MAX_BITS = 13_000  # about 3,900 digits. Bigger whole numbers could keep the whole server busy


def rounded(x, *digits):
    if digits and abs(digits[0]) > 100:
        raise ValueError("round to at most 100 digits")
    return round(x, *digits)


FUNCS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "sin": math.sin, "cos": math.cos, "tan": math.tan,
         "round": rounded, "abs": abs, "min": min, "max": max}


def power(a, b):
    # Checked before the sum is done, because Python can't be stopped halfway through one.
    if type(a) is type(b) is int and a.bit_length() * abs(b) > MAX_BITS:
        raise ValueError("that power is too large")
    return a ** b


def work(node):
    """Every step is kept small, so no sum can take long."""
    value = step(node)
    if type(value) is int and value.bit_length() > MAX_BITS:
        raise ValueError("that number is too large")
    return value


def step(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in NAMES:
        return NAMES[node.id]
    if isinstance(node, ast.BinOp):
        a, b = work(node.left), work(node.right)
        if isinstance(node.op, ast.Pow):
            return power(a, b)
        if type(node.op) in OPS:
            return OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](work(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        return FUNCS[node.func.id](*[work(a) for a in node.args])
    raise ValueError("only numbers and basic maths are allowed")


async def run(ctx, expression: str) -> str:
    if len(expression) > 300:
        return "That is too long."
    try:
        return str(work(ast.parse(expression.strip(), mode="eval").body))
    except (SyntaxError, ValueError, ArithmeticError, TypeError) as e:
        return f"Could not work that out: {e}"
