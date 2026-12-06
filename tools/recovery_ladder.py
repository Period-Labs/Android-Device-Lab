#!/usr/bin/env python3
"""Decide the next recovery step from probe results, without executing it.

A recovery ladder is an ordered list of increasingly disruptive actions
(for example: restart an agent, reconnect Wi-Fi, restart the hotspot). The
owner defines the ladder in a JSON file; this tool only decides which
action is due and records the decision in a state file. The caller (an
owner-approved wrapper script) executes the action. This keeps all
state-changing commands outside the tool and makes the escalation policy
testable.

Policy, in order:
  1. A passing probe resets the failure episode and returns "ok".
  2. While the global cooldown after the last action runs, return "wait".
  3. Among enabled steps whose `after_failures` threshold is reached and
     that have not run in this episode, pick the first (least disruptive).
     If its `max_per_window` budget is used up, do not skip ahead to a more
     disruptive step: return "escalate" (notify the owner) instead.
  4. When every enabled step has run and the episode still fails after
     `escalate_after_failures`, return "escalate" once per episode, then
     "hold".
Disabled steps (`"enabled": false`) are never chosen. Keep steps that need
explicit owner approval (for example a reboot) disabled until the owner has
approved them for unattended use.

Input: a probe result (`connectivity_probe.py` JSON with an "ok" field) or
--ok / --fail. Output: one JSON decision. The state file is replaced
atomically and should live in private local storage.

Exit status: 0 decision made, 2 invalid configuration or state.
"""

import argparse
import json
import os
import sys
import tempfile
import time

DECISIONS = ("ok", "wait", "act", "escalate", "hold")


class ConfigError(ValueError):
    pass


def load_ladder(data):
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise ConfigError("ladder must be an object with a 'steps' list")
    steps, seen, last = [], set(), 0
    for i, raw in enumerate(data["steps"]):
        step = dict(raw)
        action = step.get("action")
        if not action or not isinstance(action, str):
            raise ConfigError("step %d has no action" % i)
        if action in seen:
            raise ConfigError("duplicate action %r" % action)
        seen.add(action)
        for key, minimum in (("after_failures", 1), ("max_per_window", 1)):
            if not isinstance(step.get(key), int) or step[key] < minimum:
                raise ConfigError("step %r: %s must be an integer >= %d" % (action, key, minimum))
        if step["after_failures"] < last:
            raise ConfigError("step %r: thresholds must not decrease" % action)
        last = step["after_failures"]
        step.setdefault("window_s", 86400)
        step.setdefault("enabled", True)
        steps.append(step)
    cooldown = data.get("cooldown_s", 300)
    escalate_after = data.get("escalate_after_failures", last + 1 if steps else 1)
    if not isinstance(cooldown, (int, float)) or cooldown < 0:
        raise ConfigError("cooldown_s must be a non-negative number")
    if not isinstance(escalate_after, int) or escalate_after < 1:
        raise ConfigError("escalate_after_failures must be a positive integer")
    return {"steps": steps, "cooldown_s": cooldown, "escalate_after_failures": escalate_after}


def new_state():
    return {"consecutive_failures": 0, "episode_actions": [], "escalated": False,
            "last_action_at": None, "history": []}


def decide(ladder, state, probe_ok, now):
    """Return (decision dict, new state). Pure function apart from inputs."""
    state = json.loads(json.dumps(state))  # copy
    if probe_ok:
        state.update(consecutive_failures=0, episode_actions=[], escalated=False)
        return {"decision": "ok", "reason": "probe passed"}, state
    state["consecutive_failures"] += 1
    failures = state["consecutive_failures"]
    base = {"consecutive_failures": failures}
    last = state["last_action_at"]
    if last is not None and now - last < ladder["cooldown_s"]:
        return dict(base, decision="wait", reason="cooldown after last action"), state

    for step in ladder["steps"]:
        if not step["enabled"] or step["action"] in state["episode_actions"]:
            continue
        if failures < step["after_failures"]:
            return dict(base, decision="wait",
                        reason="next step %s at %d failures" % (step["action"],
                                                                step["after_failures"])), state
        recent = [h for h in state["history"]
                  if h["action"] == step["action"] and now - h["at"] < step["window_s"]]
        if len(recent) >= step["max_per_window"]:
            return _escalate(state, base, "budget for %s exhausted" % step["action"])
        state["episode_actions"].append(step["action"])
        state["history"].append({"action": step["action"], "at": now})
        state["last_action_at"] = now
        return dict(base, decision="act", action=step["action"],
                    reason="threshold %d reached" % step["after_failures"]), state

    if failures >= ladder["escalate_after_failures"]:
        return _escalate(state, base, "all enabled steps tried")
    return dict(base, decision="wait", reason="waiting for escalation threshold"), state


def _escalate(state, base, reason):
    if state["escalated"]:
        return dict(base, decision="hold", reason=reason + "; owner already notified"), state
    state["escalated"] = True
    return dict(base, decision="escalate", reason=reason), state


def prune_history(state, ladder, now):
    longest = max([s["window_s"] for s in ladder["steps"]] or [0])
    state["history"] = [h for h in state["history"] if now - h["at"] < longest]
    return state


def write_state(path, state):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".ladder-state-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("ladder", help="JSON ladder definition")
    p.add_argument("state", help="JSON state file (created if missing)")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--probe-result", help="connectivity_probe.py JSON output file")
    src.add_argument("--ok", action="store_true", help="the probe passed")
    src.add_argument("--fail", action="store_true", help="the probe failed")
    p.add_argument("--now", type=float, help="current time in epoch seconds (testing)")
    args = p.parse_args(argv)
    now = time.time() if args.now is None else args.now
    try:
        with open(args.ladder, encoding="utf-8") as fh:
            ladder = load_ladder(json.load(fh))
        if os.path.exists(args.state):
            with open(args.state, encoding="utf-8") as fh:
                state = dict(new_state(), **json.load(fh))
        else:
            state = new_state()
        if args.probe_result:
            with open(args.probe_result, encoding="utf-8") as fh:
                probe = json.load(fh)
            if not isinstance(probe.get("ok"), bool):
                raise ConfigError("probe result has no boolean 'ok' field")
            probe_ok = probe["ok"]
        else:
            probe_ok = args.ok
        decision, state = decide(ladder, state, probe_ok, now)
        write_state(args.state, prune_history(state, ladder, now))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    json.dump(decision, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
