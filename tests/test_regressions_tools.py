"""Problems found by the version 1.0 review in the tools and in Word and PDF export."""
import asyncio
import io
import json
import time
import zlib
from types import SimpleNamespace

import httpx
import pytest
from swarm.export import CantShow, blocks, spans, title_of, to_docx, to_pdf
from swarm.tools import Tools

TOOLS = Tools()


async def call(tool, ctx, raw=None, **args):
    async def yes(*_):
        return True
    return await TOOLS.run(tool, raw if raw is not None else json.dumps(args), ctx, yes)


def context(files=None, http=None, links=()):
    return SimpleNamespace(private=False, user={"id": 1, "admin": 1}, files=files, http=http, links=set(links))


def use(tool, ctx=None, raw=None, **args):
    return asyncio.run(call(tool, ctx or context(), raw, **args))


def quick(work, limit=2.0):
    begun = time.monotonic()
    result = work()
    assert time.monotonic() - begun < limit
    return result


# --- calculator -------------------------------------------------------------
@pytest.mark.parametrize("sum_", [
    "round(5,-300000000)", "round(5,300000000)", "round(5,-9**99)", "9**9**9", "(10**12)**1000", "(9**1000)**1000",
    "2**-(9**99)", "*".join(["9**1000"] * 30), "max(" + "9**1000," * 30 + "9**1000*9**1000*9**1000*9**1000*9**1000)"])
def test_no_sum_can_freeze_the_server(sum_):
    assert quick(lambda: use("calculator", expression=sum_)).startswith("Could not work that out")


def test_too_long_sums_are_refused():
    assert use("calculator", expression="1+" * 200 + "1") == "That is too long."


@pytest.mark.parametrize("sum_,result", [
    ("round(2.567,2)", "2.57"), ("round(1234,-2)", "1200"), ("round(2.5)", "2"), ("round(2.5,0)", "2.0"), ("2**100", str(2**100)),
    ("2**-2", "0.25"), ("1.07**30*1000", str(1.07**30 * 1000)), ("max(1,2,3)", "3"), ("9**1000", str(9**1000))])
def test_ordinary_sums_still_work(sum_, result):
    assert use("calculator", expression=sum_) == result


# --- tool input and results ---------------------------------------------------
def test_deeply_nested_tool_input_is_refused():
    assert "not valid JSON" in use("calculator", raw='{"expression":' + "[" * 200_000)


def test_broken_characters_in_a_result_are_made_safe(monkeypatch):
    async def run(ctx):
        return "ok \ud83d\ude00 \ud800."
    monkeypatch.setitem(TOOLS.plugins, "odd", SimpleNamespace(DESCRIPTION="", PARAMETERS={}, run=run))
    assert use("odd") == "ok \U0001f600 \ufffd."


# --- PDF files ------------------------------------------------------------------
def pdf(content: bytes, pages: int = 1) -> bytes:
    """Many pages that all point at one squeezed stream: a small file with a lot of work inside."""
    packed = zlib.compress(content, 9)
    kids = b" ".join(b"%d 0 R" % (5 + n) for n in range(pages))
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, kids),
             b"<</Length %d/Filter/FlateDecode>>stream\n" % len(packed) + packed + b"\nendstream",
             b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    parts += [b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 3 0 R/Resources<</Font<</F 4 0 R>>>>>>"] * pages
    out, places = b"%PDF-1.4\n", []
    for n, body in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    table = b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + b"xref\n0 %d\n0000000000 65535 f \n%strailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (
        len(parts) + 1, table, len(parts) + 1, len(out))


LINE = b"BT /F 10 Tf 1 0 0 1 10 10 Tm (hello) Tj ET\n"
HEAVY = pdf(LINE * 20_000, 300)  # 45 KB, and minutes of work


def test_ordinary_pdf_is_read(tmp_path):
    (tmp_path / "a.pdf").write_bytes(pdf(LINE, 3))
    text = use("read_file", context(tmp_path), name="a.pdf")
    assert text.startswith("[a.pdf, part 1 of 1]") and text.count("hello") == 3


def test_broken_pdf_says_so(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"not a pdf")
    assert "can't be read" in use("read_file", context(tmp_path), name="a.pdf")


def watch(monkeypatch):
    """Remember the reader processes that get started."""
    children, real = [], asyncio.create_subprocess_exec

    async def start(*args, **more):
        children.append(await real(*args, **more))
        return children[-1]
    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    return children


def test_hostile_pdf_is_stopped_and_the_server_stays_awake(tmp_path, monkeypatch):
    (tmp_path / "a.pdf").write_bytes(HEAVY)
    monkeypatch.setattr(TOOLS.plugins["read_file"], "PDF_STOP", 1.5)
    children = watch(monkeypatch)

    async def main():
        job, longest = asyncio.create_task(call("read_file", context(tmp_path), name="a.pdf")), 0
        while not job.done():
            begun = time.monotonic()
            await asyncio.sleep(0.02)
            longest = max(longest, time.monotonic() - begun)
        return job.result(), longest
    result, longest = quick(lambda: asyncio.run(main()), 6)
    assert "took too long" in result and longest < 0.5
    assert len(children) == 1 and children[0].returncode is not None


def test_stop_also_stops_the_pdf_reader(tmp_path, monkeypatch):
    (tmp_path / "a.pdf").write_bytes(HEAVY)
    children = watch(monkeypatch)

    async def main():
        job = asyncio.create_task(call("read_file", context(tmp_path), name="a.pdf"))
        while not children:
            await asyncio.sleep(0.02)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    quick(lambda: asyncio.run(main()), 6)
    assert children[0].returncode is not None and not TOOLS.plugins["read_file"].reading


def test_only_two_pdfs_are_read_at_once(tmp_path, monkeypatch):
    (tmp_path / "a.pdf").write_bytes(HEAVY)
    monkeypatch.setattr(TOOLS.plugins["read_file"], "PDF_STOP", 1)
    children, most = watch(monkeypatch), 0

    async def main():
        nonlocal most
        jobs = [asyncio.create_task(call("read_file", context(tmp_path), name="a.pdf")) for _ in range(5)]
        while not all(j.done() for j in jobs):
            most = max(most, sum(c.returncode is None for c in children))
            await asyncio.sleep(0.02)
    asyncio.run(main())
    assert len(children) == 5 and most == 2


def test_long_pdf_gives_the_pages_it_managed(tmp_path, monkeypatch):
    plugin = TOOLS.plugins["read_file"]
    monkeypatch.setattr(plugin, "PDF_SECONDS", 0)
    monkeypatch.setattr(plugin, "PDF_MEMORY", -1)  # no limit here: this runs inside the test itself
    (tmp_path / "a.pdf").write_bytes(pdf(LINE, 3))
    assert "Only the first 0 of 3 pages" in plugin.read_pdf(str(tmp_path / "a.pdf"))


# --- web pages --------------------------------------------------------------------
def open_page(content, kind):
    async def main():
        def answer(_):
            return httpx.Response(200, content=content, headers={"content-type": kind})
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
            return await call("read_page", context(http=http, links=["http://93.184.215.14/"]), url="http://93.184.215.14/")
    return asyncio.run(main())


def test_a_page_cannot_pick_a_slow_charset():
    page = b"a" * 1_000_000 + b"-" + b"b9" * 499_000
    assert quick(lambda: open_page(page, "text/plain; charset=punycode"), 3).startswith("aaa")


def test_charsets_that_pages_really_use_still_work():
    assert open_page("<p>café</p>".encode("latin-1"), "text/html; charset=iso-8859-1") == "café"
    assert open_page("<p>日本</p>".encode("shift_jis"), "text/html; charset=shift_jis") == "日本"
    assert open_page("<p>ಕನ್ನಡ</p>".encode(), "text/html; charset=nonsense") == "ಕನ್ನಡ"


def test_only_the_allowed_size_is_read():
    plugin, seen = TOOLS.plugins["read_page"], []
    real = plugin.to_text
    plugin.to_text = lambda data, *more: seen.append(len(data)) or real(data, *more)
    try:
        open_page(b"x" * 9_000_000, "text/plain")
    finally:
        plugin.to_text = real
    assert seen == [plugin.MAX_BYTES]


@pytest.mark.parametrize("address,ok", [("64:ff9b::c0a8:101", False), ("64:ff9b::7f00:1", False), ("64:ff9b::808:808", True),
                                        ("8.8.8.8", True), ("::ffff:127.0.0.1", False), ("100.64.0.1", False)])
def test_home_addresses_stay_refused_when_wrapped(address, ok):
    from ipaddress import ip_address
    assert TOOLS.plugins["read_page"].is_public(ip_address(address)) is ok


# --- Word and PDF export --------------------------------------------------------------
def test_a_bar_followed_by_a_rule_is_not_a_table():
    text = "| note |\n---\nhi"
    assert blocks(text) == [("p", "| note |"), ("rule", ""), ("p", "hi")]
    assert title_of(text) == "" and to_docx(text) and to_pdf(text)


def test_table_without_outer_bars_under_the_heading():
    text = "| a | b |\n---|---\n1 | 2\n\nafter"
    assert blocks(text) == [("table", [["a", "b"], ["1", "2"]]), ("p", "after")]
    assert to_docx(text) and to_pdf(text)


@pytest.mark.parametrize("table", ["| a | b |\n|---|---|\n| " + "word " * 3000 + " | x |",
                                   "|" + "a b|" * 60 + "\n|" + "---|" * 60 + "\n|" + "123456|" * 60])
def test_table_too_big_for_a_pdf_page_says_so(table):
    from docx import Document
    with pytest.raises(CantShow, match="Word"):
        to_pdf(table)
    assert Document(io.BytesIO(to_docx(table))).tables


@pytest.mark.parametrize("bad", ["x\ufffe y", "x\uffff y", "x\ud800 y", "x\x00 y"])
def test_characters_that_files_cannot_hold(bad):
    assert to_docx(bad) and to_pdf(bad)


@pytest.mark.parametrize("text", ["# " + "#" * 400_000 + "x", "| a\n" + "-" * 400_000 + "x", "- " * 200_000 + "x", "#" * 400_000,
                                  "# " + " " * 200_000 + "x" + " " * 200_000 + "y"])
def test_long_runs_of_one_character_do_not_freeze_the_server(text):
    quick(lambda: blocks(text))


@pytest.mark.parametrize("text", ["[" * 400_000, "[a](b" * 40_000, "**a" * 100_000, "*a " * 100_000, "`" * 400_000])
def test_odd_inline_text_is_quick(text):
    assert "".join(t for t, _ in quick(lambda: list(spans(text))))


@pytest.mark.parametrize("line,title", [("# Learning C#", "Learning C#"), ("## Title ##", "Title"), ("# ", ""), ("### a", "a")])
def test_heading_marks(line, title):
    assert title_of(line) == title
