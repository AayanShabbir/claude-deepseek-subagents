# claude-deepseek-subagents

A Claude Code `PreToolUse` hook that runs every `Agent` call on DeepSeek v4.1 Flash, while the main model stays on Claude.

Per call it:
1. refuses a brief without the delegation-brief-craft headers;
2. starts a headless Claude Code worker of the same agent type;
3. checks the matching Savant persona frame resolved;
4. returns the report through the deny reason (the UI shows it as a "hook error" starting with `DONE`).

## Simplest setup: terminal, no hook needed
Point Claude Code at the router and force subagents to Haiku. Subagents stay native and run on DeepSeek:

```sh
export ANTHROPIC_BASE_URL=http://127.0.0.1:3457
export CLAUDE_CODE_SUBAGENT_MODEL=haiku
export CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1
exec claude "$@"
```

The hook steps aside in such a session. It exists for the desktop app, which ignores the router.

## Needs (not included here)
- A local router on `127.0.0.1:3457` that sends any "haiku" model to DeepSeek (OpenCode Go).
- The `savant-native` plugin, for the brief gate and persona frames.

## Install
Copy `ds_hook.py` to `~/.claude/hooks/` and add to `~/.claude/settings.json`:

```json
{"hooks": {"PreToolUse": [{"matcher": "Agent|Workflow", "hooks": [
  {"type": "command", "command": "/usr/bin/python3 ~/.claude/hooks/ds_hook.py", "timeout": 1800}]}]}}
```

Check: `python3 test_ds_hook.py`

## Limits
- Workers run shell commands in an OS sandbox: writes only in the project and sibling workspace repos, network only to Savant.
- Sandboxed builds cannot download or unpack dependencies. Run `cargo fetch` (or the equivalent) outside first.
- Workers can read most files and can write to Savant knowledge.
- No background mode, follow-up messages, `fork`, `Workflow` or worktree isolation.
- Skills that run in their own subagent are not routed.
- Prompts and file contents go to OpenCode.
