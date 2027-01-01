"""The facts about the server, its addresses and QR codes, and what keeps it light."""
import subprocess
import sys

import pytest

from swarm import qr, server_info
from swarm.config import ROOT


def test_facts_and_who_sees_them(world, monkeypatch):
    world.app.state.info.host, world.app.state.info.port = "0.0.0.0", 8080
    monkeypatch.setattr(server_info, "address_towards", lambda to: "192.168.1.20" if to.startswith("192") else "100.100.1.2")
    owner, friend = world.person("Owner"), world.person("Friend")
    mine, theirs = owner.get("/api/server").json(), friend.get("/api/server").json()
    assert mine["name"] and mine["name"] == theirs["name"]
    assert mine["services"] == 2 and mine["uptime"] >= 0 and mine["data_bytes"] > 0 and mine["free_bytes"] > 0
    assert mine["memory_mb"] is None or 10 < mine["memory_mb"] < 5000
    assert [a["url"] for a in mine["addresses"]] == ["http://192.168.1.20:8080", "http://100.100.1.2:8080"]
    assert "addresses" not in theirs and "free_bytes" not in theirs
    assert owner.get("/api/server/qr?i=1").headers["content-type"].startswith("image/svg+xml")
    assert [owner.get(f"/api/server/qr?i={i}").status_code for i in (2, -1)] == [404, 404]
    assert friend.get("/api/server/qr").status_code == 403
    friend.cookies.clear()
    assert friend.get("/api/server").status_code == friend.get("/api/server/qr").status_code == 401


def test_no_addresses_when_others_cant_connect(monkeypatch):
    monkeypatch.setattr(server_info, "address_towards", lambda to: "192.168.1.20")
    assert server_info.addresses("127.0.0.1", 8080) == []
    assert len(server_info.addresses("0.0.0.0", 8080)) == 1  # not a Tailscale address, so only once
    monkeypatch.setenv("SWARM_DOCKER", "1")
    assert server_info.addresses("0.0.0.0", 8080) == []


def test_data_size_is_remembered(tmp_path):
    info = server_info.ServerInfo(tmp_path)
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "a").write_bytes(b"x" * 500)
    assert info.data_bytes() == 500
    (tmp_path / "b").write_bytes(b"x" * 500)
    assert info.data_bytes() == 500
    info.size = (info.size[0] - server_info.KEEP - 1, 500)
    assert info.data_bytes() == 1000


def test_unknown_system_has_no_memory(monkeypatch):
    monkeypatch.setattr(server_info.sys, "platform", "other")
    monkeypatch.setattr(server_info.os, "name", "other")
    assert server_info.memory_mb() is None


def test_qr_sizes():
    for length, side in ((1, 21), (14, 21), (15, 25), (26, 25), (42, 29), (62, 33), (84, 37), (106, 41)):
        grid = qr.matrix("x" * length)
        assert len(grid) == side and all(len(row) == side and None not in row for row in grid)
    with pytest.raises(ValueError):
        qr.matrix("x" * 107)


def test_qr_known_code():
    """Checked with a camera library (OpenCV) when it was made. Any change to it has to be checked that way again."""
    rows = ["".join("#" if x else "." for x in row) for row in qr.matrix("http://a:1")]
    assert rows == KNOWN


def test_light(world):
    owner = world.person("Owner")
    page = owner.get("/static/style.css", headers={"accept-encoding": "gzip"})
    assert page.headers["content-encoding"] == "gzip"
    assert "max-age=2592000" in owner.get("/static/fonts/figtree.woff2").headers["cache-control"]
    assert owner.get("/static/app.js").headers["cache-control"] == "no-cache"
    chat, _ = world.ask(owner, "hello")
    live = owner.get(f"/api/chats/{chat}/live", headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in live.headers  # compressing would hold back the words
    code = "import sys, swarm.app; sys.exit('fpdf' in sys.modules or 'docx' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0


KNOWN = [
    "#######.#..#..#######",
    "#.....#...#...#.....#",
    "#.###.#.##.#..#.###.#",
    "#.###.#..#..#.#.###.#",
    "#.###.#..##.#.#.###.#",
    "#.....#.#.#...#.....#",
    "#######.#.#.#.#######",
    "..........##.........",
    "#.#...##.#.##..#..#.#",
    "##...#.#.#......##.##",
    "#.######.##...#.###.#",
    "#..#.#.##.#.#..###...",
    ".#..#.#.##.........#.",
    "........#..#..#.##..#",
    "#######.#.####.####.#",
    "#.....#....#...###..#",
    "#.###.#..####......#.",
    "#.###.#...#.....#....",
    "#.###.#.##....#######",
    "#.....#...#.#...#....",
    "#######.#.#..###....#",
]
