# Git and Commit Standards

## Commit message
Use Conventional Commits: `type(scope): concise imperative summary`.
Types: feat, fix, refactor, perf, test, docs, style, build, ci, chore, revert.
Examples:
- `feat(quotation): add template management`
- `fix(customer): prevent duplicate records`
- `refactor(project): isolate lifecycle rules`
- `test(quotation): cover version history`
Use `!` and/or `BREAKING CHANGE:` for breaking changes.

## Atomicity
One commit represents one coherent, reviewable logical change. Include relevant tests.
Do not mix unrelated features, formatting sweeps and refactors. Avoid meaningless micro-commits.

## Branches
Recommended: feature/, fix/, refactor/, hotfix/, release/. Follow repository policy.

## Before commit
Inspect status and staged/unstaged diff; scan secrets; exclude unrelated user changes, generated artifacts and local data;
run applicable checks. Stage explicit paths when unrelated changes exist.

## Permissions
Read-only Git inspection is autonomous. Local branch/commit follows project/user policy.
Push, force-push, merge, rebase, tag, release and deployment follow repository policy and explicit authorization.
A local commit is not proof of remote delivery.

## Merge/release
Review both sides of conflicts; never blindly choose ours/theirs. Re-run affected checks after conflict resolution.
Release records exact commit/artifact, notes, compatibility and migration information.
