# Bounded design

## Producer and signing consumer

The application workflow already emits two ABI-specific debug-signed release
APKs and unsigned OHOS HAP/APP packages. The new schema-1 manifest exposes
their existing artifact names and archive-relative paths to the private
`qflistudio-release` consumer. Android and OHOS identifiers intentionally differ.
The source profile removes signing configuration rather than relying only on
the existing CI sanitizer. No new signing/verifier implementation is introduced.

## Tooling publication

Publish 46 `.agents` files and eight `.codex` files copied from the original
checkout, independently researched as installed Trellis 0.6.17 output. Windows
Python command rendering is declared in `research/template-publication.md`.
The catalog is generation inventory, including adapters that stay ignored.
Hosted acceptance checks only published files and referenced hook paths.

## Text and workflows

The Dart detection hint describes asynchronous work without a duration guess.
OHOS resources use existing locale catalogs. No new localization subsystem is
introduced. The required policy text remains verbatim, with an AGENTS-only
documented lint allowance. Chinese README checks retain their zero baseline.
Trigger changes follow only this task's actual publication paths. Existing
same-revision reusable native compilation and permissions remain unchanged.

## Ownership

Coordinator p1 owns task/spec records and all Git mutations. p3 owns policy and
README, p4 tooling publication, p5 UI/resources, p6 unsigned profile/developer
note, p7 release manifest and p9 hosted checks/workflows. p2 and p8 review
independently. Workers must preserve concurrent edits and notify p1 per change.
