# Product rollout release acceptance

## Accepted integration

- Repository: `azurekiln2333/qflistudio-cpp`.
- PR: #3, merged after every exact-head PR workflow succeeded.
- PR head: `ac52ea04bb08e84e0886fe53f0db24844b6271a7`.
- Tested synthetic merge: `9d6e0ef0e796260ed43b514118505093c9abffb1`.
- Main merge: `9fd4b284450eaae86a0aa11e91294a842c7d2d54`.
- Application installers: `46815303681`, attempt 3, success.
- Project records: `46815303750`, success.
- Merge-main Project records: `46870020288`, success.

The successful application run has 35 artifacts: 14 application deliveries,
seven Flutter archives, and 14 native, intermediate or diagnostic artifacts.
The central reader selects the manifest's application artifact names, not the
Flutter archives. Production signing belongs to private `qflistudio-release`.

## Native reuse receipt

Final main application acceptance uses `target=all` and
`native_run_id=46815303681`. This existing rollout reuse mechanism accepts an
explicit successful native owner run. It is separate from the queued cross-app
contract's candidate, gate and immutable run/attempt eligibility rules.

The native tree is `6ad4a8e96dd25141b2e2d72f8dce7711bf66138a` in both the
tested synthetic merge and merged main. The native workflow blob is
`c9e991ad42d7527e8770d1359166810c5da46d4e` in both revisions. The only tree
delta is `CLAUDE.md`; subsequent closeout changes are Trellis records only.
An Android native log records the synthetic merge as its `sourceCommit`.
No native source, toolchain pin or native workflow input changed.

The four native artifacts were generated in attempt 1 of owner run
`46815303681`. The aggregate run succeeded in attempt 3 after Android installer
job retries. Digests below are GitHub artifact wrapper SHA-256 values, not
hashes of individual binaries or installers.

| Artifact | ID | Wrapper SHA-256 | Expires UTC |
|---|---|---|---|
| `qfli-native-android-arm64-v8a` | `15575942141` | `f8625ba42a255cf8df2bfb6b973172ded5f22db0cce9e263df0f2a289058c692` | 2027-01-01T05:56:15Z |
| `qfli-native-android-x86_64` | `15574419266` | `bd678c08d07998e151bdeb1494deaed0c0792c61a12a1f86e402122c950c76ba` | 2027-01-01T06:03:32Z |
| `qfli-native-ohos-arm64-v8a` | `15576713088` | `ada54221bf3d68a35149a575e62944a26a1b773e1c524730e4200cec61bb8223` | 2027-01-01T06:18:40Z |
| `qfli-native-ios` | `15584681798` | `a9d98987918aab6443751462f00ea314a589f9da70212951a0d4a1a62100256c` | 2027-01-01T08:22:27Z |

The explicit-reuse main run should publish 21 artifacts: 14 application
deliveries and seven Flutter archives. The native artifacts remain in their
owner run. Read all run conclusions and artifact metadata through GitHub;
keep artifact downloads and executable checks on hosted runners.

## Accepted PR mobile outputs

| Artifact | ID | Wrapper SHA-256 |
|---|---|---|
| `app-android-arm64-v8a` | `15586966747` | `0a12ae31af276959b6db251324c3ecb266960113cb8561da7e1bd029f3040448` |
| `app-android-x86_64` | `15585128945` | `c1a63e83586840fbfea6a007c991de80e9db4a7a9889a4f9ea25a72adfdbd7f7` |
| `app-ios-arm64-unsigned` | `15585527433` | `b0462d1291dd9710e6fd7afbba88c503c2f7841d707f4be6d24eded1255a6dc8` |
| `app-ohos-arm64-unsigned` | `15585171755` | `625be57dfd96306ea36b64d9f71f7dc9fefb85a69d6de5df4a089b5c58103805` |

These PR receipts establish acceptance before merge. The central release owner
must use the successful non-PR main run for production intake.

## Original checkout preservation

Before fast-forwarding local main, the coordinator moved the original
`.agents/`, `.codex/` and `.trellis/.template-hashes.json` into
`E:/MyNewProjects/Temp/qflistudio-cpp-rollout-preserved-20261202`, retaining their
bytes and the deliberately empty Codex skills directory. The tracked baseline
catalog was restored only after its original was preserved. Main then
fast-forwarded from `b4954f7` to `9fd4b28`. User-owned `icon/` remains untouched
in the original checkout. No incidental original was staged for rollout.

The validated rollout worktree was detached and moved with `git worktree move`
to `E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-cpp-product-rollout-20261202`.
Both merged feature branch refs were removed. A Git branch listing shows only
`main`, `origin/main` and `origin/HEAD`; the open PR list is empty. Move the
preservation directory into the same recycling root after final main validation.

## Final main gate and next task

Publish the closeout records, then dispatch Application installers on that
exact main head with the explicit native owner above. Dispatch Project records
on the same head when its path filters do not trigger it. Final acceptance
requires both workflows to conclude success. Report that exact main SHA and
both run IDs through Herdr and the final user report; do not create another
record-only commit merely to refer to its own hash.

Cross-app implementation follows this rollout. Its frozen Next contract is
`8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c`. Candidate/gate receipt wiring awaits
the immutable amendment; shared codec/catalog/receiver wiring awaits Core's
green implementation SHA. Neither is invented by this rollout.
