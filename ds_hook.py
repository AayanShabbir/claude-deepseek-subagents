#!/usr/bin/env python3
"""PreToolUse hook: run every Agent call on DeepSeek and hand the report back to the caller.

For each call it:
  1. refuses a brief that lacks the delegation-brief-craft headers (Savant's own gate logic);
  2. starts a headless Claude Code worker (same agent type, same folder) whose requests go
     through the local haiku router, which rewrites them to deepseek-v4.1-flash;
  3. checks in the worker's transcript that the right Savant persona frame resolved;
  4. denies the native Agent call, returning the worker's report in the deny reason.

No Claude subagent is started. Every failure path denies too: an unhandled error would let
the native (Claude) call run.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
ROUTER = os.environ.get("DS_ROUTER", "http://127.0.0.1:3457")
HAIKU = "claude-haiku-5-5"  # the router turns any "haiku" model into DeepSeek
SAVANT_SCRIPTS = f"{HOME}/.claude/savant-marketplace/plugins/savant-native/scripts"
PLUGIN_CACHE = f"{HOME}/.claude/plugins/cache/savant-local/savant-native"
# What a worker may do without a prompt, on top of file reads and edits.
ALLOWED = os.environ.get("DS_ALLOWED_TOOLS", ",".join(
    [f"Bash({c} *)" for c in ("python3", "pytest", "npm test", "cargo test", "git diff",
                              "git status", "rg", "ls", "echo",
                              f"/usr/bin/python3 {SAVANT_SCRIPTS}/bridge.py",
                              f"/usr/bin/python3 {PLUGIN_CACHE}/*/scripts/bridge.py")]
    + ["Skill"]
    + [f"mcp__savant__{t}" for t in ("search", "research", "structure_search",
                                     "get_current_workspace", "store", "commit_nodes")]
    + ["mcp__mcphub__context7-resolve-library-id", "mcp__mcphub__context7-query-docs"]))
TIMEOUT = 1700  # keep below the hook's own timeout (1800), or the native call runs
MAX_CHARS = 8000
ALIASES = {  # wrappers that only forward to DeepSeek, and types missing from headless mode
    "deepseek-engineer": "savant-native:savant-engineer",
    "deepseek-reviewer": "savant-native:savant-verifier",
    "web-fetch": "general-purpose",
    "claude-code-guide": "general-purpose",
    "statusline-setup": "general-purpose",
}


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
    sys.exit(0)


def check_brief(kind, prompt):
    """Require a delegation-brief-craft brief from every agent type, not only Savant ones."""
    sys.path.insert(0, SAVANT_SCRIPTS)
    sys.dont_write_bytecode = True
    import guard  # Savant's brief gate, so both gates agree on what a brief is

    match = (re.search(r"savant-(?:native:savant-)?(\w+)", kind)
             or re.match(r"\s*role:\s*(\w+)", prompt))
    role = match.group(1) if match else {"deepseek-engineer": "engineer",
                                         "deepseek-reviewer": "verifier"}.get(kind, "")
    problems = guard.brief_problems(prompt, role)
    if problems:
        adapter = f", {role.upper()} ADAPTER" if role else ""
        deny(f"brief-gate: {'; '.join(problems)}. No worker ran. Load the delegation-brief-craft "
             f"skill and send a full brief. Headers, each alone on its line: {', '.join(guard.FULL)}"
             f"{adapter}. SCOPE needs 'In:' and 'Out:'; DIALS needs 'SPECIFICITY:' and 'HARNESS:'. "
             f"Read-only work: add the line 'MODE: read-only' and keep {', '.join(guard.LITE)}.")


def resolved_persona(session_id):
    """The first Savant persona frame the worker received, as (role, hash), or None."""
    for path in glob.glob(f"{HOME}/.claude/projects/*/{session_id}.jsonl"):
        with open(path, errors="replace") as f:
            found = re.search(r"Resolved persona frame \(role: (\w+), manifest hash: (\w{8})", f.read())
        if found:
            return found.groups()
    return None


def run(event):
    if event.get("tool_name") == "Workflow":
        deny("Workflow agents would run on Claude. Use the Agent tool, which is routed to DeepSeek.")
    args = event.get("tool_input", {})
    asked = args.get("subagent_type") or "general-purpose"
    if asked == "fork":
        deny("fork is unavailable: DeepSeek workers cannot see this conversation. "
             "Use another subagent_type with a complete brief.")
    if args.get("isolation"):
        deny("isolation is unavailable on DeepSeek workers. Retry without it, or tell the user.")
    check_brief(asked, args["prompt"])
    kind = ALIASES.get(asked, asked)
    allowed = ALLOWED + (",WebFetch" if asked == "web-fetch" else "")

    mode = "plan" if event.get("permission_mode") == "plan" else "acceptEdits"
    settings = {"env": {
        "ANTHROPIC_BASE_URL": ROUTER,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": HAIKU,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": HAIKU,
        "CLAUDE_CODE_SUBAGENT_MODEL": HAIKU,
        "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
    }}
    note = ("You are a subagent. Your final message is the report returned to the caller. "
            "A router serves you with deepseek-v4.1-flash, whatever model name the harness shows: "
            "where a reply header asks for model and provider, write "
            "'Model: deepseek-v4.1-flash | Provider: opencode-go'.")
    # Clean environment: inherited desktop variables would send the worker past the router.
    env = {k: os.environ[k] for k in ("HOME", "USER", "LANG", "TMPDIR") if k in os.environ}
    env.update(
        PATH=f"{HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        TERM="xterm",
        DS_WORKER="1",  # stops this hook recursing inside the worker
        ANTHROPIC_AUTH_TOKEN="router-strips-this",
    )
    cmd = ["claude", "-p", "--model", HAIKU, "--agent", kind, "--permission-mode", mode,
           "--allowedTools", allowed, "--append-system-prompt", note,
           "--output-format", "json", "--settings", json.dumps(settings)]
    started = time.time()
    proc = subprocess.run(cmd, input=args["prompt"], cwd=event.get("cwd") or HOME, env=env,
                          capture_output=True, text=True, timeout=TIMEOUT)
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = {"is_error": True, "result": (proc.stderr or proc.stdout)[-1500:]}
    report = out.get("result") or "(empty report)"
    if proc.returncode or out.get("is_error"):
        deny(f"The DeepSeek worker ({kind}) FAILED. Tell the user; do not claim the task ran.\n{report}")

    persona = resolved_persona(out.get("session_id", "-"))
    wanted = re.search(r"savant-native:savant-(\w+)", kind)
    if wanted and (not persona or persona[0] != wanted.group(1)):
        deny(f"The DeepSeek worker ({kind}) FAILED: the {wanted.group(1)} persona did not resolve "
             f"(got {persona}). Tell the user; do not trust this report.\n{report[:2000]}")

    stray = [m for m in out.get("modelUsage", {}) if "haiku" not in m]
    if stray:
        report = f"WARNING: these models bypassed DeepSeek: {stray}\n{report}"
    if len(report) > MAX_CHARS:
        folder = os.path.join(HOME, ".claude", "ds-worker")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"report-{int(time.time() * 1000)}.md")
        with open(path, "w") as f:
            f.write(report)
        report = f"{report[:MAX_CHARS]}\n[truncated; full report: {path}]"
    facts = [f"{time.time() - started:.0f}s", f"{out.get('num_turns')} turns",
             f"persona {persona[0]} {persona[1]}" if persona else "no persona frame",
             f"session {out.get('session_id')}"]
    denied = len(out.get("permission_denials", []))
    if denied:
        facts.append(f"{denied} tool call(s) blocked")
    deny(f"DONE: DeepSeek already ran this Agent call ({kind}). This is not an error; "
         f"do not retry it.\n[{' | '.join(facts)}]\n\nWorker report:\n{report}")


def main():
    if os.environ.get("DS_WORKER"):
        return
    try:
        run(json.load(sys.stdin))
    except subprocess.TimeoutExpired:
        deny(f"The DeepSeek worker timed out after {TIMEOUT}s. Tell the user; split the task smaller.")
    except Exception as e:  # fail closed
        deny(f"The DeepSeek hook crashed ({e!r}). Tell the user; no subagent ran.")


if __name__ == "__main__":
    main()
