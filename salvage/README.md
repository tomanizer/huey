# Salvage from corrupt local clones (2026-12-01)

Recovered from the corrupt local huey clones before they were deleted.
Not intended for merge. Kept for reference only.

- `stashes/stash-N.patch`: `git stash show -p` of local stashes
  - 0: On dev: pre-sync-dev-worktree-2026-03-10
  - 1: WIP on fix/e2e-helper-and-accessibility (c89f3be)
  - 2: On fix/160-cells-double-sql: ci-fixes-unknown-fields
  - 3: WIP on copilot/reject-unknown-query-fields (79c075d)
  - (stash 4, auto-stash-before-pr118-merge, was unreadable)
- `branches/<branch>/`: `git format-patch` output of local-only branch tips (partial; some objects were missing)
- Branch `backup/dev-frontend-copy-to-table` holds the full 10-commit local backup branch.
