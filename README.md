# PlaytestBot 🎮

**Scripted playtests with an FPS report for Godot games.**

You write a small JSON scenario — press this key at 2 s, call `boost()`
at 5 s, screenshot at 6.5 s — and PlaytestBot plays your game for you:
it copies the project, injects a generated driver autoload, runs Godot
for real, records **every frame time**, and hands you a report with
average/min/1%-low FPS, the worst FPS dips with timestamps, the
screenshots, and a stitched video of the run.

No more "it felt laggy, somewhere in the middle". Now it's: *dip #2,
5.0–5.8 s, min 9.09 FPS, right when the boost fired* — with a picture.

## Why

Solo devs and small teams playtest by hand, on their own machine, and
ship on vibes. PlaytestBot makes the boring part repeatable: the same
scripted run, on any machine, producing numbers you can compare between
builds. It was born inside the DYNO LAB project, where "the boss" kept
rejecting builds on feel — the fix was to measure, on rails, every time.

## Install

```bash
pip install .
playtestbot --version
```

Python 3.9+, standard library only. You also need a Godot 4 binary
(pass `--godot`, set `PLAYTESTBOT_GODOT`, or have `godot` on PATH).
Video stitching uses `ffmpeg` if present (optional).

## Quick start

`scenario.json`:

```json
{
  "project": "path/to/your-godot-project",
  "duration_s": 12,
  "capture_every_s": 2,
  "fps_warn_below": 30,
  "actions": [
    {"at_s": 1.0, "type": "key", "key": "ui_accept"},
    {"at_s": 2.0, "type": "key", "key": "KEY_W", "duration_s": 1.0},
    {"at_s": 4.0, "type": "screenshot", "name": "before-boost"},
    {"at_s": 5.0, "type": "call", "method": "boost", "args": []},
    {"at_s": 6.5, "type": "screenshot", "name": "after-boost"}
  ]
}
```

```bash
playtestbot validate scenario.json          # check it before running
playtestbot run scenario.json --out report  # play it, measure it, report it
playtestbot report report/                  # rebuild report.md from raw output
```

### Actions

| Type | Fields | What it does |
|------|--------|--------------|
| `key` | `key`, optional `duration_s` | Presses an input. `key` is an InputMap action name (`"ui_accept"`) or a physical key code (`"KEY_W"`, `"KEY_SPACE"`). Held for `duration_s` (default 0.1 s). |
| `call` | `method`, `args` | Calls a method on the main scene's root node, e.g. `boost()`. Scalar args only. If the method doesn't exist, the run log says so. |
| `screenshot` | `name` | Saves the viewport as `<name>.png` at that moment. |

Plus `capture_every_s` for periodic captures (`frame_0001.png`, …),
which are stitched into `playtest.mp4` when ffmpeg is available.
Scenarios are validated strictly — a bad field names itself
(`actions[2].at_s: actions must be in non-decreasing at_s order`),
so you fix the file, not your afternoon.

### The report

`report/` contains:

- `report.md` — FPS summary (average, min, 1% low, % of frames below
  your warning threshold), a text sparkline of FPS over time, the top-3
  worst dips with start/end/duration, screenshot list, video status.
- `summary.json` — the same numbers, machine-readable.
- `frames.csv` — every frame: `time_s,fps,frame_time_ms`.
- the screenshots, `playtest.mp4` (if ffmpeg was found), the Godot
  logs, and `scenario_used.json`.

FPS figures are per-frame measurements (1000 / frame_time_ms) recorded
by the in-game driver; averages are computed from frame times, the way
frame-time analysis is supposed to work. The report also records what
actually rendered (Godot version, rendering driver/method from the
game itself), because numbers without a machine context are how
benchmarks lie.

## How it works

1. Your project is **copied** to a work directory — the original is
   never touched.
2. A `PlaytestDriver` autoload is generated from the scenario and added
   to the copy. If your project already has an autoload with that name,
   PlaytestBot refuses instead of overwriting it.
3. Godot imports the copy, then runs it for real (not `--headless` —
   headless can't render honest frames or screenshots). On a headless
   Linux box it uses, in order: a display you provide (`DISPLAY` or
   `PLAYTESTBOT_DISPLAY`, e.g. from CI), `xvfb-run`, or an Xvfb server
   it starts and babysits itself.
4. The driver executes the actions on one clock, logs every frame to
   CSV, saves the screenshots, and quits at `duration_s`. The run is
   hard-capped (duration + 60 s) — a hung game is killed and reported,
   never left running.
5. The report is generated from the raw output; `playtestbot report`
   can regenerate it later, byte-identical.

## Demo

`examples/spin-cube/` is a complete, tiny Godot game (a spinning cube
that counts rotations) plus the scenario above. Its `sample-report/`
is real output from a headless Linux VM using the llvmpipe **software**
renderer on a shared CPU: 190 frames over 12 s, 17.78 FPS average,
1% low 6.71 FPS. An earlier run of the same scenario measured 32.97 FPS
average. Both are honest; neither says anything about your GPU —
which is the point of running the bot on the machine you ship for.

## Honest limitations

- Scenarios are capped at 120 s: PlaytestBot is a scripted probe, not
  a soak tester.
- `call` targets the main scene's root node only, with scalar args.
- One game at a time, one machine at a time; no cloud, no telemetry,
  no accounts.
- On heavily loaded shared machines, starting the virtual display can
  take a while; the runner retries rather than giving up, and says so
  in `xvfb.log`.
- FPS numbers describe the machine that ran the test. Software
  rendering (llvmpipe) numbers describe llvmpipe, not your players.

## Tiếng Việt

PlaytestBot là bot chơi thử game Godot theo kịch bản: bạn viết một file
JSON mô tả "giây 2 bấm phím này, giây 5 gọi hàm kia, giây 6.5 chụp ảnh",
bot tự chép project, cài driver, chạy game thật, ghi lại thời gian từng
khung hình rồi xuất báo cáo FPS (trung bình / thấp nhất / 1% low), các
đoạn tụt FPS nặng nhất kèm mốc giờ, ảnh chụp và video ghép từ ảnh định
kỳ. Project gốc không bao giờ bị đụng vào; game treo quá giờ là bị kill
và báo cáo rõ ràng. Demo đầy đủ nằm ở `examples/spin-cube/` kèm báo cáo
mẫu đo thật trên máy ảo không GPU.

## License

MIT © 2026 Nguyen Dang Khoa / K-tech
