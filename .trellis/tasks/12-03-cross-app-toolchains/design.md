# C++ implementation boundaries

The immutable Next amendment in `prd.md` owns wire and release record semantics.
This file maps that contract to this repository, not a replacement schema.

## Android driver

The existing compiler/linker/executor are app-local executable inputs. A new
driver validates the one owned bounded request and its closed lease, emits
`accepted`, then validates action semantics before side effects. Preaccept
failures emit no stdout, a fixed bounded stderr diagnostic and exit 2. All
admitted runs use one serialized JSONL writer and one terminal matching exit.
The driver resolves installed sibling binaries, verified leased assets and
canonical project/output roots. Initial source actions compile only the selected
entry as C17 or C++20 and link read-only shared output; compile never calls user
main. Relative headers remain available from the private snapshot. Run invokes user main
inside a supervised child, preserving the inherited process group. Existing
`android-executor.c` and the app bridge retain their current behavior.

The cross-app driver forks its own run child and reuses the executor's
`dlopen(RTLD_NOW | RTLD_LOCAL)` and exported `main` loading semantics. It does
not invoke the legacy executor's `initialize`, which calls `setpgid(0, 0)`.
Frozen Next amendment 3 section 9 explicitly requires reuse of the loading
logic without that old process-group setup. The driver child inherits Next's
group, receives the validated program arguments and finite stdin, and remains
subject to parent-death handling, reap and stream drain. This replaces the
earlier coordinator instruction to invoke the installed legacy executor; it
changes no wire field or capability and preserves the product executor.
Hosted tests must prove group inheritance and no user execution during compile.

Request parsing, output capture, Unicode replacement, checksums and confinement
need bounded reusable helpers. Choose existing repository code when suitable;
record any new parser/library source and license. Tests address the public
driver process interface rather than mirroring helper implementation details.

## Pure Android packaging

`android/toolchain-extension/` is a separate Gradle root and app module. It
does not inherit `android/settings.gradle.kts` or apply Flutter. A cloud staging
helper consumes the two exact native ABI inputs and driver bytes, validates
their identity, and produces `jniLibs/<abi>` and `assets/qfli-toolchain/` under
an explicit generated input directory supplied to Gradle. No generated payload
or build output belongs in Git. One closed manifest inventories both ABIs.

Staging validates actual ELF executable/shared role, machine, entry, interpreter,
dynamic flags and every LOAD alignment. Manifest hashes name final member
bytes. Check common-plus-selected-ABI materializations independently; mutually
exclusive ABI paths may coincide. Preserve original input archive/member and
source/run provenance. Candidate packaging does not rebuild LLVM.

## Capabilities and OHOS

`toolchain/capabilities.json` is the only authored capability document. The
exact Core generator creates Android and OHOS resources with identical bytes.
The owner approved CPP-only use of accepted Core `97cad7ed` on hosted runners;
its synchronizer and canonicalizer supply the build inputs. Capability profiles
and OS grants require separate owner acceptance. Android compile produces native
shared objects. OHOS compile produces WASI modules for the portable interpreter.
Keep commands empty until
an owner CLI adapter and parity corpus exist.

Core owns common authentication, parsing, grants and lifecycle. CPP owns
toolchain preparation and native compile/run/cancel mapping. Isolate native
session resource ownership from grant retention; compiler temporary output
must be copied into grant-owned storage before existing runtime cleanup. Keep
the editor's busy/session and callback behavior unchanged when adding the
receiver entry point. Refactoring requires tests of both existing and new paths.

## Producer and gate

Use `app-installers.yml` jobs `toolchain_candidate`, `toolchain_gate` and
`toolchain_promote` from the adopted contract. Candidate contains only APK,
`toolchain-provenance.json` and `SHA256SUMS`. The full-SHA Next reusable gate
receives exact direct candidate outputs; final promotion copies the original
three members after authenticated evidence passes. No CPP job asserts Next UID.
Separate promotion evidence binds final identity after upload. Preserve
`qfli-toolchain-cpp-android` and its single universal APK glob.

The implementation may add source, package and host-test scaffolding before
green shared pins arrive. It must not fabricate pins, create a successful
placeholder gate or expose an unaccepted extension as available. Missing handoff
is explicit pending work, not a runtime fallback or broadened schema.
