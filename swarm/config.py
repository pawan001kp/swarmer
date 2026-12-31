"""Loads .env and config/models.json. The JSON is re-read whenever it changes."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SETTINGS = {
    "max_tasks": 5,
    "max_calls_per_question": 14,
    "check_code": True,
    "history_messages": 8,
    "summarise_after": 14,
    "guest_daily_calls": 30,
    "tool_rounds": 5,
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
    providers, models, roles = raw.get("providers", {}), raw.get("models", {}), raw.get("roles", {})
    for name, p in providers.items():
        if not p.get("base_url"):
            problems.append(f'provider "{name}" needs a base_url')
    for name, m in models.items():
        if m.get("provider") not in providers:
            problems.append(f'model "{name}" uses unknown provider "{m.get("provider")}"')
        if not m.get("id"):
            problems.append(f'model "{name}" needs an id')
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
        self.error: str | None = None
        self.refresh()
        if self.error:
            raise ConfigError(self.error)

    def refresh(self) -> None:
        """Pick up edits. A broken edit keeps the last good version running."""
        try:
            stamp = self.path.stat().st_mtime_ns
            if stamp == self._stamp:
                return
            self._stamp = stamp
            self._raw = validate(json.loads(self.path.read_text(encoding="utf-8")))
            self.error = None
        except json.JSONDecodeError as e:
            self.error = f"models.json is not valid JSON (line {e.lineno}): {e.msg}"
        except (ConfigError, OSError) as e:
            self.error = str(e)

    @property
    def providers(self) -> dict:
        return self._raw["providers"]

    @property
    def models(self) -> dict:
        return self._raw["models"]

    @property
    def roles(self) -> dict:
        return self._raw["roles"]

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
        env = self.providers[provider].get("key_env")
        return os.environ.get(env) if env else ""

    def needs_key(self, provider: str) -> bool:
        return bool(self.providers[provider].get("key_env"))
