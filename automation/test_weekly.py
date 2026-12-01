"""Run the weekly entry point against a synthetic home and model stand-in."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class WeeklyReview(unittest.TestCase):
    def test_ranks_five_completes_once_and_keeps_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            now = datetime.now(timezone.utc)
            monday = (now - timedelta(days=now.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            stamp = (monday - timedelta(days=1)).isoformat()
            rows = []

            def record(kind, payload):
                rows.append(
                    json.dumps({"type": kind, "timestamp": stamp, "payload": payload})
                )

            record("session_meta", {"id": "synthetic"})
            for index in range(6):
                name = f"fixture-{index}"
                skill = home / ".codex" / "skills" / name / "SKILL.md"
                skill.parent.mkdir(parents=True)
                skill.write_text(f"---\nname: {name}\ndescription: synthetic\n---\n")
                for turn in range(index + 1):
                    record(
                        "event_msg",
                        {"type": "task_started", "turn_id": f"{index}-{turn}"},
                    )
                    record(
                        "response_item",
                        {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_text",
                                    "text": f"<skill><path>{skill}</path></skill>",
                                }
                            ],
                        },
                    )
            transcript = home / ".codex/sessions/example.jsonl"
            transcript.parent.mkdir()
            transcript.write_text("\n".join(rows) + "\n")
            cli = home / "fixture-cli"
            cli.write_text(
                f"#!{sys.executable}\n"
                "from pathlib import Path\nimport json, sys\n"
                "out = Path(sys.argv[sys.argv.index('-o') + 1])\n"
                "rank = json.loads(out.with_name('usage.json').read_text())['ranking']\n"
                "with out.with_name('launches').open('a') as f: f.write('1')\n"
                "reviews = [dict(skill=r['skill'], decision='retained', intent='fixture', "
                "evidence=[], plan='retain', change='none', verification='fixture', follow_up='none') for r in rank]\n"
                "out.write_text(json.dumps({'reviews': reviews}))\n"
            )
            cli.chmod(0o700)
            command = [
                sys.executable,
                str(Path(__file__).with_name("weekly.py")),
                "--workspace",
                tmp,
                "--private-dir",
                str(home / "private"),
                "--codex",
                str(cli),
            ]
            for attempt in range(2):
                subprocess.run(
                    command,
                    env={**os.environ, "HOME": tmp},
                    check=True,
                    capture_output=True,
                )
            directory = home / "private" / monday.date().isoformat()
            review = json.loads((directory / "review.json").read_text())
            self.assertEqual(review["status"], "completed")
            self.assertEqual(
                [r["skill"] for r in review["reviews"]],
                [f"fixture-{i}" for i in range(5, 0, -1)],
            )
            self.assertEqual((directory / "launches").read_text(), "1")


if __name__ == "__main__":
    unittest.main()
