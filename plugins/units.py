"""Converts units. Each unit is stored as how many of its kind's basic unit it is."""
import math

NAME = "units"
DESCRIPTION = "Convert units of length, mass, temperature, area, volume, speed or data size."
GOES_ONLINE = False  # it stays on this computer, so private chats may use it
PARAMETERS = {"type": "object", "properties": {
    "value": {"type": "number"}, "from_unit": {"type": "string", "description": "Such as km, sqft, MB or celsius"}, "to_unit": {"type": "string"}},
    "required": ["value", "from_unit", "to_unit"]}
# kind: {"every name of a unit, separated by |": its size}. The first name is the one shown.
KINDS = {
    "length": {"m|metre|meter": 1, "km|kilometre|kilometer": 1000, "cm|centimetre|centimeter": .01, "mm|millimetre|millimeter": .001,
               "um|micrometre|micrometer|micron": 1e-6, "nm|nanometre|nanometer": 1e-9, "inch|in|inches": .0254, "ft|foot|feet": .3048,
               "yd|yard": .9144, "mile|mi": 1609.344, "nautical mile|nmi": 1852, "light year|ly": 9460730472580800},
    "mass": {"kg|kilogram|kilo": 1, "g|gram": .001, "mg|milligram": 1e-6, "ug|microgram": 1e-9, "tonne|t|metric ton": 1000,
             "US ton|short ton": 907.18474, "lb|pound": .45359237, "oz|ounce": .028349523125, "stone|st": 6.35029318,
             "quintal": 100, "tola": .0116638038},
    "area": {"m2|sq m|sqm|square metre|square meter": 1, "km2|sq km|square kilometre|square kilometer": 1e6, "cm2|sq cm": 1e-4,
             "sq ft|sqft|ft2|square foot|square feet": .09290304, "sq yd|square yard": .83612736, "sq mile|mi2|square mile": 2589988.110336,
             "acre": 4046.8564224, "hectare|ha": 10000, "guntha|gunta": 101.17141056, "cent": 40.468564224},
    "volume": {"litre|l|liter": 1, "ml|millilitre|milliliter|cc|cm3": .001, "m3|cubic metre|cubic meter": 1000,
               "US gallon|gallon|gal": 3.785411784, "UK gallon|imperial gallon": 4.54609, "US cup|cup": .2365882365,
               "US pint|pint": .473176473, "US fluid ounce|fl oz|fluid ounce": .0295735295625, "tablespoon|tbsp": .01478676478125,
               "teaspoon|tsp": .00492892159375, "cubic foot|ft3|cubic feet": 28.316846592},
    "speed": {"m/s|mps": 1, "km/h|kmh|kmph|kph": 1 / 3.6, "mph|mi/h": .44704, "knot|kn|kt": 1852 / 3600, "ft/s|fps": .3048},
    # Capitals matter here: MB is megabytes and Mb is megabits.
    "data size": {"B|byte": 1, "bit|b": 1 / 8, "kB|KB|kilobyte": 1e3, "MB|megabyte": 1e6, "GB|gigabyte": 1e9, "TB|terabyte": 1e12,
                  "PB|petabyte": 1e15, "KiB|kibibyte": 2**10, "MiB|mebibyte": 2**20, "GiB|gibibyte": 2**30, "TiB|tebibyte": 2**40,
                  "kb|Kb|kbit|kilobit": 125, "Mb|Mbit|megabit": 125e3, "Gb|Gbit|gigabit": 125e6, "Tb|Tbit|terabit": 125e9},
    "temperature": {"C|celsius|centigrade|°C": 0, "F|fahrenheit|°F": 0, "K|kelvin": 0}}
EXACT = {name: (kind, names.split("|")[0], size) for kind, units in KINDS.items() for names, size in units.items() for name in names.split("|")}
LOOSE = {}
for _name, _unit in EXACT.items():
    LOOSE.setdefault(_name.lower(), _unit)


def find(name: str):
    name = " ".join(str(name)[:40].replace("²", "2").replace("³", "3").replace("µ", "u").split()).strip(".")
    low = name.lower().removeprefix("degrees ")
    return EXACT.get(name) or LOOSE.get(low) or LOOSE.get(low.removesuffix("s")) or LOOSE.get(low.removesuffix("es"))


def temperature(x: float, a: str, b: str) -> float:
    kelvin = {"C": x + 273.15, "F": (x + 459.67) * 5 / 9, "K": x}[a]
    if kelvin < -1e-9:
        raise ValueError("That is colder than absolute zero.")
    return {"C": kelvin - 273.15, "F": kelvin * 9 / 5 - 459.67, "K": kelvin}[b]


async def run(ctx, value: float, from_unit: str, to_unit: str) -> str:
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        value = math.nan
    if not abs(value) <= 1e100:  # also true for "not a number"
        return "That value is not a number this can convert."
    a, b = find(from_unit), find(to_unit)
    for unit, name in ((a, from_unit), (b, to_unit)):
        if not unit:
            return f"The unit {str(name)[:40]} is not known. Use a common name such as km, sq ft, litre or GB."
    if a[0] != b[0]:
        return f"{a[1]} is a {a[0]} and {b[1]} is a {b[0]}, so they can't be converted."
    try:
        result = temperature(value, a[1], b[1]) if a[0] == "temperature" else value * a[2] / b[2]
    except ValueError as e:
        return str(e)
    return f"{value:.12g} {a[1]} = {round(result, 9) if a[0] == 'temperature' else result:.10g} {b[1]}"
