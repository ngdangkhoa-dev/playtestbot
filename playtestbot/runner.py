"""Run a scenario: copy the project, inject the driver, run Godot.

The user's project is never modified. PlaytestBot copies it into a work
directory, adds the generated PlaytestDriver autoload to the copy, runs
Godot there with a hard timeout, and collects the raw output (frames.csv,
screenshots, driver metadata, the Godot log) into the output directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from .driver_gen import AUTOLOAD_NAME, DRIVER_FILENAME, generate_driver
from .scenario import Scenario

IMPORT_TIMEOUT_S = 120
RUN_GRACE_S = 60
RESOLUTION = "1280x720"

_IGNORE_NAMES = {".godot", ".git", ".undoai", "__pycache__"}


class RunError(RuntimeError):
    pass


def find_godot(explicit: str | None = None) -> str:
    candidate = explicit or os.environ.get("PLAYTESTBOT_GODOT") or shutil.which("godot")
    if not candidate:
        raise RunError(
            "Godot binary not found. Pass --godot <path>, set PLAYTESTBOT_GODOT, "
            "or put godot on PATH.")
    if not Path(candidate).is_file():
        raise RunError(f"Godot binary not found at: {candidate}")
    return candidate


def check_autoload_clash(project_godot_text: str) -> bool:
    """True if project.godot already defines an autoload with our name."""
    in_autoload = False
    for line in project_godot_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_autoload = stripped == "[autoload]"
            continue
        if in_autoload and re.match(rf"{AUTOLOAD_NAME}\s*=", stripped):
            return True
    return False


def inject_autoload(project_godot_text: str) -> str:
    """Return project.godot text with the PlaytestDriver autoload added."""
    entry = f'{AUTOLOAD_NAME}="*res://{DRIVER_FILENAME}"'
    lines = project_godot_text.splitlines()
    out: list[str] = []
    in_autoload = False
    inserted = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            if in_autoload and not inserted:
                out.append(entry)
                inserted = True
            in_autoload = stripped == "[autoload]"
        out.append(line)
    if in_autoload and not inserted:
        out.append(entry)
        inserted = True
    if not inserted:
        out += ["", "[autoload]", "", entry]
    return "\n".join(out) + "\n"


def _copy_project(project_dir: Path, dest: Path) -> None:
    def ignore(_dir, names):
        return [n for n in names if n in _IGNORE_NAMES]
    shutil.copytree(project_dir, dest, ignore=ignore)


def _run(cmd: list[str], timeout: int, env: dict | None = None,
         cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=cwd)


class _VirtualDisplay:
    """Start Xvfb directly (no shell wrapper) so the game can render.

    DYNO LAB's captures proved this pattern on headless Linux: a virtual
    X server gives Godot a real display to draw into, unlike the headless
    driver, which cannot produce real screenshots.
    """

    def __init__(self, resolution: str = RESOLUTION, log_path: Path | None = None):
        self._proc: subprocess.Popen | None = None
        self._resolution = resolution
        self._log_path = log_path
        self.display: str | None = None
        self.mode: str | None = None

    @staticmethod
    def _clear_stale_lock(number: int) -> None:
        """Remove an X lock file whose server is gone (empty lock, or the
        PID inside is dead). Locks left behind by crashed servers would
        otherwise make Xvfb refuse the display number forever."""
        lock = Path(f"/tmp/.X{number}-lock")
        if not lock.exists():
            return
        try:
            pid = int(lock.read_text(encoding="ascii").strip())
        except (ValueError, OSError):
            lock.unlink(missing_ok=True)  # unreadable/empty lock: stale
            return
        try:
            os.kill(pid, 0)
            return  # a live server owns this display
        except PermissionError:
            return  # alive, owned by another user
        except ProcessLookupError:
            lock.unlink(missing_ok=True)

    def __enter__(self) -> "_VirtualDisplay":
        xvfb = shutil.which("Xvfb")
        if xvfb is None:
            raise RunError(
                "no DISPLAY set and Xvfb not found; PlaytestBot needs a "
                "(virtual) display to render real frames and screenshots")
        import time
        log_fh = open(self._log_path, "wb") if self._log_path else subprocess.DEVNULL
        # Xvfb startup is retried until a deadline: on loaded machines its
        # xkbcomp helper intermittently fails ("Failed to compile keymap")
        # and the server exits at once; the next attempt usually succeeds.
        deadline = time.monotonic() + 240.0
        xdpyinfo = shutil.which("xdpyinfo")
        try:
            number = 99
            while time.monotonic() < deadline:
                socket = Path(f"/tmp/.X11-unix/X{number}")
                if not socket.exists():
                    self._clear_stale_lock(number)
                    self._proc = subprocess.Popen(
                        [xvfb, f":{number}", "-screen", "0", f"{self._resolution}x24"],
                        stdout=log_fh, stderr=log_fh)
                    for _ in range(30):
                        if socket.exists():
                            break
                        if self._proc.poll() is not None:
                            break
                        time.sleep(0.1)
                    # The socket file appears before the server is ready,
                    # and a server whose keyboard init fails dies just
                    # after creating it. Settle, confirm it is still alive,
                    # and probe a real connection when xdpyinfo exists.
                    if socket.exists() and self._proc.poll() is None:
                        time.sleep(1.0)
                    ready = socket.exists() and self._proc.poll() is None
                    if ready and xdpyinfo:
                        probe_env = dict(os.environ, DISPLAY=f":{number}")
                        try:
                            probe = subprocess.run(
                                [xdpyinfo, "-display", f":{number}"],
                                capture_output=True, timeout=10, env=probe_env)
                            ready = probe.returncode == 0
                        except (OSError, subprocess.TimeoutExpired):
                            ready = False
                    if ready:
                        self.display = f":{number}"
                        self.mode = f"Xvfb virtual display :{number}"
                        return self
                    self._stop()
                number = 99 + (number - 99 + 1) % 30
                time.sleep(0.3)
        finally:
            if log_fh is not subprocess.DEVNULL:
                log_fh.close()
        hint = f" (see {self._log_path})" if self._log_path else ""
        raise RunError(f"Xvfb failed to start after repeated attempts{hint}")

    def _stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def __exit__(self, *exc) -> None:
        self._stop()


def _run_game(cmd: list[str], run_timeout: int, env: dict,
              timed_out: bool) -> tuple[str, int | None, bool]:
    """Run Godot once; return (combined log, returncode, timed_out)."""
    try:
        proc = _run(cmd, timeout=run_timeout, env=env)
        return (proc.stdout or "") + (proc.stderr or ""), proc.returncode, timed_out
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        raw += f"\n[PlaytestBot] killed after {run_timeout}s timeout\n"
        return raw, None, True


def run_scenario(scenario: Scenario, out_dir: str | Path,
                 godot: str | None = None, work_dir: str | None = None,
                 keep_work: bool = False) -> dict:
    """Execute the scenario and return a dict of run metadata.

    Raw artifacts land in out_dir; report generation is a separate step
    (see report.build_report) so `playtestbot report` can redo it.
    """
    godot_bin = find_godot(godot)
    project_dir = scenario.project_dir()
    if not project_dir.is_dir():
        raise RunError(f"project directory not found: {project_dir}")
    project_godot = project_dir / "project.godot"
    if not project_godot.is_file():
        raise RunError(f"no project.godot in {project_dir} — not a Godot project")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if work_dir:
        work_root = Path(work_dir)
        work_root.mkdir(parents=True, exist_ok=True)
        cleanup = False
    else:
        work_root = Path(tempfile.mkdtemp(prefix="playtestbot-"))
        cleanup = not keep_work
    copy_dir = work_root / "project"

    meta: dict = {
        "scenario": str(scenario.source_path) if scenario.source_path else None,
        "project": str(project_dir),
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        if copy_dir.exists():
            shutil.rmtree(copy_dir)  # leftover from an earlier run in this work dir
        _copy_project(project_dir, copy_dir)
        text = (copy_dir / "project.godot").read_text(encoding="utf-8")
        if check_autoload_clash(text):
            raise RunError(
                f"the project already defines an autoload named {AUTOLOAD_NAME!r}; "
                "PlaytestBot refuses to overwrite it. Rename that autoload and retry.")
        (copy_dir / DRIVER_FILENAME).write_text(
            generate_driver(scenario), encoding="utf-8")
        (copy_dir / "project.godot").write_text(inject_autoload(text), encoding="utf-8")

        # Import step (headless is fine; it only processes resources).
        try:
            imp = _run([godot_bin, "--headless", "--path", str(copy_dir), "--import"],
                       timeout=IMPORT_TIMEOUT_S)
            (out_dir / "godot-import.log").write_text(
                (imp.stdout or "") + (imp.stderr or ""), encoding="utf-8")
        except subprocess.TimeoutExpired:
            raise RunError(f"Godot import step timed out after {IMPORT_TIMEOUT_S}s") from None

        # Run step. Rendering needs a display: use the real one if present,
        # else start Xvfb (the pattern proven on headless Linux boxes),
        # else fail honestly — the headless driver cannot produce real
        # screenshots.
        env = dict(os.environ)
        env["PLAYTESTBOT_OUT"] = str(out_dir.resolve())
        cmd = [godot_bin, "--path", str(copy_dir), "--resolution", RESOLUTION]
        if scenario.scene:
            cmd.append(scenario.scene)

        run_timeout = int(scenario.duration_s) + RUN_GRACE_S
        timed_out = False
        log = returncode = None
        provided_display = os.environ.get("PLAYTESTBOT_DISPLAY") or env.get("DISPLAY")
        if provided_display:
            # A display provided by the environment (the user's desktop,
            # or a CI-provided X server): use it as-is.
            env["DISPLAY"] = provided_display
            meta["display_mode"] = f"provided display {provided_display}"
            log, returncode, timed_out = _run_game(
                cmd, run_timeout, env, timed_out)
        else:
            # First choice: xvfb-run managing the virtual server (the
            # pattern DYNO LAB's captures proved on headless Linux). Some
            # sandboxes refuse to exec the xvfb-run shell script at all —
            # then fall back to driving the Xvfb binary directly.
            xvfb_run = shutil.which("xvfb-run")
            if xvfb_run:
                wrapped = [xvfb_run, "-a", "-s",
                           f"-screen 0 {RESOLUTION}x24"] + cmd
                try:
                    log, returncode, timed_out = _run_game(
                        wrapped, run_timeout, env, timed_out)
                    meta["display_mode"] = "xvfb-run (virtual X server)"
                except PermissionError:
                    log = None
            if log is None:
                with _VirtualDisplay(log_path=out_dir / "xvfb.log") as display:
                    env["DISPLAY"] = display.display
                    meta["display_mode"] = display.mode
                    log, returncode, timed_out = _run_game(
                        cmd, run_timeout, env, timed_out)
        (out_dir / "godot-run.log").write_text(log, encoding="utf-8")
        meta["godot_returncode"] = returncode
        meta["timed_out"] = timed_out

        # Surface the renderer line Godot itself prints (e.g. the Vulkan
        # adapter name) so the report can state what actually rendered.
        for line in log.splitlines():
            if "Vulkan API" in line or "OpenGL API" in line:
                meta["renderer_line"] = line.strip()
                break

        if timed_out:
            raise RunError(
                f"Godot run timed out after {run_timeout}s and was killed; "
                f"see {out_dir / 'godot-run.log'}")
        if not (out_dir / "frames.csv").is_file():
            raise RunError(
                "the run produced no frames.csv — the game may have failed to "
                f"start; see {out_dir / 'godot-run.log'}")
        if returncode not in (0, None):
            meta["warning"] = f"godot exited with code {returncode} (output was still collected)"
        return meta
    finally:
        if cleanup:
            shutil.rmtree(work_root, ignore_errors=True)


def write_scenario_echo(scenario: Scenario, out_dir: Path) -> None:
    data = {
        "project": scenario.project,
        "scene": scenario.scene,
        "duration_s": scenario.duration_s,
        "capture_every_s": scenario.capture_every_s,
        "fps_warn_below": scenario.fps_warn_below,
        "actions": [
            {"at_s": a.at_s, "type": a.type, "key": a.key,
             "duration_s": a.duration_s, "method": a.method,
             "args": a.args, "name": a.name}
            for a in scenario.actions
        ],
    }
    (out_dir / "scenario_used.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
