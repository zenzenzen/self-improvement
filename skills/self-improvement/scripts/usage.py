#!/usr/bin/env python3
"""Count distinct root chat turns with locally recorded skill use.

Author: Johnson Deng
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo

try:
    from compression import zstd  # Python 3.14+
except ImportError:
    zstd = None

READ_ERRORS = (OSError, EOFError, ValueError) + ((zstd.ZstdError,) if zstd else ())
UTC = timezone.utc
SLUG = r"[a-z0-9][a-z0-9_.-]*"
SKILL_PATH = re.compile(
    r"(?:^|/)skills/(?:\.system/)?(" + SLUG + r")/SKILL\.md\b", re.I
)
NAME = re.compile(
    r"(?:^|\n)---\s*\nname:\s*[\"']?("
    + SLUG
    + r")\b|(?:^|\n)## name: ("
    + SLUG
    + r") description:",
    re.I,
)
SIGIL = re.compile(
    r"(?:^|\s)[$/](" + SLUG + r"(?::" + SLUG + r")?)(?=[\s,;.!?)]|$)", re.I
)
COMMAND = re.compile(r"<command-name>/([^<>\s]+)</command-name>")
BASE_DIR = re.compile(r"^Base directory for this skill:\s*([^\n]+)")
AUDIT = re.compile(
    r"(?:\bSELF_IMPROVEMENT_AUDIT\b|(?:^|\s)[$/]self-improvement\b|skill called self-improvement\b)",
    re.I,
)
SKIP_TEXT = (
    "# AGENTS.md instructions",
    "<environment_context>",
    "<permissions instructions>",
    "<INSTRUCTIONS>",
    "<system-reminder>",
    "<local-command-",
    "<subagent_",
    "<turn_aborted>",
)
OBSERVED = {"skill_read", "native_load", "skill_tool", "skill_script"}


def instant(value):
    """Only compare dates with a known offset."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else None
    except (AttributeError, ValueError):
        return None


def weekly_end(now, zone):
    local = now.astimezone(zone)
    return (local - timedelta(days=local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def skill_registry(home):
    names, paths, short = set(), {}, defaultdict(set)
    personal = [
        home / p
        for p in (
            ".codex/skills",
            ".codex/skills/.system",
            ".agents/skills",
            ".claude/skills",
        )
    ]
    for base in personal:
        for p in base.glob("*/SKILL.md"):
            if not p.parent.name.startswith("."):
                names.add(p.parent.name)
                paths[str(p.parent)] = p.parent.name
    for cache in (home / ".codex/plugins/cache", home / ".claude/plugins/cache"):
        for p in cache.glob("*/*/*/skills/*/SKILL.md"):
            plugin = p.relative_to(cache).parts[1]
            name = f"{plugin}:{p.parent.name}"
            names.add(name)
            paths[str(p.parent)] = name
            short[p.parent.name].add(name)
    aliases = {
        s: next(iter(v)) for s, v in short.items() if len(v) == 1 and s not in names
    }
    aliases.update({s: s for s in names})
    return aliases, paths


def text_blocks(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b["text"]
            for b in content
            if isinstance(b, dict) and isinstance(b.get("text"), str)
        )
    return ""


def result_parts(content):
    """Unpack code-mode wrappers. Keep subprocess statuses attached to their own text."""
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                yield from result_parts(block["text"])
    elif isinstance(content, dict):
        if "exit_code" in content:
            if content["exit_code"] == 0:
                yield text_blocks(content.get("output")), True
        elif content.get("status") != "rejected":
            for val in content.values():
                if isinstance(val, (list, dict)):
                    yield from result_parts(val)
    elif isinstance(content, str):
        s = content.strip()
        if s.startswith(("{", "[")):
            try:
                obj = json.loads(s)
            except ValueError:
                pass
            else:
                if isinstance(obj, list):
                    for item in obj:
                        yield from result_parts(item)
                else:
                    yield from result_parts(obj)
                return
        if not re.search(
            r"(?im)^(?:Process exited with code|Exit code:)\s*[1-9]|<tool_use_error>", s
        ):
            yield (
                s,
                bool(
                    re.search(r"(?im)^(?:Process exited with code|Exit code:)\s*0\b", s)
                ),
            )


class Reader:
    def __init__(self, source, file, aliases, paths, selected, start, end):
        self.source = source
        self.host = "codex" if source.startswith("codex") else "claude"
        self.file = file.name
        self.aliases, self.paths, self.selected = aliases, paths, selected
        self.start, self.end = start, end
        self.session = self.turn = None
        self.calls = {}
        self.events = {}
        self.excluded = set()
        self.reviewing = defaultdict(set)
        self.when = None
        self.line = 0

    def named_path(self, path):
        path = path.strip().rstrip("/").removesuffix("/SKILL.md")
        if path in self.paths:
            return self.paths[path]
        namespaced = re.search(
            r"/plugins/cache/[^/]+/([^/]+)/[^/]+/skills/([^/]+)$", path
        )
        if namespaced:
            return self.aliases.get(":".join(namespaced.groups()))
        return self.aliases.get(path.rsplit("/", 1)[-1])

    def record(self, skill, kind):
        if (
            not skill
            or (self.selected and skill not in self.selected)
            or not self.turn
            or not self.session
        ):
            return
        if (
            not self.when
            or self.when >= self.end
            or (self.start and self.when < self.start)
        ):
            return
        key = self.turn, skill, kind
        if key not in self.events:
            self.events[key] = dict(
                host=self.host,
                source=self.source,
                file=self.file,
                line=self.line,
                session=self.session,
                turn=self.turn,
                skill=skill,
                kind=kind,
                timestamp=self.when.isoformat(),
            )

    def prompt(self, text):
        if not text or text.startswith(SKIP_TEXT):
            return
        if AUDIT.search(text):
            self.excluded.add(self.turn)
        command = COMMAND.search(text)
        if command:
            self.record(self.aliases.get(command[1]), "requested")
        for name in SIGIL.findall(text):
            self.record(self.aliases.get(name.lower()), "requested")
        for m in re.finditer(
            r"\b(?:use|invoke|apply|activate)\s+(?:the\s+)?("
            + SLUG
            + r"(?::"
            + SLUG
            + r")?)\b",
            text,
            re.I,
        ):
            self.record(self.aliases.get(m[1].lower()), "requested")
        # Bare mentions only for the explicitly selected pilot, never as ranking evidence.
        for name in self.selected:
            phrase = re.escape(name).replace(r"\-", "[- ]")
            if re.search(r"(?<![\w-])" + phrase + r"(?![\w-])", text, re.I):
                self.record(name, "mentioned")
        # Separate explicit authoring or evaluation of a named skill from other skills loaded to do it.
        terms = r"(?:audit|benchmark|evaluate|improve|install|update|test|rewrite|fix|create|build|review)"
        for m in re.finditer(
            r"\b"
            + terms
            + r"\s+(?:(?:my|the|our|this|skill)\s+){0,3}[$/]?("
            + SLUG
            + r")\b",
            text,
            re.I,
        ):
            skill = self.aliases.get(m[1].lower())
            if skill:
                self.reviewing[self.turn].add(skill)

    def receipt(self, call_id, content, error=False):
        call = self.calls.pop(call_id, None)
        if not call:
            return
        tool, value = call
        if tool in ("Skill", "Read"):
            if error or "<tool_use_error>" in text_blocks(content):
                if tool == "Skill":
                    self.record(value, "failed_load")
                return
            self.record(value, "skill_tool" if tool == "Skill" else "skill_read")
            return
        if error:
            return
        if "SKILL.md" in value or "document.md" in value:
            # A filename in a search, write, or token estimate alone proves no read.
            if not re.search(
                r"\b(cat|sed|head|tail|read_text|readFileSync|readFile)\b", value
            ):
                return
            candidates = {}
            for m in re.finditer(
                r"[^\s`'\"(){};,]*skills/(?:\.system/)?[\w.-]+/SKILL\.md", value
            ):
                name = self.named_path(m[0])
                if name:
                    candidates[name.rsplit(":", 1)[-1]] = name
            for body, _ in result_parts(content):
                for pair in NAME.findall(body):
                    name = next(n for n in pair if n)
                    # A canonical docpipe read returns the skill's own name in its document.
                    canonical = candidates.get(name) or (
                        self.aliases.get(name) if "document.md" in value else None
                    )
                    self.record(canonical, "skill_read")
        elif tool == "command":
            # Require a single direct packaged-script command and a confirmed exit code.
            match = re.fullmatch(
                r"(?:rtk proxy )?(?:python(?:3(?:\.\d+)?)?|bash|node)\s+([^\s;&|`]+/skills/([\w.-]+)/scripts/[\w./-]+)(?:\s+[^;&|`\n]+)?",
                value.strip(),
            )
            if (
                match
                and "--help" not in value
                and any(ok for _, ok in result_parts(content))
            ):
                self.record(
                    self.named_path(match[1].split("/scripts/")[0]), "skill_script"
                )

    def codex(self, row):
        p = row.get("payload", {})
        if not isinstance(p, dict):
            return
        typ, action = row.get("type"), p.get("type")
        if typ == "session_meta":
            source = p.get("source")
            if (
                isinstance(source, dict)
                and "subagent" in source
                or p.get("parent_thread_id")
                or p.get("agent_path") not in (None, "/root")
            ):
                return "subagent"
            if p.get("forked_from_id"):
                return "fork"
            self.session = p.get("id") or p.get("session_id")
        elif typ == "turn_context" or (typ == "event_msg" and action == "task_started"):
            self.turn = p.get("turn_id") or self.turn
        elif typ == "response_item":
            if action == "message" and p.get("role") == "user":
                t = text_blocks(p.get("content"))
                if t.startswith("<skill>"):
                    path = re.search(r"<path>([^<]+)</path>", t)
                    if path:
                        self.record(self.named_path(path[1]), "native_load")
                else:
                    self.prompt(t)
            elif action in ("function_call", "custom_tool_call") and p.get("name") in (
                "exec_command",
                "exec",
            ):
                cmd = p.get("input", "")
                if p.get("name") == "exec_command":
                    try:
                        cmd = json.loads(p.get("arguments", "{}")).get("cmd", "")
                    except (ValueError, AttributeError):
                        return
                if isinstance(cmd, str) and (
                    "SKILL.md" in cmd or "document.md" in cmd or "/scripts/" in cmd
                ):
                    self.calls[p.get("call_id")] = (
                        "command" if p["name"] == "exec_command" else "code",
                        cmd,
                    )
            elif action in ("function_call_output", "custom_tool_call_output"):
                self.receipt(p.get("call_id"), p.get("output"))
        return None

    def claude(self, row):
        if row.get("isSidechain") or row.get("agentId"):
            return "subagent"
        typ = row.get("type")
        if typ not in ("user", "assistant"):
            return
        self.session = row.get("sessionId") or self.session
        if not isinstance(row.get("message"), dict):
            return
        content = row["message"].get("content")
        blocks = content if isinstance(content, list) else []
        if typ == "assistant":
            for b in blocks:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                tool, inp = b.get("name"), b.get("input") or {}
                if not isinstance(inp, dict):
                    continue
                if tool == "Skill":
                    self.calls[b.get("id")] = (tool, self.aliases.get(inp.get("skill")))
                elif tool == "Read" and str(inp.get("file_path", "")).endswith(
                    "/SKILL.md"
                ):
                    self.calls[b.get("id")] = (tool, self.named_path(inp["file_path"]))
                elif tool == "Bash" and isinstance(inp.get("command"), str):
                    self.calls[b.get("id")] = ("command", inp["command"])
        elif any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks
        ):
            for b in blocks:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    self.receipt(
                        b.get("tool_use_id"), b.get("content"), b.get("is_error")
                    )
        else:
            text = text_blocks(content)
            if row.get("isMeta"):
                m = BASE_DIR.match(text)
                if m:
                    self.record(self.named_path(m[1]), "native_load")
            elif text and not text.startswith(SKIP_TEXT):
                self.turn = row.get("promptId") or row.get("uuid")
                self.prompt(text)

    def finish(self):
        for (turn, name, kind), event in self.events.items():
            if turn in self.excluded:
                continue
            if name in self.reviewing[turn] and kind in OBSERVED:
                event["kind"] = "inspection"
            yield event


def sources(home):
    return {
        "codex_active": home / ".codex/sessions",
        "codex_archive": home / ".codex/archived_sessions",
        "claude_projects": home / ".claude/projects",
        "claude_desktop": home
        / "Library/Application Support/Claude/local-agent-mode-sessions",
    }


def scan_source(source, root, aliases, paths, selected, start, end):
    stats = Counter()
    events = []
    if not root.is_dir():
        return events, {"missing_root": 1}
    interpreter = Reader.codex if source.startswith("codex") else Reader.claude
    for file in sorted(root.rglob("*.jsonl*")):
        if not (file.name.endswith(".jsonl") or file.name.endswith(".jsonl.zst")):
            continue
        if "subagents" in file.relative_to(root).parts or file.name.startswith(
            "agent-"
        ):
            stats["subagent"] += 1
            continue
        if source == "claude_desktop" and file.name == "audit.jsonl":
            stats["desktop_audit_stream_excluded"] += 1
            continue
        # Old chats can resume inside a later window. Skip only files unchanged since the beginning.
        try:
            if start and file.stat().st_mtime < start.timestamp():
                stats["unchanged_before_window"] += 1
                continue
            compressed = file.name.endswith(".zst")
            if compressed and zstd is None:
                stats["zstd_unavailable"] += 1
                continue
            rd = Reader(source, file, aliases, paths, selected, start, end)
            with zstd.open(file, "rb") if compressed else file.open("rb") as stream:
                for rd.line, raw in enumerate(stream, 1):
                    try:
                        row = json.loads(raw)
                    except (UnicodeDecodeError, ValueError):
                        stats["malformed_rows"] += 1
                        continue
                    if not isinstance(row, dict):
                        stats["malformed_rows"] += 1
                        continue
                    rd.when = instant(row.get("timestamp"))
                    skip = interpreter(rd, row)
                    if skip:
                        stats[skip] += 1
                        break
                else:
                    stats["scanned"] += 1
                    stats["audit_turns_excluded"] += len(rd.excluded - {None})
                    events.extend(rd.finish())
        except READ_ERRORS:
            stats["unreadable_files"] += 1
    return events, dict(stats)


def report(home, selected, start, end, zone_name, top=5):
    aliases, paths = skill_registry(home)
    for name in selected:
        aliases.setdefault(name, name)
    selected = {aliases.get(n, n) for n in selected}
    events, coverage = {}, {}
    for source, root in sources(home).items():
        found, coverage[source] = scan_source(
            source, root, aliases, paths, selected, start, end
        )
        for e in found:
            key = tuple(e[k] for k in ("host", "session", "turn", "skill", "kind"))
            events.setdefault(key, e)
    rows = sorted(
        events.values(),
        key=lambda e: (e["timestamp"], e["file"], e["line"], e["skill"]),
    )
    skills = {}
    for name in sorted(selected | {e["skill"] for e in rows}):
        seen = [e for e in rows if e["skill"] == name]
        observed = {
            (e["host"], e["session"], e["turn"]) for e in seen if e["kind"] in OBSERVED
        }
        skills[name] = dict(
            skill=name,
            observed_turns=len(observed),
            conversations=len({(h, s) for h, s, _ in observed}),
            requested_turns=sum(e["kind"] == "requested" for e in seen),
            hosts=dict(Counter(h for h, _, _ in observed)),
        )
    ranked = sorted(
        (s for s in skills.values() if s["observed_turns"]),
        key=lambda s: (-s["observed_turns"], -s["conversations"], s["skill"]),
    )
    return dict(
        schema_version=1,
        timezone=zone_name,
        start_inclusive=start.isoformat() if start else None,
        end_exclusive=end.isoformat(),
        ranking=ranked[:top],
        skills=skills,
        coverage=coverage,
        events=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--weekly",
        action="store_true",
        help="Most recently completed Monday-to-Monday week",
    )
    mode.add_argument("--all-history", action="store_true")
    parser.add_argument(
        "--timezone", default="UTC", help="IANA name for Monday boundaries"
    )
    parser.add_argument(
        "--end",
        help="Exclusive ISO timestamp with an offset, overriding automatic cutoff",
    )
    parser.add_argument(
        "--skill", action="append", default=[], help="Limit to a skill; may repeat"
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="Private output JSON (mode 0600)"
    )
    args = parser.parse_args()
    try:
        zone = ZoneInfo(args.timezone)
    except (KeyError, ValueError):
        parser.error("unknown timezone")
    now = datetime.now(UTC)
    end = (
        instant(args.end) if args.end else weekly_end(now, zone) if args.weekly else now
    )
    if end is None:
        parser.error("--end requires an offset or Z")
    start = (
        (end.astimezone(zone) - timedelta(days=7)).astimezone(UTC)
        if args.weekly
        else None
    )
    result = report(
        Path.home(), set(args.skill), start, end.astimezone(UTC), args.timezone
    )
    args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=args.out.parent, delete=False) as f:
        try:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.replace(f.name, args.out)
        finally:
            Path(f.name).unlink(missing_ok=True)
    print(
        json.dumps(
            {
                "out": str(args.out),
                "ranking": result["ranking"],
                "coverage": result["coverage"],
            }
        )
    )


if __name__ == "__main__":
    main()
