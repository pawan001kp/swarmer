"""Loads .env and config/models.json. The JSON is re-read whenever it changes."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .team import Team, TeamError, overlay

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SETTINGS = {
    "max_tasks": 5,
    "max_calls_per_question": 14,
    "check_code": True,
    "history_messages": 8,
    "summarise_after": 14,
    "guest_daily_calls": 30,
    "tool_rounds": 5,
    "switch_after_seconds": 45,
}
REQUIRED_ROLES = ("planner", "easy", "coder", "thinker", "writer", "document", "research", "questioner",
                  "checker", "combiner", "private")


class ConfigError(Exception):
    pass


def load_env(path: Path) -> None:
    """Read KEY=value lines. Real environment variables win over the file."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        if value:
            os.environ.setdefault(key.strip(), value)


def validate(raw: dict) -> dict:
    problems = []
    if not isinstance(raw, dict) or not all(
            isinstance(raw.get(part, {}), dict) and all(isinstance(v, kind) for v in raw.get(part, {}).values())
            for part, kind in (("providers", dict), ("models", dict), ("roles", list), ("settings", object))):
        raise ConfigError("models.json must have providers, models and roles, written like the ones that came with Swarmer.")
    providers, models, roles = raw.get("providers", {}), raw.get("models", {}), raw.get("roles", {})
    for name, p in providers.items():
        if not p.get("base_url"):
            problems.append(f'provider "{name}" needs a base_url')
        if p.get("signup") and not str(p["signup"]).startswith("https://"):
            problems.append(f'provider "{name}": signup must start with https://')
    for name, m in models.items():
        if m.get("provider") not in providers:
            problems.append(f'model "{name}" uses unknown provider "{m.get("provider")}"')
        if not m.get("id"):
            problems.append(f'model "{name}" needs an id')
        if m.get("good_for") not in (None, "speed", "care"):
            problems.append(f'model "{name}": good_for can be "speed" or "care"')
    for role in REQUIRED_ROLES:
        if not roles.get(role):
            problems.append(f'role "{role}" needs at least one model')
    for role, names in roles.items():
        for n in names:
            if n not in models:
                problems.append(f'role "{role}" lists unknown model "{n}"')
    if problems:
        raise ConfigError("Problems in models.json:\n- " + "\n- ".join(problems))
    return raw


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or os.environ.get("SWARM_CONFIG") or ROOT / "config" / "models.json")
        self._stamp = None
        self._raw: dict = {}
        self._shipped: dict = {}
        self.team: Team | None = None  # what the owner added in Settings
        self.team_notes: list[str] = []
        self._team_stamp = None
        self.error: str | None = None
        self.saved_keys = dict  # replaced with DB.shared_keys: keys the owner saved in the browser
        self.refresh()
        if self.error:
            raise ConfigError(self.error)

    def use_team(self, folder: Path) -> None:
        self.team, self._team_stamp = Team(Path(folder) / "team.json"), None
        self.refresh()

    def refresh(self) -> None:
        """Pick up edits. A broken edit keeps the last good version running."""
        before = self._shipped
        self._refresh_shipped()
        stamp = self.team.stamp() if self.team else None
        if self._shipped is before and stamp == self._team_stamp and self._raw:
            return
        self._team_stamp, self._raw, self.team_notes = stamp, self._shipped, []
        if stamp:
            try:
                self._raw, self.team_notes = overlay(self._shipped, self.team.read())
            except (TeamError, TypeError, ValueError, AttributeError, KeyError) as e:
                self.team_notes = [str(e) if isinstance(e, TeamError) else "data/team.json can't be used, so what you added is off."]

    def _refresh_shipped(self) -> None:
        try:
            stamp = self.path.stat().st_mtime_ns
            if stamp == self._stamp:
                return
            self._stamp = stamp
            self._shipped = validate(json.loads(self.path.read_text(encoding="utf-8")))
            self.error = None
        except json.JSONDecodeError as e:
            self.error = f"models.json is not valid JSON (line {e.lineno}): {e.msg}"
        except UnicodeDecodeError:
            self.error = "models.json has to be saved as UTF-8 text."
        except (ConfigError, OSError) as e:
            self.error = str(e)
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as e:
            self.error = f"models.json could not be read ({type(e).__name__}). Compare it with the one that came with Swarmer."

    @property
    def providers(self) -> dict:
        return self._raw["providers"]

    @property
    def models(self) -> dict:
        return self._raw["models"]

    @property
    def roles(self) -> dict:
        return self._raw["roles"]

    @property
    def agents(self) -> dict:
        """Kinds of worker the owner added: name -> about, instructions, like, model."""
        return self._raw.get("agents", {})

    def backups(self, role: str) -> set:
        """Models on this computer that answer for a role only when nothing else can."""
        return self._raw.get("backups", {}).get(role, set())

    def setting(self, name: str):
        return self._raw.get("settings", {}).get(name, DEFAULT_SETTINGS[name])

    def base_url(self, provider: str) -> str | None:
        """Fill in ${NAME} parts. None means a needed value is missing."""
        url = self.providers[provider]["base_url"]
        for name in re.findall(r"\$\{(\w+)\}", url):
            value = os.environ.get(name)
            if not value:
                return None
            url = url.replace("${%s}" % name, value)
        return url.rstrip("/")

    def shared_key(self, provider: str) -> str | None:
        """The owner's key for everyone: saved in Settings, or else from .env. "" when no key is needed."""
        env = self.providers[provider].get("key_env")
        return (self.saved_keys().get(provider) or os.environ.get(env)) if env else ""

    def needs_key(self, provider: str) -> bool:
        return bool(self.providers[provider].get("key_env"))
