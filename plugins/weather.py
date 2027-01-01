"""Weather from Open-Meteo, which needs no key and is free for non-commercial use."""
from plugins._online import fetch_json, online, short

NAME = "weather"
DESCRIPTION = "Get the weather now and a forecast of up to 7 days for a place."
GOES_ONLINE = True
PARAMETERS = {"type": "object", "properties": {
    "place": {"type": "string", "description": "For example Mysuru, India"}, "days": {"type": "integer", "minimum": 1, "maximum": 7}},
    "required": ["place"]}
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle",
       55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers",
       81: "showers", 82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
       96: "thunderstorm with hail", 99: "thunderstorm with heavy hail"}


def num(x) -> str:
    return f"{x:g}" if type(x) in (int, float) else "?"


@online("Open-Meteo")
async def run(ctx, place: str, days: int = 3) -> str:
    town, *area = [x.strip().lower() for x in short(place, 100).split(",")]
    if not town:
        return "Give the name of a place."
    days = min(max(1, int(days)), 7)
    found = (await fetch_json(ctx, "https://geocoding-api.open-meteo.com/v1/search",
                              {"name": town, "count": 10, "format": "json"})).get("results") or []

    def where(x):
        return [str(x[k]) for k in ("name", "admin1", "country") if x.get(k)]
    # The service searches for the name alone, so the state or country is matched here.
    spot = next((x for x in found if all(a in " ".join(where(x)).lower() for a in area)), None)
    if not spot:
        near = "; ".join(short(", ".join(where(x)), 80) for x in found[:5])
        return f"No place called {short(place, 100)} was found." + (f" Did you mean: {near}?" if near else "")
    got = await fetch_json(ctx, "https://api.open-meteo.com/v1/forecast", {
        "latitude": float(spot["latitude"]), "longitude": float(spot["longitude"]), "timezone": "auto", "forecast_days": days,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max,precipitation_sum"})
    now, daily = got["current"], got["daily"]
    out = [short(", ".join(where(spot)), 150),
           f"Now ({short(now['time'], 20)} local time): {SKY.get(now['weather_code'], 'unknown')}, {num(now['temperature_2m'])} C, feels like "
           f"{num(now['apparent_temperature'])} C, humidity {num(now['relative_humidity_2m'])}%, wind {num(now['wind_speed_10m'])} km/h"]
    for n, day in enumerate(daily["time"][:days]):
        out.append(f"{short(day, 12)}: {SKY.get(daily['weather_code'][n], 'unknown')}, {num(daily['temperature_2m_min'][n])} to "
                   f"{num(daily['temperature_2m_max'][n])} C, chance of rain {num(daily['precipitation_probability_max'][n])}%, "
                   f"{num(daily['precipitation_sum'][n])} mm")
    return "\n".join(out)
