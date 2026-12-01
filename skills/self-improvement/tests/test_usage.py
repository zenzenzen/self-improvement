import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import usage

T = "2026-03-03T00:00:00Z"
END = usage.instant("2026-03-09T00:00:00Z")
START = usage.instant("2026-03-02T00:00:00Z")


def codex(typ, payload, t=T):
    return dict(timestamp=t, type=typ, payload=payload)


def msg(text, role="user", t=T):
    return codex(
        "response_item",
        dict(type="message", role=role, content=[dict(type="input_text", text=text)]),
        t,
    )


def turn(key):
    return codex("event_msg", dict(type="task_started", turn_id=key))


def call(key, cmd, body, status=0):
    return [
        codex(
            "response_item",
            dict(type="custom_tool_call", name="exec", call_id=key, input=cmd),
        ),
        codex(
            "response_item",
            dict(
                type="custom_tool_call_output",
                call_id=key,
                output=[
                    dict(
                        type="input_text",
                        text=json.dumps({"exit_code": status, "output": body}),
                    )
                ],
            ),
        ),
    ]


def claude(typ, uuid, content, **extra):
    return dict(
        type=typ,
        timestamp=T,
        uuid=uuid,
        sessionId="conversation",
        message={"content": content},
        **extra,
    )


class Counts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.read = "cat ~/.codex/skills/sample/SKILL.md"
        self.body = "---\nname: sample\ndescription: example\n---\nprivate sample body"
        pkg = self.home / ".codex/skills/sample/SKILL.md"
        pkg.parent.mkdir(parents=True)
        pkg.touch()

    def write(self, source, name, rows):
        p = usage.sources(self.home)[source] / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return p

    def report(self):
        return usage.report(self.home, {"sample"}, START, END, "UTC")

    def test_count_successes_once_exclude_failed_search_and_audit(self):
        rows = [
            codex("session_meta", {"id": "chat"}),
            turn("1"),
            msg("use sample please"),
            *call("a", self.read, self.body),
            *call("b", self.read, self.body),
            turn("2"),
            msg("look at this sample"),
            *call("c", "rg --files ~/.codex/skills/sample/SKILL.md", self.body),
            turn("3"),
            *call("d", self.read, self.body, 1),
            turn("4"),
            msg("SELF_IMPROVEMENT_AUDIT"),
            *call("e", self.read, self.body),
            turn("5"),
            msg("review sample"),
            *call("f", self.read, self.body),
            turn("6"),
            msg("# AGENTS.md instructions with $sample"),
            msg("Use $sample", "developer"),
            *call(
                "x",
                "cat /tmp/.docpipe/ID/document.md",
                "## name: sample description: Example",
            ),
            turn("7"),
            msg("plain user question"),
            msg("$sample", t="2026-03-09T00:00:00Z"),
        ]
        self.write("codex_active", "chat.jsonl", rows)
        self.write("codex_archive", "chat.jsonl", rows)
        self.write(
            "codex_active",
            "child.jsonl",
            [
                codex("session_meta", {"id": "child", "source": {"subagent": {}}}),
                *rows[1:],
            ],
        )
        report = self.report()
        self.assertEqual(report["ranking"][0]["observed_turns"], 2)
        self.assertEqual(report["ranking"][0]["requested_turns"], 1)
        self.assertEqual(report["coverage"]["codex_active"]["subagent"], 1)
        self.assertEqual(
            {e["turn"] for e in report["events"] if e["kind"] == "inspection"}, {"5"}
        )
        self.assertNotIn("private sample body", json.dumps(report))

    def test_claude_native_command_tool_and_mirror(self):
        rows = [
            claude("user", "u1", "<command-name>/sample</command-name>"),
            claude(
                "user",
                "m1",
                [
                    dict(
                        type="text",
                        text="Base directory for this skill: /host/skills/sample\n\nprivate",
                    )
                ],
                isMeta=True,
            ),
            claude(
                "assistant",
                "a1",
                [
                    dict(
                        type="tool_use", id="b", name="Skill", input={"skill": "sample"}
                    )
                ],
            ),
            claude(
                "user",
                "b1",
                [dict(type="tool_result", tool_use_id="b", content="launched")],
            ),
            claude("user", "u2", "please repeat"),
            claude(
                "assistant",
                "a2",
                [
                    dict(
                        type="tool_use",
                        id="bad",
                        name="Skill",
                        input={"skill": "sample"},
                    )
                ],
            ),
            claude(
                "user",
                "b2",
                [
                    dict(
                        type="tool_result",
                        tool_use_id="bad",
                        content="<tool_use_error>missing</tool_use_error>",
                    )
                ],
            ),
        ]
        self.write("claude_projects", "p/conversation.jsonl", rows)
        self.write("claude_desktop", "d/conversation.jsonl", rows)
        self.write("claude_desktop", "d/audit.jsonl", rows)
        self.write("claude_desktop", "d/subagents/agent-abc.jsonl", rows)
        report = self.report()
        self.assertEqual(report["ranking"][0]["observed_turns"], 1)
        self.assertEqual(report["ranking"][0]["requested_turns"], 1)
        self.assertEqual(
            len([e for e in report["events"] if e["kind"] == "failed_load"]), 1
        )
        self.assertEqual(
            report["coverage"]["claude_desktop"]["desktop_audit_stream_excluded"], 1
        )

    def test_plugin_identity_and_direct_action(self):
        pkg = (
            self.home / ".codex/plugins/cache/provider/editing/2/skills/sample/SKILL.md"
        )
        pkg.parent.mkdir(parents=True)
        pkg.touch()
        rows = [
            codex("session_meta", {"id": "chat"}),
            turn("root"),
            *call("p", f"cat {pkg}", self.body),
            codex(
                "response_item",
                dict(
                    type="function_call",
                    name="exec_command",
                    call_id="script",
                    arguments=json.dumps(
                        {"cmd": "python3 /mock/skills/sample/scripts/render.py example"}
                    ),
                ),
            ),
            codex(
                "response_item",
                dict(
                    type="function_call_output",
                    call_id="script",
                    output="Process exited with code 0\nOutput:\nRendered",
                ),
            ),
        ]
        self.write("codex_active", "chat.jsonl", rows)
        r = usage.report(self.home, set(), START, END, "UTC")
        self.assertEqual(
            {item["skill"] for item in r["ranking"]}, {"editing:sample", "sample"}
        )
        self.assertEqual(r["events"][0]["kind"], "skill_read")
        self.assertEqual(r["events"][1]["kind"], "skill_script")

    def test_empty_missing_compression_and_window(self):
        p = self.write(
            "codex_active",
            "rows.jsonl",
            [
                codex("session_meta", {"id": "chat"}),
                turn("test"),
                msg("$sample", t=START.isoformat()),
            ],
        )
        p.write_bytes(p.read_bytes() + b'{"broken\n')
        compressed = p.with_suffix(".jsonl.zst")
        if usage.zstd:
            compressed.write_bytes(usage.zstd.compress(p.read_bytes()))
        else:
            compressed.write_bytes(b"unavailable")
        r = self.report()
        self.assertEqual(r["ranking"], [])
        self.assertEqual(r["skills"]["sample"]["requested_turns"], 1)
        self.assertEqual(
            r["coverage"]["codex_active"]["malformed_rows"], 2 if usage.zstd else 1
        )
        self.assertEqual(r["coverage"]["claude_desktop"], {"missing_root": 1})
        self.assertEqual(
            usage.weekly_end(
                usage.instant("2026-03-10T00:00:00Z"), ZoneInfo("America/New_York")
            ).isoformat(),
            "2026-03-09T00:00:00-04:00",
        )


if __name__ == "__main__":
    unittest.main()
