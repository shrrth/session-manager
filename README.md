# Claude Code Session Manager

[한국어](./README.ko.md)

A small CLI for managing Claude Code session files — the JSONL transcripts that live under `~/.claude/projects/<encoded-cwd>/<uuid>.jsonl`.

It lets you list every session as a table, attach memos and aliases, back up sessions to an external directory, and delete sessions you no longer need. A companion subagent (`session-manager`) wraps the CLI so you can drive it in natural language from any Claude Code conversation.

## Features

- **List** all sessions as a sortable table with project path, size, mtime, message count, and a preview of the first user prompt.
- **Interactive TUI** — full-screen curses table with arrow-key navigation and one-key actions for memo, rename, backup, delete, and filter (`tui` subcommand).
- **Annotate** any session with a memo and/or alias (stored in `~/.claude/session-manager-meta.json`; the original JSONL files are never modified).
- **Show Claude Code's `/rename` name** — if a running session was named via Claude Code's `/rename` command, that name is read from `~/.claude/sessions/<pid>.json` and shown in a `CC NAME` column. The column is hidden when no session has one. (Note: these sidecars typically only exist for active processes — terminated sessions usually fall back to their alias/memo.)
- **Look up** a session by full UUID, an unambiguous short prefix, or its alias.
- **Back up** one session, all sessions, or a project-filtered subset to any directory you choose. Each backup includes a `<sid>.info.json` sidecar with cwd, mtime, alias, memo, and first-prompt snapshot — so the backup is self-describing.
- **Delete** a session jsonl file (with `--dry-run` and an explicit `--yes` requirement to prevent accidents).

## Layout

```
session-manager/
├── session_manager.py            # the CLI
├── agents/session-manager.md     # subagent definition (install into ~/.claude/agents/)
├── README.md / README.ko.md
├── .gitignore
└── .claude/settings.json         # project permission allowlist
```

External state the CLI touches:

| Path | Role |
|---|---|
| `~/.claude/projects/<enc-cwd>/<uuid>.jsonl` | source session files (read / delete) |
| `~/.claude/sessions/<pid>.json` | Claude Code's per-process sidecar; read-only — supplies the `CC NAME` (`/rename`) value |
| `~/.claude/session-manager-meta.json` | aliases & memos (auto-created) |
| `~/.claude/session-backups/<timestamp>/` | default backup destination |
| `~/.claude/agents/session-manager.md` | subagent definition |

## Setup

Requires Python 3.9+. Standard library only.

```sh
python3 /path/to/session_manager.py --help
```

To enable the natural-language subagent, copy (or symlink) the bundled definition into your Claude Code agents directory:

```sh
mkdir -p ~/.claude/agents
cp agents/session-manager.md ~/.claude/agents/
# or, to keep it tracked by this repo:
ln -s "$PWD/agents/session-manager.md" ~/.claude/agents/session-manager.md
```

The subagent will be available in any new Claude Code conversation.

## Commands

```sh
# Listing
python3 session_manager.py list                 # full table
python3 session_manager.py list --wide          # wider columns
python3 session_manager.py list --fast          # skip jsonl parsing (no first-prompt / msg-count)
python3 session_manager.py list --json          # machine-readable
python3 session_manager.py list --project speed # filter by cwd / project-dir substring

# Inspecting one session
python3 session_manager.py show <session_id|prefix|alias>

# Annotating
python3 session_manager.py memo   <id> "<text>"     # set or replace
python3 session_manager.py memo   <id> --clear      # remove
python3 session_manager.py rename <id> "<alias>"    # set or replace alias
python3 session_manager.py rename <id> --clear      # remove alias

# Backing up
python3 session_manager.py backup <id>                                  # one session, default dest
python3 session_manager.py backup --all       --dest ~/Desktop/bk       # everything
python3 session_manager.py backup --project speed-kino --dest /tmp/bk
python3 session_manager.py backup --all --dry-run                       # preview
python3 session_manager.py backup --all --force                         # overwrite existing

# Deleting (always preview first)
python3 session_manager.py delete <id> --dry-run
python3 session_manager.py delete <id> --yes

# Interactive TUI (run in your real terminal, NOT inside Claude Code's chat)
python3 session_manager.py tui
python3 session_manager.py tui --filter speed-kino   # start with a filter applied
```

## Interactive TUI

The `tui` subcommand opens a full-screen curses table you can drive with the keyboard. Run it in a real terminal — not inside the Claude Code chat window, where curses won't render. It refuses to start when stdin/stdout is not a TTY.

### Keys

| Key | Action |
|---|---|
| `↑` `↓` / `j` `k` | move selection |
| `PgUp` `PgDn` / Space | page up / down |
| `Home` / `g` | jump to top (`g` also re-scans sessions) |
| `End` / `G` | jump to bottom |
| `Enter` / `v` | open detail modal for the selected session |
| `m` | edit memo (empty input clears it) |
| `r` | edit alias (empty input clears it) |
| `M` | clear memo (with y/N confirmation) |
| `R` | clear alias (with y/N confirmation) |
| `b` | back up the selected session (prompts for destination dir) |
| `d` | delete the selected session jsonl (with y/N confirmation) |
| `/` | apply a filter substring (matches across id/alias/memo/cwd/first-prompt) |
| `q` / `Esc` | quit |

### Notes

- Standard library only — uses `curses` and `unicodedata` (the latter for accurate East-Asian-Wide width handling, so Korean memos and prompts align correctly).
- Column layout adapts to terminal width: `PROJECT`, `ALIAS`, and `MEMO` are dropped first when narrow.
- Mutations (memo/rename/clear/delete/backup) update the in-memory table immediately. Press `g` to force a re-scan from disk.

## Natural-language usage (via subagent)

In any Claude Code conversation:

- "Show me the session list" → `list`
- "Show only speed-kino sessions" → `list --project speed-kino`
- "Add memo 'refactoring in progress' to session a4d754ea" → `memo a4d754ea "refactoring in progress"`
- "Rename a4d754ea to lotto-analysis" → `rename a4d754ea "lotto-analysis"`
- "Back up everything in speed-kino to ~/Desktop/bk" → `backup --project speed-kino --dest ~/Desktop/bk`
- "Delete session 8034f51e" → dry-run → confirm → `--yes`

The subagent always runs the destructive `delete --yes` only after explicit confirmation in the same turn.

## Design notes

- **The session UUID filename is not changed.** Claude Code uses it to resume sessions. `rename` therefore stores an alias in the meta file rather than touching the filesystem.
- **Backups are file copies, not exports.** The original `.jsonl` is preserved byte-for-byte (`shutil.copy2` keeps mtime). Pair it with the sidecar `info.json` to know where it came from and what was annotated.
- **First-prompt extraction skips noise.** Slash-command pseudo-prompts (`/clear`, `/model`, `<local-command-stdout>`, etc.) are filtered so the table shows the real first user message.
- **Ambiguous prefixes are reported, not crashed.** Passing a prefix that matches multiple sessions returns a friendly error listing the candidates and exits with code 2.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | not found / IO failure |
| 2 | usage error or ambiguous input (e.g. missing `--yes`, ambiguous session prefix) |
