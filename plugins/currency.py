"""Exchange rates from Frankfurter, which passes on the daily reference rates of central banks."""
import math
import re
from datetime import date

from plugins._online import Refused, fetch_json, online

NAME = "currency"
DESCRIPTION = "Convert money between currencies at the daily reference rate, today's or a past date's."
GOES_ONLINE = True
PARAMETERS = {"type": "object", "properties": {
    "amount": {"type": "number"}, "from_code": {"type": "string", "description": "Such as USD"}, "to_code": {"type": "string"},
    "day": {"type": "string", "description": "YYYY-MM-DD, for a past rate"}}, "required": ["amount", "from_code", "to_code"]}


def money(x: float) -> str:
    return f"{x:,.2f}" if abs(x) >= 1 or x == 0 else f"{x:.4g}"


@online("Frankfurter")
async def run(ctx, amount: float, from_code: str, to_code: str, day: str = "") -> str:
    a, b = str(from_code).strip().upper(), str(to_code).strip().upper()
    if not (re.fullmatch("[A-Z]{3}", a) and re.fullmatch("[A-Z]{3}", b)):
        return "Use three-letter currency codes, such as USD and INR."
    try:
        amount = float(amount)
    except (ValueError, TypeError, OverflowError):
        amount = math.nan
    if not abs(amount) <= 1e15:  # also true for "not a number"
        return "That amount is not a number this can convert."
    try:
        when = date.fromisoformat(str(day)).isoformat() if day else "latest"
    except ValueError:
        return "Write the day as YYYY-MM-DD."
    if a == b:
        return f"{money(amount)} {a} is the same in {b}."
    try:
        got = await fetch_json(ctx, f"https://api.frankfurter.dev/v1/{when}", {"base": a, "symbols": b})
    except Refused as e:
        if e.status in (400, 404, 422):
            return f"There is no rate from {a} to {b} for that day."
        raise
    rate, dated = float(got["rates"][b]), date.fromisoformat(got["date"])
    if not 0 < rate < 1e12:
        raise ValueError
    return (f"{money(amount)} {a} = {money(amount * rate)} {b}\nRate: 1 {a} = {rate:.6g} {b}, dated {dated:%d %B %Y}. "
            "Banks and cards charge a little more.")
