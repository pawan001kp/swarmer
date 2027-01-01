"""Sums with dates, and the time in other cities. Models often get these wrong by themselves."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, available_timezones

NAME = "dates"
DESCRIPTION = "Date sums: the weekday of a date, days until another date, a date plus or minus days. Or give a city for the time there now."
GOES_ONLINE = False  # it stays on this computer, so private chats may use it
PARAMETERS = {"type": "object", "properties": {
    "day": {"type": "string", "description": "YYYY-MM-DD, today if left out"}, "until": {"type": "string", "description": "YYYY-MM-DD"},
    "add_days": {"type": "integer"}, "city": {"type": "string", "description": "City or zone such as Asia/Tokyo"}}}
# Time zones are named after one city each. These are well-known cities that are not among them.
CITIES = {"Asia/Kolkata": "india bengaluru bangalore mumbai delhi new_delhi chennai hyderabad pune mysuru mysore mangaluru kochi jaipur ahmedabad",
          "America/Los_Angeles": "san_francisco seattle san_diego las_vegas san_jose", "America/Chicago": "houston dallas austin",
          "America/New_York": "boston washington miami atlanta philadelphia", "Asia/Shanghai": "beijing shenzhen china",
          "Europe/Berlin": "munich frankfurt hamburg germany", "Asia/Tokyo": "osaka kyoto japan", "Asia/Dubai": "abu_dhabi uae",
          "Europe/London": "uk england manchester edinburgh", "Europe/Zurich": "geneva", "Australia/Sydney": "canberra"}


def zone(city: str) -> str | None:
    """Only names from the known list are used, because a zone name is also a file path."""
    city = "_".join(city.lower().split(",")[0].split())
    named = next((z for z, names in CITIES.items() if city in names.split()), None)
    return named or next((z for z in sorted(available_timezones()) if city in (z.lower(), z.lower().split("/")[-1])), None)


def say(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B} {d.year}"


async def run(ctx, day: str = "", until: str = "", add_days: int | None = None, city: str = "") -> str:
    out = []
    if city:
        name = zone(str(city)[:60])
        if not name:
            return "That city is not in the list of time zones. Try the largest city nearby, or a zone such as Asia/Tokyo."
        now = datetime.now(ZoneInfo(name))
        offset = f"{now:%z}"
        out.append(f"{now:%H:%M} on {say(now)} in {name} (UTC{offset[:3]}:{offset[3:5]})")
        if not (day or until or add_days is not None):
            return out[0]
    try:
        start = date.fromisoformat(str(day).strip()) if day else date.today()
        end = date.fromisoformat(str(until).strip()) if until else None
    except ValueError:
        return "Write dates as YYYY-MM-DD, and check that the day exists."
    out.append(say(start))
    if end:
        gap = (end - start).days
        weeks, rest = divmod(abs(gap), 7)
        out.append(f"{say(end)} is {abs(gap)} days {'earlier' if gap < 0 else 'later'} ({weeks} weeks and {rest} days)")
    if add_days is not None:
        try:
            out.append(f"{int(add_days):+d} days: {say(start + timedelta(days=int(add_days)))}")
        except (OverflowError, ValueError, TypeError):
            return "That number of days is too large or is not a whole number."
    return "\n".join(out)
