# Ship workflow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a project `ship` skill that drives any tvhub ticket through brainstorm → spec → plan → build → simplify → review → PR, plus one `CLAUDE.md` rule requiring it.

**Architecture:** One skill file at `.claude/skills/ship/SKILL.md`, loaded natively by Claude Code and by omp's `claude` discovery provider (`omp://skills.md:121`). One bullet in `CLAUDE.md`. No hooks, scripts, or tests: the deliverable is instructions, verified by loading the skill in both harnesses.

**Tech Stack:** Markdown skills, frontmatter (`name`, `description`), Claude Code / omp skill discovery.

**Spec:** `docs/superpowers/specs/2026-12-28-ship-workflow-design.md`

## Global Constraints

- No GitHub items between the ticket and the PR: never create issues, comments, or sub-issues; read the ticket, create the PR; nothing else.
- Approval pauses: design/spec+plan, Build, Simplify, Review. Never advance past a pause without an explicit yes.
- No copied skill files, no `.omp` wrapper: `.claude/skills/ship/SKILL.md` is the only copy.
- Direct `wiring` calls stay as-is (simplify skips that finding).

---

### Task 1: Create the `ship` skill

**Files:**
- Create: `.claude/skills/ship/SKILL.md`

**Interfaces:**
- Consumes: global skills `base-brainstorming`, `base-writing-plans`, `executing-plans`, `subagent-driven-development`, `test-driven-development`, `using-git-worktrees`, `simplify`, `finishing-a-development-branch`.
- Produces: the `/ship <issue-number>` user-invoked skill referenced by the `CLAUDE.md` rule in Task 2.

- [ ] **Step 1: Write the skill file**

Create `.claude/skills/ship/SKILL.md` with this exact content:

```markdown
---
name: ship
description: "Use when starting or continuing work on a tvhub GitHub ticket: drives the ticket through design, spec, plan, build, simplify, review and PR with an approval pause after each stage. Invoked with the issue number, e.g. `/ship 251`."
---

# Ship a tvhub ticket

Take GitHub issue #N from ticket to PR. Nothing is posted to GitHub between the ticket and the PR.

## Rules

- Never create or comment on issues or sub-issues. The ticket is read-only input.
- Pause after each stage and wait for an explicit yes before the next: design, Build, Simplify, Review. Do not batch the pause with the following work.
- Work in the worktree `.worktrees/<N>-<slug>` on branch `<N>-<slug>`; run commands from its root.
- Use the issue number from the user's request. If none was given, ask for it.

## Stages

### 1. Ticket
Run `gh issue view <N>` and read the body and comments. Create the worktree with the `using-git-worktrees` skill (branch `<N>-<slug>`).

### 2. Classify and design
Apply the `base-brainstorming` classification and announce it out loud:
- **Architectural** — new subsystem or restructured components: run the full `base-brainstorming` flow, write the spec to `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`, get the user's approval of the spec, write the plan to `docs/superpowers/plans/YYYY-MM-DD-<topic>.md` with `base-writing-plans`, get the user's approval of the plan.
- **Bounded** — a well-scoped change to existing flow: ask the clarifying questions that matter, present a short spec and plan in chat. No files. Get the user's approval.
- **Spike** — a feasibility question: answer it and stop. Implementing a spike's result is a separate ticket.

### 3. Build
Execute the plan with TDD, using `executing-plans` (or `subagent-driven-development` for independent tasks). Every behaviour change follows `test-driven-development`. Verify with the project's checks (CLAUDE.md Tests section; emulator check for UI changes). Commit. Then pause and present what was built and the check results; wait for yes.

### 4. Simplify
Run the `simplify` skill on the branch diff since the default branch. Skip the `wiring` helper finding (see CLAUDE.md). Commit accepted changes. Then pause and present what changed; wait for yes.

### 5. Review
Dispatch two reviewer subagents in parallel, each given the branch diff since the default branch, the ticket text, and (architectural) the spec and plan paths or (bounded) the approved in-chat design:
- **Standards** — the diff against `CLAUDE.md` and the repo's conventions (direct `wiring` calls, `client_verify`, worker-safe tests, and the rest).
- **Spec** — the diff against the spec/plan/design and the ticket: missing behaviour and scope creep.

Fix confirmed findings, commit, then pause and present the findings and fixes; wait for yes.

### 6. PR
Run the `finishing-a-development-branch` skill. The PR body references `#<N>` with a closing keyword so merging closes the ticket, and contains a summary, test evidence, and a merge-risk call. Update `docs/backlog.md` per `CLAUDE.md`. Do not merge; report the PR URL.
```

- [ ] **Step 2: Verify the frontmatter parses and the skill is discoverable**

Run: `head -5 .claude/skills/ship/SKILL.md`
Expected: frontmatter with `name: ship` and a non-empty `description`.

- [ ] **Step 3: Commit**

```bash
git add .claude/skills/ship/SKILL.md
git commit -m "feat: add ship workflow skill"
```

---

### Task 2: Add the `CLAUDE.md` rule

**Files:**
- Modify: `CLAUDE.md` (after the first bullet, the `docs/backlog.md` line)

**Interfaces:**
- Consumes: the `/ship` skill from Task 1.
- Produces: the project rule that points every ticket workflow at `/ship`.

- [ ] **Step 1: Add the rule**

After the first bullet in `CLAUDE.md`, insert:

```markdown
- Ticket work goes through the `ship` skill (`/ship <issue-number>`): design/spec → plan → build → simplify → review → PR, pausing for approval after design, build, simplify and review. Nothing is posted to GitHub between the ticket and the PR: no issues, comments or sub-issues.
```

- [ ] **Step 2: Verify the rule is present**

Run: `grep -n "ship" CLAUDE.md`
Expected: one line containing `` `ship` skill `` and the no-GitHub-items rule.

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: require the ship workflow for ticket work"
```
