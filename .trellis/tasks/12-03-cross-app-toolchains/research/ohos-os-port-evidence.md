# OHOS OS-port evidence and unresolved grants

## Receipt scope

This records p2's read-only source handoff on December 4, 2026, against CPP
`befb34a544b4b94991bde90ba1bbdcd737ee3885` and accepted Core implementation
`97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`. The source investigation did not edit
code, execute local checks, download SDK/artifacts or dispatch CI. The coordinator
transcribed the delivered evidence here; no additional API audit is claimed.

OpenHarmony declaration and implementation evidence below does not identify
the contents of a proprietary HarmonyOS SDK or establish a commercial-device
receipt. Authenticated Ability, archive, clock and grant ports are not wired into
production. Native/adapter source and hosted compilation are separate gates.

## Exact source pins

| Label | Repository | Commit |
| --- | --- | --- |
| S | openharmony/interface_sdk-js, OpenHarmony-v6.1-Release | `13cee6598da31c0a3354feeee0f0773aac32fb31` |
| S2 | openharmony/interface_sdk-js | `8a86234f0d542e5062e24e948652f5a484d90904` |
| D | openharmony/docs | `f41b9345badd47c7ab0c263344cd7f4b5a549afb` |
| R | openharmony/ability_ability_runtime | `a0047a48162ef9b18dd403c14925058d506c3d0f` |

## Selected SDK evidence

CPP `ohos/build-profile.json5:7,9` declares compatible `5.1.0(18)` and target
`6.1.1(24)`. `tool/ci/ohos-command-line-tools.lock.json:2-6` instead pins CLT
`26.0.0.821`, size `2347882285`, SHA256
`58da7359019e9360a8bb82da0cd1d3b3b26fedc338379f257849f2162e3ac1fc`, with
`expectedApiVersion:26`. `tool/ci/ohos_build.py:193-203` permits a paired URL/SHA
repository-variable override; line 230 checks the lock API and line 254 prints
actual selected metadata. Future receipts must record whether overrides were set.

Historical CPP run `46876342099`, attempt 2, head
`c76e77028219d4eda1c757cd6d04d8b82c6047bc`, job `143463800649`, succeeded. Its
streamed log reports `Verified HarmonyOS SDK 26.0.0.105 (API 26)` and empty
override variables. This is API26 compiler evidence. Product target24 is not
genuine SDK24 compiler evidence. Core job `144777261962` likewise used API26.
No extracted proprietary SDK24 declaration or SDK24 build receipt was delivered.

## Lifecycle, identity and bounded ownership

- S `api/@ohos.app.ability.UIAbility.d.ts:488,810,518,614` declares `onCreate`,
  `onNewWant`, `onWindowStageCreate`, and `onDestroy():void|Promise<void>`.
  Map cold/warm Wants to the accepted Core host; readiness follows actual port
  readiness. Disposal belongs to destroy, not focus/pause, and is not guaranteed
  on process kill. Keep a future InteropAbility separate from Flutter EntryAbility.
- S `api/@ohos.app.ability.Want.d.ts:243-255` documents system-overwritten
  `callerBundleName:string`, `callerToken:string`, `callerUid:number`. Preserve
  received scalar types and use Core normalization, not caller-supplied identity.
- S `api/@ohos.bundle.bundleManager.d.ts:158,2211` supplies named
  `GET_BUNDLE_INFO_WITH_APPLICATION` and `getBundleInfoForSelfSync`; BundleInfo
  lines 79/139/258 and ApplicationInfo lines 481/511 expose own name, versionCode,
  accessTokenId and uid. A finite returned object is not a hard latency bound:
  this synchronous signature has no timeout/cancellation parameter.
- S `api/@ohos.security.cryptoFramework.d.ts:3081,2898,2981` exposes
  `createMd`, `updateSync` and `digestSync`. S file I/O declarations at
  `api/@ohos.file.fs.d.ts:5150,5638,7909,737` and fileUri line 187 supply
  open/read/write/close and `getUriFromPath`. Keep actual-byte copy quotas,
  short-I/O loops and stop/deadline checks between awaited chunks. These APIs
  do not establish bounded IPC latency. Await underlying quiescence; a raced
  timeout does not cancel I/O or `startAbility`.
- Core bounds 64 regular project files and 262144 decoded bytes. Validate ZIP
  central/local records, per-entry expansion and CRC before building the entry
  array. S zlib lines 1428/1912/2087/1591/1973 expose a raw-deflate streaming seam.
  Whole-directory decompression is not a quota-enforcing untrusted parser.

## Monotonic epoch candidate

S `api/@ohos.systemDateTime.d.ts:294` declares
`getUptime(TimeType.STARTUP,false)`, including sleep. S
`api/@ohos.deviceInfo.d.ts:761-769` exposes public `bootCount` since API21; D
`en/application-dev/reference/apis-basic-services-kit/js-apis-device-info.md:75`
documents `-1` on failure. Guard API21 on compatible18; absent/error/negative
epoch fails closed and expires old grants. No wall-clock, procfs or system
parameter substitute is accepted. Same-boot metadata still requires real
grant restoration and original-deadline revocation, not a renewed lifetime.

## Concrete grant/revoke blocker

D `en/application-dev/reference/apis-ability-kit/js-apis-uripermissionmanager-sys.md:15`
excludes third-party applications. S
`api/@ohos.application.uriPermissionManager.d.ts:162,361` declares
`grantUriPermission(uri,flag,targetBundleName):Promise<number>` and
`revokeUriPermission(uri,targetBundleName):Promise<number>` as system APIs.
S2 lines 159/333 corroborate those signatures. R
`frameworks/js/napi/uri_permission/js_uri_perm_mgr.cpp:337-341,442-446` checks
the system-app token for both grant and revoke.

The public ordinary-app route described by D
`en/application-dev/file-management/share-app-file.md:11-13` and
`en/application-dev/application-models/file-processing-apps-startup.md:91-123`
uses a fixed `context.startAbility(Want)` with top-level `uri` and named
`wantConstant.Flags.FLAG_AUTH_READ_URI_PERMISSION` (S line 448). Metadata URI
inside `artifactGrantJson` grants nothing by itself. This is temporary read
access, not evidence of independent persistent 900000ms producer revocation.

`fileShare.persistPermission` describes recipient/self permission and supplies
neither target-bundle nor TTL control. S2 `wantConstant:465-472` limits the
persistable flag to 2-in-1/tablet cases. No ordinary-phone recovery/revocation
receipt was delivered. Closing an input FD does not revoke an OS input grant;
deleting output does not prove permission or existing recipient FDs revoked.
Core revokes before deleting retained output and must not receive no-op success.

The fixed reply route remains `com.azurekiln.qflistudio/InteropBridgeAbility`,
action `action.system.qfli.interop.event`; receiver remains
`com.azurekiln.qfli.cpp/InteropAbility`. A future output Want must bind its URI/read
flag to the validated artifact-grant URI. Preserve only Core-defined reply keys.

## Owner resolution

Next acknowledged ownership of bounded contract/API resolution. Core is reviewing
accepted `payload_grants`/grant-port failure semantics. No accepted ordinary-app
revoke primitive or amendment has been delivered. Await that exact receipt before
publishing artifact grants, production receiver routes or capability support.
Source green, API26 compilation, real device runtime, signing and release remain
distinct claims. A5's separate no-ELF-assets rule remains unchanged.

Core subsequently returned its exact-source owner verdict at `97cad7ed`: the
supplied ordinary-app route is unsupported. `types.ets:213-220` requires
create/persist/recover/revoke/deleteOwnedData. `payload_grants.ets:169-172` awaits
revoke before marking revoked, deleting data and removing the record; rejection
preserves record/data for retry (`grants.test.ts:263-276`). Scheduling retries
does not establish OS TTL/liveness; recovery occurs on publish/sweep, not at
construction/readiness. Runtime/input confirmed-stop is a separate obligation.
Reject unsupported publication before grant side effects and keep dependent
production actions unpublished. Core requested no enum or source change.
