# Spin Cube — PlaytestBot demo game

The smallest possible Godot game used to prove PlaytestBot end to end.
The whole scene is built in code (`main.gd`): an orange 3D cube spins on
a floor and counts its rotations on a floating label.

The demo scenario (`scenario.json`, 12 seconds) drives it:

| Time | Action | Effect in the game |
|------|--------|--------------------|
| 1.0 s | `key` — `ui_accept` (InputMap action) | cube pulses |
| 2.0 s | `key` — `KEY_W` held for 1 s | cube tilts while held |
| 4.0 s | `screenshot` — `before-boost` | saves a PNG |
| 5.0 s | `call` — `boost()` | spin speed ×3 for 3 s |
| 6.5 s | `screenshot` — `after-boost` | saves a PNG |
| every 2 s | periodic capture | `frame_0001.png` … `frame_0006.png`, stitched into `playtest.mp4` |

## Run it

```bash
playtestbot run scenario.json --out report --godot /path/to/godot
```

(From this folder. `--godot` can be replaced by the `PLAYTESTBOT_GODOT`
environment variable or a `godot` on PATH.)

## Sample output

`sample-report/` holds the output of a real run on a headless Linux VM
(Godot 4.7.2, OpenGL/gl_compatibility on the llvmpipe software renderer,
on a shared CPU while other builds were running — **not** representative
of a real GPU machine): 190 frames over 12 s, average 17.78 FPS,
min 6.67 FPS, 1% low 6.71 FPS. An earlier run of the same scenario on
the same VM measured 394 frames at 32.97 FPS average — treat both as
"what this VM felt like at that moment", which is exactly the kind of
honesty PlaytestBot reports are built for. The worst dips cluster at
startup and around the boost + screenshot moments: on a software
renderer, saving a PNG is genuinely expensive, and the report shows it.
