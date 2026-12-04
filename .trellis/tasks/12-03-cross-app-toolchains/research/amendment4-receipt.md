# Opaque ASCII identifier amendment receipt

The coordinator read the exact Next objects on December 4, 2026 (local):

- Commit: `bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`.
- Design blob: `9ea3fe76c25afe3e007d338c06b15d4dd84892fc`.
- Root: `.trellis/tasks/12-02-cross-app-toolchains/`.
- Files: `design.md`, `implement.md` and
  `research/amendment4-review-receipt.md`.
- Predecessor: `2ceb001003b4185b01544242116bb7fb0d07e1e4`.

The complete decoded value of `ActionDescriptor.engine`, `Archive.id` and
artifact descriptor `id` must match `[\x21-\x7e]{1,64}`. JSON escape spelling
does not affect decoded length or identity. Punctuation, including slash,
backslash, colon and quote, is legal in these opaque IDs. Identity lookup is
exact. IDs never supply paths, URI components or shell expressions. Separate
path, command, type, version, session and digest grammars remain unchanged.
The enclosing closed schemas, uniqueness and canonical escaping still apply.

CPP follow-up covers its implemented staging/archive and event-writer
boundaries with the A45 vectors. Request correlation, snapshot rules,
source-only single-entry compile/run and empty options remain unchanged.
Core owns the capability codec and OHOS receiver. Next owns archive install
and the actual UID harness. Their accepted green implementation pins remain
undelivered. This receipt supplies no implementation or device proof.

Signature-member classification remains separately accepted at
`3ae0f5b7648df0f3585cbdbb6fb2243b135383d2`. HTTP preview, preserved-binary
acquisition and the canonical ZIP adapter remain unadopted. ELF-bearing data
assets remain rejected pending a reviewed exception; amendment 4 supplies none.

Release shapes remain those adopted in amendment 1. This receipt records the
authority before amendment 5; the current pin is in `amendment5-receipt.md`.
No source, runtime,
signing, uploader or verifier implementation pin is inferred from this SHA.
