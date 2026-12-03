# Android driver hosted tests

## Boundary and readiness

Owner p3 writes this note, `tool/ci/test_android_toolchain_driver.py`, and static
sources under `tool/ci/fixtures/android_toolchain_driver/` only. p2 owns the
production driver/parser/events. p1 owns Git, workflows, CI and contract choices.
Utility harness tests may now compile the real request/events sources on a
hosted Linux runner independently of dispatch. Full public-driver process tests
wait for p2's ready dispatch interface. No local builds, tests, parsers, installs
or downloads are permitted.

Normative input is Next amendment 1
`a22773e89f6a04bfcb3006342c10da84fd1217cb`, task
`.trellis/tasks/12-02-cross-app-toolchains/design.md`: request/limits §4.2 and
§6.1, lease §5.2, correlation/events §6.3, artifacts §7, supervision §9.
Its `implement.md` A5–A9/A27–A29/A33 separates host tests from Android proof.
The C++ task PRD/design preserve the existing app executor unchanged.

p1 approved a private strict bounded dependency-free parser. p2 has supplied
`native/toolchain/android-toolchain-json.h`; implementation and final build
inputs remain pending. Semantic prior-artifact mapping and the sysroot ELF/data
conflict are pending p1/Next decisions. Tests must not invent their resolution.

## Process API and fixture layout

The only driver argv is:

```text
<fixture-native>/libqfli_toolchain.so --qfli-request <session>/request.json
```

No test-only driver verb, request key, environment bypass, executable path or
extra lease file is introduced. Build the actual production parser/event writer.
If host adaptation is necessary, substitute only the backend at compile/link
time. Public process assertions must still pass through the real request path.

Hosted scratch layout:

```text
native/libqfli_toolchain.so
native/libqfli_clang.so
native/libqfli-ld.lld-.so
native/libqfli_executor.so
native/libc++_shared.so              # only if required by the host build
assets/<p2-confirmed production leased data layout>
project/main.c
project/input.txt                   # only in explicit stdin-policy fixtures
session/request.json                # regular, owned, mode 0600
session/output/                     # canonical, owned, mode 0700
session/home/  session/tmp/
```

All paths are fresh hosted-runner scratch, never committed output. Cwd is the
canonical project root. Harness owns finite stdin, closes it, and drains both
output pipes concurrently with an outer timeout and group cleanup. The harness
creates one outer POSIX process group; driver/compiler/executor/grandchild must
inherit it. Fixture tool programs occupy only the fixed production sibling
basenames supplied by p2. They record invocation and produce deterministic
outputs through ordinary compiler/executor argv. No request selects a tool.

Baseline lease: packageName `com.azurekiln.qfli.cpp.toolchain`,
longVersionCode `"1"`, abi `"x86_64"`, manifestSha256 64 lowercase hex.
SessionId is `0123456789abcdef0123456789abcdef`. Synthetic lease digests prove
correlation only: the driver echoes them; Next alone compares installed identity.
Changing one valid digest is not a driver-side installed-snapshot rejection test.

## Minimal test/fixture files

- `test_android_toolchain_driver.py`: stdlib unittest orchestration, hosted host
  build, raw request bytes, subprocess capture, strict JSONL oracle and bounded
  cleanup. Keep parser-helper tests subordinate to public process tests.
- `fixtures/android_toolchain_driver/tool_fixture.c`: sibling tool stand-in;
  fixed compiler/executor argv behavior, invocation/side-effect recording and
  controlled compile failure. Compile host PIC outputs rather than commit ELF.
- `fixtures/android_toolchain_driver/program_fixture.c`: compile-time-selected
  program cases: stdin/argv bytes, Unicode/invalid-byte output, nonzero exit,
  no-main-execution marker, and child/grandchild cancellation barrier.
- Parser accessor probe source is added only if p2's final interface needs
  helper-level cases not observable through the public process boundary.

Missing production source/compiler or failed host compilation is a hosted test
failure, never a successful skip. Executable tests are refused outside hosted
CI; do not offer a local execution mode. Non-Linux host handling must be explicit
and cannot turn the required hosted Linux check into skip-success.

## Concrete positive/negative fixtures

| Group | Fixtures and assertions |
|---|---|
| Baseline correlation | Owned valid request emits accepted seq=1 with exact sessionId/lease before any tool invocation, then exactly one terminal matching process exit. Capture invocation markers to distinguish accepted from authorization. |
| Unsafe preaccept | Missing file, symlink file, FIFO/directory, wrong mode/ownership where independently testable, unreadable file, >65536 request bytes, malformed JSON, trailing value, invalid UTF-8, wrong protocol, invalid sessionId, missing/malformed lease: stdout is exactly empty, exit is 2, raw stderr is one fixed UTF-8 diagnostic <=4096 bytes including LF, and tools/output/project remain unchanged. Compare diagnostics across attacker values to detect reflection. |
| Strict parser | Truncated string/object/escape; raw controls/NUL; overlong UTF-8, isolated continuation, UTF-8 surrogate encoding, >U+10FFFF; unpaired escaped surrogate; decoded NUL; duplicate literal and escaped-equivalent keys at envelope/lease depth; floats/exponents; leading-zero integer; trailing comma/comment; bounded excessive nesting/node/string growth. Each unparseable envelope follows preaccept rejection. Valid surrogate pairs and valid non-ASCII strings survive decoding. Integer accessors reject overflow/wrong types without coercion. |
| Closed envelope/lease | Unknown top-level key and unknown nested lease key reject before accepted. Lease must be exactly packageName/longVersionCode/abi/manifestSha256; test null/array/missing member, invalid package syntax, numeric instead of string version, empty/signed/nondecimal version, unsupported ABI, uppercase/63/65/nonhex hash. No OS snapshot or self-embedded manifest hash is invented. |
| Canonical sessionId | Accept exactly 32 lowercase hex; reject 31/33 chars, uppercase, hyphenated UUID, whitespace, nonhex, escaped NUL, number/null. Invalid IDs never appear in stdout or reflected diagnostics. CSPRNG provenance is Next's producer test, not inferred from one accepted string. |
| Trusted semantic errors | With trusted protocol/session/closed lease, unsupported action/language, bad path/options/timeout/argv and missing or nonboolean stdinPresent use accepted then correlated error, known code, nonzero exit, one terminal, no tool launch. Lock structural-vs-semantic required-field classification with p2 before assertions. |
| Explicit finite stdin | Every baseline request contains boolean stdinPresent. true+empty delivers immediate EOF, never input.txt fallback; true+raw bytes including NUL/non-UTF8 preserves bytes (program reports hex/count); false+zero bytes follows only the declared policy; false+nonempty rejects without program execution. Test missing/string/integer/null boolean, declared effective limit exactly and +1; close pipe in every case. Do not assign Lua's fallback policy to C++. |
| argv/paths | Empty argv and Unicode/spaces/quotes/metacharacters remain argument boundaries, never shell execution. Test count 64/65, item 4096/4097 UTF-8 bytes, aggregate 16384/+1, NUL. Entry path at 240/+1 bytes, absolute/traversal/backslash, missing/nonregular file, symlink leaf and symlink parent reject without touching outside sentinel. Also reject unsafe request/output roots; admit legitimate inventoried asset layout links separately from forbidden project/output symlinks. |
| Compile side effects | Fixture source main would create a marker if run. Successful compile emits a real host PIC artifact with exact size/hash/type/ABI/runMode after p1 freezes mapping; main marker stays absent. Compiler failure produces correlated failure, no runnable artifact and no stale output reuse. These are adapter/protocol fixtures, not packaged Clang semantics. |
| Output Unicode | Program writes multibyte scalars one byte at a time across reads, invalid byte sequences, CR/LF, quotes/backslashes, empty lines and no-final-newline text on both streams. Decoded text matches incremental replacement semantics with per-stream order, no trimming, no raw program bytes on protocol stdout. One writer owns contiguous seq across both streams. |
| Output bounds | Text chunks <=4096 UTF-8 bytes before JSON escaping. Effective frame cap includes LF; exercise escaping amplification and multibyte boundaries. Retention at limit/+1 is shared across program stdout/stderr and diagnostics, keeps a valid Unicode prefix, sets outputTruncated only on excess, continues draining and preserves final/artifact frames. No terminal log replay. Apply smaller declared limits once p2 exposes the real leased limit source; never invent request limit keys. |
| Group inheritance | Compiler, executor and grandchild report inherited PGID through fixture observation, not driver protocol/PIDfile trust. Distinct child PGID fails: old executor's setpgid(0,0) must not leak into the new path. Barrier-driven cancellation during compile/run kills the entire owned group; stubborn SIGTERM child tests escalation. Natural leader exit with a surviving pipe-holding grandchild must not yield false successful cleanup or hang forever. |

Protocol consumer negatives belong to Next/Core: malformed frames, unknown event
keys, bad protocol/lease, seq gaps/duplicates, duplicate/post-terminal final,
missing terminal, exit mismatch, >1 MiB serialized transport and >8192 events.
The owner suite checks actual driver output stays within those limits. A fixture
that manually feeds corrupt JSONL to a test-local decoder does not prove Next's
consumer. Reuse the frozen hostile-stream corpus at the actual consumer boundary.

## Cancellation evidence split

Hosted native tests prove inherited groups, bounded pipe draining, timeout/input
closure, no launch after an observed cancellation barrier, and no escaped adapter
process. They do not fabricate Next's private control channel or confirmedStop
JSONL fields. If the driver is SIGKILLed, no driver terminal is required; only
Next supervisor may issue local 130/124 after authenticated cleanup. Stale or
repeated cancel, prepare cancellation, generation fencing, liveness-pipe closure
and delayed ProcessBuilder completion are Next supervisor fixtures. Host harness
cleanup success is not itself a production confirmedStop result.

Android-only required gates remain separate: pure universal APK/native inventory,
PIE classification/dependencies and 16 KiB alignment; actual two-APK launch from
Next UID on API29/4 KiB and API35+/x86_64/16 KiB; installed foreign path and UID,
real Clang/shared output/stdlib/assets, stdin/argv/output, supervisor tree cleanup,
signer/version lease rechecks, update/removal and PATH gate before nestedPath.
No shell/run-as probe, host compiler run or fixture UID can satisfy them.

## p2 handoff needed before implementation

Confirm ready driver/parser/events source list and host build flags, fixed
preaccept diagnostic, minimum real assets layout/limit source, request semantic
classification, compile/run entry/options and artifact mapping, and signal/FD
ownership. Header availability alone is not dispatch readiness. p3 has sent the
fixed sibling/process proposal directly to p2 and waits for that handoff.

## Utility source review: test adjustments

Read request/events `.h/.c` without execution. The public argv and sibling
fixture layout do not change. The following source defects were sent directly
to p2 and p1; native files remain p2-owned. References describe this review
snapshot and may move when p2 fixes them.

- `android-toolchain-request.c:194`: `length > decoded_string_bytes` rejects the
  first nonempty key because the counter starts at zero. Baseline valid-request
  admission must be the first positive fixture, not merely malformed tests.
- `:302–306`: raw UTF-8 continuation bytes are copied before their leading byte.
  Compare literal `é`/astral text with equivalent escaped Unicode, then assert
  exact decoded argv/path bytes through the public process.
- `:751–752`: obtaining a string and its output length in separate arguments to
  `is_token` relies on unspecified C argument evaluation order. Separate those
  reads; positive action/language tests must be compiler-independent.
- `:713–864,899`: semantic path/options/timeout/stdin/argv validation currently
  runs before correlation and failure destroys the document. Split trusted
  envelope/lease admission from semantic results so correlated semantic errors
  still produce accepted then error. Do not rewrite tests to bless preaccept
  semantic rejection. Confirm missing/wrong-type semantic-field handling.
- `:914–923`: opening a FIFO with blocking `O_RDONLY` can hang before fstat.
  The unsafe-file fixture supplies no writer and requires bounded rejection.
- `android-toolchain-events.c:144–162`: admission excludes the emitted LF from
  frame/aggregate limits. Boundary tests count every wire byte including LF.
- `:250–252`: raw `%s` interpolation of artifact paths does not JSON-escape
  quotes, which canonical relative paths do not forbid. Use a quote-bearing
  artifact path fixture after artifact semantics are fixed.

The writer has no per-stream incremental decoder or lock/retention/effective
limit configuration. Confirm dispatch owns incremental replacement, Unicode-safe
chunking, aggregate retention and one serialized writer before process tests.
Do not pass split UTF-8 read buffers directly to its stateless replacement path.
Bound/validate the known error code before writing into the fixed frame buffer.
The source-only build review also found unused static `append_json_field` in
`events.c:131`, which conflicts with the supplied `-Wall -Wextra -Werror` flags.

The parser's aggregate decoded-string ceiling is currently 16384 bytes, shared
with envelope keys/values. This cannot admit argv payload totaling the advertised
16384-byte boundary once required envelope text is included. Keep a positive
exact-argv-limit fixture and a +1 rejection fixture; parser resource ceilings
must not silently shrink the approved effective public limit.

Missing dispatch still blocks full driver-process tests and side-effect claims.

## Approved utility-first increment

p1 approved source-only semantics: inputs are source, compile produces typed
reusable output without executing main, and run compiles then executes. No
prior-artifact input or new request/options field is advertised. Correlation
admits a closed syntactically valid envelope with valid protocol/session/closed
lease first. Missing/wrong-type action, language, paths, options, argv, timeout
or stdinPresent is then a correlated semantic error.

Add one static C utility harness that links the real request/events sources.
Its test-only modes are confined to that harness, never the shipped driver.
The first increment tests admission, parser/accessor bounds, owned-file rejection,
Unicode equivalence, event seq/final/escaping and exact serialized budgets.
It explicitly cannot prove driver fixed diagnostics, no backend side effects,
compile/run behavior, incremental capture, process cleanup or Next UID.

The coordinator's Linux job must invoke explicitly from repository root:
`python3 -I -B tool/ci/test_android_toolchain_driver.py -v`.
The module keeps native suite construction explicit so generic Python discovery
on other platforms cannot launch a native build. Direct invocation requires
GitHub Actions, Linux, RUNNER_TEMP and an available C compiler plus all source
files. Missing input/tool or compilation failure is a hard failure, not a skip.
The harness uses only hosted scratch below RUNNER_TEMP and has bounded subprocess
execution. No executable validation occurs during source authoring.
