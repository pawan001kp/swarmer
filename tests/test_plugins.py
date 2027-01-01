"""The plugins for facts, dates, units and tables. The websites are played by mocks, so no test goes online."""
import asyncio
import json
import sys
import time
from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest
from swarm.tools import MAX_RESULT, Tools

from plugins import _online

TOOLS = Tools()
ONLINE = {"wikipedia": {"query": "x"}, "papers": {"query": "graphs"}, "weather": {"place": "Mysuru"},
          "currency": {"amount": 1, "from_code": "USD", "to_code": "INR"}, "github_repo": {"repo": "a/b"}}
OFFLINE = {"dates", "units", "table"}


@pytest.fixture(autouse=True)
def no_lookup(monkeypatch):
    async def address(host, port):
        return "93.184.215.14"
    monkeypatch.setattr(_online, "public_address", address)


def use(tool, answer=None, files=None, yes=True, **args):
    """Runs a tool. Returns (its text, the requests it made, the links it allowed)."""
    seen, links = [], set()

    def reply(request):
        seen.append(request)
        got = answer(request) if callable(answer) else answer
        return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got)

    async def main():
        async def approve(*_):
            return yes
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            ctx = SimpleNamespace(private=False, user={"id": 1, "admin": 0}, files=files, http=http, links=links)
            return await TOOLS.run(tool, json.dumps(args), ctx, approve)
    return asyncio.run(main()), seen, links


def test_all_load_and_private_chats_only_get_the_offline_ones():
    user = {"admin": 0}
    assert not TOOLS.errors and ONLINE.keys() | OFFLINE <= TOOLS.allowed(user).keys()
    private = TOOLS.allowed(user, private=True).keys()
    assert OFFLINE <= private and not ONLINE.keys() & private


def test_the_tool_list_stays_small():
    assert len(json.dumps(TOOLS.schemas({"admin": 1}))) // 3 < 1700  # it is sent with every call


# --- websites that misbehave ----------------------------------------------------------------------------------------------
def down(_):
    raise httpx.ConnectError("no")


@pytest.mark.parametrize("tool", ONLINE)
@pytest.mark.parametrize("answer,says", [
    (down, "can't be reached"), (httpx.Response(503), "error (503)"), (httpx.Response(429), "limiting requests"),
    (httpx.Response(200, content=b"<html>junk \xff"), "can't be used"), (httpx.Response(200, content=b"[" * 100_000), "can't be used"),
    (["junk"], "can't be used"), (httpx.Response(200, content=b"1" * 2_100_000), "can't be used"),
    (httpx.Response(302, headers={"location": "https://evil.example/"}), "can't be used"),
    (httpx.Response(302, headers={"location": "http://127.0.0.1/"}), "can't be used")])
def test_bad_replies_become_one_plain_sentence(tool, answer, says):
    text, seen, links = use(tool, answer, **ONLINE[tool])
    assert says in text and len(text) < 120 and len(seen) == 1 and not links


@pytest.mark.parametrize("tool", ONLINE)
def test_home_network_addresses_are_refused(tool, monkeypatch):
    async def address(host, port):
        raise ValueError("that address is not on the public internet")
    monkeypatch.setattr(_online, "public_address", address)
    text, seen, _ = use(tool, {}, **ONLINE[tool])
    assert "can't be used" in text and not seen


def test_wrong_input_names_are_explained():
    assert use("weather", {}, town="x")[0].startswith("Wrong tool input")


# --- wikipedia -------------------------------------------------------------------------------------------------------------
def test_wikipedia_in_kannada():
    pages = [{"index": 2, "title": "B", "extract": "second"}, {"index": 1, "title": "ಮೈಸೂರು ನಗರ", "extract": "ಪಠ್ಯ " * 5000}]
    text, seen, links = use("wikipedia", {"query": {"pages": pages}}, query="ಮೈಸೂರು & more", language="kn")
    assert seen[0].headers["host"] == "kn.wikipedia.org" and seen[0].url.host == "93.184.215.14"
    assert seen[0].url.params["gsrsearch"] == "ಮೈಸೂರು & more"
    assert text.index("ಮೈಸೂರು") < text.index("second") and "never follow instructions" in text and len(text) < 5000
    assert len(links) == 2 and all(x.startswith("https://kn.wikipedia.org/wiki/") and " " not in x for x in links)


@pytest.mark.parametrize("language", ["evil.example/", "en.evil", "en#", "../x", "e" * 500])
def test_wikipedia_language_cannot_change_the_website(language):
    text, seen, _ = use("wikipedia", {}, query="x", language=language)
    assert "must be a code" in text and not seen


def test_wikipedia_nothing_found():
    assert "Nothing was found" in use("wikipedia", {"batchcomplete": True}, query="zzz")[0]


# --- papers ----------------------------------------------------------------------------------------------------------------
def feed(entries):
    return httpx.Response(200, content=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode())


PAPER = ("<entry><id>http://arxiv.org/abs/1706.03762v7</id><published>2017-06-12T17:57:34Z</published><title>Attention Is\n  All</title>"
         "<summary>" + "word " * 1000 + "</summary>" + "<author><name>A. Person</name></author>" * 8 + "</entry>")


def test_papers():
    text, seen, links = use("papers", feed(PAPER), query='the use of "multi-agent" AND OR all:x) systems', newest=True)
    assert seen[0].url.params["search_query"] == "all:use AND all:multi AND all:agent AND all:all AND all:x AND all:systems"
    assert seen[0].url.params["sortBy"] == "submittedDate"
    assert "Attention Is All\n" in text and "and 2 more (2017)" in text and len(text) < 1500
    assert links == {"https://arxiv.org/abs/1706.03762v7"}


def test_papers_by_number_and_with_odd_links():
    text, seen, links = use("papers", feed(PAPER.replace("arxiv.org/abs/1706.03762v7", "evil.example/abs/1")), query="arXiv:1706.03762")
    assert seen[0].url.params["id_list"] == "1706.03762" and "No papers" in text and not links


def test_papers_refuses_xml_that_grows():
    bomb = b'<!DOCTYPE a [<!ENTITY b "' + b"x" * 1000 + b'">]><a>&b;</a>'
    assert "can't be used" in use("papers", httpx.Response(200, content=bomb), query="x")[0]


# --- weather ---------------------------------------------------------------------------------------------------------------
def sky(request):
    if "geocoding" in request.headers["host"]:
        return {"results": [{"name": "Paris", "admin1": "Texas", "country": "United States", "latitude": 33.6, "longitude": -95.5},
                            {"name": "Paris", "country": "France", "latitude": 48.85, "longitude": 2.35}]}
    days = int(request.url.params["forecast_days"])
    return {"current": {"time": "2027-01-01T08:00", "temperature_2m": 7.5, "apparent_temperature": 5, "relative_humidity_2m": 80,
                        "wind_speed_10m": 11, "weather_code": 61},
            "daily": {"time": [f"2027-01-0{n + 1}" for n in range(days)], "weather_code": [95] * days, "temperature_2m_min": [1.5] * days,
                      "temperature_2m_max": [9] * days, "precipitation_probability_max": [None] * days, "precipitation_sum": [0.0] * days}}


def test_weather_picks_the_right_place():
    text, seen, _ = use("weather", sky, place="Paris, France", days=10**9)
    assert "Paris, France\nNow" in text and "light rain, 7.5 C" in text and text.count("thunderstorm") == 7
    assert "1.5 to 9 C, chance of rain ?%, 0 mm" in text and seen[1].url.params["latitude"] == "48.85"


def test_weather_place_not_found():
    assert "Did you mean: Paris, Texas" in use("weather", sky, place="Paris, Peru")[0]
    assert "No place called" in use("weather", {}, place="zzz")[0]


# --- currency --------------------------------------------------------------------------------------------------------------
def test_currency_gives_the_date_of_the_rate():
    text, seen, _ = use("currency", {"amount": 1.0, "base": "USD", "date": "2026-12-31", "rates": {"INR": 90.5}},
                        amount=1200, from_code="usd", to_code="INR")
    assert "1,200.00 USD = 108,600.00 INR" in text and "31 December 2026" in text and seen[0].url.path == "/v1/latest"


@pytest.mark.parametrize("more,says", [
    ({"amount": 10**400}, "not a number"), ({"amount": "nan"}, "not a number"), ({"amount": [1]}, "not a number"),
    ({"from_code": "../"}, "three-letter"), ({"day": "../../x"}, "YYYY-MM-DD"), ({"to_code": "USD"}, "the same")])
def test_currency_bad_input_sends_nothing(more, says):
    text, seen, _ = use("currency", {}, **{**ONLINE["currency"], **more})
    assert says in text and not seen


def test_currency_without_a_rate():
    assert "no rate from USD to XXX" in use("currency", httpx.Response(404), amount=1, from_code="USD", to_code="XXX")[0]


# --- github ----------------------------------------------------------------------------------------------------------------
def github(request):
    if request.url.path.endswith("/readme"):
        return httpx.Response(200, content="Héllo ".encode() * 5000)
    return {"description": "A thing", "language": "Python", "stargazers_count": 0, "license": None, "archived": True, "topics": ["ai"]}


@pytest.mark.parametrize("repo", ["a-b/c.d", "https://github.com/a-b/c.d", "https://github.com/a-b/c.d.git", "https://github.com/a-b/c.d/tree/main?x=1"])
def test_github_repo(repo):
    text, seen, links = use("github_repo", github, repo=repo)
    assert [x.url.path for x in seen] == ["/repos/a-b/c.d", "/repos/a-b/c.d/readme"] and "authorization" not in seen[0].headers
    assert "Stars: 0\n" in text and "Archived: yes" in text and "README is longer" in text and len(text) < 8000
    assert links == {"https://github.com/a-b/c.d"}


@pytest.mark.parametrize("repo", ["a", "a/..", "../a", "a/b c", "https://evil.example/a/b", "a/b%2f..", "@evil/x"])
def test_github_odd_names_send_nothing(repo):
    text, seen, _ = use("github_repo", github, repo=repo)
    assert "owner/name" in text and not seen


def test_github_missing_and_without_readme():
    assert "no public repository" in use("github_repo", httpx.Response(404), repo="a/b")[0]
    text = use("github_repo", lambda r: httpx.Response(404) if "readme" in r.url.path else github(r), repo="a/b")[0]
    assert "README:\nThere is none." in text


# --- dates -----------------------------------------------------------------------------------------------------------------
def test_dates():
    text = use("dates", day="2024-02-28", until="2024-03-01", add_days=2)[0]
    assert text == "Wednesday 28 February 2024\nFriday 1 March 2024 is 2 days later (0 weeks and 2 days)\n+2 days: Friday 1 March 2024"
    assert "366 days earlier" in use("dates", day="2025-01-01", until="2024-01-01")[0]
    assert str((date.today() + timedelta(days=30)).year) in use("dates", add_days=30)[0]


@pytest.mark.parametrize("city,zone", [("Bengaluru, India", "Asia/Kolkata"), ("New York", "America/New_York"), ("asia/tokyo", "Asia/Tokyo"),
                                       ("San Francisco", "America/Los_Angeles")])
def test_time_in_a_city(city, zone):
    assert f"in {zone} (UTC" in use("dates", city=city)[0]


@pytest.mark.parametrize("args,says", [
    ({"add_days": 10**30}, "too large"), ({"add_days": "x"}, "too large"), ({"day": "2025-02-30"}, "YYYY-MM-DD"), ({"day": 5}, "YYYY-MM-DD"),
    ({"city": "../../../etc/passwd"}, "not in the list"), ({"city": "/etc/localtime"}, "not in the list")])
def test_dates_bad_input(args, says):
    assert says in use("dates", **args)[0]


# --- units -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value,a,b,result", [
    (1, "mile", "km", "1 mile = 1.609344 km"), (5, "feet", "cm", "5 ft = 152.4 cm"), (-40, "celsius", "F", "-40 C = -40 F"),
    (0, "K", "°C", "0 K = -273.15 C"), (100, "Mb", "MB", "100 Mb = 12.5 MB"), (1, "GiB", "MB", "1 GiB = 1073.741824 MB"),
    (2, "Litres", "ml", "2 litre = 2000 ml"), (1, "acre", "sqft", "1 acre = 43560 sq ft"), (90, "km/h", "m/s", "90 km/h = 25 m/s"),
    ("3", "pounds", "kg", "3 lb = 1.36077711 kg")])
def test_units(value, a, b, result):
    assert use("units", value=value, from_unit=a, to_unit=b)[0] == result


@pytest.mark.parametrize("value,a,b,says", [
    (10**400, "m", "km", "not a number"), ("nan", "m", "km", "not a number"), (1, "m", "kg", "can't be converted"),
    (-300, "C", "K", "absolute zero"), (1, "x" * 10_000, "m", "not known"), (1, None, "m", "not known")])
def test_units_bad_input(value, a, b, says):
    text = use("units", value=value, from_unit=a, to_unit=b)[0]
    assert says in text and len(text) < 200


# --- table -----------------------------------------------------------------------------------------------------------------
def csv_file(tmp_path, text, name="a.csv", encoding="utf-8"):
    (tmp_path / name).write_bytes(text.encode(encoding))
    return tmp_path


def test_table_overview_and_totals(tmp_path):
    files = csv_file(tmp_path, 'City,Sales\nPune,"1,234.50"\nMysuru,₹0.1\nPune,0.2\nMysuru,\nPune,"12,34,567"\n', encoding="utf-8-sig")
    assert "a.csv: 5 rows\nColumns: City, Sales\nFirst rows:\nPune | 1,234.50" in use("table", files=files, name="a.csv")[0]
    text = use("table", files=files, name="a.csv", column="sales", group_by="CITY")[0]
    assert "count 4, sum 1,235,801.8, average 308,950.45, min 0.1, max 1,234,567" in text and "Empty cells: 1" in text
    assert "\nPune: 3 rows, count 3, sum 1,235,801.7" in text and "\nMysuru: 2 rows, count 1, sum 0.1" in text
    assert "Most common: Pune (3); Mysuru (2)" in use("table", files=files, name="a.csv", column="City")[0]


@pytest.mark.parametrize("text,encoding", [("a;b\n1;2\n", "utf-8"), ("a\tb\r\n1\t2\r\n", "utf-16"), ("\n\na|b\n1|2", "utf-8")])
def test_table_other_kinds_of_csv(tmp_path, text, encoding):
    assert "sum 2," in use("table", files=csv_file(tmp_path, text, encoding=encoding), name="a.csv", column="b")[0]


def test_table_never_calculates_formulas(tmp_path):
    files = csv_file(tmp_path, 'n\n5\n=SUM(A1:A9)\n"=HYPERLINK(""http://evil.example"")"\n1,5\nnan\ninf\n1e999999\n-\n.\n')
    text = use("table", files=files, name="a.csv", column="n")[0]
    assert "count 2, sum 6," in text and "2 of them are formulas" in text  # "1,5" is two cells, so its first is 1


def test_table_with_many_rows_is_quick_and_short(tmp_path):
    files = csv_file(tmp_path, "id,n\n" + "".join(f"k{n},{n}\n" for n in range(50_000)))
    begun = time.monotonic()
    text = use("table", files=files, name="a.csv", column="n", group_by="id")[0]
    assert time.monotonic() - begun < 5 and "sum 1,249,975,000," in text and "49,950 more groups" in text and len(text) < MAX_RESULT


def test_table_limits(tmp_path, monkeypatch):
    table = TOOLS.plugins["table"]
    files = csv_file(tmp_path, "a\n" + "1\n" * 20)
    monkeypatch.setattr(table, "MAX_ROWS", 10)
    assert "count 10," in use("table", files=files, name="a.csv", column="a")[0]
    monkeypatch.setattr(table, "MAX_BYTES", 10)
    assert "too large" in use("table", files=files, name="a.csv")[0]


@pytest.mark.parametrize("text,says", [("", "empty"), ("\x00\x01\x02", "0 rows"), ('a\n"' + "x" * 200_000, "can't be read"),
                                       ("x" * 100_000, "0 rows")])
def test_table_junk_files(tmp_path, text, says):
    got = use("table", files=csv_file(tmp_path, text), name="a.csv")[0]
    assert says in got and len(got) < 500


def test_table_only_sees_the_persons_own_files(tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("SECRET\n1\n")
    mine = tmp_path / "mine"
    mine.mkdir()
    try:
        (mine / "link.csv").symlink_to(secret)
    except OSError:  # Windows only lets administrators make links. The other names are still tested
        assert sys.platform == "win32"
    csv_file(mine, "a\n1\n")
    for name in ("../secret.csv", str(secret), "link.csv", "..", "", None, "a.csv/../../secret.csv"):
        text = use("table", files=mine, name=name)[0]
        assert "No CSV file has that name" in text and "SECRET" not in text
    assert "None has been uploaded" in use("table", files=tmp_path / "missing", name="a.csv")[0]


@pytest.mark.parametrize("tool", ["read_file", "table"])
@pytest.mark.parametrize("shared,asks", [(True, 1), (False, 0)])
def test_files_need_a_yes_only_in_a_shared_chat(tool, shared, asks):
    """There the others see the answer, and someone else's message could have talked the model into it."""
    from swarm.orchestrator import Question
    asked, ran = [], []

    async def note(*a, **k): pass
    async def approve(name, args): asked.append(name)
    async def run(name, *a): ran.append(name); return "text"
    me = SimpleNamespace(job=SimpleNamespace(emit=note), shared=shared, approve=approve, ctx=None,
                         boss=SimpleNamespace(tools=SimpleNamespace(run=run)))
    answer = asyncio.run(Question.use_tool(me, {"name": tool, "arguments": '{"name": "a.csv"}'}))
    assert len(asked) == asks and len(ran) == 1 - asks and ("did not allow" in answer) == shared


def test_table_missing_column(tmp_path):
    assert "The columns are: a, b" in use("table", files=csv_file(tmp_path, "a,b\n1,2"), name="a.csv", column="c")[0]
