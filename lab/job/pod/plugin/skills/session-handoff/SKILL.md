---
name: session-handoff
description: Save the state of the current Claude Code session to a handoff file in the repo's artifacts folder so a fresh session can continue the work, or resume from the latest handoff. Use when the user says stop, pause, hand off, save context, wrap up for now, or continue from the handoff; when the context window is nearly full; or at the start of a session when artifacts/handoffs holds a recent file.
argument-hint: "save [what the next session should do] | resume [path]"
---

# session-handoff

Moves work from one Claude session to the next without re-explaining. Two modes: **save** (stopping) and **resume** (starting). Handoffs live in the repository's `artifacts/handoffs/` folder, which should be git-ignored. Never `git add` them, never commit, never push.

It writes into the repo (not the OS temp directory), keeps a `LATEST.md` pointer, verifies the saved state against the repo on resume, and records the rules and loop state a new session would otherwise get wrong.

## Mode: save

1. **Collect facts with commands, not memory.** Run read-only git commands (`git status`, `git log`, `git worktree list`, `git stash list`, `git check-ignore artifacts/handoffs`) and list branch, head, upstream, uncommitted files, recent commits, worktrees, stashes, recent specs/plans, execution ledgers, existing handoffs, and whether `artifacts/handoffs` is ignored. If the folder is not ignored, tell the user and still never stage it.
2. **Write** `<repo>/artifacts/handoffs/YYYY-MM-DD-HHMM-<short-slug>.md` using the template below. Create the folder if needed. If the repo has no `artifacts/` convention, ask where before writing.
3. **Do not duplicate** content that already lives in a spec, plan, ADR, commit or research file: link it by path. The handoff holds what only this conversation knows.
4. **Redact.** Never write a secret value (API keys, passwords, tokens, connection strings, personal data). Name the variable or file where it lives instead. Then scan: `grep -nEi "sk-[A-Za-z0-9_-]{10,}|(api[_-]?key|password|passwd|token|secret)[\"']?\s*[=:]\s*[^ <]" <file>` and fix every hit.
5. **Update the pointer.** Write `artifacts/handoffs/LATEST.md` containing the new file's path and a one-line summary (overwrite; not a symlink).
6. **Tell the user** the path and the exact resume line: `/session-handoff resume`, or paste "Read artifacts/handoffs/<file> and continue".
7. Do not start new work after saving. If the user asked for a particular focus for the next session (the argument), tailor sections 1, 7 and 8 to it.

### Template (keep it under about 150 lines; omit empty sections)

```markdown
# Handoff: <title>
Saved: <date time> · Repo: <path> · Branch: <name> @ <sha> · Written by: <session purpose>

## 1. Goal and status
<One paragraph: what we are doing, why, where it stands right now.>

## 2. Standing rules for this work
<The user's instructions that still bind the next session: commit/approval rules, what must not be committed,
paid-call policy, tool/environment rules, secrets handling, style preferences. Quote the user where it matters.>

## 3. Repository state (from git)
<Branch/sha/upstream, unpushed commits, uncommitted and untracked files with a one-line purpose each,
worktrees, background jobs started this session and the files their output goes to.>

## 4. Decisions made
<Decided (the user said so) vs proposed (not yet confirmed). Only what is not already in a spec or plan.>

## 5. Read first (in order)
<Spec, plan, ledger, research files, memory index entries: paths only.>

## 6. Done / in progress / not started
<Checklist with commit shas for what is done. Mark anything explicitly "NOT started on the user's instruction".>

## 7. Next actions
<Ordered; each with the exact command or skill to run. Include what NOT to do yet.>

## 8. Open questions and waiting on the user
<Decisions only the user can make, pending approvals, items blocked on them.>

## 9. Gotchas learned
<Things that cost time: flaky commands, wrong first guesses, environment quirks.>

## 10. Paid or destructive actions
<Anything that spends money or deletes data: what, estimated cost, whether approved. Money spent so far.>

## 11. Loop state (only if an orchestration/execution loop is running)
<Who orchestrates, who executes, the temporary branch, ledger path, last completed task, next task, review rules,
stop conditions, what to report to the user.>

## 12. Skills to load
<Names only.>
```

## Mode: resume

1. **Find the handoff:** the path in the argument, else `artifacts/handoffs/LATEST.md`'s pointer, else the newest file in `artifacts/handoffs/`. If several are from the last 7 days and the newest is not clearly the right one, show the titles and ask once.
2. **Read it fully**, then **verify it against the repo** before trusting it: run the same commands; check the recorded branch matches, `git merge-base --is-ancestor <recorded sha> HEAD` succeeds, the listed uncommitted files still exist, and the spec/plan/ledger paths exist. Report drift in at most three lines; where reality differs from the handoff, reality wins.
3. **Load** the skills named in section 12 and honour section 2 as standing instructions, exactly as if the user had just said them.
4. **State the plan back in a few lines:** where things stand, the next action, anything marked not-to-start, anything waiting on the user. Do not execute work the handoff marks as not started on the user's instruction unless the user says go. If section 8 has open questions, ask the first one.
5. **Mark it used:** append `Resumed: <date time>` to the end of the handoff file. Never delete or rewrite it.

## Notes
- A handoff is a working document, not memory. Durable facts about the user or project still belong in the auto-memory directory; do not copy handoffs there.
- Optional, only if the user asks: a SessionStart hook that prints "handoff available: <path>". This skill never edits settings or hooks.
- If a conversation spans several independent efforts, write one handoff per effort.
