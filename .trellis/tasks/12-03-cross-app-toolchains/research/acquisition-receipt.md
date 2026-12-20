# Fresh main acquisition receipt

GitHub API inspection on December 3, 2026 confirms Application installers run
`46933817230`, attempt `1`, concluded `success` at main source
`c76e77028219d4eda1c757cd6d04d8b82c6047bc`. It was a new `workflow_dispatch`
with `target=all` and explicit `native_run_id=46815303681`.

All eleven executed jobs succeeded. The reusable native build was intentionally
skipped because this run consumed the previously accepted native inputs. The
run contains 21 nonexpired artifacts: fourteen deliveries and seven Flutter
build archives. No artifact was downloaded locally.

The central consumer requires attempt 1 for application acquisition until it
has authenticated artifact-attempt evidence. This run meets that attempt rule.
The earlier successful run `46876342099`, attempt 2, remains rollout acceptance
evidence but is not the central acquisition input. This record does not request
production signing or claim toolchain candidate/gate/promotion acceptance.

| Artifact | Immutable ID | GitHub archive SHA-256 |
| --- | --- | --- |
| app-android-arm64-v8a | 15635012188 | 611e775b156c4b69c9024d61c3794fc77751f74d291025e3f1053fc0a39764bd |
| app-android-x86_64 | 15635352459 | 5a13af5817b51a4cf35a87f1b458ed66507689ce097955e047583dc97ac5e437 |
| app-ohos-arm64-unsigned | 15637181398 | 99576480decc1ec0776953cccd1eba4b649aad779333b88f1cef3a0bc38b8233 |
| app-ios-arm64-unsigned | 15635421813 | 99107acdd0797179bc3259243205e01760d11bc9907dcf49b4f2ffbdf369640a |

These digests identify GitHub artifact archives, not raw APK/HAP/APP members.
Existing schema-1 app selectors and intentionally different Android/OHOS IDs
remain unchanged. The central owner was notified through Herdr with the full
source revision, run ID, attempt and conclusion.
