"""Tests for recovery_ladder. The tool decides only; nothing is executed."""

import json
import os

import pytest

import recovery_ladder as rl
from helpers import run_tool

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")

LADDER = {
    "cooldown_s": 60,
    "escalate_after_failures": 8,
    "steps": [
        {"action": "restart-agent", "after_failures": 2, "max_per_window": 2, "window_s": 3600},
        {"action": "reconnect", "after_failures": 4, "max_per_window": 1, "window_s": 3600},
        {"action": "reboot", "after_failures": 6, "max_per_window": 1, "enabled": False},
    ],
}


def run_sequence(results, ladder=LADDER, start=0, step_s=120, state=None):
    ladder = rl.load_ladder(ladder)
    state = state or rl.new_state()
    decisions = []
    for i, ok in enumerate(results):
        decision, state = rl.decide(ladder, state, ok, start + i * step_s)
        decisions.append(decision.get("action") or decision["decision"])
    return decisions, state


def test_escalates_in_order_and_skips_disabled_steps():
    decisions, state = run_sequence([False] * 10)
    assert decisions == ["wait", "restart-agent", "wait", "reconnect",
                         "wait", "wait", "wait", "escalate", "hold", "hold"]
    assert "reboot" not in state["episode_actions"]


def test_success_resets_the_episode():
    decisions, state = run_sequence([False, False, True, False, False])
    assert decisions == ["wait", "restart-agent", "ok", "wait", "restart-agent"]
    assert state["consecutive_failures"] == 2


def test_cooldown_blocks_back_to_back_actions():
    ladder = dict(LADDER, steps=[dict(LADDER["steps"][0], after_failures=1),
                                 dict(LADDER["steps"][1], after_failures=2)])
    decisions, _ = run_sequence([False, False, False], ladder=ladder, step_s=20)
    assert decisions == ["restart-agent", "wait", "wait"]  # 20 s and 40 s < 60 s cooldown
    decisions, _ = run_sequence([False, False], ladder=ladder, step_s=61)
    assert decisions == ["restart-agent", "reconnect"]


def test_exhausted_budget_escalates_instead_of_skipping_ahead():
    # restart-agent may run twice per hour; the third episode within the hour
    # must not jump to the more disruptive "reconnect".
    seq = [False, False, True] * 3
    decisions, _ = run_sequence(seq, step_s=61)
    assert decisions[-2] == "escalate"
    assert decisions.count("reconnect") == 0


def test_budget_window_expires():
    seq = [False, False, True] * 2
    _, state = run_sequence(seq, step_s=61)
    decisions, _ = run_sequence([False, False], start=10_000, step_s=61, state=state)
    assert decisions == ["wait", "restart-agent"]


@pytest.mark.parametrize("ladder,message", [
    ({}, "steps"),
    ({"steps": [{"after_failures": 1, "max_per_window": 1}]}, "no action"),
    ({"steps": [{"action": "a", "after_failures": 0, "max_per_window": 1}]}, "after_failures"),
    ({"steps": [{"action": "a", "after_failures": 1, "max_per_window": 0}]}, "max_per_window"),
    ({"steps": [{"action": "a", "after_failures": 3, "max_per_window": 1},
                {"action": "b", "after_failures": 2, "max_per_window": 1}]}, "decrease"),
    ({"steps": [{"action": "a", "after_failures": 1, "max_per_window": 1}] * 2}, "duplicate"),
    ({"steps": [], "cooldown_s": -1}, "cooldown_s"),
])
def test_invalid_ladders(ladder, message):
    with pytest.raises(rl.ConfigError) as exc:
        rl.load_ladder(ladder)
    assert message in str(exc.value)


def test_cli_with_state_file_and_probe_result(tmp_path):
    ladder = tmp_path / "ladder.json"
    ladder.write_text(json.dumps(LADDER))
    state = tmp_path / "state.json"
    probe = tmp_path / "probe.json"
    probe.write_text(json.dumps({"ok": False, "checks": []}))
    outputs = []
    for now in (0, 120):
        rc, decision = run_tool(rl, [str(ladder), str(state), "--probe-result", str(probe),
                                     "--now", str(now)])
        assert rc == 0
        outputs.append(decision)
    assert outputs[1] == {"consecutive_failures": 2, "decision": "act",
                          "action": "restart-agent", "reason": "threshold 2 reached"}
    saved = json.loads(state.read_text())
    assert saved["episode_actions"] == ["restart-agent"]
    rc, decision = run_tool(rl, [str(ladder), str(state), "--ok", "--now", "240"])
    assert decision["decision"] == "ok"


def test_cli_rejects_bad_probe_result(tmp_path, capsys):
    ladder = tmp_path / "ladder.json"
    ladder.write_text(json.dumps(LADDER))
    probe = tmp_path / "probe.json"
    probe.write_text("{}")
    rc, _ = run_tool(rl, [str(ladder), str(tmp_path / "s.json"), "--probe-result", str(probe)])
    assert rc == 2 and "boolean 'ok'" in capsys.readouterr().err


def test_example_ladder_is_valid_and_keeps_reboot_disabled():
    with open(os.path.join(EXAMPLES, "recovery-ladder.example.json")) as fh:
        ladder = rl.load_ladder(json.load(fh))
    reboot = [s for s in ladder["steps"] if s["action"] == "reboot"]
    assert reboot and reboot[0]["enabled"] is False
