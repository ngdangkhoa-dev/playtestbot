"""PlaytestBot command line: run / validate / report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .report import build_report
from .runner import RunError, run_scenario, write_scenario_echo
from .scenario import ScenarioError, load_scenario

EXIT_OK = 0
EXIT_VALIDATION = 1
EXIT_RUNTIME = 2


def _cmd_validate(args) -> int:
    try:
        scenario = load_scenario(args.scenario)
    except ScenarioError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return EXIT_VALIDATION
    project_dir = scenario.project_dir()
    problems = []
    if not project_dir.is_dir():
        problems.append(f"project directory not found: {project_dir}")
    elif not (project_dir / "project.godot").is_file():
        problems.append(f"no project.godot in {project_dir}")
    if problems:
        for problem in problems:
            print(f"INVALID: {problem}", file=sys.stderr)
        return EXIT_VALIDATION
    captures = 0
    if scenario.capture_every_s:
        captures = int(scenario.duration_s // scenario.capture_every_s)
    print(f"OK: {args.scenario}")
    print(f"  project        : {project_dir}")
    print(f"  scene          : {scenario.scene or '(project main scene)'}")
    print(f"  duration       : {scenario.duration_s:g}s")
    print(f"  actions        : {len(scenario.actions)}")
    print(f"  periodic shots : {captures} (every {scenario.capture_every_s}s)"
          if scenario.capture_every_s else "  periodic shots : none")
    print(f"  fps warn below : {scenario.fps_warn_below:g}")
    return EXIT_OK


def _cmd_run(args) -> int:
    try:
        scenario = load_scenario(args.scenario)
    except ScenarioError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return EXIT_VALIDATION
    out_dir = Path(args.out)
    try:
        meta = run_scenario(scenario, out_dir, godot=args.godot,
                            work_dir=args.work_dir, keep_work=args.keep_work)
    except RunError as exc:
        print(f"RUN FAILED: {exc}", file=sys.stderr)
        return EXIT_RUNTIME
    write_scenario_echo(scenario, out_dir)
    meta.update({
        "scenario": str(Path(args.scenario)),
        "duration_s": scenario.duration_s,
        "actions": len(scenario.actions),
    })
    (out_dir / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        summary = build_report(out_dir, scenario.fps_warn_below,
                               capture_every_s=scenario.capture_every_s,
                               extra_meta=meta)
    except (OSError, ValueError) as exc:
        print(f"REPORT FAILED: {exc}", file=sys.stderr)
        return EXIT_RUNTIME
    stats = summary["stats"]
    print(f"Done. {stats['frame_count']} frames over "
          f"{stats['duration_covered_s']}s — avg {stats['avg_fps']} FPS, "
          f"min {stats['min_fps']}, 1% low {stats['one_percent_low_fps']}, "
          f"{stats['pct_frames_below_warn']}% below {scenario.fps_warn_below:g} FPS.")
    print(f"Report: {out_dir / 'report.md'}")
    print(f"Summary: {out_dir / 'summary.json'}")
    print(f"Video: {summary['video']}")
    return EXIT_OK


def _cmd_report(args) -> int:
    raw_dir = Path(args.raw_dir)
    if not (raw_dir / "frames.csv").is_file():
        print(f"REPORT FAILED: no frames.csv in {raw_dir}", file=sys.stderr)
        return EXIT_RUNTIME
    fps_warn = args.fps_warn
    capture_every = None
    echo_path = raw_dir / "scenario_used.json"
    if echo_path.is_file():
        try:
            echo = json.loads(echo_path.read_text(encoding="utf-8"))
            if fps_warn is None:
                fps_warn = echo.get("fps_warn_below")
            capture_every = echo.get("capture_every_s")
        except (OSError, json.JSONDecodeError):
            pass
    if fps_warn is None:
        fps_warn = 30.0
    try:
        summary = build_report(raw_dir, float(fps_warn),
                               capture_every_s=capture_every)
    except (OSError, ValueError) as exc:
        print(f"REPORT FAILED: {exc}", file=sys.stderr)
        return EXIT_RUNTIME
    stats = summary["stats"]
    print(f"Report regenerated: {raw_dir / 'report.md'} "
          f"(avg {stats['avg_fps']} FPS over {stats['frame_count']} frames)")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="playtestbot",
        description="Scripted playtests with an FPS report for Godot games.")
    parser.add_argument("--version", action="version",
                        version=f"playtestbot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="check a scenario file")
    p_validate.add_argument("scenario")
    p_validate.set_defaults(func=_cmd_validate)

    p_run = sub.add_parser("run", help="run a scenario and build the report")
    p_run.add_argument("scenario")
    p_run.add_argument("--out", required=True, help="output directory for the report")
    p_run.add_argument("--godot", default=None,
                       help="path to the Godot binary (or set PLAYTESTBOT_GODOT)")
    p_run.add_argument("--work-dir", default=None,
                       help="where to copy the project (default: a temp directory)")
    p_run.add_argument("--keep-work", action="store_true",
                       help="keep the copied project after the run (debugging)")
    p_run.set_defaults(func=_cmd_run)

    p_report = sub.add_parser("report", help="rebuild a report from raw output")
    p_report.add_argument("raw_dir", help="directory containing frames.csv")
    p_report.add_argument("--fps-warn", type=float, default=None,
                          help="FPS warning threshold (default: from scenario_used.json, else 30)")
    p_report.set_defaults(func=_cmd_report)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
