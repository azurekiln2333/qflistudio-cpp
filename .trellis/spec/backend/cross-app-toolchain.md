# Cross-app C++ toolchain boundary

## 1. Scope / Trigger

Applies to `native/toolchain/android-toolchain-{request,events,driver}.*`,
the standalone Android extension and their hosted checks. This boundary is
separate from the legacy app-local executor and multi-source editor runner.
The active task pins the normative Next contract and records implementation
receipts separately. A contract commit never supplies a runtime or release pin.

## 2. Signatures

- `qfli_toolchain_request_read_owned_file(path, document, error)` performs
  bounded file admission and preaccept parsing.
- `qfli_toolchain_events_write_accepted(writer, request)` echoes the validated
  correlation fields before `qfli_toolchain_request_validate(document, error)`
  checks action semantics.
- Hosted utility and public process entry points are
  `python3 -I -B tool/ci/test_android_toolchain_driver.py -v` and
  `python3 -I -B tool/ci/test_android_toolchain_driver_process.py -v`.
- `tool/ci/run_android_toolchain_driver_checks.sh` compiles and inspects both
  Android ABIs. Run all validation only on GitHub-hosted runners.

## 3. Contracts

- Package syntax follows amendment 5 after JSON decoding: fullmatch
  `[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+`, 3..223 bytes.
  Preserve exact case and echo all admitted bytes. Catalog membership,
  installed identity and expected-lease correlation belong to their owners.
- Opaque archive/artifact identifiers follow amendment 4: decoded visible
  ASCII U+0021..U+007E, 1..64 characters. Keep identifiers independent from
  paths, URI interpretation and shell syntax. A private C-string API does not
  establish rejection of decoded embedded NUL at a JSON boundary.
- JSON syntax accepts valid fraction/exponent tokens and escaped NUL in
  semantic fields. Semantic integer/range/NUL failures occur after accepted.
  Closed keys, duplicate decoded keys, protocol/session/lease and parser
  resource ceilings remain preaccept checks.
- Compile/run initially use one selected canonical entry and absent or empty
  `options`. Prefix the compiler source operand with `./` so `@args.c` and
  `-name.c` remain filenames. `--` alone does not stop response-file expansion.
- Compile never calls user main. Run loads the verified shared object in a
  supervised child that preserves the inherited process group.
- Bound each output-drain turn, including discarded/truncated bytes, and
  return to stdin, the other stream, cancellation and deadline supervision.
- Failed descendant enumeration retains partial inventory and still signals
  the known direct child. Cleanup uses bounded nonblocking reaping and reports
  incomplete cleanup. It must never fall through to blocking `waitpid`.
- Check cancellation/deadline before launches, after verification, around
  publication and after cleanup before success. Retract published output when
  a final fence fails; emit no artifact/success terminal for that operation.
- Request/event utility constants are implementation ceilings, not a new
  package-limit source. Candidate limits must agree with the actual host
  admission limits or be enforced by the host before spawn. Never invent a
  manifest key or silently advertise a larger capability than the driver.
- An inventory of ELF-bearing historical SDK assets does not waive the
  current extracted-ELF rejection. Preserve that gate until the contract owner
  supplies a reviewed layout/exception decision.

## 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Invalid correlation envelope or package syntax | Empty stdout, fixed bounded stderr, exit 2, no tool launch |
| Valid correlation plus invalid action fields | Accepted then one structured error, no native side effects |
| Valid package different from the CPP catalog entry | Preserve syntax admission and exact echo; later semantics remain separate |
| Continuous stdout/stderr, including after truncation | Bounded drain turns; cancellation/deadline still serviced |
| Partial or failed descendant enumeration | Signal known children, bound reaping, propagate cleanup failure |
| Cancel/deadline at a launch or promotion boundary | No later launch/artifact/success; clean up owned output |
| Native ELF lacks actual PIE flag or required ABI/layout | Fail hosted ELF gate |

## 5. Good / Base / Bad Cases

- Good: a 223-byte decoded package echoes intact and an `@args.c` request
  compiles that literal source only.
- Base: successful host utility/process and cross-ABI package checks are
  reported as those gates; Next UID execution requires the Next-owned probe.
- Bad: return success after incomplete cleanup, treat an opaque ID as a path,
  or replace the real ELF inspection with a text grammar fixture.

## 6. Tests Required

- A46 vectors cover literal/escaped 223 versus 224 bytes, malformed/duplicate
  package values, exact echoed identity, and unchanged default lease matching.
- B1-B4 process cases cover literal option-like source names, hot stdout plus
  stderr, cancellation/timeouts, procfs enumeration failures, bounded reaping
  and launch/publication barriers. Fault injection stays in hosted fixtures.
- Event tests count the trailing LF in line and aggregate limits, reserve a
  terminal frame, and report buffered text lost at finalization as truncation.
- The PIE matcher requires numeric `DT_FLAGS_1` tag `0x6ffffffb`, literal
  `(FLAGS_1)` and a whole `PIE` token on the same row. Accept both LLVM bare
  tokens and GNU's optional `Flags:` label. Reject wrong tag/value, XPIE,
  PIE_SUFFIX, library-name matches and split rows. Inspect each real ELF's
  machine, ET_DYN, entry, interpreter and LOAD alignment afterward.
- Retain exact failed hosted diagnostics before changing output grammar.
  Synthetic parser cases must represent the tool output actually observed.
- The public process fixture must pin GCC's transitive assembler/linker
  lookup with a fixture-only absolute `-B` directory. An absolute compiler
  alone still searches for `as`/`ld`; keep production's sanitized PATH intact.

## 7. Wrong vs Correct

Wrong: append raw `request->entry` after `-c`, or rely only on `--`.
Correct: use `./` plus the validated canonical entry as the sole source operand.

Wrong: require the GNU `Flags:` decoration to establish Android PIE.
Correct: require the real numeric FLAGS_1 row and whole PIE flag, then retain
the independent interpreter, entry and alignment gates.

Wrong: abort all cleanup when one procfs read fails, then wait indefinitely.
Correct: terminate known children, preserve partial discovery, use bounded
WNOHANG reaping and propagate incomplete cleanup.

## 8. Isolated Gate D diagnostic evidence

- Keep diagnostics under `native/toolchain/gate_d`, `tool/ci/gate_d` and
  `android/toolchain-diagnostics`. They do not change the production driver,
  A5 asset policy, candidate schema or release eligibility.
- Bind the actual checkout separately from the GitHub run API head. A PR
  merge checkout, native producer jobs and referenced reusable workflow must
  agree. Acquire only the exact artifact IDs reported by successful producer
  upload steps in the current attempt. Verify digest, length and inventory.
- Isolate the native upload action transaction within its successful step.
  Second-resolution API timestamps can overlap the following diagnostics
  upload; its digest must not enter native artifact authentication. Preserve
  the requirement for exactly one matching finalized artifact and digest.
- Fetch each exact GitHub endpoint with explicit `gh api --method GET`.
  Permit at most three attempts for recognized transport, HTTP 429 or 5xx
  failures, sharing one 300-second monotonic budget and 1/2-second backoffs.
  Check stdout and stderr caps on running and exited children. Reap each
  child and rewind/truncate both files before retrying. Auth, validation,
  unknown errors and cap failures do not retry. Emit only fixed categories,
  numeric status, exit code and attempt count; never signed URLs or stderr.
  Hosted tests must prove partial responses are replaced before the actual
  artifact authenticator consumes them, and preserve deadline/cap failures.
- Retain original resource ZIP/profile bytes. Each ABI packages four original
  native files, five byte-preserved CRT/stub inputs and three diagnostic PIEs.
  The baseline remains `libqfli_toolchain.so`; only the mapped variant accepts
  the five confined symlinks. Staging and APK verification remain independent.
- Launch wrappers from ordinary app instrumentation, never through `run-as`
  or `adb shell`. D1 requires API 29/4096-byte pages; D2 requires API 35+ and
  observed 16384-byte pages. Both device profiles execute x86_64 only.
- Treat incomplete observation separately from an observed unsafe operation.
  Trace schema `gate-d-load-trace/2` records hardware-loader-entry requests
  for both loader entrypoints. `coverage.load` and `complete` become true only
  when every armed tracee, loader request, executable/map/read/identity and
  cleanup condition passes. Empty, denied or truncated traces cannot pass.
  Preserve observed failures and incomplete cleanup.
- Retain raw traces up to 128 MiB independently of the 32 MiB semantic parse
  limit. Stream complete input profiles up to 512 MiB. Exceeding semantic
  limits retains raw evidence and yields inconclusive status.
- Read saved app checkpoints even if instrumentation emits no RESULT bundle
  or its terminal log is empty. Copy logs to a distinct evidence path; keep
  nonempty requirements for APK inputs. Test this through the real verifier
  entrypoint with only the adb readback boundary replaced.

Hosted helper regressions live in `tool/ci/gate_d/test_*.py`. The isolated
workflow runs them before packaging. Its D1/D2 jobs retain receipts on failure
and require complete evidence for success; no placeholder success is allowed.
