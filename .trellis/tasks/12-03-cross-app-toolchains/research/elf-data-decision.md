# ELF data decision and producer representation gaps

## Normative decision received December 4, 2026

The Next contract owner retained the current asset rule: reject ELF members
in toolchain data/assets. `link-time-elf-evidence.md` sections 8.2-8.5 record
historical member bytes from failed producer/inspection runs; they grant no
exception and make neither ZIP eligible. Payload source and claimed head
remain distinct provenance fields.

The CPP producer must either produce a corrected data ZIP containing no ELF
members or submit an explicit contract amendment for a separately reviewed
platform-runtime dependency model. A correction needs hosted source/package/
asset checks and exact source SHA, run/attempt, job IDs, inventory and hashes.
No historical artifact gains eligibility retroactively.

## Bounded source investigation

p2 reviewed CPP `726ea5181fcd5a26489817f4f67d2b3d3882490e` against exact Next
A5 `67b384e0be946af43796852ceb920f15ee0b5c42`. This is source evidence only;
no code change, local execution, artifact retrieval or CI dispatch occurred.

- A5 design lines 444-450 define native `pie`, `shared` and runtime VM `data`
  roles. Lines 467-471 permit links to inventoried selected-ABI native files.
  Lines 482-484 retain extracted-ELF rejection. Runtime VM data does not
  establish a relocatable CRT representation.
- `package-android-llvm.ps1:155` copies API/triple CRT and system stubs,
  `libunwind.a`, `libatomic.a` and compiler-rt builtins. Its C++ script refers
  to `libc++_shared.so`; that runtime also has an installed-native copy.
  The resource ZIP includes every resource file at line 275.
- Historical inventory proves ET_REL `crtbegin_so.o`/`crtend_so.o`, ELF
  system stubs and a C++ runtime in each data ZIP. It does not establish
  native-role or LOAD-alignment eligibility for those stubs.
- `stage-android-extension.py:259` currently admits native `lib*.so` entries
  with pie/shared roles; line 567 requires ET_DYN, PT_LOAD and PT_DYNAMIC.
  Renaming ET_REL CRT objects does not make those checks true. The archive
  scanner inspects every regular member, not only selected inventory rows.
- `android-toolchain-driver.c:330` requires CRT, libc, the C++ link script
  and three static archives at leased paths. Its file walker rejects links.
  Existing NativeFile(shared)+Link can describe the real C++ runtime, but
  using that route requires deliberate driver adaptation and does not solve
  the CRT representation gap.
- The installed native directory supplies `LD_LIBRARY_PATH` to both the
  cross-app driver and legacy bridge. Installing link stubs there under
  runtime names `libc.so`, `libm.so`, `libdl.so` violates the existing
  link-stub exclusion. An ET_DYN label alone is insufficient.
- The legacy AndroidToolchain/NativeCompilerBridge consume the same sysroot;
  `package-ci-artifact.py:56` exports the four existing native files. Deleting
  required inputs from the shared ZIP breaks the product link path.

## Required owner decisions before implementation

The coordinator relayed these concrete gaps to Next on December 4:

1. Define an approved pinned ABI/API representation for link-only ET_REL CRT
   inputs, including installer naming, inventory/link identity, non-runtime
   role and validation without PT_LOAD. No new kind or field is inferred.
2. Resolve existing static ar inputs and any proposed CRT transformation
   explicitly. An ar header bypass of a four-byte ELF check is not approval
   to wrap raw CRT objects, nor proof of linking parity.
3. Define an eligible system-stub/platform dependency model with correct API
   semantics, no runtime shadowing, applicable native checks and lease/path
   identity. Current Links do not authorize arbitrary system/APEX targets.
4. Preserve legacy product behavior while correcting producer, exporter,
   stager and driver together. Re-run hosted link/package gates and the
   separate Next app-origin API29/16-KiB probes after the model is approved.

There is no complete implemented A5-supported no-ELF-assets compile/run path
in the inspected source. The current data rejection stays active. Next UID,
uploader and verifier implementation handoffs remain separate missing gates.
