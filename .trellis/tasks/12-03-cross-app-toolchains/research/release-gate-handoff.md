# Release-gate handoff — C++ cross-app toolchain

Status: **amendment 4 contract adopted; producer and Next gate implementation pins and hosted acceptance are pending.** This note records the C++ handoff boundary. It does not add record fields, implement a verifier, or claim a candidate, gate, promotion, or release exists.

## Normative inputs and current evidence

- Current immutable contract: `azurekiln2333/qflistudio-next` commit `bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`, with verified `design.md` blob `9ea3fe76c25afe3e007d338c06b15d4dd84892fc`. Amendment 4 adds opaque ASCII identifiers. Amendment 3 adds canonical capability bytes, queryModes, compiled-ABI equality and post-accept semantic NUL rejection. Amendment 2's private snapshot rules remain in force.
- Adopted release-record shape source: amendment 1 commit `a22773e89f6a04bfcb3006342c10da84fd1217cb`, exact files under `.trellis/tasks/12-02-cross-app-toolchains/release-gate/` (`next-gate-contract-draft.md`, `next-gate-records.schema.json`, and the provenance, gate receipt, and promotion examples). Amendments 2 through 4 leave those release-record shapes unchanged. Use amendment 1 as the shape/schema source and amendment 4 (`bd9a9e5...`) as the current `contractSha` value in producer and subsequent records.
- Amendment 1's §13.1–13.3, `implement.md` S6/A28/A33/A34/A36 and release-gate draft §§2–9 define the producer, Next gate, record and attestation requirements. No contract amendment supplies a green Core implementation, Next harness, reusable gate, or release verifier.
- Contract source provenance: release research snapshot commit `21805d9fdb77d5c4eabfe4e928a6cbb41c768399`; it is not the current contract pin. The amendment 1 release-record shapes are an adopted contract, not hosted acceptance.
- C++ task base: `c76e77028219d4eda1c757cd6d04d8b82c6047bc`. Accepted application rollout evidence (`46933817230`, attempt 1, success) and earlier rollout evidence are not toolchain candidate/gate evidence.
- Current feature branch `feat/cross-app-toolchains` has no implementation receipt or `toolchain_candidate`, `toolchain_gate`, or `toolchain_promote` workflow jobs. Its `.github/workflows/app-installers.yml` retains the existing application/native jobs. This is source inspection only; no workflow was run.
- The current task `design.md` §“Producer and gate” requires the producer to leave Next UID assertions to Next. Its §“The implementation may add…” prohibits fabricated pins, a successful placeholder gate, and availability claims before acceptance.

All identifiers, job results, hashes, sizes, versions, certificate fingerprints and source pins in the amendment 1 JSON examples are synthetic. Do not copy them into a producer, receipt, report, or release record as evidence.

## Frozen C++ producer selector

At the producer source SHA, `.github/release-artifacts.json` keeps the existing entries and adds `androidToolchain` with exactly these four keys:

```json
{
  "workflow": "app-installers.yml",
  "artifact": "qfli-toolchain-cpp-android",
  "files": ["packages/qfli-toolchain-cpp-*-android-arm64-x64.apk"],
  "applicationId": "com.azurekiln.qfli.cpp.toolchain"
}
```

The selector names the **promoted final artifact**, not the candidate, gate evidence, or promotion evidence artifact. It selects exactly one universal APK for both `arm64-v8a` and `x86_64`; zero or multiple matching APKs fail. Preserve the frozen APK name `packages/qfli-toolchain-cpp-<version>-android-arm64-x64.apk`. The producer's app workflow, not the native-only workflow, owns the candidate/gate/promotion graph.

## Acyclic records and artifact transitions

All producer jobs operate in one GitHub Actions run **and attempt**. The required graph is:

```text
toolchain_candidate -> toolchain_gate -> toolchain_promote
```

`toolchain_gate` is a job-level reusable workflow call to `azurekiln2333/qflistudio-next/.github/workflows/android-toolchain-gate.yml@<full40>`. The full reference must equal the reviewed `next_sha`; Next checks out that exact source and the approved Core `core_sha`. No branch, tag, short SHA, arbitrary dispatch pin, fallback, latest-artifact search, or cross-run receipt reuse is acceptable.

| Stage | Artifact identity and contents | Record boundary |
|---|---|---|
| Candidate | `qfli-toolchain-cpp-android-candidate-<runId>-<runAttempt>`; exactly the APK, `toolchain-provenance.json`, and `SHA256SUMS` | Provenance binds producer repository/workflow/source/run/attempt, APK identity/ABI/hash, manifest/capabilities/payload hashes, runtime source/build inputs/outputs, signing state, and contract/Core/Next pins. It is written before candidate upload. It has **no candidate or final artifact ID, gate result, gate receipt, or future final digest**. |
| Next gate | `qfli-toolchain-cpp-android-gate-<runId>-<runAttempt>`; canonical `next-gate-receipt.json`, inventoried evidence, detached signature bundle, and `SHA256SUMS` | Receipt binds the uploaded candidate API ID/archive digest and APK/member hashes, direct candidate output/job/attempt mapping, pinned source checkouts, generated per-candidate plan, package report, both probe reports, and authenticated Next reusable-workflow writer. The receipt does **not** contain its own future gate-evidence artifact ID/digest. The reusable workflow returns actual upload outputs only after the evidence upload. |
| Promotion | Final `qfli-toolchain-cpp-android`, plus separate `qfli-toolchain-cpp-android-promotion-<runId>-<runAttempt>` | Only after the exact-attempt gate and evidence pass, promotion uploads the original three candidate members byte-for-byte under the frozen final name. It then writes/signs a separate promotion record binding the candidate, gate evidence and final upload outputs. That record does **not** contain its own containing promotion-artifact ID/digest. Its final artifact ID/digest must come from its own `upload_final` step, after upload. |

Candidate and final archive digests may differ because Actions creates distinct ZIP archives. The APK, provenance and checksum **member bytes** must match exactly. Promotion is pre-central-signing. It is not official-signing evidence. If final upload occurs but its promotion receipt/signature fails, the final artifact remains ineligible. An existing frozen final name on a rerun blocks that attempt; start a new workflow run rather than overwrite/delete or reuse artifacts.

The `SHA256SUMS` file is lowercase SHA-256, two spaces, canonical relative path, LF, sorted, one line per other regular member and never hashes itself. Reject extra/missing/duplicate members, unsafe paths, links, or checksum mismatch. Any illustrative size in the examples is not a value to copy.

## Direct upload-output and exact-attempt requirements

The producer's reviewed `upload_candidate` wrapper freezes read-only staging, hashes the exact APK, calls a pinned artifact uploader and emits actual uploader artifact ID/digest, APK subject hash, API job ID, and attempt. The job outputs map directly to the corresponding wrapper outputs (`artifact-id`, `artifact-digest`, `subject-sha256`, `job-id`, `run-attempt`). Every gate input maps directly from `needs.toolchain_candidate.outputs.*`; no fallback or caller-selected expected identity is allowed.

Within the Next workflow, package and probe report job outputs must map directly to their upload-step outputs. Both probes directly need `package_checks`; `receipt.needs` includes package checks and both probes. Gate receipt outputs map through the receipt job/workflow to `upload_gate_evidence`. Promotion directly needs both candidate and gate. The five gate-receipt output bindings reach promotion from those reusable workflow outputs. The final ID/digest comes exclusively from `upload_final`.

The writer and release verifier inspect the exact immutable caller/reusable YAML output and `needs` graph, conditions, permissions and step identities, then compare received outputs with attempt-scoped Jobs API records and downloaded archive/member bytes. GitHub artifact metadata does not authenticate uploader job or run attempt; Jobs API does not expose YAML job keys or `needs` outputs. Do not claim either API proves those mappings alone, or infer an uploader/attempt from a name or timestamp. Partial reruns with inherited outputs must fail current-attempt equality.

Before eligibility, independently check repository numeric identity, workflow identity/path, source SHA/branch/event, run and exact attempt, job IDs/conclusions, candidate artifact ID/name/API digest/expiry and downloaded archive/member hashes. The gate runs while its caller run is active and must not claim whole-run success. Release checks the completed successful exact attempt later.

## Next-owned runtime proof; no CPP-side UID claim

Only the Next-owned gate can produce the required two-APK execution evidence. It tests the actual candidate payload (never a rebuilt substitute) from the Next application process on:

1. x86_64 API 29 with observed 4096-byte pages.
2. x86_64 API 35 or later with observed 16384-byte pages.

Next must launch the extension driver from the extension's installed `nativeLibraryDir`. Evidence observes the driver UID equal to Next UID and different from the extension UID, the real driver path, actual executed advertised actions/commands, and page size from that app/child process. An emulator property, host test, package inspection, shell/`run-as` launch, or ELF alignment alone is not this proof. Test-signed copies use a temporary common debug key only; verify their payload inventory equals the original candidate. Promotion retains the original APK and signing state, never the test-signed copy.

Independent review of the proposed boundary found **no claim that C++ CI fabricates or proves Next UID**: this task's design expressly forbids a CPP-side Next UID assertion, while the frozen contract assigns that observation to the Next probes. It also found **no claim that the candidate is the final artifact**: the frozen exact final selector is uploaded only by promotion after the gate, and a final artifact without successful promotion evidence is ineligible. Current C++ workflow source has not yet implemented those jobs, so these are contract requirements, not achieved results.

## Required immutable pins and hosted implementation receipts

| Pin or identity | Required source and acceptance rule |
|---|---|
| `contractSha` | Exactly `bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`, the current amendment 4 contract commit. The adopted release-record shapes remain sourced from amendment 1 `a22773e89f6a04bfcb3006342c10da84fd1217cb`; do not use that predecessor as the current contract SHA. |
| Release-record shapes/schema | Amendment 1 commit `a22773e89f6a04bfcb3006342c10da84fd1217cb` exact release-gate files. Amendments 2 through 4 leave the shapes unchanged; no schema or record fields are inferred from their parser, snapshot or capability clarifications. |
| `coreSha` | Reviewed full SHA of the merged green Core codec/catalog/shared receiver implementation. The C++ task receipt says this handoff was not delivered; no value may be invented. |
| `nextSha` | Reviewed full SHA of the accepted Next reusable gate/harness implementation. It must be the exact reusable workflow reference and Next checkout revision. The amendment SHA is not automatically this implementation pin. |
| Producer `sourceSha` | Actual immutable active workflow SHA. Gate requires it to equal the producer run head SHA and reviewed caller workflow source. |
| Producer/reusable workflow graph | Exact workflow paths and workflow IDs/source revisions, with direct output bindings, permissions, and step IDs reviewed at those immutable commits. |
| Artifact upload implementation | Exact pinned artifact uploader action and reviewed `upload_candidate`, `upload_package_checks`, `upload_probe_report`, `upload_gate_evidence`, `upload_final` wrapper/source. Record the real action revision, wrapper source digest and hosted evidence. No action pin or uploader output may be fabricated. |
| OIDC/Sigstore attestation | `github-oidc-sigstore-v1`, issuer `https://token.actions.githubusercontent.com`; detached signature over canonical receipt-file bytes. Gate signer is the exact Next reusable workflow; promotion signer is the reviewed producer promotion job. Keep raw bearer tokens and private credentials out of artifacts/logs. |
| Attestation verifier/trust root | Exact pinned official verifier, version/action or binary digest, trust-root policy and hosted verification profile. Cryptographically verify the same certificate result's subject, caller workflow/source, signer workflow/full digest, GitHub-hosted runner, and exact producer run **and attempt** invocation. Predicate JSON or caller-filled identity is not authentication. |
| Next generated plan and test closure | Actual generator and catalog paths/raw blob hashes at `nextSha`, with every transitive case/fixture source pinned. The generated candidate-specific canonical execution plan has its own digest; it is not the generator/catalog source digest. Receipt writer and release verifier independently regenerate and compare it. |
| Emulator inputs | Exact API 29 and API 35+ system-image package, revision and archive SHA-256, plus exact Next/instrumentation/core build inputs and hosted job IDs/results. Observe the required page sizes and runtime identities in the probe. |
| Runtime inputs | For every packaged toolchain runtime, pin source archive/revision and hash, build-input repository/full source SHA/path/size/hash, and both final post-strip ABI output path/size/hash values. If a separate producer supplies a runtime, also pin its exact producer run/attempt, artifact ID/archive/member hashes, successful jobs, reviewed upload graph and authenticated runtime-build receipt. Never select a latest runtime artifact. |
| Hosted validation | Exact producer SHA, run ID/attempt, workflow and job conclusions, artifact IDs/API digests, canonical record subject hashes, test-plan hash, package/probe reports and detached-verification result. Record signing limitation separately; producer/test signatures are not central-release signatures. |

Before eligibility, hosted validation must cover closed schema plus semantic/canonicalization rules; direct-output/source-substitution and cross-attempt negatives; API/artifact/member truth; signer/caller/run-attempt identity including rerun negatives; generated plan and transitive test-source closure; candidate/test payload equality; actual API29 and 16 KiB Next-UID probes; failed/skipped/missing cases; and promotion original-member equality. If the pinned verifier cannot expose authenticated required claims, fail closed and resolve that verifier-profile blocker; do not downgrade to predicate-only or self-reported checks.

## Historical amendment 2 boundary review

I read amendment 1's immutable record/graph, probe, attestation and promotion requirements alongside the amendment 2 exact design diff (commit `9e74ae678acf87573700161c38bc83e4aa09334f`, blob `e791debc8f9518009ba3b412461cce8ca1244cae`) and the C++ task boundary/current workflow. Amendment 2 clarifies request parsing and Next-owned project snapshot leases and leaves the adopted release-record shapes unchanged. The boundary assigns Next UID proof to the Next-owned API29/16 KiB gate and requires actual post-upload IDs in later receipts. Current C++ workflow contains no candidate/gate/promotion jobs, so this confirms no current p9 implementation or hosted acceptance. It does not establish that a CI run has passed.

## Limits of this handoff

This is a source-backed contract handoff only. No schema parser, test, build, install, emulator, analysis, dependency operation, or artifact download was run. No release-gate action/verifier pin, Core green SHA, Next harness green SHA, receipt, Next UID observation, candidate artifact, final artifact, or hosted gate conclusion is asserted here. Coordinator owns pin adoption, workflow implementation/review, Git operations, hosted CI and release eligibility.
