# Self-improvement for agent skills

![Self-Improvement for Agent Skills: Fix agent instructions using evidence from real runs.](.github/branding/banner.jpg)

Self-improvement is a skill for Codex and Claude Code that helps maintainers improve agent instructions using evidence from real conversations. It traces a user's request to an agent decision and its consequence, changes the instruction responsible, and checks the revision against a failure case and a case that already worked.

**Author** · Johnson Deng

## What does the skill look for?

An agent might ask the user to approve work they already authorized, call helpers for a task one agent can finish, or skip a requested skill because its description excludes the document at hand. Each is a hypothesis until a transcript shows what happened. A stronger host instruction, an unavailable tool, or a change in the user's request can lead to the same outcome.

Consider a synthetic editing task. A user asks for a shorter release note. The agent interprets an instruction to “confirm the audience” as a reason to pause, even though the user named the audience. A maintainer can replay that request and a second one where the audience is genuinely missing. A good revision lets the first edit proceed and preserves the question in the second case.

## How do I review one skill?

Link the skill into your host from the checkout root. Use the directory for each host where you want it available.

```sh
mkdir -p "$HOME/.codex/skills"
ln -s "$PWD/skills/self-improvement" "$HOME/.codex/skills/self-improvement"
# For Claude Code, use ~/.claude/skills as the destination directory.
```

In a fresh session, ask **“Use self-improvement to review my editing skill. Find a repeated correction, check a successful use, and test the smallest justified change.”** The review records the skill's intended result, the evidence, the proposed change and the outcome of verification. A skill can finish a review with its existing instructions intact.

## How does the weekly review choose skills?

The collector ranks skills by distinct turns with observable use in available local transcripts. Repeated reads of one skill in a turn contribute one observation. Explicit requests are reported separately so a missed invocation is still available for investigation. A catalog listing, a skill's popularity, or an agent's assertion that it used a skill cannot establish that the skill improved an answer.

The weekly runner takes up to five ranked skills from the previous complete Monday-to-Monday window. It runs the review with the Codex CLI, accounts for each selected skill, and saves the result under the Monday ending that window. A completed week can be invoked again without starting another review. Use Python 3.14 or later to read compressed sessions.

```sh
python3.14 automation/weekly.py --workspace "$projects_dir" \
  --private-dir "$private_reports_dir" --timezone UTC
```

Supply the directory containing the skills you maintain and a private destination outside published repositories. Set the timezone to the IANA name for your review calendar. Schedule this command on Mondays using the host's scheduler. The runner uses the authenticated local Codex CLI and its configured model. Use `scripts/usage.py` within the skill directory to collect counts without starting a model review.

## What stays private?

The collector processes local transcript files and writes a local index. Its event locators can identify private projects and conversations. During a review, the agent may read relevant turns into its configured model context. Keep indexes, transcripts, snapshots, and weekly reports outside public source control. Use fresh synthetic examples for public documentation or tests.

Read the [skill instructions](skills/self-improvement/SKILL.md) for the evidence and evaluation procedure.
