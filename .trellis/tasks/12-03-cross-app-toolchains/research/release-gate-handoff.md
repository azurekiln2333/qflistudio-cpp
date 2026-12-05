# Release-gate handoff — C++ cross-app toolchain

Status: **amendment 6 is current; amendment 1 release-record shapes are unchanged. Uploader, attestation-verifier and Next-UID gate implementation handoffs remain UNDELIVERED.** The accepted classifier and public source transport are separate, limited handoffs. This note records the C++ boundary. It does not add record fields, implement a verifier, or claim a candidate, gate, promotion, or release exists.

## Normative inputs and current evidence

- Current immutable contract: `azurekiln2333/qflistudio-next` commit `b3c53351fd01cc3dd6996aa910e9bbbaa302098d` (amendment 6). Exact authority blobs are `design.md` `8d87159148ffc43ff8a2d9e93023e868bcd394f1`, `implement.md` `88575bbfaa3d04c2020fc71dec1141a6c0ca446d`, and `research/amendment6-review-receipt.md` `eb6dbb709275c87c5fcb6392c9c5f7c52b7e25aa`, under `.trellis/tasks/12-02-cross-app-toolchains/`. A6 adds a JSON-owned product-routing exception; CPP behavior and acceptance cases are unchanged. See `research/amendment6-receipt.md` for the CPP disposition.
- Amendment 5 defines decoded request and echoed lease `packageName`: complete fullmatch `[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+`, 3..223 decoded UTF-8 bytes. Decode JSON escapes first and preserve exact case and identity. Syntax admission, Next catalog/installed-identity checks, accepted-lease correlation and later action semantics remain separate. Its A46 vectors are requirements, not executed acceptance. The separate 200-character release `testApk.applicationId` limit is unchanged.
- Amendment 4 (`bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`) is amendment 5's predecessor, not the current authority. Its opaque ASCII identifier rule remains in force. Amendment 3's canonical capability bytes, queryModes, compiled-ABI equality and post-accept semantic NUL rejection, and amendment 2's private snapshot rules remain in force.
- Adopted release-record shape source: amendment 1 commit `a22773e89f6a04bfcb3006342c10da84fd1217cb`, exact files under `.trellis/tasks/12-02-cross-app-toolchains/release-gate/` (`next-gate-contract-draft.md`, `next-gate-records.schema.json`, and the provenance, gate receipt, and promotion examples). Amendments 2 through 6 leave those release-record shapes unchanged. Use amendment 1 as the shape/schema source and amendment 6 (`b3c53351fd01cc3dd6996aa910e9bbbaa302098d`) as the current `contractSha` in producer and subsequent records.
- Current design §13.1–13.3, `implement.md` S6/A28/A33/A34/A36 and the unchanged amendment 1 release-gate draft §§2–9 define the producer, Next gate, record and attestation requirements. No contract amendment supplies a green Core implementation, Next harness, reusable gate, or release verifier.
- Contract source provenance: release research snapshot commit `21805d9fdb77d5c4eabfe4e928a6cbb41c768399`; it is not the current contract pin. The amendment 1 release-record shapes are an adopted contract, not hosted acceptance.
- C++ task base: `c76e77028219d4eda1c757cd6d04d8b82c6047bc`. Accepted application rollout evidence (`46933817230`, attempt 1, success) and earlier rollout evidence are not toolchain candidate/gate evidence.
- Directly reviewed C++ source: `b04d963861be32c7b8a1f348823f64666e889074`, branch `feat/cross-app-toolchains`, open PR 4. At that SHA, `.github/workflows/app-installers.yml` has source, link-evidence and extension-smoke jobs but no `toolchain_candidate`, `toolchain_gate`, or `toolchain_promote` jobs. `.github/release-artifacts.json` retains the Android/OHOS application entries and has no `androidToolchain` entry. These are immutable source observations, not hosted gate results.
- The current task `design.md` §“Producer and gate” requires the producer to leave Next UID assertions to Next. Its §“The implementation may add…” prohibits fabricated pins, a successful placeholder gate, and availability claims before acceptance.

All identifiers, job results, hashes, sizes, versions, certificate fingerprints and source pins in the amendment 1 JSON examples are synthetic. Do not copy them into a producer, receipt, report, or release record as evidence.

## Direct authority read receipt

The requested Next contract worktree `E:/MyNewProjects/Temp/qflistudio-next-toolchain-contract-20261202` has moved to `E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-next-toolchain-contract-20261202`. Direct Git worktree metadata identifies that registered detached worktree. Its current HEAD is not used as the contract pin. The earlier A5 update read the exact amendment-5 objects with bounded Git source reads, including design §6.3 and §13, implementation S6/A46/§10, and the complete amendment-5 review receipt.

Direct `git ls-tree -r -l` reads at amendment 1 and amendment 5 return the same five release-gate blobs:

| Release-gate file | Unchanged Git blob at both commits |
|---|---|
| `next-gate-contract-draft.md` | `63d5e5dc721ffe712c5d24d4488fe153bf89f51d` |
| `next-gate-records.schema.json` | `6a26e4ee516724c7555665e7a5e58bef126e1a20` |
| `next-gate-provenance.example.json` | `38853ba6c27db992716cf1c4040194a2939eb5c3` |
| `next-gate-receipt.example.json` | `b35fe86bcd6bbf0d86cee5231001386796fe5022` |
| `next-gate-promotion.example.json` | `4e4a1aed7c89ba4e292a6b443bfce19bac63b79d` |

This establishes unchanged filed source bytes, not schema-parser or runtime acceptance. No schema, record field or hash domain is changed by this handoff.

## Accepted classifier source and public transport

Central's accepted private signature-member classifier source is `azurekiln2333/qflistudio-release@3ae0f5b7648df0f3585cbdbb6fb2243b135383d2`. Its unchanged two-file public distribution is `azurekiln2333/qflistudio-signing-tools@a41ff44c81426da2fd8f0ace5d152984e6bbad8c`, repository ID `1482418527`, owner ID `43383580`. Direct bounded GitHub metadata confirms that public repository identity and both script tree entries. Direct local Git trees at the accepted private source, the public commit and the ignored-pair mutation source below show the same two blob IDs and byte sizes.

The directly read central transport receipt is `azurekiln2333/qflistudio-release@e0c0a6df8ae179d497943aab9cf7881677101232`, path `.trellis/tasks/12-02-toolchain-signing/research/public-classifier-transport-receipt.md`, blob `5626e8ea883d83751b6d6d7ad2935fdeae66bfe7`. Its acceptance covers public source transport only. Its amendment-4 footer is historical; the exact Next amendment-5 authority above governs this handoff.

| Required public source path | Raw bytes | Git blob | Owner-published raw SHA-256 |
|---|---:|---|---|
| `scripts/android_signing.py` | 32241 | `e67af3ffe94ace80e3a53cfe587f4355929f9ec0` | `0676d17520a6b9bb292baaf865cc42d60fea7dacdf5f37dd46ff6903d88de595` |
| `scripts/VerifiedJarMetadata.java` | 7273 | `9303eae8579e2c4beab91a93c64c49a9612d5e15` | `dfcac1891adde25a6fadcbe26e27863fa3f9429cba325132d7aaf790336ec037` |

The raw SHA-256 values are pins published in the immutable central receipt and public README, not hashes recomputed in this update. Before **either** script is used, a GitHub-hosted runner must acquire **both** from that full public commit and independently verify both raw byte sizes and SHA-256 values, repository/owner identity and blob pins. A missing or mismatching member fails closed. Keep the pair together in the same directory. Do not substitute a branch, latest revision, local copy or one-file-only fetch. This credential-free public route supersedes private cross-repository transport; it does not require a private central checkout or a cross-repository secret.

Use JDK **17** and Android build-tools **35.0.0** on that hosted runner. Put the trusted JDK `bin` and matching build-tools executables on `PATH`. Set `ANDROID_SDK_ROOT` or `ANDROID_HOME`; if both are set, their resolved roots must be equal. The Java helper uses only `build-tools/35.0.0/lib/apksigner.jar` under that trusted root, and remains beside the Python script.

The supported producer interface is only:

```text
python3 scripts/android_signing.py inventory --apk APK --output INVENTORY.json
python3 scripts/android_signing.py compare-inventory --before INVENTORY.json --after FINAL.apk --output FINAL-INVENTORY.json
```

`inventory` does not sign or modify the APK. `compare-inventory` inventories the APK supplied to `--after`, not another JSON file, and requires exact ordered equality against the trusted `--before` inventory. Bind that baseline to the intended input APK bytes and keep those bytes stable during inspection. Python imports, other subcommands, the Java helper's internal output and `--aligned-intermediate` are not supported producer interfaces.

The accepted raw output is an array of `{name,size,sha256}` records. `name` preserves the exact ZIP member name, including explicit directory entries; sizes and hashes describe uncompressed contents. Only authenticated verifier-used JAR signature members may be excluded; ignored or unproved signature-looking members remain substantive. This is **not** the canonical `apk-entry-inventory/1` `{path,size,sha256}` domain. The canonical adapter remains **UNADOPTED**. Do not rename `name` to `path`, strip directory entries, filter members or populate canonical payload-hash fields through an unreviewed conversion. Classifier/transport acceptance changes no release-record schema and supplies no accepted canonical adapter.

A successful raw comparison alone does not establish an expected signer, authenticate the baseline, prove whole-APK byte equality, ZIP path safety, runtime compatibility, Next UID, or release eligibility. All package, signer, attestation and runtime gates remain separate.

## Central hosted evidence: owner report versus direct reads

The central owner supplied the following handoff. Direct evidence in this update is limited to immutable text/tree reads and bounded GitHub run/job metadata; no test log, artifact archive, signature bundle or runtime probe was read or executed.

| Scope | Central-owner report | Direct reads in this update |
|---|---|---|
| Central PR #5 | Head `9aa4bf5755a84293d8cc6d6923b6404bf226f0ea`, run `47188227945`, success | Run API: exact head SHA, `pull_request`, attempt 1, completed/success. Jobs API: `acquisition-smoke`, `sdk-tools` and `lint-and-tests` all success. |
| Central merged main | `0e3caf71d405f6358531eca8137688bc7a8d1131`, run `47189070271`, success; 186 tests plus real smoke; public pair verified before use | Run API: exact head SHA, `push`, attempt 1, completed/success. Jobs API: all three named jobs success. The 186-test count, real-smoke execution details and pre-use raw-hash verification remain owner-reported, not independently log-verified here. |
| Owner-reported later ignored-pair mutation | `419a17baf20c7d7b7da6c369b5d41fabb2620b94`, run `47128772235`; source pair unchanged | Run API: exact head SHA, `push`, attempt 1, completed/success. Jobs API: all three named jobs success. Direct private Git tree: both accepted script blobs and byte sizes above are unchanged. No publication chronology is inferred from run IDs. |

These central classifier/transport results are not C++ candidate/gate/promotion evidence. An `acquisition-smoke` job name or successful run metadata does not establish a Next-UID probe, an authenticated attestation-verifier profile, or any toolchain's release eligibility.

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
| `contractSha` | Exactly `b3c53351fd01cc3dd6996aa910e9bbbaa302098d`, the current amendment 6 contract commit. The adopted release-record shapes remain sourced from amendment 1 `a22773e89f6a04bfcb3006342c10da84fd1217cb`; earlier amendment commits are not the current contract SHA. |
| Release-record shapes/schema | Amendment 1 commit `a22773e89f6a04bfcb3006342c10da84fd1217cb` exact release-gate files, with the unchanged blobs recorded above. Amendments 2 through 6 leave the shapes unchanged; infer no new field or schema from parser, snapshot, capability or package-name clarifications. |
| `coreSha` | Core source acceptance is delivered for `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`. The later explicit owner decision authorizes CPP-only pin advancement and hosted sync/canonicalizer at this SHA. CPP implementation/hosted acceptance and other repositories' dependency decisions remain separate. |
| `nextSha` | **UNDELIVERED:** reviewed full SHA and hosted receipt of the accepted Next reusable gate/harness, including actual Next-UID probes. It must be the exact reusable workflow reference and Next checkout revision. Neither amendment 6 nor the accepted classifier/publication SHA is this implementation pin. |
| Producer `sourceSha` | Actual immutable active workflow SHA. Gate requires it to equal the producer run head SHA and reviewed caller workflow source. |
| Producer/reusable workflow graph | Exact workflow paths and workflow IDs/source revisions, with direct output bindings, permissions, and step IDs reviewed at those immutable commits. |
| Artifact upload implementation | **UNDELIVERED:** exact pinned artifact uploader action and reviewed `upload_candidate`, `upload_package_checks`, `upload_probe_report`, `upload_gate_evidence`, `upload_final` wrapper/source with hosted evidence. Record the real action revision and wrapper source digest. The public classifier is not an uploader handoff; fabricate no action pin or output. |
| OIDC/Sigstore attestation | `github-oidc-sigstore-v1`, issuer `https://token.actions.githubusercontent.com`; detached signature over canonical receipt-file bytes. Gate signer is the exact Next reusable workflow; promotion signer is the reviewed producer promotion job. Keep raw bearer tokens and private credentials out of artifacts/logs. |
| Attestation verifier/trust root | **UNDELIVERED:** exact pinned official verifier, version/action or binary digest, trust-root policy and hosted verification profile. Cryptographically verify the same certificate result's subject, caller workflow/source, signer workflow/full digest, GitHub-hosted runner, and exact producer run **and attempt** invocation. Predicate JSON or caller-filled identity is not authentication. The APK signature-member classifier is not this verifier. |
| Next generated plan and test closure | Actual generator and catalog paths/raw blob hashes at `nextSha`, with every transitive case/fixture source pinned. The generated candidate-specific canonical execution plan has its own digest; it is not the generator/catalog source digest. Receipt writer and release verifier independently regenerate and compare it. |
| Emulator inputs | Exact API 29 and API 35+ system-image package, revision and archive SHA-256, plus exact Next/instrumentation/core build inputs and hosted job IDs/results. Observe the required page sizes and runtime identities in the probe. |
| Runtime inputs | For every packaged toolchain runtime, pin source archive/revision and hash, build-input repository/full source SHA/path/size/hash, and both final post-strip ABI output path/size/hash values. If a separate producer supplies a runtime, also pin its exact producer run/attempt, artifact ID/archive/member hashes, successful jobs, reviewed upload graph and authenticated runtime-build receipt. Never select a latest runtime artifact. |
| Hosted validation | Exact producer SHA, run ID/attempt, workflow and job conclusions, artifact IDs/API digests, canonical record subject hashes, test-plan hash, package/probe reports and detached-verification result. Record signing limitation separately; producer/test signatures are not central-release signatures. |

Before eligibility, hosted validation must cover closed schema plus semantic/canonicalization rules; direct-output/source-substitution and cross-attempt negatives; API/artifact/member truth; signer/caller/run-attempt identity including rerun negatives; generated plan and transitive test-source closure; candidate/test payload equality; actual API29 and 16 KiB Next-UID probes; failed/skipped/missing cases; and promotion original-member equality. If the pinned verifier cannot expose authenticated required claims, fail closed and resolve that verifier-profile blocker; do not downgrade to predicate-only or self-reported checks.

## Open eligibility blockers and owners

- **Uploader / attestation-verifier / Next UID: UNDELIVERED.** Next and release owners must supply exact implementation pins and hosted receipts. Classifier/transport acceptance supplies none of those proofs.
- **Core source accepted; CPP adoption authorized, validation pending.** The exact owner receipt below closes source acceptance. Later CPP-only authorization permits the pin/sync/canonicalizer update; device/runtime acceptance and sibling pin waves are separate.
- **Canonical inventory adapter: UNADOPTED.** Next/release owners must resolve that separate proposal before treating the accepted raw classifier array as the canonical payload-hash domain. Preserve the amendment 1 schema.
- **ELF data correction pending; no exception.** On December 4, the Next owner explicitly retained extracted-ELF rejection and assigned the CPP producer either a corrected no-ELF data ZIP or an explicit separately reviewed dependency-model amendment. Historical ZIPs remain ineligible. See `elf-data-decision.md` for the representation gaps; no gate is relaxed.

## December 4 Core source acceptance and Next gate delta

The CPP coordinator directly read the immutable Core owner receipt at
`0fff0893c8faee2d2a6f72d5c703d5d9acdbe74a`, path
`.trellis/tasks/12-03-cross-app-toolchains/research/accepted-merge-receipt.md`,
blob `2adbaa469ba2178c3a903ff133572d4a7ddf1ad5`. It accepts source merge
`97cad7ed134f6f9f3f1dae00a1a4a51586b4a524` from PR 5 head
`552f57d416fb63e03f598b2da5f467275d46752f`. The receipt reports all nine jobs
successful in Core run `47254204593` attempt 1 and both consumer jobs
successful in run `47254204633` attempt 1. Central separately records this
bounded acceptance at `849fae887fca746059b0b2d0cc55ca0e38bd5e7d`,
`validation.md` blob `3b79b05575dfa763b5274dbaf234c0bc188e44e7`.

The coordinator also directly read generator blob
`a9f3e0142a5f57e4af02c98962518e3eb7b9d5dd` at the accepted Core merge:

```text
dart run tool/interop/canonicalize_capabilities.dart --input INPUT --output OUTPUT --digest-output DIGEST [--check]
```

Canonical UTF-8 and the 64-byte lowercase ASCII digest have no terminal LF.
The CLI requires a GitHub-hosted Actions runner. Exports are
`package:qfli_studio_core/interop/interop_toolchain.dart` and OHOS
`interop/ohos/receiver/v1/index.ets`, including
`createInteropReceiverHost(ports: ReceiverPorts)`. The source receipt does not
prove OS identity injection, URI grants, runtime stop, preview lifetime,
device execution, signing or promotion. Integration/API coordination remains
with Core; no CPP dependency or workflow pin is changed here.

The Next owner's final audit at main
`5fd42d5127c22d735603470436127cfd6da31e37` reports no accepted Next-UID harness,
reusable gate, generator/catalog, uploader wrapper, attestation/verifier/trust
root, `android-toolchain-gate.yml`, `toolchain/gate` or `androidTest` tree.
No API 29 or observed real-16-KiB two-APK app-origin runtime receipt exists.
Reported native `47240291406`/`144729823795`, host
`47240291476`/`144739542657`, and installer
`47240291459`/`144750666677` results remain static/packaging evidence only.

## Subsequent owner receipts, December 4

The final Core receipt is archived at docs commit
`d45a0415cc66f6a1a6b455c81235efbbeb464103`,
`.trellis/tasks/archive/2026-12/12-03-cross-app-toolchains/research/accepted-merge-receipt.md`,
blob `5da314cd7c215c78ec9eb5e05e557833b28ea54f`. The owner reports final Core
`47303390808` and consumer `47303390832` successful. The implementation pin
remains `97cad7ed`; documentation CI does not replace its immutable receipt.

Release's corrected G5 review is `a195f295078423bb15cba2bf63e0b12ad0534da4`,
`.trellis/tasks/12-02-toolchain-signing/research/g5-link-input-release-impact-review.md`,
blob `6900192cfac786ba46d3ffdb255081c24ade7af7`. It supersedes wording at
`ff0e269f85909d9083272aa74faf99403b6335bf`. Owner-reported Check `47320733892`
attempt 1 passed all three jobs. This is research, with no A5/schema/Stage C
amendment or implementation adoption.

- A separately source-built runtime remains eligible for its existing A5
  provenance branch when all signed source/job/authentication/final-output
  bindings are present. CRT objects and stubs are not thereby runtime outputs.
- Acquisition-only provenance depends on actual inputs; CPP's classification
  is not presumed. `manifestSha256` hashes exact APK
  `assets/qfli-toolchain/manifest.json` bytes, not a Git manifest.
- Existing `nativeFiles` bounds are 1..4096 files and 1..2147483648 bytes per
  file. The proposed 64 KiB link-validator read is distinct from the unchanged
  1 MiB classifier iteration. Logical linker-visible charging does not replace
  physical native/asset/storage accounting.

## Historical amendment 2 source review

I read amendment 1's immutable record/graph, probe, attestation and promotion requirements alongside the amendment 2 exact design diff (commit `9e74ae678acf87573700161c38bc83e4aa09334f`, blob `e791debc8f9518009ba3b412461cce8ca1244cae`) and the C++ task boundary/current workflow. Amendment 2 clarifies request parsing and Next-owned project snapshot leases and leaves the adopted release-record shapes unchanged. The boundary assigns Next UID proof to the Next-owned API29/16 KiB gate and requires actual post-upload IDs in later receipts. Current C++ workflow contains no candidate/gate/promotion jobs, so this confirms no current p9 implementation or hosted acceptance. It does not establish that a CI run has passed.

## Limits of this handoff

This is a source-backed contract and classifier-transport handoff only. This update edits only `.trellis/tasks/12-03-cross-app-toolchains/research/release-gate-handoff.md`; it changes no product source, workflow, schema or dependency pin and leaves other agents' changes untouched. No local script, parser, hash computation, check, test, lint, build, install, emulator, analysis, dependency operation, artifact download or Git mutation was run. Direct immutable-source and run/job metadata observations are separated above from central-owner reports.

No uploader/verifier adoption, Core dependency-pin authorization, green Next harness pin, authenticated toolchain candidate/gate/promotion receipt, Next UID observation, eligible final artifact, release conclusion or signing authorization is established here. The central classifier/transport evidence does not close those gates or the ELF exception. Coordinator owns Git publication, remaining pin receipts, workflow implementation/review, hosted validation and release eligibility.
