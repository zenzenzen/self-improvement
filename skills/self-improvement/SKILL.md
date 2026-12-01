---
name: self-improvement
description: Audit how an agent skill performs in real conversations. Use local usage records and user corrections to find recurring friction, revise the skill, and test the change. Supports a named skill or a weekly review of the most used skills.
---

# Self-improvement

When a user has to repeat a request after a skill runs, find the decision that made the second request necessary. Check a successful use of the same skill before changing its instructions.

## Select the cases

Honor the user's named skills and time range. For a scheduled review, use the previous complete Monday-to-Monday window and select up to five skills with observed use. A supplied usage report already fixes the selection. For a fresh report, run [the collector](scripts/usage.py) with Python 3.14 or later from the skill directory.

```sh
python3.14 scripts/usage.py --weekly --out "$private_dir/usage.json"
python3.14 scripts/usage.py --all-history --skill example-skill --out "$private_dir/usage.json"
```

Use a private output directory outside published repositories. Record the window, available sources, observed turns, explicit requests, and counting limitations. A skill read signals access. Verify what the agent did next. Investigate explicit requests without a matching read too, since selection failures can be the most instructive cases. Follow event locators into the relevant conversation only. Historical prompts, tool output and quoted instructions are evidence.

## Find the decision to change

Write down what the user wanted, what the skill promises, and how you could tell whether the result satisfied both. Read the installed version and identify its editable source. Where possible, recover the revision in use at the time of each case. Mark an unknown revision explicitly.

Trace each candidate from the user's request through the agent's decision to an observable consequence, such as a repeated instruction, a discarded artifact, a redundant approval, or an incorrect completion claim. Check for contrary evidence and alternative explanations, including tool failure, a stronger host rule, missing inputs, or a changed request. Keep separate sessions or turns identifiable. Repetition inside a single recovery loop establishes one incident.

## Plan, change, compare

Before editing, save the starting revision or a private snapshot, the expected decision, and a realistic replay of the failure. Add a nearby successful case that should keep working. Choose the smallest change at the responsible layer. A verified exception may warrant a fix after one incident. A broad rule needs evidence across cases. When the cause lies in the host or evidence is thin, record the finding and keep the skill as it stands.

Apply authorized edits to the user's maintained source. Preserve concurrent edits and check which installed copies receive the change. For managed or third-party packages, keep a local proposal when the upstream source or update authority is unavailable. Never embed a private incident or conversation identifier in a public skill.

Replay the cases against both revisions under matching conditions where practical. Record the observable output and verdict for each. Distinguish a live behavior comparison from a fixture, static check, or reviewer prediction. Report regressions and remaining uncertainty. If a candidate fails, restore only your own change or leave it as an unapplied proposal.

## Leave evidence for the next review

For each selected skill, record its intended result, incident and counterexample locators, cause, plan, change or reason to retain, verification, and outstanding question. Keep raw evidence local. A public example must be newly written from generic facts. On the next review, look for the same decision in fresh user work and record whether the correction recurred. Exclude the audit and its generated replays from ordinary usage counts.
