# Implementation plan

## Separate-download implementation (2026-12-01)

The user requested independent desktop package downloads.
The temporary worktree is detached under `E:/MyNewProjects/Temp`.
The main checkout and its unrelated changes remain untouched.

- [x] Replace the three desktop directory uploads with seven raw file uploads.
- [x] Use `archive: false` and each package filename as the artifact name.
- [x] Add three evidence ZIPs with four explicit record paths each.
- [x] Add separate package and evidence links to job summaries.
- [x] Preserve existing packaging, mobile/Flutter uploads, action pins, and permissions.
- [x] Independent source/diff review passed for the final workflow.
- [x] Publish the reviewed workflow as `2dd49f2` under the user's commit/push authorization.
- [ ] Verify the new artifact contract on GitHub-hosted runners.

Application run `46720451625` validates the download change.
The user subsequently required PR CI before merging code or workflow changes.
Policy commit `0aab184` records that rule and the retained-worktree recycling procedure.
Project records run `46724561312` passed for that policy commit.
The `ci/pr-validation` follow-up adds missing PR triggers through a reviewed PR.

A successful all-target run should contain fourteen application artifacts.
Seven are raw desktop package files, three are evidence ZIPs, and four are mobile archives.
Seven Flutter archives bring this count to twenty-one, excluding native artifacts.
Evidence names are `app-windows-x64-evidence`, `app-linux-x64-evidence`,
and `app-macos-universal-evidence`.
Each contains only `SHA256SUMS`, `SIGNING.txt`, `provenance.json`, and `LICENSE`.

Baseline run `46179847862` passed at `e3bc51a` with the old grouped upload schema.
It does not validate the new upload behavior.
No local build, test, lint, installation, artifact download, or cleanup occurred.
Historical commands and grouped-artifact gates below remain dated planning evidence.
Cloud-only policy and the new download contract override them.
See `reports/desktop-download-split-2026-12-01.md` for the implementation record.

## Current checkpoint (2026-11-25)

Coordinator merge `b5896d9` integrates the environment, icon and portable-package
work; `9e34dcc` fixes core-patch test line endings. Commits `5f8f962`, `7eb0dd5`,
`2924b76`, `b894ec1` and `d673a23` are included. This is local integration, not
publication or a new passing cloud run. The historical order and local commands
below are retained as planning evidence and are superseded where noted here.
All builds and future integrated validation run on GitHub. No local build is
permitted. This housekeeping pass does not run Flutter or package checks.

Current open gates: integrated Flutter checks, real Windows Clang/GCC setup and
C/C++ execution, Node24 annotation checks, all-platform cloud success, package
contents/checksums and explicit macOS GCC requirement resolution. Historical
`44822103705` does not contain the new portable packages. Worktree cleanup is
not part of this housekeeping pass. Publication belongs to the coordinator.

## Historical plan

## Steps

- [x] 0.1 Base in the worktree `D:/MyNewProjects/_wt/qfli_c-ci-app-installers`:
      interface, stub, `crypto`, `file_selector`, lock file.
- [x] 0.2 Briefs: `wp-common.md`, `wp-ci.md`, `wp-icons.md`, `wp-env-core.md`,
      `wp-env-ui.md`.
- [ ] 0.3 Base commit on `ci/app-installers`, four worktrees, `task.py start`.
- [ ] 1 Dispatch the four packages to `w5C:p2`, `w5C:p3`, `w5C:p4`, `w5C:p5`.
- [ ] 2 Gate A for each package when its report arrives.
- [x] 3 Integrate ICONS, CI, ENV-CORE and ENV-UI: coordinator merged the
      resulting branch into local main in `b5896d9` on 2026-11-25.
- [ ] 4 Gate B on the integrated branch.
- [x] 5 Specs: `app-installers.md`, `desktop-runtime.md`, `forge-tools.md`, a
      new section for the toolchain environment.
- [ ] 6 Commits, signature scan, push `ci/app-installers`, cloud run (gate C).
- [ ] 7 Push to GitHub `main`. Check the runs on `main`.
- [ ] 8 Merge into local `main` without a push. Remove the four worktrees and
      the four package branches.

## Gate A: one package

- The report exists and states `DONE`, `PARTIAL` or `BLOCKED`.
- `git status --short` in the worktree lists owned files only. The generated
  plugin files of `flutter pub get` do not count.
- `git log` shows no new commit. The public branch list shows no new branch.
- The main session reads the whole diff. It reruns the checks of the brief. A
  claim of the report counts only after the rerun.
- No new secret, no new permission in a workflow, no suppressed analyzer
  finding, no weakened test.

## Gate B: integrated branch

```bash
cd D:/MyNewProjects/_wt/qfli_c-ci-app-installers
flutter pub get
flutter analyze
flutter test
python -m unittest discover -s tool/ci -p "test_*.py"
python -m unittest discover -s tool/icons -p "test_*.py"
python tool/icons/generate_app_icons.py --check
git hash-object assets/app_icon.png ohos/AppScope/resources/base/media/app_icon.png
python -c "import yaml,sys; [yaml.safe_load(open(p, encoding='utf-8')) for p in sys.argv[1:]]" .github/workflows/app-installers.yml .github/workflows/native-artifacts.yml
git diff --check github/main
PYTHONIOENCODING=utf-8 python D:/MyNewProjects/qfli_c/scripts/ste-lint-zh.py tool/ci/README.md
```

- One real run of each Windows setup action, with a compiled and started C
  program and C++ program.
- The main session looks at the contact sheet of the icons.

## Gate C: cloud run

- Scan before each push: author, committer and message of every outgoing
  commit hold no `claude`, `anthropic` or `co-authored`.
- The outgoing diff holds no signing material and nothing from the local-only
  commits.
- Push with an explicit refspec: `git push github ci/app-installers:ci/app-installers`.
- Every job of the run ends with `success`. The run shows no Node.js 20
  annotation.
- `app-windows-x64` holds three packages. `app-linux-x64` holds three
  packages. `SHA256SUMS` lists each one.
- Then `git push github ci/app-installers:main`, and the same check for the
  runs on `main`.

## Rollback points

- Before step 3: delete a package worktree and dispatch the package again.
- After step 3: `git revert` of the package commit on `ci/app-installers`.
- After step 7: a revert commit on the branch, a green run, then `main`.

## Reports

`reports/wp-ci.md`, `reports/wp-icons.md`, `reports/wp-env-core.md`,
`reports/wp-env-ui.md`, `reports/wp-icons-contact-sheet.png`.
