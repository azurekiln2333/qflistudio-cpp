# Desktop toolchain setup, unified icons, single-file packages, Node 24 actions

## Goal

The desktop application offers an environment page with a one-click setup of
clang and gcc. Every platform shows the OHOS icon. Windows and Linux get a
single-file edition. The workflow actions run on Node.js 24.

## Source requests (2026-11-18)

- "为什么linux windows都只有x64 没有x86_64 为什么都是安装版没有安装版和单文件版？"
- "nodejs能不能更新一下"
- "windows linux macos 在软件设置内能不能加个环境配置的？？能不能加上一键配置clang、gcc环境的"
- "还有 图标能不能跟随ohos已配置的图标 几个平台都一样"
- "制定完计划立马派下去给herdr同工作区的4个pi先做"
- "做完立马gitcommit不带上你的署名 cicd"

## Requirements

- R1 Node.js 24: every action of `app-installers.yml` and
  `native-artifacts.yml` runs on Node.js 24.
- R2 Desktop downloads: Windows publishes separate setup, portable EXE and
  ZIP files. Linux publishes separate DEB, tar.gz and AppImage files. macOS
  keeps its existing DMG only. Each format keeps its package filename and
  packaging tool. GitHub adds no outer ZIP to these seven downloads.
- R3 Names: the job names and README state that x64 equals x86_64. Raw desktop
  GitHub artifact names equal their package filenames because the upload omits
  `name` and sets `archive: false`.
- R4 Environment page on Windows, Linux and macOS: the compiler in use, the
  preferred compiler family, the toolchain directory. The application has an
  entry to the page.
- R5 One-click setup: one action makes clang usable, one action makes gcc
  usable, where the platform allows it.
- R6 Icon: Android, iOS, OHOS, Windows, Linux, macOS and the web show the
  OHOS-configured icon.
- R7 Publication: conventional commit messages without an AI signature, a scan
  before each push, a green cloud run, then GitHub `main`.

## Current checkpoint and publication authorization (2026-11-25)

Coordinator merge `b5896d9` includes the desktop/icon/package work in local
main. `9e34dcc` repairs a core-patch test. These commits await publication and
new GitHub verification. The old branch-only publication constraint below is
superseded by the user's main-integration instruction. This housekeeping agent
may commit only its `.trellis/` changes and may not push. All builds run on
GitHub; local builds are no longer permitted. Historical commands in the plan
remain evidence recipes, not authorization for local builds.

The added release-signing configuration was removed from the feature history;
old default signing fields and local paths still exist and need a separate
coordinator/pi-ci review. Do not describe the repository as free of all signing
material. Historical cloud run `44822103705` predates the new portable packages.
Real Windows setup, current integrated Flutter checks, Node24 cloud annotations
and package verification remain open. macOS currently exposes command-line
Clang installation; its GCC requirement is not closed.

## Constraints

- Historical publication route: keep the original unpublished main isolated
  and publish through `ci/app-installers`. The 2026-11-25 authorization above
  replaces that route for the reviewed merged source.
- The shared core is pinned at `573d1b6`. This task changes no file of the
  core and pushes nothing to the core repository.
- No secret, key, token or keystore path enters the repository or an
  artifact.
- The OHOS product stays offline (`offline-platform-policy.md`). The
  environment page and its network use exist on desktop only.
- The application downloads only after the user confirmed an action that
  shows the exact address.
- A report states what a real computer or a cloud run verified, and what
  nobody verified.

## Separate desktop downloads (accepted 2026-12-01)

The user accepted separate install and portable formats with no extra outer
ZIP. Existing packaging tools remain unchanged. macOS publishes its existing
DMG only. Do not add a `.pkg` or an `.app` ZIP.

Raw desktop artifact names equal these filenames:

- `qfli-forge-windows-x64-setup.exe`
- `qfli-forge-windows-x64-portable.exe`
- `qfli-forge-windows-x64.zip`
- `qfli-forge-linux-x64.deb`
- `qfli-forge-linux-x64.tar.gz`
- `qfli-forge-linux-x64.AppImage`
- `QFLIForge-macos-universal.dmg`

Each platform also uploads one evidence ZIP: `app-windows-x64-evidence`,
`app-linux-x64-evidence`, and `app-macos-universal-evidence`. Each evidence
ZIP contains only `SHA256SUMS`, `SIGNING.txt`, `provenance.json`, and `LICENSE`.
A successful all-target cloud run is expected to produce 14 application
artifacts: seven raw desktop files, three evidence ZIPs, and four mobile
artifacts. It is also expected to produce seven Flutter build archives, for 21
application and Flutter artifacts total. Separate native artifacts are excluded
from this count. Run `46179847862` is dated baseline evidence for the old
seven-application and seven-Flutter grouped schema, not evidence for this
contract.

## Acceptance criteria

- [ ] The cloud run on the pushed commit ends with all jobs `success` and
      shows no Node.js 20 annotation.
- [ ] The run lists all seven raw desktop artifacts by the exact filenames
      above. The three evidence artifact names and their four-file contents
      match this contract. Mobile artifact names and formats stay unchanged.
      `SHA256SUMS` lists every desktop package.
- [ ] The run lists 14 application artifacts and seven Flutter build archives,
      excluding separate native artifacts.
- [ ] `python -m unittest discover -s tool/ci -p "test_*.py"` passes.
- [ ] `python tool/icons/generate_app_icons.py --check` passes, and the two
      byte copies have the blob `4a004e995ec9534bbc36f1cb8830d5f2d65f6f44`.
- [ ] `flutter analyze` reports no issues and `flutter test` passes on the
      integrated branch.
- [ ] On Windows, one real run of each setup action ends with a compiled and
      started C program and C++ program.
- [ ] The outgoing commits hold no `claude`, `anthropic` or `co-authored` text
      in author, committer or message.
- [ ] The final report names the Linux and macOS parts that no real computer
      ran.

## Out of scope

- An entry inside the Settings page of the shared core. It needs a change and
  a push in `qflistudio-core`, which the user did not authorize.
- Desktop packages for arm64 and for 32-bit x86.
- Code signing and notarization.
