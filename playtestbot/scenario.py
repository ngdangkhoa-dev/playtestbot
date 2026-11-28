"""Load and validate a PlaytestBot scenario file.

A scenario is a JSON document describing one scripted playtest:

    {
      "project": "path/to/godot-project",
      "scene": "res://main.tscn",          // optional
      "duration_s": 12,
      "capture_every_s": 2,                // optional
      "fps_warn_below": 30,                // optional, default 30
      "actions": [
        {"at_s": 1.0, "type": "key", "key": "ui_accept"},
        {"at_s": 2.0, "type": "key", "key": "KEY_W", "duration_s": 1.0},
        {"at_s": 5.0, "type": "call", "method": "boost", "args": []},
        {"at_s": 6.0, "type": "screenshot", "name": "after-boost"}
      ]
    }

Validation is strict on purpose: every problem is reported with the JSON
path of the offending item (e.g. ``actions[2].at_s``), and JSON syntax
errors carry the line number from the parser.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_DURATION_S = 120.0  # a playtest scenario is a short scripted probe
DEFAULT_FPS_WARN_BELOW = 30.0

_KEY_CODE_RE = re.compile(r"^KEY_[A-Z0-9_]+$")
_SCREENSHOT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_METHOD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_TOP_LEVEL_FIELDS = {"project", "scene", "duration_s", "capture_every_s", "fps_warn_below", "actions"}
_ACTION_FIELDS = {
    "key": {"at_s", "type", "key", "duration_s"},
    "call": {"at_s", "type", "method", "args"},
    "screenshot": {"at_s", "type", "name"},
}


class ScenarioError(ValueError):
    """Raised when a scenario file is invalid. Message names the bad item."""


@dataclass
class Action:
    at_s: float
    type: str
    key: str | None = None
    duration_s: float | None = None
    method: str | None = None
    args: list = field(default_factory=list)
    name: str | None = None

    @property
    def is_key_code(self) -> bool:
        return bool(self.key and _KEY_CODE_RE.match(self.key))


@dataclass
class Scenario:
    project: str
    duration_s: float
    scene: str | None = None
    capture_every_s: float | None = None
    fps_warn_below: float = DEFAULT_FPS_WARN_BELOW
    actions: list[Action] = field(default_factory=list)
    source_path: Path | None = None

    def project_dir(self) -> Path:
        """Resolve the project path (relative paths are relative to the
        scenario file's folder, falling back to the current directory)."""
        p = Path(self.project)
        if p.is_absolute():
            return p
        if self.source_path is not None:
            candidate = self.source_path.parent / p
            if candidate.exists():
                return candidate
        return p


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _fail(path: str, message: str):
    raise ScenarioError(f"{path}: {message}")


def load_scenario(path: str | Path) -> Scenario:
    """Read, parse and validate a scenario file. Raises ScenarioError."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ScenarioError(f"scenario file not found: {path}") from None
    except OSError as exc:
        raise ScenarioError(f"cannot read scenario file {path}: {exc}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScenarioError(
            f"{path}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from None
    scenario = validate_scenario(data)
    scenario.source_path = path
    return scenario


def validate_scenario(data) -> Scenario:
    if not isinstance(data, dict):
        _fail("$", f"scenario must be a JSON object, got {type(data).__name__}")

    unknown = sorted(set(data) - _TOP_LEVEL_FIELDS)
    if unknown:
        _fail("$", f"unknown field(s): {', '.join(unknown)} "
                   f"(allowed: {', '.join(sorted(_TOP_LEVEL_FIELDS))})")

    project = data.get("project")
    if project is None:
        _fail("project", "missing required field")
    if not isinstance(project, str) or not project.strip():
        _fail("project", f"must be a non-empty string path, got {project!r}")

    duration = data.get("duration_s")
    if duration is None:
        _fail("duration_s", "missing required field")
    if not _is_number(duration):
        _fail("duration_s", f"must be a number, got {duration!r}")
    if duration <= 0:
        _fail("duration_s", f"must be > 0, got {duration}")
    if duration > MAX_DURATION_S:
        _fail("duration_s", f"must be <= {MAX_DURATION_S:g} (PlaytestBot scenarios are "
                            f"short scripted probes), got {duration}")

    scene = data.get("scene")
    if scene is not None and (not isinstance(scene, str) or not scene.startswith("res://")):
        _fail("scene", f"must be a res:// path string, got {scene!r}")

    capture_every = data.get("capture_every_s")
    if capture_every is not None:
        if not _is_number(capture_every):
            _fail("capture_every_s", f"must be a number, got {capture_every!r}")
        if capture_every <= 0:
            _fail("capture_every_s", f"must be > 0, got {capture_every}")
        if capture_every > duration:
            _fail("capture_every_s", f"must be <= duration_s ({duration}), got {capture_every}")

    fps_warn = data.get("fps_warn_below", DEFAULT_FPS_WARN_BELOW)
    if not _is_number(fps_warn):
        _fail("fps_warn_below", f"must be a number, got {fps_warn!r}")
    if fps_warn <= 0:
        _fail("fps_warn_below", f"must be > 0, got {fps_warn}")

    raw_actions = data.get("actions", [])
    if not isinstance(raw_actions, list):
        _fail("actions", f"must be a list, got {type(raw_actions).__name__}")

    actions: list[Action] = []
    prev_at: float | None = None
    for i, raw in enumerate(raw_actions):
        base = f"actions[{i}]"
        if not isinstance(raw, dict):
            _fail(base, f"each action must be an object, got {type(raw).__name__}")
        atype = raw.get("type")
        if atype is None:
            _fail(f"{base}.type", "missing required field")
        if atype not in _ACTION_FIELDS:
            _fail(f"{base}.type", f"unknown action type {atype!r} "
                                  f"(allowed: {', '.join(sorted(_ACTION_FIELDS))})")
        extra = sorted(set(raw) - _ACTION_FIELDS[atype])
        if extra:
            _fail(base, f"unknown field(s) for a '{atype}' action: {', '.join(extra)}")

        at_s = raw.get("at_s")
        if at_s is None:
            _fail(f"{base}.at_s", "missing required field")
        if not _is_number(at_s):
            _fail(f"{base}.at_s", f"must be a number, got {at_s!r}")
        if at_s < 0:
            _fail(f"{base}.at_s", f"must be >= 0, got {at_s}")
        if at_s > duration:
            _fail(f"{base}.at_s", f"must be <= duration_s ({duration}), got {at_s}")
        if prev_at is not None and at_s < prev_at:
            _fail(f"{base}.at_s", f"actions must be in non-decreasing at_s order "
                                  f"(previous action is at {prev_at}, this one is at {at_s})")
        prev_at = at_s

        action = Action(at_s=float(at_s), type=atype)
        if atype == "key":
            key = raw.get("key")
            if key is None:
                _fail(f"{base}.key", "missing required field")
            if not isinstance(key, str) or not key.strip():
                _fail(f"{base}.key", f"must be a non-empty string, got {key!r}")
            if key.startswith("KEY_") and not _KEY_CODE_RE.match(key):
                _fail(f"{base}.key", f"malformed key code {key!r} "
                                     f"(expected e.g. KEY_W, KEY_SPACE, KEY_ENTER)")
            if any(ch.isspace() for ch in key):
                _fail(f"{base}.key", f"must not contain spaces, got {key!r}")
            action.key = key
            hold = raw.get("duration_s")
            if hold is not None:
                if not _is_number(hold):
                    _fail(f"{base}.duration_s", f"must be a number, got {hold!r}")
                if hold <= 0:
                    _fail(f"{base}.duration_s", f"must be > 0, got {hold}")
                if at_s + hold > duration:
                    _fail(f"{base}.duration_s", f"key hold would end at {at_s + hold}, "
                                                f"after duration_s ({duration})")
                action.duration_s = float(hold)
        elif atype == "call":
            method = raw.get("method")
            if method is None:
                _fail(f"{base}.method", "missing required field")
            if not isinstance(method, str) or not _METHOD_RE.match(method):
                _fail(f"{base}.method", f"must be a valid method name, got {method!r}")
            args = raw.get("args", [])
            if not isinstance(args, list):
                _fail(f"{base}.args", f"must be a list, got {type(args).__name__}")
            for j, arg in enumerate(args):
                if not (arg is None or isinstance(arg, (str, int, float, bool))):
                    _fail(f"{base}.args[{j}]", f"only scalar args are supported "
                                               f"(string/number/bool/null), got {type(arg).__name__}")
            action.method = method
            action.args = list(args)
        elif atype == "screenshot":
            name = raw.get("name")
            if name is None:
                _fail(f"{base}.name", "missing required field")
            if not isinstance(name, str) or not _SCREENSHOT_NAME_RE.match(name):
                _fail(f"{base}.name", f"must match [A-Za-z0-9][A-Za-z0-9_-]* "
                                      f"(it becomes a file name), got {name!r}")
            action.name = name
        actions.append(action)

    return Scenario(
        project=project,
        duration_s=float(duration),
        scene=scene,
        capture_every_s=float(capture_every) if capture_every is not None else None,
        fps_warn_below=float(fps_warn),
        actions=actions,
    )
