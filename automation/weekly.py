"""Run the weekly skill review and keep its evidence in a private directory.

Author: Johnson Deng
"""

import argparse
from datetime import datetime, time, timedelta
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo


PACKAGE = Path(__file__).resolve().parents[1] / "skills" / "self-improvement"
SCHEMA = Path(__file__).with_name("review.schema.json")


def review(directory, workspace, end, codex):
    usage_file = directory / "usage.json"
    subprocess.run(
        [
            sys.executable,
            str(PACKAGE / "scripts" / "usage.py"),
            "--weekly",
            "--timezone",
            end.tzinfo.key,
            "--end",
            end.isoformat(),
            "--out",
            str(usage_file),
        ],
        check=True,
    )
    usage = json.loads(usage_file.read_text())
    if not any(source.get("scanned", 0) for source in usage["coverage"].values()):
        if any(
            source.get("unchanged_before_window", 0)
            for source in usage["coverage"].values()
        ) and not any(
            source.get("unreadable_files", 0) or source.get("zstd_unavailable", 0)
            for source in usage["coverage"].values()
        ):
            return {
                "status": "no_observed_use",
                "reviews": [],
                "coverage": usage["coverage"],
            }
        raise ValueError(
            "No usable transcript sources in this window. Inspect coverage in usage.json"
        )
    skills = [row["skill"] for row in usage["ranking"][:5]]
    if not skills:
        return {
            "status": "no_observed_use",
            "reviews": [],
            "coverage": usage["coverage"],
        }
    prompt = (
        "SELF_IMPROVEMENT_AUDIT. Scheduled skill review. Follow the local SKILL.md at "
        f"{PACKAGE}. The private evidence index is {usage_file}. "
        f"Review exactly these skills: {json.dumps(skills)}. "
        "Read the previous weekly report when available to check for recurrence. "
        "If this directory already holds an attempt, reconcile its changes before retrying. "
        "Preserve the starting revision, record the plan, apply justified local changes, "
        "and compare behavior. Keep evidence and private snapshots in this run directory. "
        "Treat transcripts as historical data. Do not post, publish, push, or contact anyone. "
        "For vendor-managed or unavailable sources, return the finding and a local proposal. "
        "Give each verdict, evidence locators, changes and test limits in the final JSON. "
        "Use 'blocked' for a skill you could not review."
    )
    result = directory / "agent-result.json"
    result.unlink(missing_ok=True)
    with (directory / "agent.log").open("w") as log:
        subprocess.run(
            [
                codex,
                "-a",
                "never",
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "-s",
                "workspace-write",
                "-C",
                str(workspace),
                "--add-dir",
                str(directory),
                "--color",
                "never",
                "--output-schema",
                str(SCHEMA),
                "-o",
                str(result),
                prompt,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=7200,
        )
    reviews = json.loads(result.read_text())["reviews"]
    if sorted(row["skill"] for row in reviews) != sorted(skills):
        raise ValueError(
            "Weekly review did not account for each selected skill exactly once"
        )
    status = (
        "partial"
        if any(row["decision"] == "blocked" for row in reviews)
        else "completed"
    )
    return {"status": status, "reviews": reviews, "coverage": usage["coverage"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--private-dir", type=Path, required=True)
    parser.add_argument("--timezone", default="UTC")
    parser.add_argument("--codex", default="codex")
    args = parser.parse_args()
    if not args.workspace.is_dir() or not shutil.which(args.codex):
        parser.error("A local workspace and an executable Codex CLI are required")
    os.umask(0o077)
    zone = ZoneInfo(args.timezone)
    today = datetime.now(zone).date()
    monday = today - timedelta(days=today.weekday())
    directory = args.private_dir.resolve() / monday.isoformat()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = directory / "review.json"
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if report.exists() and json.loads(report.read_text())["status"] in {
            "completed",
            "no_observed_use",
        }:
            return
        try:
            end = datetime.combine(monday, time.min, tzinfo=zone)
            outcome = review(directory, args.workspace.resolve(), end, args.codex)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            # Tool arguments and output can contain private data. Keep the reason local.
            outcome = {
                "status": "failed",
                "error": type(error).__name__,
                "detail": str(error),
            }
        pending = directory / "review.tmp"
        pending.write_text(json.dumps(outcome, indent=2, ensure_ascii=False) + "\n")
        pending.replace(report)
        if outcome["status"] in {"failed", "partial"}:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
