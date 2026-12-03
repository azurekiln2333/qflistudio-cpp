# Android link-time and runtime input evidence

Owner: p5. Scope: `tool/ci/inspect_android_link_inputs.py` and this note only.
Root owns `native/toolchain/stage-android-extension.py` and
`tool/ci/test_android_extension_staging.py`; neither was read for edit nor
changed here.

Status: collector source frozen and reviewed by p7; evidence not yet collected.
No hosted run has executed it, so this note records the fixed identity chain,
what the collector measures, and the source-reviewed link-vs-runtime split. It
does not record member bytes. Those appear only in the collector's JSON output
on a hosted runner.

No staging, commit, push, workflow edit, download, hash, local script run, build,
test, lint, analyzer or install occurred. The stager audit is not repeated here.

Frozen source for review: `tool/ci/inspect_android_link_inputs.py`, 970 lines,
SHA-256 `f759221a2552bed5cfb2c928e8184ac0668cf0a6c4baa3872535b096080c69a8`,
together with its source fixtures `tool/ci/test_android_link_inputs.py`, 456
lines, SHA-256 `822c7046af082c26d20a51e879518135d279d16b6257f8581dbfd89d23369144`.
Any later byte change to either file invalidates this note's contract section and
needs a new review; these are the snapshots p7 reviews against. The fixtures are
source-only: they build archives in memory and call the module's functions, so
they neither launch the collector nor read an artifact.

## 1. Immutable authority and fixed identity chain

Immutable contract: Next `2ceb001003b4185b01544242116bb7fb0d07e1e4`
(amendment 3, adopted 2026-12-03), with amendment 1 rules in force. Its
predecessor `9e74ae678acf87573700161c38bc83e4aa09334f` (amendment 2) remains the
source of the wording below. Amendment 3 changes canonical codec and queryModes
semantics and explicitly leaves C++ link-time ELF assets as separate review
work. Section 4.1 of `design.md` is byte-identical between the two commits
(2057 bytes, compared in Git), so every asset and ELF statement in this note
stands unchanged. Contract citations are in `prd.md`, `design.md`,
`research/capability-boundary.md` and `research/release-gate-handoff.md`.

Producer run `46815303681`, `pull_request`, branch `feat/product-rollout`,
run-level `head_sha` `ac52ea04bb08e84e0886fe53f0db24844b6271a7`. Both artifacts
report `expired=false` on the read-only API check.

| ABI | Artifact | ID | Archive SHA-256 | Bytes |
| --- | --- | --- | --- | --- |
| arm64-v8a | `qfli-native-android-arm64-v8a` | `15575942141` | `f8625ba42a255cf8df2bfb6b973172ded5f22db0cce9e263df0f2a289058c692` | 54923511 |
| x86_64 | `qfli-native-android-x86_64` | `15574419266` | `bd678c08d07998e151bdeb1494deaed0c0792c61a12a1f86e402122c950c76ba` | 57682453 |

Producer jobs `Build native dependencies / Android arm64-v8a`
`143337610252` and `/ Android x86_64` `143337611165` concluded `success`.
These IDs are the archive identity. The collector never resolves "latest" and
has no fallback branch: p9 passes the IDs and digests explicitly.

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
| `libc++.so` | absent | same, generated `INPUT` script |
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
--expected-run-attempt 3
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

## 3. Invocation for p9's hosted job

```
python3 -I -B tool/ci/inspect_android_link_inputs.py \
  --abi arm64-v8a \
  --archive "$RUNNER_TEMP/arm64-v8a.zip" \
  --repository "$GITHUB_REPOSITORY" \
  --expected-run-id 46815303681 \
  --expected-run-attempt 3 \
  --expected-head-sha ac52ea04bb08e84e0886fe53f0db24844b6271a7
```

x86_64 uses `--abi x86_64 --archive "$RUNNER_TEMP/x86_64.zip"` and the same
values. The job's `gh api` checks stay where p9 put them: artifact
`workflow_run.id` equals `46815303681`, `digest` equals the pinned value,
`expired == false`, and an independent `sha256sum` of the downloaded ZIP equal
to the pinned digest. The collector's `source.artifactDigest` re-derives that
same value from the bytes it read, so the JSON carries its own copy of the
identity rather than restating the API field.

Exit codes: `0` clean, `1` unreadable or self-contradictory evidence, `2` usage,
`3` absent probe without `--allow-absent-probe`. Exactly one JSON document on
stdout; all diagnostics on stderr.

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
container is a `probe-duplicate` deviation. Nothing is collapsed. A duplicated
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
- `libc++.so` is not a library. It is generated text,
  `INPUT ( libc++_shared.so )`, at `package-android-llvm.ps1:162-163`. It exists
  only so upstream Clang 15's `-lc++` resolves to the NDK runtime name
  (`README.android.md:68-74`). Neither the app nor the executor ever opens it.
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

Consequence for the data-ELF conflict, stated as fact and not as a ruling: every
plausible form of `crt*.o` is ELF, and the NDK's `libc.so`/`libm.so`/`libdl.so`
are either ELF stubs or scripts. If the collector reports ELF for any of them,
the frozen §4.1 refusal of an ELF header in the asset layout conflicts with the
same section's link-time-stub allowance, and only root decides between excluding
or transforming them and moving them to the installed native inventory. If the
collector reports scripts or absence, the packager description in
`research/capability-boundary.md` needs the same correction. The collector does
not weaken either rule.

## 7. Coverage limits

Proves: raw byte identity, size, class, type, machine and role of every
requested member in both layers; whether `libc.so`/`libm.so`/`libdl.so` are ELF
or linker scripts; whether `crtbegin_so.o`/`crtend_so.o` reached the packaged
data ZIP; whether any member's machine contradicts the ABI; whether the
package's own checksum list and `toolchain.json` agree with the bytes and the
pinned versions; and which commit the archive itself says it was built from.

Does not prove: that an ELF member in `assets` is contract-compliant; that
linking succeeds from these inputs; 16 KiB ELF or ZIP alignment of an APK;
APK or Gradle shape; dependency closure of the staged inventory; or any device,
app-process or Next-UID behaviour. Those are separate gates. `sixteenKibLoads`
is a per-member property of the packaged bytes and is not the APK/ZIP
alignment gate. No member sha256 or size for run `46815303681` is recorded
anywhere yet: only a hosted run of this collector produces them, and p9 owns
that job and its artifact.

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
