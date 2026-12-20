# Amendment 6 intake — C++ toolchain

The current contract is Next commit
`b3c53351fd01cc3dd6996aa910e9bbbaa302098d`. This December 5, 2026 receipt
records direct reads of immutable local Git objects. It does not supply
implementation, package, device, Next-UID or release acceptance.

## Exact authority

All paths below are under Next `.trellis/tasks/12-02-cross-app-toolchains/`.

| File | Git object |
|---|---|
| `design.md` | `8d87159148ffc43ff8a2d9e93023e868bcd394f1` |
| `implement.md` | `88575bbfaa3d04c2020fc71dec1141a6c0ca446d` |
| `research/amendment6-review-receipt.md` | `eb6dbb709275c87c5fcb6392c9c5f7c52b7e25aa` |
| `release-gate/` tree | `da73e8b8d5d1656737814415d5ab89c005441abb` |

The release-gate tree is unchanged from amendment 5. Its adopted record
shapes remain those of amendment 1. Future producer records must use the
current amendment-6 commit as `contractSha`; the schema source and current
contract revision are distinct identities. No executable CPP source currently
hardcodes the old amendment-5 commit.

## CPP disposition

A6 defines JSON product routing and its owner-specific A47 acceptance. It
preserves the public protocol, CPP compile/run semantics, package grammar,
opaque identifiers, A1–A46, capabilities, limits and OHOS behavior. CPP needs
no driver or test behavior change for this amendment. Existing package-name
tests remain required. The JSON product exception is not a CPP fallback.

A6 authorizes no Core upgrade, runtime rebuild, link-input exception,
provenance exception, release eligibility or signing. A5 extracted-ELF
rejection remains in force. The isolated Gate D diagnostic boundary remains
separate from production adoption.

No accepted Next UID harness, reusable gate, uploader or attestation-verifier
implementation receipt was found in the inspected local refs. Next
`e27093ea88414628db21f8129cb9685253ed5fd6`,
`research/driver-jsonl-framer-source-scope.md`, still lists those units as
pending. Release `3c1c3bd7596d4173469068553c91a97c2d411225`, task
`12-02-toolchain-signing/research/amendment6-receipt.md`, preserves the
missing Stage C implementation and hosted-evidence gates. These documentation
receipts do not fill any implementation pin.
