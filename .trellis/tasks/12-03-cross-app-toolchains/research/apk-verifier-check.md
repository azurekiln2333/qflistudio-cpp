# Hosted APK verifier handoff

Status: **bounded AAPT parse-failure diagnostics ready; hosted rerun pending.**
Current owner: fresh APK verifier implementation assignment on December 4, 2026.
Earlier fixture corrections were completed by bound_staging_archives.

- `tool/ci/check_android_extension_apk.py`
- `tool/ci/test_android_extension_apk.py`
- `.trellis/tasks/12-03-cross-app-toolchains/research/apk-verifier-check.md`

No files outside this assignment were edited. The five committed Gradle files
(`30d873f9fbd35335baa3c316c172094c72927855`) are unchanged. No local build,
test, parser run, hash scan, install or download was executed for either file;
everything below is source inspection only.

## What the validator enforces

CLI: `check_android_extension_apk.py --release-root --apk --stage-root
--gradle-file --aapt [--report]`. All five required paths must be absolute.

1. **Discovery without a basename guess.** `discover_release_apk` walks the
   explicit release root without following links and requires exactly one
   `.apk`. The explicit `--apk` must be that same file. Newer AGP nests release
   output under `outputs/apk/release/`, so the test uses
   `qfli-cpp-toolchain-1.0.0-arm64-x64-unsigned.apk` and a bare `renamed.apk`.
2. **Unsigned.** v1 `META-INF/*.SF|RSA|DSA|EC` entries fail, and an APK Signing
   Block is detected structurally at its real location: the 8-byte size and
   `APK Sig Block 42` immediately before the ZIP central directory, with the
   leading and trailing sizes equal. Payload bytes cannot fake it.
3. **Merged manifest.** Parsed from compiled AXML (`AndroidManifest.xml`) by an
   independent bounded reader: UTF-8 and UTF-16 string pools, namespace,
   resource-map, element and CDATA chunks. Enforced: package
   `com.azurekiln.qfli.cpp.toolchain`, `versionName` grammar, integer
   `versionCode` in 1..2100000000 with no `versionCodeMajor`, no `split`,
   `minSdkVersion` 24, `targetSdkVersion` 36, not debuggable, no `sharedUserId`
   or split-type declarations, `hasCode=false`, `extractNativeLibs=true`, zero
   component/permission `*` elements, and exactly the seven
   `com.azurekiln.qfli.toolchain.*` meta-data keys, each a `@string/` reference
   bound to its own resource id. The external contract keys are the frozen
   camelCase set, so `assetsVersion` is required and the owner-local
   `assets_version` spelling is rejected; `MANIFEST_KEY_FOR_RESOURCE` states the
   one mapping to `qfli_toolchain_assets_version` instead of deriving both sides
   from a single list. `verify_string_resources` requires the manifest
   reference for `protocol` to equal the id `aapt` reports for
   `qfli_toolchain_protocol`, and likewise for the other six keys, then rejects
   two keys aliasing one id. Seven unrelated, correct strings therefore cannot
   excuse a swapped reference.
4. **Seven compiled resource values.** The staged
   `res/values/qfli_toolchain_metadata.xml` is decoded back to the original
   strings: each `<string>` must be non-translatable, text-only, and exactly one
   quoted Android literal, decoded with the Android escape rules the staging
   root now writes (Android escaping, then XML escaping). The APK is decoded
   with the pinned Build-Tools `aapt dump resources`; quoted spans are removed
   before the declaration search, so a value such as `"qfli-toolchain/1"` is
   never read as a `type/name` declaration, and a non-string declaration ends
   the previous block instead of donating its literal to it. The declared id is
   retained for the binding above. The staged JSON key and resource name keep
   the owner-local `assets_version` spelling; only the manifest meta-data key is
   the external `assetsVersion`. All seven values must equal the staged
   metadata, equal each other across configurations, and `actions`/`commands`
   must parse as a JSON array/object with `protocol` and `manifest` pointers
   fixed.
5. **Native and asset payload.** Staged `jniLibs/<abi>` must hold only
   `lib*.so` regular files with a bounded size and both ABIs must contain
   `libqfli_toolchain.so`. The APK `lib/` entry set must equal the staged
   inventory exactly; every member is hashed from the ZIP and compared with the
   staged raw bytes. `read_staged_asset_inventory` walks the whole
   `assets/qfli-toolchain` tree, hashes every regular file, rejects linked
   directories, and rejects any entry directly under `assets/` that is not the
   payload root. The APK `assets/` entry set must equal that tree exactly, so a
   missing, tampered or undeclared asset fails even when both JSON documents are
   intact. `assets/qfli-toolchain/{manifest,capabilities}.json` additionally
   must match the staged size, hash and parsed document.
6. **Bounded archive reads.** `AndroidManifest.xml`, every companion JSON and
   every asset/native member are read only after `ZipInfo.file_size` is checked
   against the caller limit; reads are capped at `limit + 1`, the decoded length
   must equal the declared length, and a truncated or corrupt stream becomes an
   `ApkCheckError` instead of an exception traceback.
7. **Version binding.** `--gradle-file` must still bind `versionName` and
   `versionCode` to `qfliToolchainVersionName`/`qfliToolchainVersionCode`, and
   the merged manifest `versionName` must equal the staged `metadata.version`.

Report JSON records the APK path/name/size/SHA-256, release and stage roots,
unsigned state, manifest facts, the seven resources, per-ABI member hashes,
every asset hash with `assetCount`, entry count and the bound Gradle properties.

## Tests (`tool/ci/test_android_extension_apk.py`)

Synthetic only: the module builds AXML and ZIP fixtures in memory. Coverage:
one green unsigned package, no basename assumption including nested release
dirs, UTF-8 pool, Unicode/escape round trip, two APKs, missing/empty APK,
explicit-vs-discovered mismatch, v1 signature, signing block, DEX, extra and
missing native members, native byte tampering, asset tampering, missing
capabilities, duplicate and encrypted ZIP entries, every manifest negative
above, staged XML quoting/translatability/missing key, compiled value mismatch,
missing compiled resource, conflicting values, a value that looks like a
resource declaration, a non-string block between two string blocks, staged
native inventory negatives, path escape, and CLI exit codes.

Coverage added for the three review blockers:

- `SwappedResourceTest` — protocol/language swap, actions/commands swap, two
  keys aliasing one id, all seven correct strings with one swapped reference,
  and a compiled id that disagrees with the manifest reference.
- `AssetTreeTest` — every staged asset required, nested directories hashed,
  tampered declared data rejected, missing declared data rejected, undeclared
  APK asset rejected, stray staged asset outside the payload root rejected.
- `DeclaredSizeTest` — oversize declared manifest and declared asset rejected
  before reading, caller limit enforced, directory entry rejected.

Coverage added for the contract-key correction:

- `test_contract_assets_key_is_camel_case` — the fixture builder emits the
  literal UTF-16 name `com.azurekiln.qfli.toolchain.assetsVersion`, and the
  checker reports `assetsVersion` as a contract key with no `assets_version`
  among the external names.
- `test_snake_case_assets_key_is_rejected` — a manifest whose only deviation is
  `assets_version` fails with `not a contract key`, even though the staged
  resource and JSON keep that spelling.

## Completed fixture corrections

- The binary-manifest fixture encodes the literal unqualified package
  attribute and gives Android attributes the Android namespace. Tests assert
  those namespaces and prove an unqualified Android name cannot satisfy the
  checker.
- The signing-block fixture uses uint64 size | pairs | uint64 size | 16-byte
  magic. Tests cover v2/v3/v3.1 pair IDs, payload magic decoys, malformed
  sizes, bounded reads and a maximum ZIP comment with an embedded EOCD marker.
- The Gradle fixture matches the committed decimal-text property,
  toIntOrNull, positive-decimal/range check and defaultConfig assignment.
  Mutation cases reject broken conversion chains and derived assignments.
- The Unicode actions fixture uses JSON serialization so its embedded quote
  and newline form valid JSON while retaining non-ASCII text.
- The truncated-manifest assertion matches the parser's bounded chunk error.
  The encrypted-entry fixture sets the encryption bit in both ZIP headers after
  writing because Python's ZIP writer clears that flag.

Hosted failure record: run 47058484171 on commit b7520ed ran 265 tests and
reported 46 failures plus 8 errors. The verifier suite's repeated manifest
failures shared the malformed synthetic package attribute; the log also
showed the direct-only Gradle matcher rejecting the committed conversion chain
and invalid JSON in the Unicode fixture. These source corrections address the
recorded causes. They have not been executed locally; the coordinator owns the
next hosted run and result.

## December 4 diagnostic-only handoff

### Observed hosted failure

Read-only GitHub API and hosted log inspection confirmed:

- Repository: `azurekiln2333/qflistudio-cpp`.
- Run `47194519137`, attempt `1`, source
  `570d159e6ea770f9bbcee82def96efa5971a8d6e`, conclusion `failure`.
- Job `144584781531`, `Android toolchain extension synthetic Gradle smoke`,
  conclusion `failure`. Build Tools `36.0.0` were selected.
- `:validateToolchainInputs` succeeded at `2026-12-03T21:06:56Z`.
  `:assembleRelease` succeeded at `2026-12-03T21:07:14Z` with
  `44 actionable tasks: 44 executed`.
- At `2026-12-03T21:07:15Z`, the package checker printed exactly
  `check-android-extension-apk: resource qfli_toolchain_actions declares no compiled value`
  and exited `1`. The log contains no resource dump. This establishes a
  checker parse failure, not why the compiled value was not collected.
- The same run's Python helper job `144568785752` succeeded and logged
  `Ran 288 tests` / `OK`. This is historical evidence for that source, not
  execution of the new diagnostic tests or a green overall run.

Evidence was read using `gh api` for the run/job records and
`gh run view 47194519137 --repo azurekiln2333/qflistudio-cpp --job
144584781531 --log-failed`. No APK, build artifact, SDK or cache was downloaded
by this worker. No local parser, test, lint, build or executable validation ran.

### Smallest correction and preserved checks

Only `decode_apk_resources` now catches an `ApkCheckError` raised by
`parse_decoded_string_resources`. It rethrows that failure with the original
message first, retaining the exception cause, and appends one labelled,
ASCII JSON-quoted stdout excerpt. It never returns fallback values or success.

- `MAX_AAPT_DIAGNOSTIC_BYTES` limits the excerpt to the first `4096` raw
  stdout bytes. The label reports included/total byte counts and states
  `truncated` only when bytes were omitted.
- JSON quoting escapes newlines, CR, terminal escapes, NUL and non-ASCII
  characters. Dump contents cannot emit raw additional log-command lines.
  Escaping can expand the excerpt to at most `6 * 4096 + 2` ASCII bytes,
  excluding the fixed label and unchanged original parser error.
- A prefix cut inside UTF-8 is decoded with replacement for diagnostics only.
  Full stdout still passes the existing strict UTF-8 check first.
- Successful parsing stays silent. Nonzero AAPT exit, full-output byte limit
  and invalid UTF-8 errors keep their existing behavior without an excerpt.
- AAPT runs once with the same arguments, timeout and environment. No version
  probe, second dump, file emission, parser retry or alternate grammar was added.
- Resource declaration grammar, quoted-literal decoding, ids, missing-value
  rejection and cross-configuration equality are unchanged. All seven values,
  staged equality, manifest-reference binding and actions/commands JSON checks
  remain unchanged. Manifest, unsigned, ABI, asset and SHA-256 checks are intact.
- No Gradle, workflow, smoke runner, stager or other shared-worktree file was
  edited. No Git mutation was performed. The initial owned paths were clean;
  the inspected worktree HEAD was `30bcab05c10af2ef77c1509238dd2e747dc5c66c`.

### Added synthetic coverage

`AaptParseDiagnosticTest` adds nine test methods. The AAPT subprocess is mocked;
resource parsing and the CLI error path use their real implementations:

1. Successful decoding retains all seven exact values/ids and emits no output.
2. Missing `actions` value retains the original error/cause and escapes controls.
3. Exact-limit and over-limit dumps obey the byte cap and truncation marker,
   including worst-case control-character escaping and an omitted tail sentinel.
4. A UTF-8 split at the excerpt boundary cannot mask the parser failure.
5. Conflicting values still fail, now with the bounded diagnostic attached.
6. Nonzero AAPT exit keeps its prior error without a parse diagnostic.
7. Invalid full-output UTF-8 keeps its prior error without a parse diagnostic.
8. The full-output limit fails before parsing or adding an excerpt.
9. CLI parse failure returns `1`, writes stderr and creates no success report.

Source read-back and scoped Git diff inspection completed. The existing parser
and every existing test are unchanged. The coordinator owns the next hosted
helper-test and synthetic Gradle smoke run. Hosted-only focused command:
`python3 -I -B tool/ci/test_android_extension_apk.py -v`.
If the smoke job still fails, inspect its new excerpt before proposing any
parser or producer change. The new diagnostics have no hosted result yet.

## Explicit limits

- Production claim: none. Run `47194519137` passed 288 Python helper tests at
  its exact source but failed the synthetic Gradle package checker after
  assembly. The new diagnostic-only change and its nine tests await a hosted
  rerun owned by the coordinator.
- All staged payload data is hashed; the JSON capability/manifest schema stays
  owned by Core and staging. This validator compares documents, not semantics.
- `decode_apk_resources` shells out to the caller-supplied `aapt`; no APK is
  built, signed, installed or launched here.
- 16 KiB ELF/ZIP alignment, PIE runtime behaviour and Next-UID execution remain
  with the staging, ZIP and Next reusable gates. This validator asserts none of
  them, and no Core generator, final upload or real driver claim is made.
- The real AAPT dump shape remains unavailable in the inspected failed log.
  The next hosted failure will expose only its bounded prefix. The parser
  remains layout-tolerant and rejects conflicting decodes instead of guessing.
