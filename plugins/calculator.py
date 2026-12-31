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
FUNCS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "sin": math.sin, "cos": math.cos, "tan": math.tan,
         "round": round, "abs": abs, "min": min, "max": max}


def power(a, b):
    if abs(b) > 1000 or abs(a) > 1e12:
        raise ValueError("that power is too large")
    return a ** b


def work(node):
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
