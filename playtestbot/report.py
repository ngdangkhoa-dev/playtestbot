"""Turn raw playtest output (frames.csv + screenshots) into a report.

Pure functions over the CSV so they can be unit-tested without Godot:

- load_frames: parse (time_s, fps, frame_time_ms) rows.
- compute_stats: average FPS, min FPS, 1% low, % of frames under the
  warning threshold. Averages are computed from frame times
  (avg FPS = 1000 / mean(frame_time_ms)), not by averaging per-frame FPS.
- find_dips: contiguous runs of frames under the warning threshold.
- sparkline: a block-character FPS-over-time chart for the Markdown report.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_BLOCKS = "▁▂▃▄▅▆▇█"


@dataclass
class Frame:
    time_s: float
    fps: float
    frame_time_ms: float


def load_frames(csv_path: str | Path) -> list[Frame]:
    frames: list[Frame] = []
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or "frame_time_ms" not in reader.fieldnames:
            raise ValueError(f"{csv_path}: missing header 'time_s,fps,frame_time_ms'")
        for row in reader:
            try:
                frames.append(Frame(
                    time_s=float(row["time_s"]),
                    fps=float(row["fps"]),
                    frame_time_ms=float(row["frame_time_ms"]),
                ))
            except (TypeError, ValueError):
                continue  # skip a torn final line rather than fail the report
    if not frames:
        raise ValueError(f"{csv_path}: no frame rows found")
    return frames


def compute_stats(frames: list[Frame], fps_warn_below: float) -> dict:
    times = [f.frame_time_ms for f in frames]
    n = len(times)
    mean_ms = sum(times) / n
    worst_count = max(1, math.ceil(n * 0.01))
    worst = sorted(times, reverse=True)[:worst_count]
    worst_mean_ms = sum(worst) / len(worst)
    under = sum(1 for f in frames if f.fps < fps_warn_below)
    return {
        "frame_count": n,
        "duration_covered_s": round(frames[-1].time_s, 3),
        "avg_fps": round(1000.0 / mean_ms, 2) if mean_ms > 0 else 0.0,
        "min_fps": round(1000.0 / max(times), 2) if max(times) > 0 else 0.0,
        "one_percent_low_fps": round(1000.0 / worst_mean_ms, 2) if worst_mean_ms > 0 else 0.0,
        "mean_frame_time_ms": round(mean_ms, 3),
        "worst_frame_time_ms": round(max(times), 3),
        "fps_warn_below": fps_warn_below,
        "frames_below_warn": under,
        "pct_frames_below_warn": round(100.0 * under / n, 2),
    }


def find_dips(frames: list[Frame], fps_warn_below: float, top: int = 3) -> list[dict]:
    """Contiguous runs of frames below the warning FPS, longest first."""
    segments: list[dict] = []
    start: int | None = None
    for i, frame in enumerate(frames):
        if frame.fps < fps_warn_below:
            if start is None:
                start = i
        else:
            if start is not None:
                segments.append(_segment(frames, start, i - 1))
                start = None
    if start is not None:
        segments.append(_segment(frames, start, len(frames) - 1))
    segments.sort(key=lambda s: s["duration_s"], reverse=True)
    return segments[:top]


def _segment(frames: list[Frame], first: int, last: int) -> dict:
    start_t = frames[first].time_s
    end_t = frames[last].time_s + frames[last].frame_time_ms / 1000.0
    return {
        "start_s": round(start_t, 3),
        "end_s": round(end_t, 3),
        "duration_s": round(end_t - start_t, 3),
        "min_fps": round(min(f.fps for f in frames[first:last + 1]), 2),
        "frames": last - first + 1,
    }


def sparkline(frames: list[Frame], width: int = 60) -> str:
    """Average FPS per time bucket, drawn with block characters."""
    if not frames:
        return ""
    t_end = frames[-1].time_s
    if t_end <= 0:
        t_end = 1.0
    buckets: list[list[float]] = [[] for _ in range(width)]
    for f in frames:
        idx = min(width - 1, int(f.time_s / t_end * width))
        buckets[idx].append(f.fps)
    values = []
    last_value = frames[0].fps
    for bucket in buckets:
        if bucket:
            last_value = sum(bucket) / len(bucket)
        values.append(last_value)
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return _BLOCKS[3] * width
    chars = []
    for v in values:
        level = int((v - lo) / (hi - lo) * (len(_BLOCKS) - 1))
        chars.append(_BLOCKS[level])
    return "".join(chars)


def list_screenshots(raw_dir: Path) -> list[dict]:
    shots = []
    for png in sorted(raw_dir.glob("*.png")):
        shots.append({"file": png.name, "size_bytes": png.stat().st_size})
    return shots


def make_video(raw_dir: Path, capture_every_s: float | None) -> str | None:
    """Stitch the periodic frame_%04d.png captures into playtest.mp4.

    Returns a note: the video file name on success, or the reason it was
    skipped. Explicit screenshot actions are not part of the sequence.
    """
    frames = sorted(raw_dir.glob("frame_*.png"))
    if capture_every_s is None:
        return "skipped: scenario has no capture_every_s, so there is no periodic frame sequence"
    if len(frames) < 2:
        return "skipped: fewer than 2 periodic captures"
    if shutil.which("ffmpeg") is None:
        return "skipped: ffmpeg not found on PATH"
    out = raw_dir / "playtest.mp4"
    cmd = [
        "ffmpeg", "-y",
        "-framerate", f"{1.0 / capture_every_s:.6f}",
        "-i", str(raw_dir / "frame_%04d.png"),
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"skipped: ffmpeg failed to run ({exc})"
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or "").strip().splitlines()
        reason = tail[-1] if tail else "unknown error"
        return f"skipped: ffmpeg exited {proc.returncode} ({reason})"
    return out.name


def build_report(raw_dir: str | Path, fps_warn_below: float,
                 capture_every_s: float | None = None,
                 extra_meta: dict | None = None) -> dict:
    """Generate report.md + summary.json inside raw_dir. Returns summary."""
    raw_dir = Path(raw_dir)
    frames = load_frames(raw_dir / "frames.csv")
    stats = compute_stats(frames, fps_warn_below)
    dips = find_dips(frames, fps_warn_below)
    shots = list_screenshots(raw_dir)
    video = make_video(raw_dir, capture_every_s)

    meta: dict = {}
    for name in ("run_meta.json", "driver_meta.json"):
        meta_path = raw_dir / name
        if meta_path.exists():
            try:
                meta.update(json.loads(meta_path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
    if extra_meta:
        meta.update(extra_meta)

    summary = {
        "stats": stats,
        "worst_dips": dips,
        "screenshots": shots,
        "video": video,
        "meta": meta,
        "sparkline": sparkline(frames),
    }
    (raw_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (raw_dir / "report.md").write_text(
        _render_markdown(summary), encoding="utf-8")
    return summary


def _render_markdown(summary: dict) -> str:
    s = summary["stats"]
    meta = summary["meta"]
    lines = [
        "# PlaytestBot report",
        "",
    ]
    if meta:
        lines += ["## Run", ""]
        for key in ("scenario", "project", "godot_version", "os",
                    "rendering_driver", "rendering_method", "display_mode",
                    "started_at"):
            if key in meta:
                lines.append(f"- **{key}**: {meta[key]}")
        lines.append("")
    lines += [
        "## FPS summary",
        "",
        f"- Frames recorded: **{s['frame_count']}** over {s['duration_covered_s']} s",
        f"- Average FPS: **{s['avg_fps']}**",
        f"- Minimum FPS: **{s['min_fps']}**",
        f"- 1% low FPS: **{s['one_percent_low_fps']}**",
        f"- Mean frame time: {s['mean_frame_time_ms']} ms "
        f"(worst single frame: {s['worst_frame_time_ms']} ms)",
        f"- Frames below {s['fps_warn_below']:g} FPS: {s['frames_below_warn']} "
        f"({s['pct_frames_below_warn']}%)",
        "",
        "FPS over time (each character is one time bucket, scaled between the "
        "lowest and highest bucket average):",
        "",
        "```",
        summary["sparkline"],
        "```",
        "",
        "## Worst FPS dips",
        "",
    ]
    if summary["worst_dips"]:
        lines.append("| # | Start (s) | End (s) | Duration (s) | Min FPS | Frames |")
        lines.append("|---|-----------|---------|--------------|---------|--------|")
        for i, dip in enumerate(summary["worst_dips"], 1):
            lines.append(f"| {i} | {dip['start_s']} | {dip['end_s']} | "
                         f"{dip['duration_s']} | {dip['min_fps']} | {dip['frames']} |")
    else:
        lines.append(f"No frames dropped below {s['fps_warn_below']:g} FPS.")
    lines += ["", "## Screenshots", ""]
    if summary["screenshots"]:
        for shot in summary["screenshots"]:
            lines.append(f"- `{shot['file']}` ({shot['size_bytes']} bytes)")
    else:
        lines.append("No screenshots were captured.")
    lines += ["", "## Video", "", f"- {summary['video']}", ""]
    lines += [
        "---",
        "Generated by PlaytestBot. FPS figures are per-frame measurements "
        "(1000 / frame_time_ms) recorded by the in-game driver; averages are "
        "computed from frame times. Numbers describe the machine that ran "
        "the test only.",
        "",
    ]
    return "\n".join(lines)
