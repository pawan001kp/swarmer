"""What the owner adds in Settings: AI services, models and agents. It lives in data/team.json, so updates never touch it.

config/models.json is what comes with Swarmer. This file is laid over it: a model added here joins the jobs it was
given, and an agent added here is a new kind of worker the planner can choose. An entry that no longer fits, because
an update removed what it points to, is skipped and named in `notes`. It never stops the server.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

import httpx

JOBS = ("easy", "coder", "thinker", "writer", "document", "research", "planner", "questioner", "checker", "combiner")
WORKERS = JOBS[:6]
STAFF = {  # how the Team page introduces everyone: title, what they do
    "planner": ("Manager", "Reads the question, decides who should answer and splits big work into parts."),
    "coder": ("Programmer", "Writes and fixes code."),
    "thinker": ("Strategist", "Handles planning, design, maths and hard logic."),
    "writer": ("Writer", "Writes explanations, emails and summaries."),
    "document": ("Document writer", "Writes long reports, proposals and assignments."),
    "research": ("Researcher", "Looks things up on the web and in your files."),
    "easy": ("Assistant", "Answers small, simple questions quickly."),
    "questioner": ("Critic", "Questions your plan before you commit to it."),
    "checker": ("Reviewer", "Checks the work of someone else, never their own."),
    "combiner": ("Editor", "Joins the finished parts into one answer."),
}
MOST = {"providers": 20, "models": 100, "agents": 20}
HOME = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                         "::1/128", "fc00::/7")]  # 100.64/10 is Tailscale


class TeamError(ValueError):
    """Something the owner typed can't be used. The text is shown to them."""


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")


def one_line(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most].strip()


def is_home(host: str) -> bool:
    """This computer or the home network, where plain http is fine."""
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in net for net in HOME if net.version == address.version)


def check_address(text: str) -> str:
    url = text.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname or "", parts.port
        _ = httpx.URL(url).host  # what it can't read would fail in the middle of a question
    except (ValueError, httpx.InvalidURL):
        raise TeamError("That address doesn't look right.")
    if parts.scheme not in ("http", "https") or not host or re.search(r"[\s$]", url):
        raise TeamError("The address has to start with https:// and usually ends in /v1.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise TeamError("Leave keys and passwords out of the address. The key gets its own box.")
    if parts.scheme == "http" and not is_home(host):
        raise TeamError("Use https:// for services on the internet, so your key and questions can't be read on the way.")
    return url.removesuffix("/chat/completions").removesuffix("/models")


class Team:
    def __init__(self, path: Path):
        self.path, self.lock = Path(path), threading.Lock()

    def stamp(self):
        try:
            s = self.path.stat()
            return s.st_mtime_ns, s.st_size
        except OSError:
            return None

    def read(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError, RecursionError):
            raise TeamError("data/team.json can't be read, so the models and agents you added are off. Fix the file, or delete it to start again.")
        if not isinstance(raw, dict) or not all(
                isinstance(raw.get(part, {}), dict) and all(isinstance(v, dict) for v in raw.get(part, {}).values()) for part in MOST):
            raise TeamError("data/team.json isn't written the way Swarmer writes it, so the models and agents you added are off.")
        return {**{part: raw.get(part, {}) for part in MOST}, "parts": raw.get("parts")}

    def change(self, edit) -> None:
        """Read, edit, write. A half-written file can't happen, and two changes can't undo each other."""
        with self.lock:
            team = self.read()
            edit(team)
            for part, most in MOST.items():
                if len(team[part]) > most:
                    raise TeamError(f"That's more than {most} {part}. Remove one first.")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            new = self.path.with_suffix(".new")
            new.write_text(json.dumps(team, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.chmod(new, 0o600)
            os.replace(new, self.path)


def overlay(base: dict, team: dict) -> tuple[dict, list[str]]:
    """models.json with the owner's additions. Never changes `base`, and never fails because of one bad entry."""
    notes = []
    providers, models = dict(base["providers"]), dict(base["models"])
    roles, agents = {r: list(names) for r, names in base["roles"].items()}, {}
    for name, p in team["providers"].items():
        try:
            if name in base["providers"]:
                raise TeamError("a service with this name came with an update")
            providers[name] = {
                "label": one_line(p.get("label"), 40) or name, "base_url": check_address(str(p.get("base_url"))),
                "key_env": f"SWARM_KEY_{name.upper().replace('-', '_')}" if p.get("needs_key", True) else None,
                "parallel": 3, "private": bool(p.get("private")), "timeout": 600 if not p.get("needs_key", True) else 120,
                "added": True, "why": "You added this service.",
                **({"limit_field": "max_completion_tokens"} if urlsplit(str(p.get("base_url"))).hostname == "api.openai.com" else {})}
        except TeamError as e:
            notes.append(f"{name}: {e}")
    for name, m in team["models"].items():
        if name in base["models"] or m.get("provider") not in providers or not isinstance(m.get("id"), str) or not m["id"]:
            notes.append(f"{m.get('name') or name}: its service isn't there any more, so it's skipped.")
            continue
        models[name] = {"provider": m["provider"], "id": m["id"], "name": one_line(m.get("name"), 60) or m["id"], "added": True}
        if m.get("good_for") in ("speed", "care"):
            models[name]["good_for"] = m["good_for"]
        if m.get("tools") is False:
            models[name]["tools"] = False
        if m.get("backup"):  # a model on this computer is slow, so it gets short answers and plenty of time
            models[name].update(backup=True, max_tokens=1500, switch_after_seconds=600)
        for job in m.get("jobs") if isinstance(m.get("jobs"), list) else []:
            if job in JOBS and name not in roles.get(job, [name]):
                roles[job].insert(0 if m.get("first") else len(roles[job]), name)
        if providers[m["provider"]].get("private"):
            roles["private"].append(name)
    for name, a in team["agents"].items():
        like = a.get("like") if a.get("like") in JOBS else "thinker"
        if name in roles or slug(name) != name or not one_line(a.get("about"), 200):
            notes.append(f"{name}: this name or description can't be used, so the agent is skipped.")
            continue
        favourite = [a["model"]] if isinstance(a.get("model"), str) and a["model"] in models else []
        if a.get("model") and not favourite:
            notes.append(f"{name}: its own model isn't there any more, so it uses the usual ones.")
        roles[name] = list(dict.fromkeys([*favourite, *roles[like]]))
        agents[name] = {"about": one_line(a["about"], 200), "instructions": str(a.get("instructions") or "").strip()[:4000],
                        "like": like, "model": favourite[0] if favourite else None}
    # Not for planning or checking: a small model does both badly, and without them one model simply answers.
    backups = {}
    for name in [n for n, m in models.items() if m.get("backup")]:
        for role in roles:
            if role not in ("planner", "checker", "private") and name not in roles[role]:
                roles[role].append(name)
                backups.setdefault(role, set()).add(name)
                # The same model may be in models.json too. It steps back with its twin.
                backups[role].update(n for n in roles[role] if (models[n]["provider"], models[n]["id"]) == (models[name]["provider"], models[name]["id"])
                                     and n in base["models"])
    settings = dict(base.get("settings", {}))
    if isinstance(team.get("parts"), int) and not isinstance(team["parts"], bool):
        settings["max_tasks"] = min(8, max(2, team["parts"]))
        # Room for each part, a check or a second try for each, the plan and the combining.
        settings["max_calls_per_question"] = max(int(settings.get("max_calls_per_question", 14)), 2 * settings["max_tasks"] + 4)
    return {**base, "providers": providers, "models": models, "roles": roles, "agents": agents, "backups": backups, "settings": settings}, notes
