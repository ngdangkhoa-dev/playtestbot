"""PlaytestBot tests — no Godot required.

Covers scenario validation, GDScript driver generation, the report
math on synthetic CSV data with hand-computed expectations, and the
project.godot autoload helpers.
"""

import json

import pytest

from playtestbot.driver_gen import generate_driver
from playtestbot.report import Frame, compute_stats, find_dips, load_frames, sparkline
from playtestbot.runner import check_autoload_clash, inject_autoload
from playtestbot.scenario import Action, Scenario, ScenarioError, load_scenario, validate_scenario


# ---------------------------------------------------------------- validation

def valid_data(**overrides):
    data = {
        "project": "some/game",
        "duration_s": 10,
        "actions": [{"at_s": 1.0, "type": "key", "key": "ui_accept"}],
    }
    data.update(overrides)
    return data


def test_valid_scenario_passes():
    sc = validate_scenario(valid_data())
    assert sc.project == "some/game"
    assert sc.duration_s == 10.0
    assert sc.fps_warn_below == 30.0
    assert len(sc.actions) == 1


def test_missing_project_field():
    data = valid_data()
    del data["project"]
    with pytest.raises(ScenarioError, match=r"project"):
        validate_scenario(data)


def test_missing_duration():
    data = valid_data()
    del data["duration_s"]
    with pytest.raises(ScenarioError, match=r"duration_s"):
        validate_scenario(data)


def test_negative_duration():
    with pytest.raises(ScenarioError, match=r"duration_s"):
        validate_scenario(valid_data(duration_s=-5))


def test_unknown_top_level_field():
    with pytest.raises(ScenarioError, match=r"bogus"):
        validate_scenario(valid_data(bogus=1))


def test_unknown_action_type():
    with pytest.raises(ScenarioError, match=r"actions\[0\]\.type.*unknown action type"):
        validate_scenario(valid_data(actions=[{"at_s": 1, "type": "teleport"}]))


def test_key_action_missing_key():
    with pytest.raises(ScenarioError, match=r"actions\[0\]\.key"):
        validate_scenario(valid_data(actions=[{"at_s": 1, "type": "key"}]))


def test_negative_at_s():
    with pytest.raises(ScenarioError, match=r"actions\[0\]\.at_s"):
        validate_scenario(valid_data(
            actions=[{"at_s": -1, "type": "screenshot", "name": "x"}]))


def test_at_s_after_duration():
    with pytest.raises(ScenarioError, match=r"at_s.*duration_s"):
        validate_scenario(valid_data(
            actions=[{"at_s": 11, "type": "screenshot", "name": "x"}]))


def test_actions_out_of_order():
    with pytest.raises(ScenarioError, match=r"non-decreasing"):
        validate_scenario(valid_data(actions=[
            {"at_s": 5, "type": "screenshot", "name": "a"},
            {"at_s": 2, "type": "screenshot", "name": "b"},
        ]))


def test_malformed_key_code():
    with pytest.raises(ScenarioError, match=r"malformed key code"):
        validate_scenario(valid_data(
            actions=[{"at_s": 1, "type": "key", "key": "KEY_w"}]))


def test_bad_screenshot_name():
    with pytest.raises(ScenarioError, match=r"actions\[0\]\.name"):
        validate_scenario(valid_data(
            actions=[{"at_s": 1, "type": "screenshot", "name": "my shot!"}]))


def test_call_args_must_be_scalars():
    with pytest.raises(ScenarioError, match=r"args\[0\]"):
        validate_scenario(valid_data(
            actions=[{"at_s": 1, "type": "call", "method": "boost", "args": [[1, 2]]}]))


def test_json_syntax_error_reports_line(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{\n  "project": "x",\n  oops\n}\n', encoding="utf-8")
    with pytest.raises(ScenarioError, match=r"line 3"):
        load_scenario(path)


def test_load_scenario_roundtrip(tmp_path):
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(valid_data()), encoding="utf-8")
    sc = load_scenario(path)
    assert sc.source_path == path


# ------------------------------------------------------------- driver output

def make_scenario(actions, **kwargs):
    return Scenario(project="game", duration_s=12.0, actions=actions, **kwargs)


def test_driver_contains_action_key_step():
    gd = generate_driver(make_scenario([Action(at_s=1.0, type="key", key="ui_accept")]))
    assert '"kind": "key_action"' in gd
    assert '"action": "ui_accept"' in gd
    assert "InputEventAction" in gd
    assert "Input.parse_input_event" in gd


def test_driver_contains_key_code_step():
    gd = generate_driver(make_scenario(
        [Action(at_s=2.0, type="key", key="KEY_W", duration_s=1.5)]))
    assert '"kind": "key_code"' in gd
    assert '"keycode": KEY_W' in gd
    assert '"hold": 1.5' in gd
    assert "InputEventKey" in gd


def test_driver_contains_call_step_with_args():
    gd = generate_driver(make_scenario(
        [Action(at_s=5.0, type="call", method="boost", args=[2, "fast", True, None])]))
    assert '"kind": "call"' in gd
    assert '"method": "boost"' in gd
    assert '"args": [2, "fast", true, null]' in gd
    assert "callv" in gd


def test_driver_contains_screenshot_step_and_csv_header():
    gd = generate_driver(make_scenario(
        [Action(at_s=6.0, type="screenshot", name="after-boost")]))
    assert '"kind": "screenshot"' in gd
    assert '"name": "after-boost"' in gd
    assert "time_s,fps,frame_time_ms" in gd
    assert "save_png" in gd
    assert "PLAYTESTBOT_DONE" in gd


def test_driver_capture_interval():
    gd = generate_driver(make_scenario([], capture_every_s=2.0))
    assert "CAPTURE_EVERY_S := 2.0" in gd
    assert "frame_%04d" in gd


def test_driver_string_arg_escaping():
    gd = generate_driver(make_scenario(
        [Action(at_s=1.0, type="call", method="say", args=['he said "hi"\n'])]))
    assert '"args": ["he said \\"hi\\"\\n"]' in gd


# ------------------------------------------------------------------- report

def make_frames(specs):
    """specs: list of fps values; times accumulate from frame times."""
    frames = []
    t = 0.0
    for fps in specs:
        ms = 1000.0 / fps
        frames.append(Frame(time_s=t, fps=fps, frame_time_ms=ms))
        t += ms / 1000.0
    return frames


def test_stats_hand_computed():
    # frame times 10,10,10,30 ms -> fps 100,100,100,33.33
    frames = [Frame(0.00, 100.0, 10.0), Frame(0.01, 100.0, 10.0),
              Frame(0.02, 100.0, 10.0), Frame(0.03, 33.33, 30.0)]
    stats = compute_stats(frames, fps_warn_below=50.0)
    assert stats["frame_count"] == 4
    assert stats["avg_fps"] == pytest.approx(66.67, abs=0.01)   # 1000 / mean(15ms)
    assert stats["min_fps"] == pytest.approx(33.33, abs=0.01)   # 1000 / 30ms
    assert stats["one_percent_low_fps"] == pytest.approx(33.33, abs=0.01)
    assert stats["frames_below_warn"] == 1
    assert stats["pct_frames_below_warn"] == 25.0


def test_stats_one_percent_low_uses_worst_one_percent():
    # 200 frames: 198 at 10ms (100fps), 2 at 50ms (20fps).
    # worst 1% = ceil(200*0.01) = 2 frames -> the two 50ms ones -> 20 fps.
    frames = make_frames([100.0] * 198 + [20.0] * 2)
    stats = compute_stats(frames, fps_warn_below=30.0)
    assert stats["one_percent_low_fps"] == pytest.approx(20.0, abs=0.01)
    assert stats["frames_below_warn"] == 2
    assert stats["pct_frames_below_warn"] == 1.0


def test_find_dips_segments():
    frames = make_frames([60, 60, 20, 20, 20, 60, 60, 10, 60])
    dips = find_dips(frames, fps_warn_below=30.0)
    assert len(dips) == 2
    longest = dips[0]
    assert longest["frames"] == 3
    assert longest["min_fps"] == 20.0
    assert longest["start_s"] == pytest.approx(frames[2].time_s, abs=0.001)
    assert dips[1]["frames"] == 1
    assert dips[1]["min_fps"] == 10.0


def test_find_dips_none_when_smooth():
    frames = make_frames([60] * 30)
    assert find_dips(frames, fps_warn_below=30.0) == []


def test_sparkline_length_and_flat():
    frames = make_frames([60] * 120)
    line = sparkline(frames, width=60)
    assert len(line) == 60
    assert len(set(line)) == 1  # flat line when fps never changes


def test_load_frames_csv(tmp_path):
    path = tmp_path / "frames.csv"
    path.write_text("time_s,fps,frame_time_ms\n0.000,60.00,16.667\n0.017,59.88,16.700\n",
                    encoding="utf-8")
    frames = load_frames(path)
    assert len(frames) == 2
    assert frames[1].frame_time_ms == pytest.approx(16.7)


# --------------------------------------------------------- project.godot aid

BASE_GODOT = """config_version=5

[application]

config/name="Demo"
"""


def test_no_clash_on_plain_project():
    assert check_autoload_clash(BASE_GODOT) is False


def test_clash_detected():
    text = BASE_GODOT + '\n[autoload]\n\nPlaytestDriver="*res://other.gd"\n'
    assert check_autoload_clash(text) is True


def test_inject_appends_section_when_missing():
    out = inject_autoload(BASE_GODOT)
    assert "[autoload]" in out
    assert 'PlaytestDriver="*res://playtest_driver.gd"' in out
    assert check_autoload_clash(out) is True


def test_inject_into_existing_autoload_section():
    text = BASE_GODOT + '\n[autoload]\n\nOther="*res://other.gd"\n\n[display]\n'
    out = inject_autoload(text)
    auto_block = out.split("[autoload]")[1].split("[display]")[0]
    assert 'PlaytestDriver="*res://playtest_driver.gd"' in auto_block
    assert 'Other="*res://other.gd"' in auto_block


# ------------------------------------------------------------ Xvfb lock care

def test_stale_x_lock_with_dead_pid_is_cleared():
    import os
    from pathlib import Path
    from playtestbot.runner import _VirtualDisplay
    lock = Path("/tmp/.X987-lock")
    lock.write_text("999999\n", encoding="ascii")  # a PID that cannot be alive
    try:
        _VirtualDisplay._clear_stale_lock(987)
        assert not lock.exists()
    finally:
        lock.unlink(missing_ok=True)


def test_live_x_lock_is_kept():
    import os
    from pathlib import Path
    from playtestbot.runner import _VirtualDisplay
    lock = Path("/tmp/.X987-lock")
    lock.write_text(f"{os.getpid()}\n", encoding="ascii")  # this test process lives
    try:
        _VirtualDisplay._clear_stale_lock(987)
        assert lock.exists()
    finally:
        lock.unlink(missing_ok=True)
