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

## Earlier retained-work checkpoint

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

## Completed branch and worktree closure

PR #2 merged as `8161634ad344303e7cbd13cef55a4a80645486db` after all three
PR workflows succeeded at head `fa4dc5957fc00a83f03f6db22f5a7cda7adc2cc8`.
Those runs are Application installers `46736886715`, Native artifacts `46736886591`,
and Project records `46736886688`.
The merged-main records run `46788646720` also succeeded.

All three temporary worktrees were clean before retirement.
The coordinator ran `git switch --detach` inside each worktree, then moved it with
`git worktree move` to these retained paths:

| Worktree | Retained path | Retained HEAD |
| --- | --- | --- |
| Delivery and audits | `E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-cpp-delivery-parity-20261201` | `b342a5e48974814520ba558419bfaf09880dd4ec` |
| PR workflows | `E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-cpp-pr-validation-20261202` | `fa4dc5957fc00a83f03f6db22f5a7cda7adc2cc8` |
| User READMEs | `E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-cpp-user-readme-20261202` | `70a4056be1e185dd29aa45be83f90112564a0fb0` |

After proving the PR branch was an ancestor of main, the coordinator deleted
its local and remote refs. `git branch -a` now lists only `main`, `origin/main`,
and the symbolic `origin/HEAD`. `git ls-remote --heads origin` returns only main.
`gh pr list --state open` returns an empty list.
No file was deleted. The earlier source workspace remains unchanged.
The main checkout still preserves its unrelated Trellis/template, helper, and icon files.

## Three-language README receipt

| Path | Separate content commit | Follow-up |
| --- | --- | --- |
| `README.md` | `0063b0ef17bce5ea9fc5fb3ad76c2bc500573be0` | License-notes link: `70a4056be1e185dd29aa45be83f90112564a0fb0` |
| `docs/README.zh-CN.md` | `0c732beb44f6eaec93cc58c7cd6d4b04068676fb` | None |
| `docs/README.zh-TW.md` | `b4663ce3205dc93a123d4a10c256c88327f19890` | None |
| `docs/development.md` | `00ff1610d8e83946ae55694782b84213aebd624d` | Developer content moved from the former English document |

All three user READMEs use the application title QFLIForge.
Their facts and section order match. P9's bounded review passed at `70a4056`.
Commit `fa4dc59` adds mandatory hosted Chinese checks without a baseline.
Project records `46736886688` and `46788646720` passed those checks.

Final bookkeeping changes only documentation and Trellis records.
The coordinator runs exact-head application and records checks after the last such commit.
The GitHub run records and final receipt identify that head without a recursive final-SHA claim here.
Native reuse provenance is recorded in `desktop-download-split-2026-12-01.md`.
The broader task remains open for real desktop setup and device/signing acceptance.
Cross-app toolchain implementation waits for next coordinator `w6D:p1` to freeze its contract.
