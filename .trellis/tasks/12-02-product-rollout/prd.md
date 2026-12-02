# C++ product rollout

Approved by the user on 2026-12-02. This task implements sections 1, 2 and the
remaining section 5 corrections from the workspace plan at
`qflistudio-next/.trellis/tasks/12-02-product-rollout/prd.md`.
The user reconfirmed local task creation during the resumed session.

## Requirements

1. Append the exact Chinese collaboration block from workspace PRD 1.1 to
   `AGENTS.md`, followed by its exact section 5.6 README bullet.
2. Publish the researched Trellis 0.6.17 `.agents` and `.codex` adapters and
   generation hash catalog. Add narrow ignore exceptions for the generated
   Codex root configuration and hook registration. Preserve ignored `.pi`
   integration inventory and the user's untracked `icon/` sources.
3. Replace the compiler detection duration estimate with its current state.
   Preserve cancellation uncertainty and technical facts. Replace approved OHOS
   launcher/module/package placeholder descriptions in existing catalogs.
4. Keep the tracked OHOS `app.signingConfigs` empty and remove product signer
   references. Preserve all other SDK/runtime fields and `com.azurekiln.qfli.cpp`.
   Existing hosted `--no-codesign` HAP and `assembleApp` commands remain.
5. Publish `.github/release-artifacts.json`, schema 1 and branch `main`.
   Android selects `app-android-*` and
   `qfli-forge-android-*-test-signed.apk`, with applicationId
   `com.azurekiln.qfli.forge`. OHOS selects `app-ohos-arm64-unsigned`, with
   bundleName `com.azurekiln.qfli.cpp` and exact unsigned HAP/APP basenames.
   Document the private central signing handoff in `docs/development.md`.
6. Retain the completed three user READMEs. Change only the English component
   license note to the approved single sentence.
7. Expand Project records push and PR filters only for `.agents/**`, `.codex/**`,
   `.trellis/.template-hashes.json`, `.github/release-artifacts.json`, and
   `.gitignore` because this task changes it. Add the release manifest path to
   both Application installers event filters. Leave Native artifacts unchanged.
8. Add hosted checks for the published adapters' Python/JSON/TOML syntax and
   hook references, declared 0.6.17 provenance, release manifest contract and
   committed unsigned profile. The catalog includes unused adapters: do not
   require every catalog path to exist or blanket hash equality for overrides.
   Preserve required AGENTS wording, with a documented narrow lint allowance.

## Acceptance

- Independently review the exact source diff and every owned change.
- Commit completed changes separately and push each commit to the PR branch.
- All PR workflows at the final revision must conclude success before merge.
- Read the hosted OHOS log and record the `assembleApp` invocation.
- Retain hosted APK, HAP and APP outputs. Do not download artifacts locally.
- Record final main SHA, workflow IDs and conclusions through `gh`.
- Detach and move the validated worktree to `Temp/ARecyclerBin`, then remove
  merged branch refs. End with only main refs and no open PRs.

## Boundaries

All local validation commands, builds, tests, analyzers, dependency installs,
packaging, artifact downloads and product execution are prohibited. Source and
document edits and read-only Git/text inspection are permitted. No files are
deleted. Cross-app toolchain implementation is a separate task and requires the
next coordinator's explicit contract freeze. Runtime/device proof is unchanged.

## Accepted starting checkpoint

Main `0e894b989b0b29bfd948148f3095b324096d6ef9` has successful Application
installers run `46790188456` and Project records run `46790194231`, re-read with
`gh run list --commit` on 2026-12-02. The application run publishes 21 delivery
artifacts and reuses native owner `46736886715`. These runs predate this change.
