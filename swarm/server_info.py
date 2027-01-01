"""What Swarmer can say about the computer it runs on: name, memory, disk and the addresses for other devices.

Uses only what comes with Python, and works on Linux, Mac and Windows. Anything that can't be found out is None.
"""
from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

KEEP = 60  # seconds the size of the data folder is remembered, so that looking doesn't keep the disk busy


def address_towards(target: str) -> str | None:
    """This computer's own address on the way to `target`. Nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 9))
            address = s.getsockname()[0]
        return None if address.startswith(("127.", "0.")) else address
    except OSError:
        return None


def addresses(host: str, port: int) -> list[dict]:
    """Where other devices can open Swarmer. Empty when they can't, or when a container hides the real address."""
    if os.environ.get("SWARM_DOCKER") or host in ("127.0.0.1", "localhost", "::1"):
        return []
    found = []
    home = address_towards("192.0.2.1") if host in ("0.0.0.0", "::") else host
    tail = address_towards("100.100.100.100")
    if home:
        try:
            public = ipaddress.ip_address(home).is_global
        except ValueError:  # SWARM_HOST can also be a name
            public = False
        found.append({"kind": "wifi", "url": f"http://{f'[{home}]' if ':' in home else home}:{port}", "public": public})
    if tail and tail != home and ipaddress.ip_address(tail) in ipaddress.ip_network("100.64.0.0/10"):
        found.append({"kind": "tailscale", "url": f"http://{tail}:{port}", "public": False})
    return found


def _windows_memory() -> int:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
            "peak", "now", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    ask = kernel.K32GetProcessMemoryInfo
    ask.argtypes, ask.restype = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD], wintypes.BOOL
    counters = Counters(cb=ctypes.sizeof(Counters))
    if not ask(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise OSError(ctypes.get_last_error())
    return counters.now


def memory_mb() -> int | None:
    """Memory this program uses. On a Mac it is the most it has used since it started."""
    try:
        if sys.platform.startswith("linux"):
            pages = int(Path("/proc/self/statm").read_text().split()[1])
            used = pages * os.sysconf("SC_PAGE_SIZE")
        elif sys.platform == "darwin":
            import resource
            used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        elif os.name == "nt":
            used = _windows_memory()
        else:
            return None
        return round(used / 1e6)
    except (OSError, ValueError, AttributeError, ImportError, IndexError):
        return None


def folder_size(folder: Path) -> int:
    total, waiting = 0, [folder]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            waiting.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:  # deleted meanwhile
                        pass
        except OSError:
            pass
    return total


class ServerInfo:
    def __init__(self, folder: Path):
        self.folder, self.started = folder, time.time()
        self.clock = time.monotonic()
        self.host: str | None = None  # filled in by manage.py, which chooses the port
        self.port: int | None = None
        self.size: tuple[float, int] | None = None
        self.lock = threading.Lock()

    def data_bytes(self) -> int:
        with self.lock:
            if not self.size or time.monotonic() - self.size[0] > KEEP:
                self.size = time.monotonic(), folder_size(self.folder)
            return self.size[1]

    def addresses(self) -> list[dict]:
        return addresses(self.host, self.port) if self.host and self.port else []

    def describe(self, services: int, owner: bool) -> dict:
        info = {"name": socket.gethostname().split(".")[0] or "Server", "started": self.started,
                "uptime": round(time.monotonic() - self.clock), "memory_mb": memory_mb(),
                "data_bytes": self.data_bytes(), "services": services}
        if owner:
            try:
                free = shutil.disk_usage(self.folder).free
            except OSError:
                free = None
            info |= {"addresses": self.addresses(), "free_bytes": free}
        return info
