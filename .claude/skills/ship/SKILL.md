---
name: ship
description: "Use when starting or continuing work on a tvhub GitHub ticket: drives the ticket through design, spec, plan, build, simplify, review and PR, pausing for approval after design, build, simplify and review. Invoked with the issue number, e.g. `/ship 251`."
---

# Ship a tvhub ticket

Take GitHub issue #N from ticket to PR. Nothing is posted to GitHub between the ticket and the PR.

## Rules

- Never create or comment on issues or sub-issues. The ticket is read-only input. The only GitHub side effects allowed are the PR and the Android release tag.
- Pause after each stage and wait for an explicit yes before the next: design, Build, Simplify, Review. Do not batch the pause with the following work.
- Work in the worktree `.worktrees/<N>-<slug>` on branch `<N>-<slug>`; run commands from its root. Never commit on local `master`.
- Commit with `git commit` from the worktree root. The eval `commit` helper only sees the main checkout, not the worktree (#246).
- Use the issue number from the user's request. If none was given, ask for it.

## Stages

### 1. Ticket
Run `gh issue view <N>` and read the body and comments. Run `git fetch origin`, then create the worktree from `origin/master` with the `using-git-worktrees` skill (branch `<N>-<slug>`).

Then check each point of the ticket against the current code in the worktree: a ticket can predate refactors that moved, fixed or removed what it describes. Before designing, report which points still hold, which changed, and which are already done (#102: the API rating check it named no longer existed, and one of its Watchlist cases was already handled).

### 2. Classify and design
Apply the `base-brainstorming` classification and announce it out loud:
- **Architectural** — new subsystem or restructured components: run the full `base-brainstorming` flow, write the spec to `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`, get the user's approval of the spec, write the plan to `docs/superpowers/plans/YYYY-MM-DD-<topic>.md` with `base-writing-plans`, get the user's approval of the plan.
- **Bounded** — a well-scoped change to existing flow: ask the clarifying questions that matter, present a short spec and plan in chat. No files. Get the user's approval.
- **Spike** — a feasibility question: answer it and stop. Implementing a spike's result is a separate ticket.

Whatever the class, read the ADRs in `docs/adr/` whose title touches the change (the list is in CLAUDE.md "Decisions"), and use `GLOSSARY.md` terms. The design names the ADRs it relies on. If it contradicts one, say so before anything else; the user then approves a new ADR that replaces it as part of the design.

### 3. Build
Execute the plan with TDD, using `executing-plans` (or `subagent-driven-development` for independent tasks). Every behaviour change follows `test-driven-development`. Verify with the project's checks (CLAUDE.md Tests section). Commit.

Judge a check by its exit code, never by grep-filtered output: Vitest fails the run on an unhandled error even when every test passes (#270: the first `android-v0.7.25` run failed on one the filtered local run hid).

If the branch diff touches `frontend/`, verify the changed screen on the user's USB-connected phone yourself before pausing: install the build (`adb install -r <apk>`), drive to the changed screen, capture `adb exec-out screencap -p > <tmp>.png`, and look at it. Never ask the user whether they can see the change; show the screenshot. A local debug APK can't replace the phone's release install (version downgrade and signature mismatch; uninstalling wipes the saved token): verify a branch build with `pwsh frontend/scripts/emulator.ps1 -Apk <debug apk>` instead. A worktree build needs `frontend/android/local.properties` with `sdk.dir`. If the emulator can't run (the script wakes the TV, or warns and continues if it stays off, #288) and the release isn't deferred, cut the release first and `adb install -r` its `tvhub.apk` on the phone (#169).

**Android release.** When the branch diff touches `frontend/` (anything in the APK; backend-only changes skip this):
- If the diff does **not** touch backend deploy paths (`src/**`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `deploy/**`), cut the release now on the branch head (steps below).
- If it **does**, the app needs the new backend live first, and the backend deploys only from `master` (`.github/workflows/deploy-backend.yml`). Defer the release to stage 7 and say so at the pause.

Release steps:
1. Read the latest tag: `git tag --list 'android-v*' --sort=-v:refname | head -1`. Propose the next patch version (e.g. `android-v0.7.19` → `0.7.20`).
2. Ask the user with an `ask` form whose single text field is prefilled with the proposed version, so they can edit it or decline. Use their answer verbatim.
3. `git tag android-v<version> <commit> && git push origin android-v<version>`. This triggers `.github/workflows/android-release.yml`, which builds `tvhub.apk` and creates the GitHub release. Watch the run to success, then report the release URL. If it fails, fix it in the Build loop.

Then pause and present what was built, the check results, the phone screenshot (if any), and the Android release (cut, deferred, or why none); wait for yes.

### 4. Simplify
Run the `simplify` skill on the branch diff since `origin/master`. Skip any finding an ADR in `docs/adr/` already rejects (the `wiring` helper is ADR 0002). Commit accepted changes. Then pause and present what changed; wait for yes.

### 5. Review
Dispatch two reviewer subagents in parallel, each given the branch diff since `origin/master`, the ticket text, and (architectural) the spec and plan paths or (bounded) the approved in-chat design:
- **Standards** — the diff against `CLAUDE.md`, the ADRs in `docs/adr/`, `GLOSSARY.md` terms and the repo's conventions (direct `wiring` calls, `client_verify`, worker-safe tests, and the rest).
- **Spec** — the diff against the spec/plan/design and the ticket: missing behaviour and scope creep.

Fix confirmed findings, commit, then pause and present the findings and fixes; wait for yes.

### 6. PR
1. `git fetch origin` and merge `origin/master` into the branch. If the branch bumps `SCHEMA_VERSION` and master bumped it too, renumber the branch's migration above master's, then re-run the suites.
2. Run the `finishing-a-development-branch` skill. Write the PR body to a fresh file from `mktemp` and pass it with `--body-file`; never reuse a fixed path. The body references `#<N>` with a closing keyword so merging closes the ticket, and contains a summary, test evidence, a merge-risk call, the ADRs the change relies on or adds, and whether an Android release is deferred to after merge. A new ADR's title goes into CLAUDE.md "Decisions" in the same PR.
3. Update `docs/backlog.md` per `CLAUDE.md`. Do not merge; report the PR URL.

### 7. Deferred Android release (only when Build deferred it)
After the user merges the PR: find the `deploy-backend` run for the merge commit and watch it to success. Then run the release steps from Build on the merge commit (`origin/master` after `git fetch`).
Then verify the changed screen on the release with `pwsh frontend/scripts/emulator.ps1` without `-KeepToken`: a release can't update the emulator's earlier install, and with `-KeepToken` the script stops instead of reinstalling. A failing TV check at the end doesn't block checking screens that don't need the TV.
