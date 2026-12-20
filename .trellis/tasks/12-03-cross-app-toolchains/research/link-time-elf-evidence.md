# Android link-time and runtime input evidence

Owner: p5. This redispatch owns this note only. The collector
`tool/ci/inspect_android_link_inputs.py`, its fixtures, the workflow and all
staging sources are read-only here. The coordinator owns Git operations.

Status: historical hosted evidence collected on December 4, 2026 from
`Inventory link-time and runtime ELF inputs` in run `47194519137`, attempt 1.
Both ABI inventory jobs succeeded. The inspection run and the historical
producer run attempt both concluded `failure`; neither is an all-green receipt.
Section 8 records the exact streamed member rows, identity and findings.
The ELF-data exception remains unresolved. This note makes no eligibility,
runtime, Next-UID, candidate, promotion, signing or release claim.

This redispatch used read-only source/Git inspection and GitHub REST metadata
and text logs. No artifact was downloaded locally. No local check, hash,
script validation, build, test, lint, analyzer, install, staging, commit, push
or source/workflow edit was performed. Hashes below are hosted observations,
API fields or the previously recorded source-review hashes, not local hashes.

Historical p7 review snapshot: collector, 970 lines, recorded SHA-256
`f759221a2552bed5cfb2c928e8184ac0668cf0a6c4baa3872535b096080c69a8`;
fixtures, 456 lines, recorded SHA-256
`822c7046af082c26d20a51e879518135d279d16b6257f8581dbfd89d23369144`.
The fixture hash names that earlier review snapshot, not the later file.
Commit `2e30f667589886297fbdebbd45af32d1cd2d11f2` subsequently corrected the
absent-probe fixture's JSON/stderr assertions, as described at the end of §7.
The inspection head and assigned baseline have identical Git blobs:
collector `4fa289a36bd7ad5b18dc310aa30088d8a27a678b`, fixtures
`8a07541dfdbcd87150b98823e9de8f9eb3a87ec8`. The regression-site references in
§4b retain their original reviewed-snapshot meaning. The fixtures build
archives in memory; their existence is not evidence about a real artifact.

## 1. Immutable authority and fixed identity chain

Current adopted contract: Next amendment 5
`67b384e0be946af43796852ceb920f15ee0b5c42`, design blob
`40c81bc0e2da3c9339ecaab8c0069627d92c637a`, read through the GitHub contents
API at that exact ref. Its `design.md:482-484` still says to reject an
extracted ELF header and separately lists link-time stubs as data. Amendment 5
supplies no ELF waiver. The assigned CPP baseline
`30bcab05c10af2ef77c1509238dd2e747dc5c66c` still adopted amendment 4
`bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`; the current task artifacts adopt
amendment 5. Both sets of task requirements were read without changing them.

The original collector review used Next amendment 3
`2ceb001003b4185b01544242116bb7fb0d07e1e4` and its amendment 2 predecessor
`9e74ae678acf87573700161c38bc83e4aa09334f`. The historical review recorded
byte-identical §4.1 wording between those two commits. The newly observed
ELF bytes are evidence for a separate contract decision, not permission to
weaken the current asset rule. Contract citations also remain in `prd.md`,
`design.md`, `research/capability-boundary.md` and
`research/release-gate-handoff.md`.

Producer: `Application installers` run `46815303681`, **attempt 1**,
`pull_request`, branch `feat/product-rollout`, conclusion `failure`.
Its run-level `head_sha` is `ac52ea04bb08e84e0886fe53f0db24844b6271a7`.
Both input artifacts report `expired=false` on the December 4 read-only API
check. These are the historical outer Actions ZIP identities:

| ABI | Artifact | ID | Archive SHA-256 | Bytes |
| --- | --- | --- | --- | --- |
| arm64-v8a | `qfli-native-android-arm64-v8a` | `15575942141` | `f8625ba42a255cf8df2bfb6b973172ded5f22db0cce9e263df0f2a289058c692` | 54923511 |
| x86_64 | `qfli-native-android-x86_64` | `15574419266` | `bd678c08d07998e151bdeb1494deaed0c0792c61a12a1f86e402122c950c76ba` | 57682453 |

Original producing jobs `Build native dependencies / Android arm64-v8a`
`143237336703` and `/ Android x86_64` `143237336762` each concluded `success`
on attempt 1. Their API metadata and logs bind that attempt to these uploads.
The previously cited `143337610252`/`143337611165` replay rows and attempt 3
are not the jobs/attempt that produced these archives. The collector never
resolves "latest" and has no fallback branch: the hosted job passes the IDs
and digests explicitly.

`head_sha` is not the checked-out revision. The producer checks out without an
explicit `ref` (`.github/workflows/native-artifacts.yml:103-105`), so the build
used `github.sha`, the PR merge ref tip. `native/toolchain/package-ci-artifact.py`
records the real checked-out commit as `sourceCommit` via `git rev-parse HEAD`,
plus `sourceDirty`, `runId` and `runAttempt`, into
`manifests/build-<abi>.json` inside the archive. The collector therefore reports
`identity.sourceCommit` from the archive and `identity.claimedHeadSha` from the
argument, and sets `headShaComparedToSourceCommit: false`. Any claim that these
bytes were built from `ac52ea04bb08…` is wrong.

## 2. What the collector accepts and where the members actually live

Two layers, because the probes are not in one place. The collector trusts
neither layer's container shape: an ELF member shorter than its own
identification block yields a recorded `elf-unreadable` record, and a duplicated
or ambiguous container identity is rejected instead of resolved (see §5).

`native/toolchain/package-android-llvm.ps1:155-163` copies the whole NDK
sysroot library directory file by file, copies its `$ApiLevel` subdirectory,
adds `libunwind.a` and `libatomic.a`, and writes
`libc++.so = "INPUT ( libc++_shared.so )"`. So the only place the crt objects and
the `libc.so`/`libm.so`/`libdl.so` stubs exist is inside the packaged data ZIP:

| Probe | Package tar | `assets/qfli_toolchain/<abi>.zip` |
| --- | --- | --- |
| `crtbegin_so.o`, `crtend_so.o` | absent | `sysroot/usr/lib/<triple>[/<api>]/` |
| `libc.so`, `libm.so`, `libdl.so` | absent | same |
| `libc++.so` | absent | `<triple>/21/` and `<triple>/` linker scripts; exact paths in §8 |
| `libc++_shared.so` | `jniLibs/<abi>/` | same `sysroot/usr/lib/<triple>/` |

`jniLibs/<abi>/` holds only `libqfli_clang.so`, `libqfli-ld.lld-.so`,
`libqfli_executor.so` and `libc++_shared.so`
(`package-android-llvm.ps1:173-186`). A collector that scans `jniLibs/` alone
reports every crt and libc probe `absent`, which is the evidence gap this tool
closes. The data ZIP is read in memory; nothing is extracted.

Accepted inputs, exactly one required:

```
--archive <Actions artifact ZIP>   # unwrapped in memory: one <name>.tar.gz + its .sha256
--archive <package .tar.gz>        # the inner archive directly
--root <extracted package dir>
```

Expected-value arguments, all optional, all explicit:

```
--abi arm64-v8a|x86_64   (required)
--expected-run-id 46815303681
--expected-run-attempt 1
--expected-head-sha ac52ea04bb08e84e0886fe53f0db24844b6271a7   (recorded, not compared)
--repository azurekiln2333/qflistudio-cpp
--allow-absent-probe
```

`--expected-head-sha` is intentionally not compared to `sourceCommit`, and the
two identify different commits. The argument carries the API-reported PR head
`ac52ea04bb08…`, which is what the run reports as its `head_sha`. The archive's
`sourceCommit` is the checkout of `github.sha`, the PR merge commit, because
`native-artifacts.yml:103` passes no `ref`. Comparing them would assert that the
payload was built from the PR head, which is false. The collector keeps the
supplied value in `identity.claimedHeadSha` and compares only `runId` and
`runAttempt` against the package's own `build-<abi>.json`, because that metadata
is what actually binds these bytes to this run.

## 3. Invocation used by the hosted inspection job

```
python3 -I -B tool/ci/inspect_android_link_inputs.py \
  --abi arm64-v8a \
  --archive "$RUNNER_TEMP/arm64-v8a.zip" \
  --repository "$GITHUB_REPOSITORY" \
  --expected-run-id 46815303681 \
  --expected-run-attempt 1 \
  --expected-head-sha ac52ea04bb08e84e0886fe53f0db24844b6271a7
```

x86_64 uses `--abi x86_64 --archive "$RUNNER_TEMP/x86_64.zip"` and the same
values. The job's `gh api` checks stay where p9 put them: artifact
`workflow_run.id` equals `46815303681`, `digest` equals the pinned value,
`expired == false`, and an independent `sha256sum` of the downloaded ZIP equal
to the pinned digest. The collector's `source.artifactDigest` re-derives that
same value from the bytes it read, so the JSON carries its own copy of the
identity rather than restating the API field.

Exit codes: `0` inventory completed (deviations may remain), `1` unreadable or
self-contradictory evidence, `2` usage, `3` absent probe without
`--allow-absent-probe`. Exactly one JSON document on stdout; all diagnostics
on stderr.

## 4. Reported fields

Top level: `schema`, `abi`, `expectedMachine`, `expectedMachineCode`,
`expectedTriple`, `source`, `provenance`, `identity`, `build`, `package`,
`members`, `findings`.

`source` distinguishes the three inputs, and for an Actions artifact ZIP holds
`artifactDigest`, `innerMember`, `innerBytes`, `innerSha256` and the archive's
own `innerDeclared` digest. A mismatch between the inner archive and its own
`.sha256` member is a hard failure, not a footnote.

`build` is the archive's own `build-<abi>.json`: `platform`, `architecture`,
`sourceCommit`, `sourceDirty`, `runId`, `runAttempt`, `runUrl`,
`packagerSha256`, `llvmVersion`, `ndkVersion`, `deviceExecutionVerified`, plus
the member path it was read from.

`package` carries the data-ZIP inventory: `entries`, `declaredBytes`,
`readBytes`, `skipped` (directories, links, other non-regular members),
`checksumMember`, `checksumEntries`, `dataZips[]` and
`toolchainManifest.checks[]`. Each `dataZips[]` entry names the member, its
SHA-256 and size, its role (`target-abi` or `other-abi`), its `probeMembers`,
and whether the package `SHA256SUMS-<abi>` line matches. A mismatch aborts. The
`toolchain.json` checks are `architecture`, `targetTriple`, `llvmVersion`,
`ndkVersion`, `apiLevel`, `resourceDirectory` and `sysroot` against the pinned
values used by `package-ci-artifact.py:48-55` and `AndroidToolchain.kt:77-93`.

Per member, one record per occurrence, in probe order
`crtbegin_so.o`, `crtend_so.o`, `libc.so`, `libm.so`, `libdl.so`, `libc++.so`,
`libc++_shared.so`, then an `absent` record when nothing matched. Each present
record has `name`, `member`, `layer`, `archive`, `kind` (`link-time` or
`runtime`), `status`, `bytes`, `size`, `sha256`, `magic`, `linkScript`, and the
ELF facts `format`, `class`, `endian`, `dataEncoding`, `type`, `typeCode`,
`machine`, `machineCode`, `entry`, `sections`, `segments`, `interpreter`,
`loadSegments`, `minLoadAlign`, `loadAlignments`, `sixteenKibLoads`. `class`,
`type`, `typeCode`, `machine` and `machineCode` are always present and are
`null` for non-ELF members, so "absent field" never means "unknown". Linker
scripts add `linkScriptFirstLine`; plain data adds `headText`. `abiMismatch`
appears when the ELF machine contradicts `--abi`. `sixteenKibLoads` is `true`
only when every `PT_LOAD` has `p_align >= 16384` and its RELRO padding is a
multiple of 16384; it is `null` for members with no `PT_LOAD`, which is every
relocatable object and every linker script.

Duplicate handling is per layer. The same probe legitimately appears twice when
`libc++_shared.so` is in both `jniLibs/<abi>/` and the data ZIP; that is
reported as two records and is not a finding. Two occurrences inside one
container is a `probe-duplicate` deviation. This counts probe basenames, not
only identical entry paths: the API-specific and triple-root `libc++.so`
scripts are separate paths in the same ZIP. Nothing is collapsed. A duplicated
container path is a different case and fails: see §5.

## 4b. Review corrections and their line references

Four source defects found in review, all in the collector and all fixed. Line
numbers are for the frozen snapshot named at the top of this note.

| # | Defect | Fix | Collector lines | Fixture |
| --- | --- | --- | --- | --- |
| 1 | `parse_elf` read `data[4]`/`data[5]` from a 4-byte magic, so a short member raised `IndexError` past the collector | 16-byte identification guard before any class/data read; `describe` already turns `EvidenceError` into an `elf-unreadable` deviation | `parse_elf:137-145`, guard at `142`; `describe:289-325` | `TruncatedElfTest` |
| 2 | `unwrap_actions_artifact` had no entry cap, read the `.sha256` sidecar unbounded, and could not distinguish a duplicate sidecar or archive identity | entry cap over the whole central directory including directories, linear duplicate detection, foreign-sidecar rejection, per-read bound by declared size, `MAX_SIDECAR_BYTES` | constant `55`; `unwrap_actions_artifact:541-630`, cap at `556-562`, duplicate scan at `564-582` | `ArtifactUnwrapTest` |
| 2b | the cap was applied after directories were filtered out, so a directory-only archive evaded it; duplicate detection used `names.count` per name, which is quadratic at the entry cap | the cap now counts `infolist()` before the directory filter, and duplicates are found with one `set` pass and an early exit at nine names | `556-562`, `564-582` | `test_directory_entries_count_towards_the_cap`, `test_directory_entries_within_the_cap_do_not_hide_the_archive`, `test_duplicate_scan_is_linear_and_bounded` |
| 3 | a duplicated target data-ZIP path produced two records with one `member` and silently replaced the earlier `toolchain.json` | duplicate target container is now a hard ambiguous failure; a second `toolchain.json` is rejected; duplicate probe members stay observations | `collect:700-716` and `748-753` | `DataZipIdentityTest` |
| 4 | §2 said the claimed head SHA names the merge ref tip | §2 now states the argument is the API-reported PR head and `sourceCommit` is the merge checkout | this note §2 | `InvocationTest.test_claimed_head_sha_is_recorded_and_not_compared` |

## 5. Severity: measure the conflict, do not fail on it

An evidence collector that aborts on the anomaly it was built to measure
produces no evidence. Severity is therefore three-tier, and the split follows
one rule: a failure to read the container at all is exit `1`; a readable
container that holds a surprising member is a recorded deviation.

- Hard failure, exit `1` - the container or its identity chain is unusable:
  bad archive/ZIP magic, a tar or ZIP read/CRC failure, a lookback or
  `NotImplementedError` from a ZIP member, a member over the read cap or whose
  read count disagrees with its own header, an artifact ZIP over the entry cap
  or whose declared content exceeds the archive cap, a duplicated artifact
  member name, an artifact checksum sidecar that describes another archive, a
  sidecar over its own cap, an inner `.tar.gz` whose SHA-256 differs from its
  own `.sha256` member, a data ZIP whose SHA-256 differs from
  `SHA256SUMS-<abi>`, a missing or foreign-ABI `build-<abi>.json`, no target-ABI
  data ZIP, **more than one data ZIP sharing the target container path**, a
  duplicate data-ZIP container path, a duplicate manifest or inventory key, an
  unsafe or malformed inventory line, a `--expected-run-id`/`--expected-run-attempt`
  mismatch, or a `toolchain.json` whose architecture contradicts `--abi`.
- `absent`, exit `3` unless `--allow-absent-probe`: a requested probe has no
  occurrence in either layer.
- `deviation`, never fails the run - the member is readable and is reported as
  found: an ELF member shorter than its 16-byte identification block or one
  whose header, section table or program table is truncated or
  self-contradictory (`elf-unreadable`), a wrong ELF machine (`abi-mismatch`),
  a member that is not the expected form (`member-form`), two occurrences of one
  probe inside one container (`probe-duplicate`), an absent package-level
  checksum list or `toolchain.json`, a non-matching `toolchain.json` field, or an
  artifact ZIP without its `.sha256` member.

The boundary between the first and third tier is container identity, not member
content. Two data ZIPs with one container path cannot be described
unambiguously, so they fail; two `libm.so` members inside one described
container are a fact about that container, so they are reported.

`elf-unreadable` is deliberately a deviation and not exit `1`. A member that
begins with the ELF magic and cannot be parsed is itself a finding about the
payload; turning it into an exit `1` would let one damaged member destroy the
whole report for the other six probes. The record still carries its `sha256`,
`size` and the exact `problem` string, so the damage is attributable. The same
rule covers a member shorter than the 16-byte ELF identification block: the
header guard fires before the class and data bytes are read, so a four-byte
`\x7fELF` becomes that record instead of an exception escaping the collector.

The consequences are deliberate. If `crtbegin_so.o` and `crtend_so.o` are real
ELF in the data ZIP, the report says so and exits `0`: that is the fact the
amendment-3 §4.1 decision needs, and the v1-Android 16 KiB robot rule does not
permit a collector to make a contract ruling. If a probe is missing, p9 gets exit `3`.
If the archive is damaged at the container level, p9 gets exit `1` and no
misleading report; if only one member's ELF is damaged, p9 gets a complete
report plus an attributable `elf-unreadable` deviation.

An absent probe defaults to failing because a packager that drops
`crtbegin_so.o` is a real finding, not a neutral one. `--allow-absent-probe`
exists only for a deliberate "what is here" inventory run; p9's job should not
pass it.

Hard caps: `128 MiB` per read member, `512 MiB` per archive's read content,
`4 KiB` per artifact checksum sidecar, `200000` entries. The entry cap counts
the whole artifact central directory, directories included, because a
file-only count would let a directory-only archive past the bound. Every
artifact read is bounded by the member's own declared size, so a lying header
cannot allocate past the cap. Link, symlink, device and other non-regular
members are counted in `package.skipped` and never followed.

## 6. Source-reviewed link versus runtime use

Static use, with exact sites.

- Link-time objects: `package-android-llvm.ps1:155-163` copies `crt*.o` from the
  NDK sysroot into the packaged sysroot. Clang's driver then resolves startup
  objects and `-lc`, `-lm`, `-ldl`, `-lc++` against that sysroot because the app
  passes `--sysroot` and `-resource-dir`
  (`AndroidToolchain.kt:21-29`, `NativeCompilerBridge.kt:206-208`). Nothing else
  consumes them.
- Both observed `libc++.so` occurrences are linker scripts, not libraries.
  The packager generates the triple-root copy as
  `INPUT ( libc++_shared.so )` at `package-android-llvm.ps1:162-163` so
  upstream Clang 15's `-lc++` resolves to the NDK runtime name
  (`README.android.md:68-74`). The hosted inventory also finds a distinct
  API-21 script; §8 preserves both paths, sizes and hashes. The streamed
  summary does not print that script's text. Neither script is a runtime
  library for the app or executor to load.
- `libc.so`, `libm.so`, `libdl.so` and `crt*.o` are link inputs only. The
  runtime README states directly: do not put SDK link-time stubs into
  `LD_LIBRARY_PATH`; use the installed native library directory
  (`README.android.md:73-74`). The app obeys that literally: the child
  environment sets `LD_LIBRARY_PATH` to `toolchain.nativeDirectory.path`, which
  is `applicationInfo.nativeLibraryDir` (`NativeCompilerBridge.kt:294-295`,
  `AndroidToolchain.kt:13,95-96`). The sysroot never enters it.
- `README.android.md:61-66` separates the roles: the three `libqfli*.so` files
  are PIE executables started from the read-only native directory, the compiler
  and linker use static libc++, and generated C++ programs use the packaged
  `libc++_shared.so`.

Runtime use: exactly one probe.

- `libc++_shared.so` is installed twice by design: once in the data ZIP sysroot
  and once in `jniLibs/<abi>/` (`package-android-llvm.ps1:172-176`), the second
  copy hashed into `toolchain.json` `binaryMetadata`. It is resolved at load time
  from the installed native directory by `LD_LIBRARY_PATH`
  (`NativeCompilerBridge.kt:294-295`) for generated C++ shared objects. It is
  also the `DT_NEEDED` target of the generated `program.so`, and
  `package-android-llvm.ps1:90-95` allows that name in `Inspect-Elf`.
- User code is loaded by the executor with `RTLD_NOW`, not by the app process
  (`README.android.md:104-118`, `android-executor.c`). So the runtime consumer of
  `libc++_shared.so` is the child, and the collector's job is to prove the bytes
  are a shared ELF of the right machine, not to prove they load.

Consequence for the data-ELF conflict: the hosted rows now prove that both
crt objects and all three `libc.so`/`libm.so`/`libdl.so` stubs are ELF in each
data ZIP. Each ZIP also contains an ELF `libc++_shared.so`. Their intended
link-time or runtime use does not change that byte-level fact. Current Next
§4.1 still rejects extracted ELF headers. The CPP coordinator must take this
receipt to the Next/root contract owners for a reviewed decision before any
exception, exclusion, transformation or native-layout relocation is adopted.
No exception or layout change is adopted by this note.

## 7. Coverage limits

Collector JSON coverage: raw member identity, size, class, type, machine,
structural role, link-script detection, packaged data-ZIP placement, ABI
mismatches, package checksums, `toolchain.json` checks and archived source
identity. Section 8 transcribes only the fields actually emitted in the hosted
text summary, plus separately attributed API and producer-log fields. The JSON
artifacts remain on GitHub and were not opened or downloaded locally.

This receipt does not prove: that ELF-bearing assets comply with the contract;
that linking or runtime loading succeeds; actual APK contents, dependency
closure, Gradle shape, 16 KiB ELF/ZIP alignment, device/app-process behaviour,
or Next-UID execution. The stdout table does not expose class, entry,
interpreter, LOAD details, the data-ZIP hash, script text or all manifest fields;
those values are not invented here. `sixteenKibLoads` in the full report is a
per-member observation, not an APK alignment gate. Historical member sizes
and SHA-256 values are now recorded in §8, not inferred from package source.

`tool/ci/test_android_link_inputs.py` covers the five reviewed regressions only:
the short-ELF guard, the bounded and unambiguous artifact layer, the
directory-inclusive entry cap with linear duplicate detection, the ambiguous
duplicate container versus the observation-level duplicate member, and the
recorded-not-compared claimed head SHA. It runs under the existing
`python3 -I -m unittest discover -s tool/ci -p 'test_*.py'` step in
`.github/workflows/app-installers.yml:179`, which already imports every module in
that directory without executing its `__main__` block. The fixtures build all
archives in memory and call the module directly, so they create no files outside
temporary directories, download nothing, and launch no subprocess. They do not
exercise a real artifact, a real NDK member, an APK or any device path.

The absent-probe fixture asserts both output surfaces as they are defined:
`findings[]` carries `code: "probe-absent"` with `severity: "absent"` in the JSON
document, while stderr carries only the human `failure: <probe>: no occurrence ...`
diagnostic. It does not expect the finding code on stderr, because
the collector never prints codes there.

## 8. Historical hosted inventory receipt — December 4, 2026

### 8.1 Read boundary and exact GitHub evidence

This fresh redispatch read the assigned CPP baseline
`30bcab05c10af2ef77c1509238dd2e747dc5c66c`, current task artifacts and relevant
backend specs. The shared worktree had already advanced to
`874544236c71fd377e11c9032e2ac0286940b5d6` at the first read and advanced again
under its coordinator. No checkout, reset, task activation, staging or other
Git mutation was made here. The only edited path is this note.

Inspection workflow: `Application installers`, run `47194519137`, attempt 1,
`pull_request`, branch `feat/cross-app-toolchains`, run-level head
`570d159e6ea770f9bbcee82def96efa5971a8d6e`, conclusion **`failure`**.
Checkout in each inspection log is PR-4 merge
`cb60ebbcbb555178a9790bc06089cc80b5763857`, not that run-level head and not
the historical payload source commit. Both jobs used GitHub-hosted
`ubuntu-24.04` runners. Their step 7, `Inventory link-time and runtime ELF
inputs`, concluded `success`.

| ABI | Inspection job | Job started (UTC) | Job completed (UTC) | Inventory step window (UTC) | Job / step conclusion |
| --- | --- | --- | --- | --- | --- |
| x86_64 | `144584781629` | `2026-12-03T21:04:12Z` | `2026-12-03T21:04:23Z` | `21:04:20Z`–`21:04:20Z` | `success` / `success` |
| arm64-v8a | `144584781712` | `2026-12-03T21:21:56Z` | `2026-12-03T21:22:06Z` | `21:22:02Z`–`21:22:03Z` | `success` / `success` |

Source log links and physical line anchors below refer to the full text
returned by the job-log API, counting its first timestamped line as line 1:

- [x86_64 inventory job](https://github.com/azurekiln2333/qflistudio-cpp/actions/runs/47194519137/job/144584781629):
  `GET /repos/azurekiln2333/qflistudio-cpp/actions/jobs/144584781629/logs`.
- [arm64-v8a inventory job](https://github.com/azurekiln2333/qflistudio-cpp/actions/runs/47194519137/job/144584781712):
  `GET /repos/azurekiln2333/qflistudio-cpp/actions/jobs/144584781712/logs`.
- Both logs: checkout `113-143`; authenticated artifact `221`, producer attempt
  `265`, original producer job `316`, hosted outer-ZIP digest match `340`;
  collector invocation and postconditions `341-466`; observation/identity
  `467-477`; exact nine member rows `481-489`; finding `491`; report upload
  `519-525`. The tables below remove timestamps, not member values.
- [x86_64 original producer job](https://github.com/azurekiln2333/qflistudio-cpp/actions/runs/46815303681/job/143237336762):
  API log checkout `33,108-138`, package JSON `6218-6233`, outer artifact upload
  `6261-6265`.
- [arm64-v8a original producer job](https://github.com/azurekiln2333/qflistudio-cpp/actions/runs/46815303681/job/143237336703):
  API log checkout `33,108-138`, package JSON `6234-6249`, outer artifact upload
  `6277-6281`.

Read-only metadata endpoints were `/actions/runs/47194519137`,
`/actions/runs/46815303681/attempts/1`, the four `/actions/jobs/<id>`
endpoints, `/actions/artifacts/15574419266`, `/actions/artifacts/15575942141`
and `/actions/runs/47194519137/artifacts?per_page=100`, all under this
repository. Text logs were streamed through `gh api` and authenticated
in-memory REST responses. Intermittent transport EOFs were retried read-only.
No artifact `/zip` endpoint was called locally; the archive retrieval and
hashing visible in these logs occurred only on the GitHub-hosted runners.

### 8.2 Payload identity, attempt and source fields

The original producer is run `46815303681`, **attempt 1**, `pull_request`,
`feat/product-rollout`, conclusion **`failure`**, created
`2026-12-02T05:11:43Z` and updated `2026-12-02T08:39:52Z`. Original ABI jobs:

| ABI | Original producer job | Job started (UTC) | Job completed (UTC) | API run_attempt | Conclusion |
| --- | --- | --- | --- | --- | --- |
| x86_64 | `143237336762` | `2026-12-02T05:21:38Z` | `2026-12-02T06:03:41Z` | `1` | `success` |
| arm64-v8a | `143237336703` | `2026-12-02T05:17:27Z` | `2026-12-02T05:56:19Z` | `1` | `success` |

Both inventory logs print this exact source pair at line 468:

```text
sourceCommit=9d6e0ef0e796260ed43b514118505093c9abffb1 claimedHeadSha=ac52ea04bb08e84e0886fe53f0db24844b6271a7 (recorded, not compared)
```

| Field | Observed value and attribution |
| --- | --- |
| `repository` | `azurekiln2333/qflistudio-cpp`; hosted invocation and API artifact workflow identity |
| `identity.sourceCommit` | `9d6e0ef0e796260ed43b514118505093c9abffb1`; inventory lines 468/475, asserted against the archived build manifest |
| Producer checkout | `9d6e0ef0e796260ed43b514118505093c9abffb1`; both producer checkout logs use `refs/pull/3/merge` |
| `identity.claimedHeadSha` | `ac52ea04bb08e84e0886fe53f0db24844b6271a7`; producer run/ artifact API head and recorded collector argument, not payload source |
| `identity.headShaComparedToSourceCommit` | `false`; the hosted postcondition requires `is False` before emitting the table |
| `identity.sourceDirty` / producer `sourceDirty` | `false`; hosted postcondition and both producer package JSON blocks |
| `build.runId` / producer `runId` | `"46815303681"`; hosted equality check and producer package JSON |
| `build.runAttempt` / producer `runAttempt` | `"1"`; hosted equality check and producer package JSON, not an attempt-3 replay |
| Producer `platform`, `architecture` | `android`, with exact selected `x86_64` or `arm64-v8a` in its package JSON |
| Producer `llvmVersion`, `ndkVersion` | `15.0.7`, `27.0.12077973` |
| Producer `packagerSha256` | `192a2c3e913364d418bbd978024236c33d3c10bec9393f1b20925b35e1fe57aa` |
| Producer `deviceExecutionVerified` | `false` |
| Producer `runUrl` | `https://github.com/azurekiln2333/qflistudio-cpp/actions/runs/46815303681` |

**Observed summary display gap, not a missing producer attempt:** line 475 in
both inventory logs literally prints `(runAttempt None)`. The formatter reads
`identity.get('runAttempt')`, but that collector identity object does not
contain `runAttempt`. The attempt resides in `build.runAttempt`; the same
hosted step checks it equals `1` before output, and both original producer
JSON blocks explicitly print `"runAttempt": "1"`. This note preserves the
literal `None` display and the separately evidenced build attempt. It does
not silently replace one with the other or edit the formatter.

The Actions outer ZIP identities are in §1. Producer JSON also prints these
**inner package tar** identities, which are not the outer artifact digests:

| ABI | Inner package member | Inner bytes | Producer-reported inner SHA-256 |
| --- | --- | ---: | --- |
| x86_64 | `qfli-native-android-x86_64.tar.gz` | 57682001 | `aa186e7bb4de74eb038b658a6ecefcec4425e44a7920238b92a41c7b0acf6e0b` |
| arm64-v8a | `qfli-native-android-arm64-v8a.tar.gz` | 54923044 | `edf2becf787695a53d16e47581b7e1bd5f1e0d010faafe8610908a8a2970c99a` |

Input artifact API retention observations on December 4:

| ABI / artifact ID | Created / updated (UTC) | Expires (UTC) | Expired |
| --- | --- | --- | --- |
| x86_64 / `15574419266` | `2026-12-02T06:03:36Z` | `2027-01-01T06:03:32Z` | `false` |
| arm64-v8a / `15575942141` | `2026-12-02T05:56:16Z` | `2027-01-01T05:56:15Z` | `false` |

### 8.3 x86_64 — exact per-occurrence rows

Source: inspection job `144584781629`, inventory stdout
`2026-12-03T21:04:20.9868610Z`–`2026-12-03T21:04:20.9888193Z`, log lines
481-489. `data-zip` rows are members of
`assets/qfli_toolchain/x86_64.zip` inside the inner package above; `package`
is that package's outer tar layer. Format, type, machine and role below are
the collector's exact strings, including `not-elf` for scripts. The logged
`bytes` column is the raw member size (`size` is its JSON alias).

| probe | layer | member | bytes | sha256 | format | type | machine | role |
| --- | --- | --- | ---: | --- | --- | --- | --- | --- |
| `crtbegin_so.o` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/crtbegin_so.o` | 3048 | `fa12e6171b1e03fdcec08af70fe55e1e7925ec3f07e562bce45f1ace2719f51a` | elf | rel | x86-64 | link-time-object |
| `crtend_so.o` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/crtend_so.o` | 696 | `793ea43b5c52399fdc7a4c7bbf04c02abaf59d2c34d0b630ece694110f6f3b2c` | elf | rel | x86-64 | link-time-object |
| `libc.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/libc.so` | 155864 | `14ff1a136104707024e73aa22c890ed81d7363ad4da67560cebe6c275ed78621` | elf | dyn | x86-64 | shared-object |
| `libm.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/libm.so` | 37800 | `ecc9e5630de5ba88f8f20e9ec33c478083fb77ee409cf8c66550aee77fceb7d8` | elf | dyn | x86-64 | shared-object |
| `libdl.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/libdl.so` | 11640 | `89a2b8711f20ac5b83c3d51e6eace72ba9284c3abd7cc95fb00775fb8471cedb` | elf | dyn | x86-64 | shared-object |
| `libc++.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/21/libc++.so` | 19 | `f5e33f488b74ee4efb1b398bbb72e0c14b9006f9c0e6db62c5c967e1e9336955` | link-script | not-elf | not-elf | link-script |
| `libc++.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/libc++.so` | 26 | `ac33fcbee731d8f2ad1904978f6dc3bfd7d26de01bc33129ab8dd8d89e2ae6a3` | link-script | not-elf | not-elf | link-script |
| `libc++_shared.so` | data-zip | `sysroot/usr/lib/x86_64-linux-android/libc++_shared.so` | 1617608 | `936e1150309bdae86216f14e493f478d39e588095f1577105856da6d0f24f149` | elf | dyn | x86-64 | shared-object |
| `libc++_shared.so` | package | `jniLibs/x86_64/libc++_shared.so` | 1617608 | `936e1150309bdae86216f14e493f478d39e588095f1577105856da6d0f24f149` | elf | dyn | x86-64 | shared-object |

### 8.4 arm64-v8a — exact per-occurrence rows

Source: inspection job `144584781712`, inventory stdout
`2026-12-03T21:22:03.5316658Z`–`2026-12-03T21:22:03.5328202Z`, log lines
481-489. `data-zip` rows are members of
`assets/qfli_toolchain/arm64-v8a.zip`; `package` is the inner tar layer.

| probe | layer | member | bytes | sha256 | format | type | machine | role |
| --- | --- | --- | ---: | --- | --- | --- | --- | --- |
| `crtbegin_so.o` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/crtbegin_so.o` | 3424 | `6e3a4e519e511eda3383359d778b5551483de549fbf697c6097aba29b914a9ec` | elf | rel | AArch64 | link-time-object |
| `crtend_so.o` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/crtend_so.o` | 840 | `60ac71634f21a7b2ba70e0c60deaaeee2058f4aa06b7000dc63677771a87c3b6` | elf | rel | AArch64 | link-time-object |
| `libc.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/libc.so` | 180848 | `ff4cfb5da651cee071851fc2faa5b87d73316d316d45829a84d2ef77d4e201bf` | elf | dyn | AArch64 | shared-object |
| `libm.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/libm.so` | 44944 | `76bd2a25d0633e7899d0ae6771d6f4fb1507c4dc2498fabbf1c33e36a57d4db0` | elf | dyn | AArch64 | shared-object |
| `libdl.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/libdl.so` | 12264 | `753f6e0e8fa9262af69792da79a2c75cdcab2b19ec0b1719b761e3586fd8501e` | elf | dyn | AArch64 | shared-object |
| `libc++.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/21/libc++.so` | 19 | `f5e33f488b74ee4efb1b398bbb72e0c14b9006f9c0e6db62c5c967e1e9336955` | link-script | not-elf | not-elf | link-script |
| `libc++.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/libc++.so` | 26 | `ac33fcbee731d8f2ad1904978f6dc3bfd7d26de01bc33129ab8dd8d89e2ae6a3` | link-script | not-elf | not-elf | link-script |
| `libc++_shared.so` | data-zip | `sysroot/usr/lib/aarch64-linux-android/libc++_shared.so` | 1794776 | `46b51d661454b9cfaf42c1dc90893b5ad601b7a7ffc2e09d44bb3cc9d20e7ae2` | elf | dyn | AArch64 | shared-object |
| `libc++_shared.so` | package | `jniLibs/arm64-v8a/libc++_shared.so` | 1794776 | `46b51d661454b9cfaf42c1dc90893b5ad601b7a7ffc2e09d44bb3cc9d20e7ae2` | elf | dyn | AArch64 | shared-object |

### 8.5 Findings, retained reports and unresolved decision

Exact findings emitted at line 491 in each log:

- x86_64: deviation `probe-duplicate`: libc++.so: 2 occurrences in data-zip assets/qfli_toolchain/x86_64.zip
- arm64-v8a: deviation `probe-duplicate`: libc++.so: 2 occurrences in data-zip assets/qfli_toolchain/arm64-v8a.zip

Each ABI has seven requested probe names and nine reported occurrences. The
extra rows are the distinct API-21/triple-root `libc++.so` scripts and the
data-ZIP/package copies of `libc++_shared.so`. The `probe-duplicate` finding
counts two basenames within one data ZIP, not duplicate ZIP entry paths. The
two `libc++_shared.so` occurrences are byte-identical within each ABI and
appear in different layers; the collector does not flag that as a duplicate.
The emitted findings contain no `probe-absent`, `abi-mismatch`, `member-form`
or `elf-unreadable` row. Collector success permits deviations by design; it
is not a contract-compliance result.

`shared-object` is the collector's structural ELF role, not proof of runtime
use. The collector classifies `libc.so`/`libm.so`/`libdl.so` as `kind=link-time`
from their probe names, and §6 source review explains their sysroot use.
Likewise the structural `shared-object` role of `libc++_shared.so` does not
prove that either copy loads in an app, a driver child or Next's UID.

The two report ZIPs remain on GitHub. Upload logs and the artifacts API agree
on these identities; none was downloaded:

| ABI | Report artifact name | ID | Outer report ZIP bytes | Outer report ZIP SHA-256 | Created / updated (UTC) | Expires (UTC) | Expired |
| --- | --- | --- | ---: | --- | --- | --- | --- |
| x86_64 | `qfli-toolchain-link-evidence-x86_64-47194519137-1` | `15772037971` | 13819 | `8fd3c28ba9eab26fa23fbe6156c1ce36e098086d86e84d85175ebc69f82dd51b` | `2026-12-03T21:04:21Z` | `2027-01-02T21:04:21Z` | `false` |
| arm64-v8a | `qfli-toolchain-link-evidence-arm64-v8a-47194519137-1` | `15772829640` | 13933 | `5331fbef4cf47ace798f4be883f0091659f4dc9616c879dcd930fc575ea5f9fa` | `2026-12-03T21:22:04Z` | `2027-01-02T21:22:03Z` | `false` |

These are ZIP-container hashes, not hashes of the JSON member inside them.
The hosted upload path was `<abi>.link-inputs.json`, with 30-day retention.
The API binds both report artifacts to inspection run `47194519137` and head
`570d159e6ea770f9bbcee82def96efa5971a8d6e`.

**ELF-data exception: unresolved.** Each historical data ZIP contains six
ELF occurrences among these probes: two relocatable crt objects, three
shared-format system stubs and one shared C++ runtime. Next amendment-5
`design.md:482-484` still rejects extracted ELF headers; its link-time-stub
wording is not a waiver. The CPP coordinator owns escalation of this exact
receipt to the Next/root contract owners. Until a reviewed decision arrives,
this evidence authorizes no asset-rule exception or eligibility, runtime,
Next-UID, candidate, gate, promotion, official-signing or release claim.

