---
name: ship
description: "Use when starting or continuing work on a tvhub GitHub ticket: drives the ticket through design, spec, plan, build, simplify, review and PR with an approval pause after each stage. Invoked with the issue number, e.g. `/ship 251`."
---

# Ship a tvhub ticket

Take GitHub issue #N from ticket to PR. Nothing is posted to GitHub between the ticket and the PR.

## Rules

- Never create or comment on issues or sub-issues. The ticket is read-only input. The only GitHub side effects allowed are the PR and the Android release tag in Build.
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
Execute the plan with TDD, using `executing-plans` (or `subagent-driven-development` for independent tasks). Every behaviour change follows `test-driven-development`. Verify with the project's checks (CLAUDE.md Tests section; emulator check for UI changes). Commit.

Then, if the branch diff touches `frontend/` (anything that ships in the Android APK; a backend-only change skips this), cut a new Android release on the branch head:
1. Read the latest release tag: `git tag --list 'android-v*' --sort=-v:refname | head -1`. Propose the next patch version (e.g. `android-v0.7.19` → `0.7.20`).
2. Ask the user with an `ask` form whose single text field is prefilled with the proposed version, so they can edit it or decline. Use their answer verbatim as the version.
3. Push tag `android-v<version>`: `git tag android-v<version> && git push origin android-v<version>`. This triggers `.github/workflows/android-release.yml`, which builds `tvhub.apk` and creates the GitHub release. Wait for the run to succeed (`gh run watch`), then report the release URL. If it fails, diagnose and fix in the Build loop before pausing.

Then pause and present what was built, the check results, and the Android release (or why none was cut); wait for yes.

### 4. Simplify
Run the `simplify` skill on the branch diff since the default branch. Skip the `wiring` helper finding (see CLAUDE.md). Commit accepted changes. Then pause and present what changed; wait for yes.

### 5. Review
Dispatch two reviewer subagents in parallel, each given the branch diff since the default branch, the ticket text, and (architectural) the spec and plan paths or (bounded) the approved in-chat design:
- **Standards** — the diff against `CLAUDE.md` and the repo's conventions (direct `wiring` calls, `client_verify`, worker-safe tests, and the rest).
- **Spec** — the diff against the spec/plan/design and the ticket: missing behaviour and scope creep.

Fix confirmed findings, commit, then pause and present the findings and fixes; wait for yes.

### 6. PR
Run the `finishing-a-development-branch` skill. The PR body references `#<N>` with a closing keyword so merging closes the ticket, and contains a summary, test evidence, and a merge-risk call. Update `docs/backlog.md` per `CLAUDE.md`. Do not merge; report the PR URL.
