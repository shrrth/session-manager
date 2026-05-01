#!/usr/bin/env python3
"""Claude Code session manager.

Lists, annotates, renames (alias), and deletes Claude Code session files
stored under ~/.claude/projects/<encoded-cwd>/<uuid>.jsonl.

Aliases and memos are stored in ~/.claude/session-manager-meta.json so the
original UUID-named files are never renamed (Claude Code uses the UUID to
resume sessions).
"""

from __future__ import annotations

import argparse
import curses
import json
import locale
import os
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECTS_DIR = Path.home() / ".claude" / "projects"
META_PATH = Path.home() / ".claude" / "session-manager-meta.json"
DEFAULT_BACKUP_ROOT = Path.home() / ".claude" / "session-backups"
SESSIONS_INDEX_DIR = Path.home() / ".claude" / "sessions"


# ---------- metadata storage ----------

def load_meta() -> dict[str, dict[str, str]]:
    if not META_PATH.exists():
        return {}
    try:
        with META_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def save_meta(meta: dict[str, dict[str, str]]) -> None:
    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = META_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    tmp.replace(META_PATH)


def load_cc_names() -> dict[str, str]:
    """Read ~/.claude/sessions/<pid>.json sidecars Claude Code maintains for active
    sessions. Returns sessionId -> name (the value set by /rename inside Claude Code).
    These records are typically only present for currently-running sessions."""
    out: dict[str, str] = {}
    if not SESSIONS_INDEX_DIR.exists():
        return out
    for p in SESSIONS_INDEX_DIR.glob("*.json"):
        try:
            with p.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        sid = data.get("sessionId")
        name = data.get("name")
        if isinstance(sid, str) and isinstance(name, str) and name:
            out[sid] = name
    return out


# ---------- session discovery ----------

@dataclass
class Session:
    session_id: str
    path: Path
    project_dir: str
    size: int
    mtime: float
    cwd: str = ""
    first_prompt: str = ""
    message_count: int | None = None
    alias: str = ""
    memo: str = ""
    cc_name: str = ""  # name set inside Claude Code via /rename (active sessions only)

    @property
    def short_id(self) -> str:
        return self.session_id[:8]

    @property
    def mtime_str(self) -> str:
        return datetime.fromtimestamp(self.mtime, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")

    @property
    def size_str(self) -> str:
        n = self.size
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024:
                return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
            n /= 1024
        return f"{n:.1f}TB"

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "short_id": self.short_id,
            "path": str(self.path),
            "project_dir": self.project_dir,
            "cwd": self.cwd,
            "size": self.size,
            "size_str": self.size_str,
            "mtime": self.mtime_str,
            "message_count": self.message_count,
            "alias": self.alias,
            "memo": self.memo,
            "cc_name": self.cc_name,
            "first_prompt": self.first_prompt,
        }


_NOISE_PREFIXES = (
    "<local-command-caveat>",
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<command-name>",
    "<command-message>",
    "<command-args>",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "Caveat:",
)


def _is_noise_prompt(text: str) -> bool:
    t = text.lstrip()
    return any(t.startswith(p) for p in _NOISE_PREFIXES)


def _extract_first_user_prompt(jsonl_path: Path) -> tuple[str, str, int]:
    """Return (cwd, first_real_user_prompt, total_message_count).

    Iterates the whole file. cwd/first_prompt search short-circuits internally
    (but the loop continues to count messages).
    """
    cwd = ""
    first_prompt = ""
    count = 0
    try:
        with jsonl_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                count += 1
                if cwd and first_prompt:
                    continue  # keep counting, skip parsing
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not cwd and isinstance(obj.get("cwd"), str):
                    cwd = obj["cwd"]
                if not first_prompt and obj.get("type") == "user" and not obj.get("isMeta"):
                    msg = obj.get("message", {})
                    content = msg.get("content", "")
                    text = ""
                    if isinstance(content, str):
                        text = content
                    elif isinstance(content, list):
                        parts = []
                        for p in content:
                            if isinstance(p, dict) and isinstance(p.get("text"), str):
                                parts.append(p["text"])
                        text = "\n".join(parts)
                    text = text.strip()
                    if text and not _is_noise_prompt(text):
                        first_prompt = text
    except OSError:
        pass
    return cwd, first_prompt, count


def discover_sessions(load_details: bool = True) -> list[Session]:
    sessions: list[Session] = []
    if not PROJECTS_DIR.exists():
        return sessions
    meta = load_meta()
    cc_names = load_cc_names()
    for project_dir in sorted(PROJECTS_DIR.iterdir()):
        if not project_dir.is_dir():
            continue
        for jsonl in sorted(project_dir.glob("*.jsonl")):
            try:
                stat = jsonl.stat()
            except OSError:
                continue
            session_id = jsonl.stem
            cwd = ""
            first_prompt = ""
            msg_count: int | None = None
            if load_details:
                cwd, first_prompt, msg_count = _extract_first_user_prompt(jsonl)
            entry = meta.get(session_id, {})
            sessions.append(
                Session(
                    session_id=session_id,
                    path=jsonl,
                    project_dir=project_dir.name,
                    size=stat.st_size,
                    mtime=stat.st_mtime,
                    cwd=cwd,
                    first_prompt=first_prompt,
                    message_count=msg_count,
                    alias=entry.get("alias", ""),
                    memo=entry.get("memo", ""),
                    cc_name=cc_names.get(session_id, ""),
                )
            )
    return sessions


def find_session(session_id_or_short: str, sessions: list[Session] | None = None) -> Session | None:
    if sessions is None:
        sessions = discover_sessions(load_details=False)
    needle = session_id_or_short.strip()
    # exact match
    for s in sessions:
        if s.session_id == needle:
            return s
    # short id (prefix) match — must be unique
    matches = [s for s in sessions if s.session_id.startswith(needle)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        candidates = ", ".join(m.short_id for m in matches[:8])
        more = "" if len(matches) <= 8 else f" (+{len(matches) - 8} more)"
        raise ValueError(
            f"ambiguous session id '{needle}' matches {len(matches)} sessions: {candidates}{more}"
        )
    # alias match
    for s in sessions:
        if s.alias and s.alias == needle:
            return s
    return None


def _resolve(session_id: str) -> tuple[Session | None, int]:
    """Resolve a session id; return (session, exit_code).
    On success: (session, 0). On not-found: (None, 1). On ambiguous: (None, 2)."""
    try:
        s = find_session(session_id)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return None, 2
    if not s:
        print(f"session not found: {session_id}", file=sys.stderr)
        return None, 1
    return s, 0


# ---------- rendering ----------

def _truncate(s: str, n: int) -> str:
    s = s.replace("\n", " ").replace("\r", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def render_table(sessions: list[Session], wide: bool = False) -> str:
    if not sessions:
        return "(no sessions found)"
    sessions_sorted = sorted(sessions, key=lambda s: s.mtime, reverse=True)
    show_cc = any(s.cc_name for s in sessions_sorted)
    headers = ["SHORT", "PROJECT", "SIZE", "MTIME", "MSGS"]
    if show_cc:
        headers.append("CC NAME")
    headers += ["ALIAS", "MEMO", "FIRST PROMPT"]
    rows = []
    prompt_w = 80 if wide else 40
    memo_w = 40 if wide else 20
    project_w = 40 if wide else 24
    cc_w = 18
    for s in sessions_sorted:
        proj = s.cwd or s.project_dir
        row = [
            s.short_id,
            _truncate(proj, project_w),
            s.size_str,
            s.mtime_str,
            "?" if s.message_count is None else str(s.message_count),
        ]
        if show_cc:
            row.append(_truncate(s.cc_name, cc_w))
        row += [
            _truncate(s.alias, 20),
            _truncate(s.memo, memo_w),
            _truncate(s.first_prompt, prompt_w),
        ]
        rows.append(row)
    widths = [max(len(h), max((len(r[i]) for r in rows), default=0)) for i, h in enumerate(headers)]
    sep = "  "
    out_lines = [sep.join(h.ljust(w) for h, w in zip(headers, widths))]
    out_lines.append(sep.join("-" * w for w in widths))
    for r in rows:
        out_lines.append(sep.join(c.ljust(w) for c, w in zip(r, widths)))
    out_lines.append(f"\n{len(sessions_sorted)} session(s)")
    return "\n".join(out_lines)


# ---------- commands ----------

def cmd_list(args: argparse.Namespace) -> int:
    sessions = discover_sessions(load_details=not args.fast)
    if args.project:
        sessions = [s for s in sessions if args.project in (s.cwd or s.project_dir)]
    if args.json:
        print(json.dumps([s.to_dict() for s in sessions], ensure_ascii=False, indent=2))
    else:
        print(render_table(sessions, wide=args.wide))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    s, code = _resolve(args.session_id)
    if not s:
        return code
    # reload with details
    cwd, first_prompt, count = _extract_first_user_prompt(s.path)
    s.cwd = cwd
    s.first_prompt = first_prompt
    s.message_count = count
    print(json.dumps(s.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _set_meta_field(session_id: str, short_id: str, field: str, value: str | None) -> None:
    """Set or clear a meta field. If value is None, the field is removed; if the
    entry becomes empty, the entire entry is dropped."""
    meta = load_meta()
    entry = meta.get(session_id, {})
    if value is None:
        entry.pop(field, None)
    else:
        entry[field] = value
    if entry:
        meta[session_id] = entry
    elif session_id in meta:
        del meta[session_id]
    save_meta(meta)


def cmd_memo(args: argparse.Namespace) -> int:
    s, code = _resolve(args.session_id)
    if not s:
        return code
    if args.clear:
        if args.text is not None:
            print("--clear cannot be combined with text", file=sys.stderr)
            return 2
        _set_meta_field(s.session_id, s.short_id, "memo", None)
        print(f"memo cleared for {s.short_id}")
        return 0
    if args.text is None:
        print("memo text is required (or pass --clear to remove)", file=sys.stderr)
        return 2
    _set_meta_field(s.session_id, s.short_id, "memo", args.text)
    print(f"memo saved for {s.short_id}: {args.text}")
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    s, code = _resolve(args.session_id)
    if not s:
        return code
    if args.clear:
        if args.alias is not None:
            print("--clear cannot be combined with alias", file=sys.stderr)
            return 2
        _set_meta_field(s.session_id, s.short_id, "alias", None)
        print(f"alias cleared for {s.short_id}")
        return 0
    if args.alias is None:
        print("alias is required (or pass --clear to remove)", file=sys.stderr)
        return 2
    _set_meta_field(s.session_id, s.short_id, "alias", args.alias)
    print(f"alias set for {s.short_id}: {args.alias}")
    return 0


def _backup_one(session: Session, dest_root: Path, force: bool) -> tuple[Path, Path] | None:
    """Copy one session jsonl + write info.json sidecar. Returns (jsonl_dest, info_dest) or None on skip."""
    proj_dir = dest_root / session.project_dir
    proj_dir.mkdir(parents=True, exist_ok=True)
    jsonl_dest = proj_dir / f"{session.session_id}.jsonl"
    info_dest = proj_dir / f"{session.session_id}.info.json"
    if jsonl_dest.exists() and not force:
        print(f"skipping {session.short_id}: {jsonl_dest} already exists (use --force to overwrite)")
        return None
    shutil.copy2(session.path, jsonl_dest)
    info = {
        "session_id": session.session_id,
        "original_path": str(session.path),
        "project_dir": session.project_dir,
        "cwd": session.cwd,
        "size": session.size,
        "mtime_iso": datetime.fromtimestamp(session.mtime, tz=timezone.utc).isoformat(),
        "alias": session.alias,
        "memo": session.memo,
        "first_prompt": session.first_prompt,
        "message_count": session.message_count,
        "backed_up_at": datetime.now(timezone.utc).astimezone().isoformat(),
    }
    info_dest.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonl_dest, info_dest


def cmd_backup(args: argparse.Namespace) -> int:
    # Determine target sessions
    targets: list[Session] = []
    if args.all or args.project:
        sessions = discover_sessions(load_details=True)
        if args.project:
            sessions = [s for s in sessions if args.project in (s.cwd or s.project_dir)]
        targets = sessions
    elif args.session_id:
        s, code = _resolve(args.session_id)
        if not s:
            return code
        # reload with details for richer info.json
        cwd, first_prompt, count = _extract_first_user_prompt(s.path)
        s.cwd = cwd
        s.first_prompt = first_prompt
        s.message_count = count
        targets = [s]
    else:
        print("specify a session_id, or use --all / --project <substr>", file=sys.stderr)
        return 2

    if not targets:
        print("no sessions matched")
        return 1

    # Resolve destination
    if args.dest:
        dest_root = Path(args.dest).expanduser().resolve()
    else:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest_root = (DEFAULT_BACKUP_ROOT / ts).resolve()

    dest_display = args.dest if args.dest else str(dest_root)

    if args.dry_run:
        print(f"[DRY-RUN] would back up {len(targets)} session(s) to {dest_display}")
        for s in targets:
            loc = s.cwd if s.cwd else "(cwd unknown)"
            print(f"  {s.short_id}  {s.size_str}  {loc}")
        return 0

    dest_root.mkdir(parents=True, exist_ok=True)
    ok = 0
    skipped = 0
    failed = 0
    for s in targets:
        try:
            result = _backup_one(s, dest_root, force=args.force)
        except OSError as e:
            print(f"failed {s.short_id}: {e}", file=sys.stderr)
            failed += 1
            continue
        if result is None:
            skipped += 1
        else:
            ok += 1
    print(f"\nbackup complete: {ok} copied, {skipped} skipped, {failed} failed")
    print(f"destination: {dest_display}")
    return 0 if failed == 0 else 1


def cmd_delete(args: argparse.Namespace) -> int:
    s, code = _resolve(args.session_id)
    if not s:
        return code
    if args.dry_run:
        print(f"[DRY-RUN] would delete {s.path} ({s.size_str}) and meta entry")
        return 0
    if not args.yes:
        print(f"refusing to delete without --yes (target: {s.path})", file=sys.stderr)
        return 2
    try:
        s.path.unlink()
    except OSError as e:
        print(f"failed to delete {s.path}: {e}", file=sys.stderr)
        return 1
    meta = load_meta()
    if s.session_id in meta:
        del meta[s.session_id]
        save_meta(meta)
    print(f"deleted {s.short_id} ({s.path})")
    return 0


# ---------- TUI ----------

def _disp_width(s: str) -> int:
    w = 0
    for c in s:
        if unicodedata.east_asian_width(c) in ("W", "F"):
            w += 2
        elif unicodedata.category(c)[0] == "C":
            continue
        else:
            w += 1
    return w


def _disp_pad(s: str, width: int) -> str:
    """Truncate with ellipsis and right-pad to exactly `width` display cells."""
    s = s.replace("\n", " ").replace("\r", " ")
    if _disp_width(s) <= width:
        return s + " " * (width - _disp_width(s))
    out = ""
    cur = 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        if cur + cw > width - 1:
            break
        out += c
        cur += cw
    out += "…"
    cur += 1
    if cur < width:
        out += " " * (width - cur)
    return out


def _safe_addnstr(win, y: int, x: int, text: str, max_cells: int, attr: int = 0) -> None:
    """Write text into the window without exceeding max_cells display cells, swallowing curses errors at edges."""
    try:
        # truncate to max_cells (text already padded but be safe)
        out = ""
        cur = 0
        for c in text:
            cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
            if cur + cw > max_cells:
                break
            out += c
            cur += cw
        win.addstr(y, x, out, attr)
    except curses.error:
        pass


def _tui_prompt(stdscr, label: str, initial: str = "") -> str | None:
    """Prompt at the bottom line. Returns the entered string or None if Esc."""
    h, w = stdscr.getmaxyx()
    buf = list(initial)
    curses.curs_set(1)
    while True:
        stdscr.move(h - 1, 0)
        stdscr.clrtoeol()
        text = label + "".join(buf)
        _safe_addnstr(stdscr, h - 1, 0, _disp_pad(text, w - 1), w - 1, curses.A_REVERSE)
        # place cursor at end of buffer
        cx = min(_disp_width(label) + _disp_width("".join(buf)), w - 1)
        try:
            stdscr.move(h - 1, cx)
        except curses.error:
            pass
        stdscr.refresh()
        try:
            ch = stdscr.get_wch()
        except curses.error:
            continue
        if ch == "\x1b":  # Esc
            curses.curs_set(0)
            return None
        if ch in ("\n", "\r"):
            curses.curs_set(0)
            return "".join(buf)
        if isinstance(ch, str):
            if ch in ("\b", "\x7f"):
                if buf:
                    buf.pop()
                continue
            if ch.isprintable() or _disp_width(ch) > 0:
                buf.append(ch)
                continue
        elif isinstance(ch, int):
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                if buf:
                    buf.pop()
                continue
            if ch == curses.KEY_RESIZE:
                h, w = stdscr.getmaxyx()
                continue
        # ignore other keys


def _tui_confirm(stdscr, message: str) -> bool:
    h, w = stdscr.getmaxyx()
    label = f"{message} (y/N) "
    stdscr.move(h - 1, 0)
    stdscr.clrtoeol()
    _safe_addnstr(stdscr, h - 1, 0, _disp_pad(label, w - 1), w - 1, curses.A_REVERSE)
    stdscr.refresh()
    while True:
        try:
            ch = stdscr.get_wch()
        except curses.error:
            continue
        if isinstance(ch, str):
            if ch in ("y", "Y"):
                return True
            if ch in ("n", "N", "\x1b", "\n", "\r", " "):
                return False


def _tui_view_modal(stdscr, session: Session) -> None:
    """Show full details of a session in a modal window."""
    h, w = stdscr.getmaxyx()
    mh = max(10, min(h - 4, 24))
    mw = max(40, min(w - 4, 100))
    y0 = (h - mh) // 2
    x0 = (w - mw) // 2
    win = curses.newwin(mh, mw, y0, x0)
    win.box()
    title = f" session {session.short_id} "
    _safe_addnstr(win, 0, 2, title, mw - 4, curses.A_BOLD)

    lines: list[tuple[str, str]] = [
        ("session_id", session.session_id),
        ("path", str(session.path)),
        ("project_dir", session.project_dir),
        ("cwd", session.cwd or "(unknown)"),
        ("size", session.size_str),
        ("mtime", session.mtime_str),
        ("messages", "?" if session.message_count is None else str(session.message_count)),
        ("cc_name", session.cc_name or "(none)"),
        ("alias", session.alias or "(none)"),
        ("memo", session.memo or "(none)"),
        ("first_prompt", session.first_prompt or "(none)"),
    ]
    y = 2
    inner_w = mw - 4
    for k, v in lines:
        if y >= mh - 2:
            break
        _safe_addnstr(win, y, 2, _disp_pad(f"{k}:", 14), 14, curses.A_DIM)
        # wrap value
        remaining = v
        col = 16
        while remaining and y < mh - 2:
            chunk = ""
            cur = 0
            for c in remaining:
                cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
                if cur + cw > inner_w - 14:
                    break
                chunk += c
                cur += cw
            _safe_addnstr(win, y, col, chunk, inner_w - 14)
            remaining = remaining[len(chunk):]
            y += 1
            col = 16 + 0  # continuation indent same column
            if remaining:
                _safe_addnstr(win, y, 2, "", 14)
    _safe_addnstr(win, mh - 1, 2, " press any key to close ", mw - 4, curses.A_DIM)
    win.refresh()
    try:
        win.get_wch()
    except curses.error:
        pass
    del win
    stdscr.touchwin()
    stdscr.refresh()


def _tui_status_bar(stdscr, msg: str) -> None:
    h, w = stdscr.getmaxyx()
    stdscr.move(h - 1, 0)
    stdscr.clrtoeol()
    _safe_addnstr(stdscr, h - 1, 0, _disp_pad(msg, w - 1), w - 1, curses.A_REVERSE)


def _tui_layout_columns(width: int, show_cc: bool) -> list[tuple[str, int]]:
    """Decide visible columns and widths given terminal width."""
    # (header, width). Order matters; later columns dropped first if narrow.
    cols = [
        ("SHORT", 9),
        ("SIZE", 7),
        ("MTIME", 17),
        ("MSG", 5),
    ]
    if show_cc:
        cols.append(("CC NAME", 16))
    cols += [
        ("ALIAS", 14),
        ("MEMO", 22),
        ("PROJECT", 25),
        ("FIRST", 9999),  # absorb the rest
    ]
    cur = 1  # leading marker column
    visible: list[tuple[str, int]] = []
    for name, w in cols:
        if name == "FIRST":
            remaining = width - cur - len(visible)  # account for one space between cols
            if remaining < 12:
                break
            visible.append((name, max(12, remaining)))
            break
        if cur + w + 1 + 12 > width:  # leave room for FIRST
            # not enough room — drop this column unless it's essential
            if name in ("SHORT", "SIZE", "MTIME"):
                visible.append((name, w))
                cur += w + 1
            continue
        visible.append((name, w))
        cur += w + 1
    return visible


def _tui_draw_table(stdscr, sessions: list[Session], selected: int, top: int, filter_text: str) -> None:
    h, w = stdscr.getmaxyx()
    stdscr.erase()

    # header
    title = f"Claude Code Session Manager — {len(sessions)} session(s)"
    if filter_text:
        title += f"  [filter: {filter_text}]"
    _safe_addnstr(stdscr, 0, 0, _disp_pad(title, w), w, curses.A_BOLD)

    show_cc = any(s.cc_name for s in sessions)
    cols = _tui_layout_columns(w, show_cc)
    # header row
    x = 0
    _safe_addnstr(stdscr, 1, 0, " ", 1)
    x = 2
    header_attr = curses.A_UNDERLINE
    for name, cw in cols:
        _safe_addnstr(stdscr, 1, x, _disp_pad(name, cw), cw, header_attr)
        x += cw + 1

    # rows
    rows_h = h - 3  # leave space for header rows (2) and footer (1)
    for i in range(rows_h):
        idx = top + i
        if idx >= len(sessions):
            break
        s = sessions[idx]
        attr = curses.A_REVERSE if idx == selected else 0
        marker = "►" if idx == selected else " "
        y = 2 + i
        _safe_addnstr(stdscr, y, 0, marker, 1, attr)
        _safe_addnstr(stdscr, y, 1, " ", 1, attr)
        x = 2
        for name, cw in cols:
            if name == "SHORT":
                val = s.short_id
            elif name == "SIZE":
                val = s.size_str
            elif name == "MTIME":
                val = s.mtime_str
            elif name == "MSG":
                val = "?" if s.message_count is None else str(s.message_count)
            elif name == "CC NAME":
                val = s.cc_name
            elif name == "ALIAS":
                val = s.alias
            elif name == "MEMO":
                val = s.memo
            elif name == "PROJECT":
                val = s.cwd or s.project_dir
            elif name == "FIRST":
                val = s.first_prompt
            else:
                val = ""
            _safe_addnstr(stdscr, y, x, _disp_pad(val, cw), cw, attr)
            x += cw + 1

    # footer hint
    hint = "↑↓ nav  Enter view  m memo  r rename  M/R clear  b backup  d delete  / filter  g refresh  q quit"
    _safe_addnstr(stdscr, h - 1, 0, _disp_pad(hint, w - 1), w - 1, curses.A_DIM)
    stdscr.refresh()


def _tui_main(stdscr, initial_filter: str = "") -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    try:
        curses.use_default_colors()
    except curses.error:
        pass

    all_sessions = discover_sessions(load_details=True)
    all_sessions.sort(key=lambda s: s.mtime, reverse=True)
    filter_text = initial_filter
    sessions = _tui_apply_filter(all_sessions, filter_text)
    selected = 0
    top = 0
    status: str | None = None

    while True:
        h, w = stdscr.getmaxyx()
        if not sessions:
            stdscr.erase()
            _safe_addnstr(stdscr, 0, 0, "Claude Code Session Manager — 0 sessions", w, curses.A_BOLD)
            _safe_addnstr(stdscr, 2, 0, "no sessions match (try / to change filter, or q to quit)", w)
            _safe_addnstr(stdscr, h - 1, 0, _disp_pad("/ filter   g refresh   q quit", w - 1), w - 1, curses.A_DIM)
            stdscr.refresh()
        else:
            selected = max(0, min(selected, len(sessions) - 1))
            rows_h = max(1, h - 3)
            if selected < top:
                top = selected
            elif selected >= top + rows_h:
                top = selected - rows_h + 1
            _tui_draw_table(stdscr, sessions, selected, top, filter_text)
            if status:
                _tui_status_bar(stdscr, status)
                stdscr.refresh()
                status = None

        try:
            ch = stdscr.get_wch()
        except curses.error:
            continue
        except KeyboardInterrupt:
            break

        # quit
        if ch in ("q", "Q") or ch == "\x1b":
            break
        if ch == curses.KEY_RESIZE:
            continue

        # navigation
        if ch == curses.KEY_DOWN or ch == "j":
            selected += 1
            continue
        if ch == curses.KEY_UP or ch == "k":
            selected -= 1
            continue
        if ch == curses.KEY_NPAGE or ch == " ":
            selected += max(1, h - 4)
            continue
        if ch == curses.KEY_PPAGE:
            selected -= max(1, h - 4)
            continue
        if ch == curses.KEY_HOME or ch == "g":
            if ch == "g":
                # 'g' is also refresh in our hint; treat as refresh+top
                all_sessions = discover_sessions(load_details=True)
                all_sessions.sort(key=lambda s: s.mtime, reverse=True)
                sessions = _tui_apply_filter(all_sessions, filter_text)
                status = "refreshed"
            selected = 0
            continue
        if ch == curses.KEY_END or ch == "G":
            selected = len(sessions) - 1 if sessions else 0
            continue

        if not sessions:
            if ch == "/":
                new = _tui_prompt(stdscr, "filter (empty to clear): ", filter_text)
                if new is not None:
                    filter_text = new
                    sessions = _tui_apply_filter(all_sessions, filter_text)
                    selected = 0
            continue

        s = sessions[selected]

        if ch in ("\n", "\r") or ch == "v":
            _tui_view_modal(stdscr, s)
            continue

        if ch == "m":
            new = _tui_prompt(stdscr, f"memo for {s.short_id}: ", s.memo)
            if new is None:
                continue
            _set_meta_field(s.session_id, s.short_id, "memo", new if new else None)
            s.memo = new
            status = f"memo {'cleared' if not new else 'saved'} for {s.short_id}"
            continue

        if ch == "r":
            new = _tui_prompt(stdscr, f"alias for {s.short_id}: ", s.alias)
            if new is None:
                continue
            _set_meta_field(s.session_id, s.short_id, "alias", new if new else None)
            s.alias = new
            status = f"alias {'cleared' if not new else 'saved'} for {s.short_id}"
            continue

        if ch == "M":
            if not s.memo:
                status = "no memo to clear"
                continue
            if _tui_confirm(stdscr, f"clear memo on {s.short_id}?"):
                _set_meta_field(s.session_id, s.short_id, "memo", None)
                s.memo = ""
                status = f"memo cleared for {s.short_id}"
            continue

        if ch == "R":
            if not s.alias:
                status = "no alias to clear"
                continue
            if _tui_confirm(stdscr, f"clear alias on {s.short_id}?"):
                _set_meta_field(s.session_id, s.short_id, "alias", None)
                s.alias = ""
                status = f"alias cleared for {s.short_id}"
            continue

        if ch == "b":
            default_dest = str(DEFAULT_BACKUP_ROOT / datetime.now().strftime("%Y%m%d-%H%M%S"))
            dest = _tui_prompt(stdscr, "backup dest dir: ", default_dest)
            if dest is None or not dest.strip():
                continue
            dest_root = Path(dest).expanduser()
            try:
                dest_root.mkdir(parents=True, exist_ok=True)
                result = _backup_one(s, dest_root, force=False)
            except OSError as e:
                status = f"backup failed: {e}"
                continue
            if result is None:
                if _tui_confirm(stdscr, "destination exists, overwrite?"):
                    try:
                        result = _backup_one(s, dest_root, force=True)
                    except OSError as e:
                        status = f"backup failed: {e}"
                        continue
                    status = f"backed up {s.short_id} → {dest_root} (forced)"
                else:
                    status = "backup skipped"
            else:
                status = f"backed up {s.short_id} → {dest_root}"
            continue

        if ch == "d":
            if not _tui_confirm(stdscr, f"DELETE {s.short_id} ({s.size_str})?"):
                continue
            try:
                s.path.unlink()
            except OSError as e:
                status = f"delete failed: {e}"
                continue
            meta = load_meta()
            if s.session_id in meta:
                del meta[s.session_id]
                save_meta(meta)
            all_sessions = [x for x in all_sessions if x.session_id != s.session_id]
            sessions = _tui_apply_filter(all_sessions, filter_text)
            status = f"deleted {s.short_id}"
            continue

        if ch == "/":
            new = _tui_prompt(stdscr, "filter (empty to clear): ", filter_text)
            if new is None:
                continue
            filter_text = new
            sessions = _tui_apply_filter(all_sessions, filter_text)
            selected = 0
            top = 0
            continue


def _tui_apply_filter(sessions: list[Session], needle: str) -> list[Session]:
    if not needle:
        return list(sessions)
    needle = needle.lower()
    out = []
    for s in sessions:
        hay = " ".join([
            s.session_id, s.short_id, s.alias, s.memo, s.cc_name,
            s.cwd, s.project_dir, s.first_prompt,
        ]).lower()
        if needle in hay:
            out.append(s)
    return out


def cmd_tui(args: argparse.Namespace) -> int:
    locale.setlocale(locale.LC_ALL, "")
    if not sys.stdout.isatty():
        print("tui requires a terminal (TTY). Use the other subcommands for non-interactive use.", file=sys.stderr)
        return 2
    try:
        curses.wrapper(_tui_main, args.filter or "")
    except KeyboardInterrupt:
        pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="session_manager", description="Claude Code session manager")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("list", help="list sessions in a table")
    pl.add_argument("--json", action="store_true", help="output as JSON")
    pl.add_argument("--wide", action="store_true", help="wider columns")
    pl.add_argument("--fast", action="store_true", help="skip jsonl parsing (no first-prompt/msg-count)")
    pl.add_argument("--project", help="filter by substring of cwd or project dir")
    pl.set_defaults(func=cmd_list)

    ps = sub.add_parser("show", help="show one session as JSON")
    ps.add_argument("session_id")
    ps.set_defaults(func=cmd_show)

    pm = sub.add_parser("memo", help="set/replace/clear memo on a session")
    pm.add_argument("session_id")
    pm.add_argument("text", nargs="?", help="memo text (omit with --clear)")
    pm.add_argument("--clear", action="store_true", help="remove the memo")
    pm.set_defaults(func=cmd_memo)

    pr = sub.add_parser("rename", help="set/clear alias for a session (file is not renamed)")
    pr.add_argument("session_id")
    pr.add_argument("alias", nargs="?", help="new alias (omit with --clear)")
    pr.add_argument("--clear", action="store_true", help="remove the alias")
    pr.set_defaults(func=cmd_rename)

    pd = sub.add_parser("delete", help="delete a session jsonl file (and its memo)")
    pd.add_argument("session_id")
    pd.add_argument("--yes", action="store_true", help="confirm deletion")
    pd.add_argument("--dry-run", action="store_true", help="show what would be deleted")
    pd.set_defaults(func=cmd_delete)

    pt = sub.add_parser("tui", help="interactive curses-based table (arrow keys + hotkeys)")
    pt.add_argument("--filter", help="initial filter substring", default="")
    pt.set_defaults(func=cmd_tui)

    pb = sub.add_parser("backup", help="copy session jsonl(s) + metadata sidecar to an external dir")
    pb.add_argument("session_id", nargs="?", help="single session to back up (omit with --all/--project)")
    pb.add_argument("--all", action="store_true", help="back up every session")
    pb.add_argument("--project", help="filter by substring of cwd or project dir")
    pb.add_argument("--dest", help="destination directory (default: ~/.claude/session-backups/<timestamp>/)")
    pb.add_argument("--force", action="store_true", help="overwrite existing files at destination")
    pb.add_argument("--dry-run", action="store_true", help="show what would be backed up")
    pb.set_defaults(func=cmd_backup)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
