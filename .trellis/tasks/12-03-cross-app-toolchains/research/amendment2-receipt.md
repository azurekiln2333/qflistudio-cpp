# Android parser and snapshot amendment receipt

The coordinator read exact Next Git objects on December 3, 2026:

- Commit: `9e74ae678acf87573700161c38bc83e4aa09334f`.
- Design blob: `e791debc8f9518009ba3b412461cce8ca1244cae`.
- Files: `.trellis/tasks/12-02-cross-app-toolchains/design.md`, `implement.md`
  and `research/amendment2-review-receipt.md`.
- Diff base: amendment 1 `a22773e89f6a04bfcb3006342c10da84fd1217cb`.

The source read confirmed these replacement rules:

1. Lease `longVersionCode` remains a string. Accept canonical positive decimal
   integers from 1 through 9223372036854775807. Reject zero, leading zeros,
   signs, whitespace, fractional/exponent forms and overflow before correlation.
2. Parse JSON syntax independently from capability canonicalization. Retain
   valid fractional/exponent tokens without coercion. Integer-only semantic
   fields reject them after `accepted`, using correlated `bad_request`.
   Invalid JSON/Unicode, duplicate decoded keys, unknown top-level or lease
   keys, and invalid correlation fields still reject before acceptance.
3. Missing or wrong-type semantic fields are correlated errors after the
   protocol, session, structural envelope and closed lease establish trust.
   Action-specific option errors are semantic errors.
4. Entry paths are at most 240 UTF-8 bytes. Reject absolute/drive paths,
   colon, backslash, controls through U+001F, U+007F, empty/dot/dotdot segments
   and links. Support search-only ancestor traversal; final file checks remain.
5. Next owns a complete private snapshot of unsaved project inputs and local
   dependencies: at most 32 MiB, 4096 regular files, 64 components and 240 UTF-8
   bytes per relative path. SDK/assets are separately inventoried. Keep the
   snapshot until actual process and stream cleanup; do not claim same-UID
   hostile-code isolation. OHOS transfer limits are unchanged.

p2 owns request/event/driver changes. p3 owns hosted utility/process fixtures.
p6 reviews the corrected boundary. p9 owns explicit hosted Linux invocation
and package source gates. These owners received the immutable revision through
Herdr. New snapshot keys or a second CPP snapshot manager are not introduced.

The user also approved initial `inputs: ["source"]` while prior-artifact input
mapping remains unresolved. Compile produces a reusable artifact without
execution; source run compiles then executes. Android output uses existing
`native-shared-object` type/runMode with the selected ABI. No new wire key is
introduced. The contract owner explicitly accepted initial single-entry
compile/run: `entry` is the sole translation unit, with snapshot-relative
headers. Options are absent or an empty object; reject nonempty/unknown CPP
options with correlated `bad_request`. Program `argv` never carries a source
list, and no environment source-list channel is introduced. Multi-translation-
unit and prior-artifact dispatch wait for a reviewed shared interface and are
not part of the initial advertised action boundary.

The implementation target for run stdin is the existing
`request-preferred-project-input-file-fallback` policy: true forwards exact
request bytes, including empty input; false requires an empty request pipe,
then uses bounded snapshot `input.txt` or EOF. Compile uses `none`. These are
implementation decisions to verify on hosted runners, not current capability
availability claims.

Amendment 1's OHOS, capability, runtime and release-record rules remain in
force. ELF link-time stubs, preserved-binary acquisition, signature-member
classification and green Core/Next implementation pins remain separate owner
handoffs. No contract SHA is a runtime, device or release acceptance receipt.
