"""Checks the paths that must refuse without starting a worker. Run: python3 test_ds_hook.py"""
import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ds_hook.py")


def call(tool, tool_input, **env):
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True, timeout=30,
                       input=json.dumps({"tool_name": tool, "tool_input": tool_input}),
                       env={**os.environ, **env})
    return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None


bare = call("Agent", {"subagent_type": "savant-native:savant-engineer", "prompt": "fix the bug"})
assert bare["permissionDecision"] == "deny" and "ENGINEER ADAPTER" in bare["permissionDecisionReason"]
assert "brief-gate" in call("Agent", {"subagent_type": "general-purpose", "prompt": "hi"})["permissionDecisionReason"]
assert "fork" in call("Agent", {"subagent_type": "fork", "prompt": "x"})["permissionDecisionReason"]
assert "Workflow" in call("Workflow", {})["permissionDecisionReason"]
assert "crashed" in call("Agent", {"subagent_type": "general-purpose"})["permissionDecisionReason"]
assert call("Agent", {"prompt": "x"}, DS_WORKER="1") is None
print("PASS")
