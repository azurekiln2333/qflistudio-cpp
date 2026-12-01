# Branch closure and retained worktrees

The user authorized branch closure on 2026-12-02.
Later instructions require retaining files in `E:/MyNewProjects/Temp/ARecyclerBin`.
No file deletion is part of this work.

## Retired remote branches

The coordinator fetched GitHub refs and checked each tip with
`git merge-base --is-ancestor <tip> origin/main`.
All three checks returned exit code 0.
The independent Pi audit also found zero branch-only commits.

| Removed remote branch | Retained commit in main history |
| --- | --- |
| `ci/app-installers` | `1969ef40d69134e45eaab6b558d71b96cf9be68a` |
| `ci/cloud-validation` | `82f344657b5074698aa934db77408599d26024c5` |
| `ci/ui-core-installers-20261121` | `dcb4355a6e9e3526db8b69956959dc1680a44872` |

GitHub confirmed deletion of these three branch refs.
No corresponding local branches or registered worktrees existed in this clone.
No archive tag was needed because every tip is already an ancestor of main.

## Active retained work

- `ci/pr-validation` remains active for the required PR-trigger changes.
- The detached delivery worktree holds published documentation and coordination records.
- The detached user-README worktree holds the approved three-language rewrite.
- The main checkout's unrelated Trellis and icon changes remain preserved.

After validation and merge, detach each temporary worktree before moving it.
Use `git worktree move` to a distinct path inside `E:/MyNewProjects/Temp/ARecyclerBin`.
Delete a merged local and remote branch only after its worktree is detached and moved.
Worktrees outside `E:/MyNewProjects/Temp` are inventory-only.
The user owns emptying the recycling directory.

Final closure still requires no open PRs, only main branch refs,
and successful workflows on the eventual latest main revision.

## Added user-documentation scope

The user approved three matching README files on 2026-12-02:
`README.md`, `docs/README.zh-CN.md`, and `docs/README.zh-TW.md`.
The English file is the default.
Chinese uses the approved skill's smooth mode and Taiwan usage for Traditional Chinese.
The title follows the application label.
These files explain the product, capabilities, platforms, and first use.
Developer material moves to `docs/development.md` with its information preserved.
Each file receives a separate Conventional Commit without attribution.
The existing records workflow will check the Chinese README files on GitHub.
