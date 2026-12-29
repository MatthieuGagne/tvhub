# Ship workflow design

## Problem

Ticket work in tvhub follows no fixed process. Tickets are often barebone, and
steps such as simplify and review get skipped. We want one path from a GitHub
ticket to a PR, used the same way in Claude Code and omp.

## Decisions

- **Both harnesses, one file.** The workflow lives in
  `.claude/skills/ship/SKILL.md`. Claude Code loads it natively; omp loads
  project `.claude/skills` through its `claude` discovery provider. There is
  no wrapper or copy.
- **Guidance, not hooks.** Enforcement is the skill plus one `CLAUDE.md` rule.
  There are no hooks, state files, or runtime gates.
- **No GitHub items between the ticket and the PR.** The workflow never
  creates issues, comments, or sub-issues. The ticket is read-only input; the
  PR is the only GitHub item it creates.

## Workflow

Invoked with an issue number (`ship 251`).

1. **Ticket.** Read issue #N with `gh issue view`. Create the worktree
   `.worktrees/<N>-<slug>` (`using-git-worktrees`).
2. **Classify and design.** Apply `base-brainstorming`'s classification and
   announce it:
   - *Architectural*: full brainstorm, spec at
     `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`, plan at
     `docs/superpowers/plans/YYYY-MM-DD-<topic>.md` (`base-writing-plans`).
     The user approves the spec, then the plan.
   - *Bounded*: clarifying questions, then a short spec and plan in chat. The
     user approves them. No files.
   - *Spike*: answer the question; no build. Shipping a spike's result is a
     new ticket.
3. **Build.** Execute the plan with TDD (`executing-plans` or
   `subagent-driven-development`; `test-driven-development`). Stop for user
   approval.
4. **Simplify.** Run `simplify` on the branch diff, honouring the
   `CLAUDE.md` exception for direct `wiring` calls. Stop for user approval.
5. **Review.** Two reviewer subagents in parallel, each given the branch diff:
   - *Standards*: the diff against `CLAUDE.md` and the repo's conventions.
   - *Spec*: the diff against the approved spec and plan (or the in-chat
     design) and the original ticket: missing behaviour and scope creep.
   Fix the findings, then stop for user approval.
6. **PR.** `finishing-a-development-branch`. The PR body references `#N` with
   a closing keyword, so the merge closes the ticket. Update
   `docs/backlog.md` per `CLAUDE.md`.

The user approves after the design, Build, Simplify, and Review. Nothing
advances past a stop without an explicit yes.

## `CLAUDE.md` rule

One bullet: ticket work goes through the `ship` skill, and nothing is
posted to GitHub between the ticket and the PR.

## Out of scope

Hooks, per-branch state files, emulator gates in review, and changes to the
global skills.
