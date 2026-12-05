# Amendment 3 staging review receipt

Reviewed objects, read locally on December 3, 2026. The review below was
performed at `9f46bbd`; the p7 re-review recorded in "Amendment 3 receipt
amendment" reads source revision
`cbe5e3d47bcc3046f35ab40174863711cc8dda78`.

- C++ stager: `native/toolchain/stage-android-extension.py` at `9f46bbd`.
- Stager tests: `tool/ci/test_android_extension_staging.py` at `9f46bbd`.
- Root hosted stager job: run `47035696831`, job `144011222050`, reported green
  by coordinator `w6J:p1`.
- Frozen Next amendment 3: `2ceb001003b4185b01544242116bb7fb0d07e1e4`.
- Frozen Next amendment 2 predecessor:
  `9e74ae678acf87573700161c38bc83e4aa09334f`.

## Verdict

PASS on the six assigned boundaries. One present blocker remains.

Boundaries that pass by source inspection:

1. Android string quoting precedes XML escaping, and the compiled-resource
   equality gate stays hosted. `stage-android-extension.py:757-771` rejects
   control characters, then quotes and Android-escapes, and only then calls
   `xml_escape`. The source-spelling test states it is not an AAPT substitute
   (`test_android_extension_staging.py:459-471`). Compiled equality is enforced
   against `aapt dump resources` output at
   `check_android_extension_apk.py:683-704,958-984`.
2. Closed wire source stays separate from local provenance. A wire record is
   explicit and closed at `stage-android-extension.py:855-876`; local roots are
   never emitted; an archive-backed row is cross-checked against its declared
   archive at `:1110-1121`. Coverage:
   `test_android_extension_staging.py:391-404,428-457`.
3. Stage and provenance roots are proven disjoint before any directory is
   created (`stage-android-extension.py:889-908`). Coverage:
   `test_android_extension_staging.py:405-414` asserts neither path exists.
4. ABI logical and physical paths stay distinct. Destination collision checks
   run per materialized ABI (`stage-android-extension.py:464-520`), and each ABI
   row is copied to its own closed wire `assetPath` (`:1100-1109`). Coverage:
   `test_android_extension_staging.py:235-244,378-390`.
5. Same-ABI needed libraries. Every non-system `DT_NEEDED` resolves in the same
   ABI's final native map and must be a staged `shared` member
   (`stage-android-extension.py:972-983`). Coverage:
   `test_android_extension_staging.py:416-420`.
6. Archive link-time ELF rejection. Direct assets and every regular archive
   member are rejected on ELF magic before selection
   (`stage-android-extension.py:685-727`). Coverage:
   `test_android_extension_staging.py:474-496`.

## Blocker at review time, fixed at `cbe5e3d`

Status at `9f46bbd`, the reviewed revision: archive members were decompressed
with `archive.read(info)` before any size bound, and the row size and SHA-256
check ran only after the read. A member that inflated past the declared data
budget was materialized in memory before rejection.

The frozen §4.2 hard-limit rule requires integers to be checked before
arithmetic, allocation and extraction. This was a stager change, not a
contract change; it did not reopen the six boundaries above.

Fixed in `cbe5e3d47bcc3046f35ab40174863711cc8dda78`; the current source is
described in "Amendment 3 receipt amendment" below. The historical line
numbers above therefore no longer identify the live read path.

## Prior findings

The ABI equal-byte conflict and the missing same-ABI dependency closure are
historical and fixed at `9f46bbd`. They are labelled as fixed in
`research/capability-boundary.md`, which also records amendment 3 while keeping
the source-only, single-entry, empty-options and stdin policies current.

The synthetic-fixture limit remains open: the staged two-ABI ELF inputs are
byte-built, so the shipped-inventory and post-transform gates stay hosted work.

## Amendment 3 receipt amendment (p7 independent source re-review)

Verdict: PASS on source at
`cbe5e3d47bcc3046f35ab40174863711cc8dda78`. Independent re-review of the same
six boundaries, plus the former ZIP read blocker. Hosted validation of this
revision is pending.

This section is amendment work by a second reviewer. It does not replace the
review recorded above and does not attribute the six original boundary
conclusions to the later reviewer.

The former blocker is closed by bounds that run before extraction:

1. The declared data budget is a named constant set:
   `MAX_ASSET_BYTES = 2147483648` (2 GiB),
   `MAX_ASSET_FILES = 100000`, and
   `ZIP_READ_CHUNK_BYTES = 64 * 1024` at
   `stage-android-extension.py:64-66`.
2. Archive members are read only through `_read_zip_member_bounded`
   (`stage-android-extension.py:707-758`). It validates the declared
   `file_size`, the remaining aggregate budget and the row member limit before
   opening the member stream, and requests at most one byte past the tightest
   limit (min of declared size, remaining budget and member limit). A stream
   that outgrows its declaration fails closed without expanding the full
   member.
3. Aggregate and count bounds run over the central directory before any read:
   the entry count against `MAX_ASSET_FILES`, the per-member and running
   declared totals against `MAX_ASSET_BYTES`, the selected member against the
   row size, and regular-file mode
   (`stage-android-extension.py:787-817`).
4. The ELF data boundary inspects the leading bytes of every regular member,
   selected or not, using the bounded prefix returned by the reader and rejects
   on ELF magic before any member is copied
   (`stage-android-extension.py:826-842`). No link-time stub exception exists.
5. Coverage: declared-member, selected-member, aggregate and entry-count
   rejections assert the member stream is never opened
   (`test_android_extension_staging.py:509-534`); a stream that expands past
   its declaration is shown to read only one byte past it
   (`:537-570`); an archive carrying an ELF member is rejected as asset data
   (`:572-594`).

The six original boundaries hold unchanged at this revision:

1. Android string quoting precedes XML escaping
   (`stage-android-extension.py:873-887`; rejection of control characters at
   `:868-871`). Source spelling is asserted at
   `test_android_extension_staging.py:460-471`, which states it is not an AAPT
   substitute. Compiled equality is the hosted gate over `aapt dump resources`
   (`check_android_extension_apk.py:1061-1087,1116-1117`), bound per resource
   name, id and value at `:738-761` against staged metadata decoded at
   `:764-800`.
2. Closed wire source stays separate from local provenance. A wire record is
   explicit and closed to `{assetPath}` or `{archive, entry}`
   (`stage-android-extension.py:971-991`), and an archive-backed row is
   cross-checked against its declared archive source before use
   (`:1214-1226`). Coverage:
   `test_android_extension_staging.py:392-457`.
3. Stage and provenance roots are proven disjoint before any directory is
   created (`stage-android-extension.py:1006-1009`). Coverage:
   `test_android_extension_staging.py:406-414`, which asserts neither path
   exists.
4. ABI logical and physical paths stay distinct. Destination collisions are
   resolved per materialized ABI (`stage-android-extension.py:467-520`), and
   each ABI row is copied to its own closed wire `assetPath`
   (`:1214-1226`). Coverage: `test_android_extension_staging.py:236-244,
   379-390`.
5. Same-ABI needed libraries. Every non-system `DT_NEEDED` resolves in the same
   ABI's final native map and must be a staged `shared` member
   (`stage-android-extension.py:1092-1099`). The per-file `DT_NEEDED` enum check
   remains at `:61-64,626-637`. Coverage:
   `test_android_extension_staging.py:417-420`.
6. Archive link-time ELF rejection. Direct assets and every regular archive
   member are rejected on ELF magic before selection
   (`stage-android-extension.py:774-780,826-842`). Coverage:
   `test_android_extension_staging.py:572-594`.

Unresolved items carried forward:

- **Actual ELF link-stub exception.** The NDK sysroot and the `libc++.so`
  linker script are still copied into the resource tree
  (`native/toolchain/package-android-llvm.ps1:155-163`). The ELF-header
  rejection is unconditional, so a link-time stub that is an ELF file cannot be
  staged as data. Whether to exclude, transform, or move those stubs to the
  installed native inventory remains the frozen-contract decision recorded in
  `research/capability-boundary.md`.
- **Core Next green pins.** No green Core generator/receiver handoff, no two-APK
  Next-UID gate and no hosted action proof covers this revision. Both platform
  profiles stay unavailable.
- **Hosted validation.** Source inspection only. The hosted stager and APK jobs
  for `cbe5e3d` or later revisions have not concluded success at the time of
  this receipt.
- **Synthetic fixtures.** The staged two-ABI ELF inputs remain byte-built
  (`test_android_extension_staging.py:22-77`), so shipped-inventory and
  post-transform gates stay hosted work.

This amendment is source review. No build, test, parser, analyzer, lint,
install, download, Git mutation or CI action ran locally. The historical review
above also ran none.
