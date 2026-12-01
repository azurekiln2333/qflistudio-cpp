# Separate desktop downloads

Date: 2026-12-01.
Base application: `e3bc51a500d774490811bc02cd91d092c253f760`.
Implementation location: `E:/MyNewProjects/Temp/qflistudio-cpp-delivery-parity-20261201`.
The initial download implementation used a detached worktree.
The later PR-trigger change uses the separate `ci/pr-validation` branch.

## Requested behavior

Users can download each desktop format independently.
GitHub must not put the installer and portable editions inside one extra ZIP.

| Platform | Existing package formats | Existing packaging tool |
| --- | --- | --- |
| Windows x64 | setup EXE, portable EXE, portable ZIP | Inno Setup 6, NSIS, ZIP writer |
| Linux x64 | DEB, tar.gz, AppImage | dpkg-deb, tar writer, appimagetool |
| macOS universal | DMG | hdiutil |

The package generators already create separate files.
The old workflow uploaded the entire output directory as one artifact per desktop platform.
The change replaces those three uploads with seven single-file uploads.
Each uses the pinned upload action with `archive: false`.
The raw artifact name is its package filename.
Each upload keeps failure on a missing file and 30-day retention.

Three platform evidence archives contain only `SHA256SUMS`, `SIGNING.txt`,
`provenance.json`, and `LICENSE`.
They do not duplicate installer payloads.
Job summaries link each package and its evidence separately.

Expected successful all-target output: fourteen application artifacts plus seven Flutter archives.
The fourteen application artifacts comprise seven desktop files, three evidence ZIPs, and four mobile artifacts.
Separate native artifacts are outside this count.
Targeted workflow runs produce only their selected platform outputs.

## Ownership and review

All eight existing Pi workers switched to `gpt-6.1-sol` before assignment.
`w6J:p2` owns the workflow change.
`w6J:p3` drafted delivery documentation and acceptance updates.
The coordinator took ownership of the final five delivery documents.
`w6J:p9` independently reviewed the final workflow and reported source/diff PASS.
The coordinator read the full workflow diff.
The download commit changes no packaging command, existing validation, mobile upload, Flutter upload,
permission, action pin, trigger, concurrency rule, or native workflow changed.
Existing signing and device limitations remain.

## Evidence boundary

Baseline run `46179847862`, attempt 1, succeeded at the exact base revision.
All twenty jobs passed. The helper suite reported 112 tests.
Windows Flutter analysis reported no issues and its suite passed 268 tests.
GitHub listed the old seven application, seven Flutter, and fourteen native/intermediate artifacts.
This baseline does not verify the pending raw-upload change.

No local build, test, lint, analyzer, package installation, or product execution ran.
No artifact was downloaded.
An exact-revision hosted run must still verify the new artifact names, links, digests, and evidence archives.

## Publication and policy update (2026-12-02)

The user explicitly authorized committing and pushing each completed change.
The coordinator published the reviewed workflow as `2dd49f221f7b553b590c36235e257c76d80cc8fa`.
Application run `46720451625` was started by that push.
Its result was still pending when this publication entry was written.
This publication preceded the user's new requirement for code and workflow PRs.
All subsequent code and workflow changes must pass PR CI before merging.
Documentation and Trellis-only commits may go directly to `main`.

Policy commit `0aab184` records the PR gate and cloud-only validation.
It also records Pi model/thinking settings and safe Herdr slash commands.
Temporary worktrees and files stay under the approved `E:/MyNewProjects/Temp` task paths.
After validation and merge, worktrees are detached and moved into `ARecyclerBin` with `git worktree move`.
Files are retained for the user to clear.
Obsolete unmerged branches require published archive tags before branch deletion.

The former source clone and its orchestration mapping remain unchanged.
The main checkout's unrelated changes remain untouched.

## Hosted desktop result (2026-12-02)

Run `46720451625` uses exact download commit `2dd49f221f7b553b590c36235e257c76d80cc8fa`.
Desktop jobs `142905896344` (Windows), `142905896301` (Linux),
and `142905896294` (macOS) all concluded `success`.
The native and mobile portion was still running at this checkpoint.
This section accepts the desktop download split, not the full all-target run.

GitHub metadata lists these seven independent raw artifacts.
Each API digest matches its package checksum in the hosted packaging log.

| Filename | Artifact ID | SHA-256 |
| --- | --- | --- |
| `qfli-forge-windows-x64-setup.exe` | `15525584145` | `989e0bd806926a3e4ed17f670610e1e84dfd84416a81a745fbe79a23da9d33cb` |
| `qfli-forge-windows-x64-portable.exe` | `15524809438` | `f4049acc11eb02c62a68bda3dd27d5ba09f0ddff2742975f596844c8e4722e14` |
| `qfli-forge-windows-x64.zip` | `15526443642` | `b3d2eb6cb1f0b75eea45bdaf1b0e1d28072ea7b1480d386243265b765066b214` |
| `qfli-forge-linux-x64.deb` | `15527370174` | `696c1d3c4e9ebb8e3258c61e1a4faa0e510503428750da7bc69e6671c584d994` |
| `qfli-forge-linux-x64.tar.gz` | `15526418995` | `c68980b45796d2122bd00c91650aaadccc44da5c60736521c375d29970050957` |
| `qfli-forge-linux-x64.AppImage` | `15524864951` | `3e0d4394258993976625b162d203b90bf6e22ba1c6be3dc3dd0bf9c7b76cb654` |
| `QFLIForge-macos-universal.dmg` | `15529001300` | `587736d85c6675f09f460562665b0600690c06c2d58783eb0272eb59721ec649` |

The three evidence artifact IDs are `15524719741` (Windows),
`15526854707` (Linux), and `15529591051` (macOS).
Each evidence step enumerates the four contracted paths.
Hosted upload logs report four files for each evidence archive.
The corresponding package and evidence steps emit distinct artifact URLs.
All ten desktop artifacts were unexpired when inspected.
This inspection used the GitHub API and text logs without downloading payloads.
Signing and installed-app runtime gates remain open.

The LLVM platform audit is recorded separately in
`../../10-01-cross-platform-native-runtime/research/llvm-platform-parity-2026-12-01.md`.
It documents missing product dispatch and separates current builds from historical device evidence.
