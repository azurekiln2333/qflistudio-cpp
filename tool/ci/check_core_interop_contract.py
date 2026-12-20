#!/usr/bin/env python3
"""Hosted-only Core source, canonicalizer and real CPP ArkTS contract gates.

Core owns synchronization and canonicalization. This helper verifies their
outputs; it does not implement either producer. All fixture sources, compiler
state, logs and test-only capability outputs stay below RUNNER_TEMP. No fixture
is a production capability declaration, receiver route or runtime acceptance.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urljoin, urlsplit
from urllib.request import url2pathname


PROJECT = Path(__file__).resolve().parents[2]
CORE_REVISION = "97cad7ed134f6f9f3f1dae00a1a4a51586b4a524"
RECEIVER_SOURCE = "interop/ohos/receiver/v1"
RECEIVER_DESTINATION = Path("interop/shared/core")
RECEIVER_MODULES = (
    "capability_codec.ets", "event_writer.ets", "identity.ets", "index.ets",
    "payload_grants.ets", "receiver_host.ets", "request_codec.ets",
    "session_registry.ets", "strict_json.ets", "types.ets",
)
MANIFEST_NAME = "CORE-SOURCE-MANIFEST.json"
DIGEST_NAME = "CORE-SOURCE.sha256"
RECEIVER_MANIFEST_SHA256 = "075d71ab737c731414a804c094583484210efeb0ddd045df2e9f045a68c497de"
ADAPTER = Path("ohos/entry/src/main/ets/interop/OhosReceiverRuntime.ets")
NATIVE_TYPES = Path("ohos/entry/src/main/cpp/types/libqfli_ohos_runner")
CORE_FIXTURE = Path("tool/interop/arkts_fixture")
CAPABILITY_FIXTURE = Path("tool/ci/fixtures/core-interop-capabilities-test-only.json")
# The accepted Core test/capability_generator_test.dart vector, NOT a product
# profile. Both platforms advertise zero actions/commands and delivery "none".
CANONICAL_TEST_BYTES = (
    b'{"language":"cpp","languages":["cpp"],"platforms":{'
    b'"android":{"actions":[],"commands":{},"delivery":"none",'
    b'"nestedPath":false,"presentation":"caller"},'
    b'"ohos":{"actions":[],"commands":{},"delivery":"none",'
    b'"nestedPath":false,"presentation":"receiver"}},'
    b'"protocol":"qfli-toolchain/1","revision":1,"schema":1}'
)
TEST_DIGEST = b"d60132b4ff80b71f4962ae28e61095deb91a82a5078e9229638329ad3322325b"


class ContractError(ValueError):
    """Fail a hosted gate rather than accepting a substitute or partial check."""


def require_hosted(environment: dict[str, str]) -> None:
    if (environment.get("GITHUB_ACTIONS") != "true"
            or environment.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise ContractError("Requires an actual GitHub-hosted Actions runner.")


def _git(root: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    ).stdout


def verify_core(core: Path) -> None:
    if os.environ.get("CORE_REVISION") != CORE_REVISION:
        raise ContractError(f"CORE_REVISION must be exactly {CORE_REVISION}.")
    head = _git(core, "rev-parse", "HEAD").decode("ascii").strip()
    if head != CORE_REVISION:
        raise ContractError(f"Core HEAD {head} is not {CORE_REVISION}.")
    paths = (
        RECEIVER_SOURCE, "lib/interop", "tool/interop/sync_ohos_receiver.py",
        "tool/interop/canonicalize_capabilities.dart", CORE_FIXTURE.as_posix(),
    )
    if _git(core, "diff", CORE_REVISION, "--", *paths):
        raise ContractError("Core interop sources/tools differ from the accepted Git objects.")
    if _git(core, "ls-files", "--others", "--", *paths):
        raise ContractError("Core interop sources/tools contain untracked files.")


def verify_synced(consumer: Path) -> tuple[dict, bytes]:
    destination = consumer / RECEIVER_DESTINATION
    for parent in (*destination.parents, destination):
        if parent.is_symlink():
            raise ContractError(f"Linked receiver source directory: {parent}")
    expected = {*RECEIVER_MODULES, MANIFEST_NAME, DIGEST_NAME}
    actual = set()
    for path in destination.rglob("*"):
        if path.is_symlink() or not path.is_file():
            raise ContractError(f"Unexpected nonregular receiver source: {path}")
        actual.add(path.relative_to(destination).as_posix())
    if actual != expected:
        raise ContractError(f"Receiver inventory differs: missing={sorted(expected - actual)}, "
                            f"unexpected={sorted(actual - expected)}")
    manifest_bytes = (destination / MANIFEST_NAME).read_bytes()
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    if digest != RECEIVER_MANIFEST_SHA256:
        raise ContractError("Receiver manifest differs from the accepted exact-byte digest.")
    if (destination / DIGEST_NAME).read_bytes() != (digest + "\n").encode("ascii"):
        raise ContractError("Receiver provenance digest must be the exact lowercase hash plus LF.")
    manifest = json.loads(manifest_bytes)
    if (set(manifest) != {"schema", "sourceRevision", "sourcePath", "files"}
            or manifest["schema"] != 1 or manifest["sourceRevision"] != CORE_REVISION
            or manifest["sourcePath"] != RECEIVER_SOURCE):
        raise ContractError("Receiver provenance does not identify the accepted Core source.")
    records = manifest["files"]
    if not isinstance(records, list) or [item.get("path") for item in records] != list(RECEIVER_MODULES):
        raise ContractError("Receiver manifest must enumerate exactly the ten sorted ETS modules.")
    for record in records:
        if set(record) != {"path", "length", "sha256"}:
            raise ContractError("Unexpected receiver source record fields.")
        content = (destination / record["path"]).read_bytes()
        if (type(record["length"]) is not int or record["length"] != len(content)
                or record["sha256"] != hashlib.sha256(content).hexdigest()):
            raise ContractError(f"Receiver source bytes differ: {record['path']}")
    return manifest, manifest_bytes


def _temporary_output(path: Path) -> Path:
    temporary = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    output = path.resolve()
    if output == temporary or not output.is_relative_to(temporary):
        raise ContractError("Evidence and generated inputs must stay below RUNNER_TEMP.")
    if output == PROJECT or output.is_relative_to(PROJECT):
        raise ContractError("Generated contract inputs cannot be written in the application checkout.")
    if output.exists():
        raise ContractError(f"Contract output must be a fresh directory: {output}")
    output.mkdir(parents=True)
    return output


def _json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _receipt() -> dict:
    return {
        "schema": 1, "applicationCommit": _git(PROJECT, "rev-parse", "HEAD").decode("ascii").strip(),
        "coreCommit": CORE_REVISION, "githubSha": os.environ["GITHUB_SHA"],
        "runId": os.environ["GITHUB_RUN_ID"], "runAttempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "deviceRuntimeVerified": False,
    }


def source_check(core: Path, consumer: Path, evidence: Path) -> None:
    verify_core(core)
    manifest, raw = verify_synced(consumer)
    output = _temporary_output(evidence)
    (output / MANIFEST_NAME).write_bytes(raw)
    (output / DIGEST_NAME).write_bytes((RECEIVER_MANIFEST_SHA256 + "\n").encode("ascii"))
    record = _receipt()
    record.update({"sourceManifest": manifest, "manifestSha256": RECEIVER_MANIFEST_SHA256,
                   "consumerRoot": str(consumer.resolve()), "validation": "source sync only"})
    _json(output / "source-check.json", record)
    print(f"Verified ten exact Core {CORE_REVISION} ETS modules and synchronization provenance.")


def verify_package_config(config: Path, core: Path) -> None:
    packages = json.loads(config.read_text(encoding="utf-8"))["packages"]
    matches = [item for item in packages if item.get("name") == "qfli_studio_core"]
    if len(matches) != 1:
        raise ContractError("Package config must resolve exactly one qfli_studio_core.")
    uri = urlsplit(urljoin(config.resolve().as_uri(), matches[0]["rootUri"]))
    if uri.scheme != "file" or uri.netloc:
        raise ContractError("Core must resolve to the accepted local sibling checkout.")
    actual = Path(url2pathname(uri.path)).resolve()
    if actual != core.resolve():
        raise ContractError(f"Resolved Core {actual} is not the accepted checkout {core.resolve()}.")


def verify_capability_bytes(canonical: bytes, digest: bytes) -> None:
    if canonical != CANONICAL_TEST_BYTES or len(canonical) != 305 or canonical.endswith(b"\n"):
        raise ContractError("Producer did not emit the accepted 305 canonical test bytes without LF.")
    if (re.fullmatch(rb"[0-9a-f]{64}", digest) is None or digest != TEST_DIGEST
            or digest != hashlib.sha256(canonical).hexdigest().encode("ascii")):
        raise ContractError("Producer digest must be the exact 64 lowercase hex bytes without LF.")


def canonicalizer_smoke(core: Path, config: Path, dart: Path, evidence: Path) -> None:
    verify_core(core)
    verify_package_config(config, core)
    output = _temporary_output(evidence)
    fixture = PROJECT / CAPABILITY_FIXTURE
    original = fixture.read_bytes()
    canonical = output / "test-only-canonical.json"
    digest = output / "test-only-canonical.sha256"
    command = [str(dart.resolve(strict=True)), f"--packages={config.resolve(strict=True)}",
               str(core / "tool/interop/canonicalize_capabilities.dart")]
    results = []

    def invoke(label: str, source: Path, target: Path, checksum: Path, *, check: bool,
               expected: int, environment: dict[str, str] | None = None) -> None:
        arguments = [*command, "--input", str(source), "--output", str(target),
                     "--digest-output", str(checksum)]
        if check:
            arguments.append("--check")
        result = subprocess.run(arguments, cwd=PROJECT, env=environment, check=False,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        (output / f"{label}.log").write_bytes(result.stdout)
        if result.returncode != expected:
            raise ContractError(f"Real Core canonicalizer {label} returned {result.returncode}, "
                                f"expected {expected}: {result.stdout.decode('utf-8', errors='replace')}")
        results.append({"case": label, "exitCode": result.returncode})

    invoke("generate", fixture, canonical, digest, check=False, expected=0)
    verify_capability_bytes(canonical.read_bytes(), digest.read_bytes())
    invoke("check", fixture, canonical, digest, check=True, expected=0)
    invoke("repeat", fixture, canonical, digest, check=False, expected=0)
    verify_capability_bytes(canonical.read_bytes(), digest.read_bytes())
    # Each failing --check must preserve the defective/missing bytes exactly.
    cases = {
        "canonical-lf": (CANONICAL_TEST_BYTES + b"\n", TEST_DIGEST),
        "canonical-whitespace": (b" " + CANONICAL_TEST_BYTES, TEST_DIGEST),
        "digest-lf": (CANONICAL_TEST_BYTES, TEST_DIGEST + b"\n"),
        "digest-uppercase": (CANONICAL_TEST_BYTES, TEST_DIGEST.upper()),
        "digest-short": (CANONICAL_TEST_BYTES, TEST_DIGEST[:-1]),
        "missing": (None, None),
    }
    for label, (raw, sha) in cases.items():
        target, checksum = output / f"{label}.json", output / f"{label}.sha256"
        if raw is not None:
            target.write_bytes(raw)
        if sha is not None:
            checksum.write_bytes(sha)
        invoke(label, fixture, target, checksum, check=True, expected=1)
        if ((target.read_bytes() if target.exists() else None) != raw
                or (checksum.read_bytes() if checksum.exists() else None) != sha):
            raise ContractError(f"Core --check repaired drift instead of rejecting it: {label}")
    refused, refused_digest = output / "refused.json", output / "refused.sha256"
    invoke("non-hosted-refusal", fixture, refused, refused_digest, check=False, expected=1,
           environment={**os.environ, "RUNNER_ENVIRONMENT": "self-hosted"})
    if refused.exists() or refused_digest.exists() or fixture.read_bytes() != original:
        raise ContractError("Canonicalizer changed the source or created refused outputs.")
    record = _receipt()
    record.update({"fixture": CAPABILITY_FIXTURE.as_posix(), "testOnly": True,
                   "fixtureSha256": hashlib.sha256(original).hexdigest(),
                   "canonicalLength": 305, "canonicalSha256": TEST_DIGEST.decode("ascii"),
                   "digestLength": 64, "canonicalHasFinalLf": False, "digestHasFinalLf": False,
                   "cases": results, "productionCapabilitiesPublished": False})
    _json(output / "canonicalizer-check.json", record)
    print("Real Core canonicalizer passed the test-only 305-byte/no-LF and exact-64-hex/no-LF contract.")


def _checked_copy(source: Path, target: Path) -> dict:
    if source.is_symlink() or not source.is_file():
        raise ContractError(f"Compile source must be a regular file: {source}")
    content = source.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    if target.read_bytes() != content:
        raise ContractError(f"Compiler staging changed source bytes: {source}")
    return {"path": str(source), "length": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def stage_compile_fixture(core: Path, consumer: Path, project: Path) -> list[dict]:
    # Reuse Core's accepted pure HAP fixture, not its separate SDK downloader/lock.
    shutil.copytree(core / CORE_FIXTURE, project, ignore=shutil.ignore_patterns("sdk-lock.json", "README.md"))
    ets = project / "entry/src/main/ets"
    records = []
    for name in (*RECEIVER_MODULES, MANIFEST_NAME, DIGEST_NAME):
        records.append(_checked_copy(consumer / RECEIVER_DESTINATION / name,
                                     ets / RECEIVER_DESTINATION / name))
    records.append(_checked_copy(PROJECT / ADAPTER, ets / "interop/OhosReceiverRuntime.ets"))
    types = project / "entry/src/main/cpp/types/libqfli_ohos_runner"
    for name in ("index.d.ts", "oh-package.json5"):
        records.append(_checked_copy(PROJECT / NATIVE_TYPES / name, types / name))
    package = json.loads((types / "oh-package.json5").read_text(encoding="utf-8"))
    if package.get("name") != "libqfli_ohos_runner.so" or package.get("types") != "./index.d.ts":
        raise ContractError("Native package must resolve the actual CPP index.d.ts.")
    entry_package = project / "entry/oh-package.json5"
    document = json.loads(entry_package.read_text(encoding="utf-8"))
    document["dependencies"] = {"libqfli_ohos_runner.so": "file:./src/main/cpp/types/libqfli_ohos_runner"}
    _json(entry_package, document)
    modules = project / "entry/oh_modules"
    modules.mkdir()
    (modules / "libqfli_ohos_runner.so").symlink_to(types, target_is_directory=True)
    # The actual producer/imported modules remain byte-identical. Only this
    # disposable root and Ability are generated; no ports are faked or invoked.
    imports = "\n".join(f"import './interop/shared/core/{Path(name).stem}';" for name in RECEIVER_MODULES)
    (ets / "receiver_compile_roots.ets").write_text(
        "// Hosted compile-only roots; no runtime or production receiver route.\n" + imports + "\n"
        "import { createOhosReceiverRuntime, OhosReceiverRuntimePorts, OhosReceiverRuntime } "
        "from './interop/OhosReceiverRuntime';\n"
        "import { ReceiverRequest, ReceiverExecutionContext, ReceiverRuntimeHandle } "
        "from './interop/shared/core/index';\n\n"
        "export function requireAllReceiverModules(): void { return; }\n"
        "export function requireCppRuntimeSignature(ports: OhosReceiverRuntimePorts, "
        "request: ReceiverRequest, context: ReceiverExecutionContext): ReceiverRuntimeHandle {\n"
        "  const requiredPorts: OhosReceiverRuntimePorts = {\n"
        "    cacheDirectory: ports.cacheDirectory, clock: ports.clock, sha256: ports.sha256,\n"
        "    prepareToolchain: ports.prepareToolchain, releasePreparation: ports.releasePreparation,\n"
        "  };\n"
        "  const runtime: OhosReceiverRuntime = createOhosReceiverRuntime(requiredPorts);\n"
        "  return runtime.startRuntime(request, context);\n}\n", encoding="utf-8",
    )
    (ets / "entryability/CompileContractAbility.ets").write_text(
        "import UIAbility from '@ohos.app.ability.UIAbility';\n"
        "import { createInteropReceiverHost, InteropReceiverHost, ReceiverPorts, ReceiverRequest, "
        "ReceiverExecutionContext, ReceiverRuntimeHandle } from '../interop/shared/core/index';\n"
        "import { OhosReceiverRuntimePorts } from '../interop/OhosReceiverRuntime';\n"
        "import { requireAllReceiverModules, requireCppRuntimeSignature } from '../receiver_compile_roots';\n"
        "export default class CompileContractAbility extends UIAbility {\n"
        "  onCreate(): void { requireAllReceiverModules(); }\n"
        "  createHost(ports: ReceiverPorts): InteropReceiverHost { return createInteropReceiverHost(ports); }\n"
        "  startRuntime(ports: OhosReceiverRuntimePorts, request: ReceiverRequest, "
        "context: ReceiverExecutionContext): ReceiverRuntimeHandle {\n"
        "    return requireCppRuntimeSignature(ports, request, context);\n  }\n}\n", encoding="utf-8",
    )
    # Keep CPP's real product compatibility/target declarations. The selected SDK
    # metadata below, not targetSdkVersion, identifies the compiler API.
    product_profile = json.loads((PROJECT / "ohos/build-profile.json5").read_text(encoding="utf-8"))
    products = product_profile["app"]["products"]
    if len(products) != 1 or products[0]["name"] != "default" or "signingConfig" in products[0]:
        raise ContractError("Expected the sanitized CPP default product without a signing identity.")
    fixture_profile = project / "build-profile.json5"
    document = json.loads(fixture_profile.read_text(encoding="utf-8"))
    document["app"]["products"] = products
    _json(fixture_profile, document)
    return records


def selected_sdk(temporary: Path) -> tuple[Path, Path, dict]:
    record = json.loads((temporary / "ohos-toolchain.json").read_text(encoding="utf-8"))
    sdk = Path(os.environ["DEVECO_SDK_HOME"]).resolve(strict=True)
    metadata_path = sdk / "default/sdk-pkg.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("data") != record.get("sdk"):
        raise ContractError("Selected SDK metadata differs from the verified bootstrap record.")
    if int(str(metadata["data"]["apiVersion"]).split(".")[0]) < 24:
        raise ContractError("Selected SDK API is below the existing CPP minimum.")
    lock = json.loads((PROJECT / "tool/ci/ohos-command-line-tools.lock.json").read_text(encoding="utf-8"))
    override = os.environ.get("OHOS_COMMAND_LINE_TOOLS_SHA256", "").strip().lower()
    expected = override or lock["sha256"]
    if record.get("archiveSha256") != expected:
        raise ContractError("Selected SDK archive is not the configured verified CPP toolchain.")
    node = (Path(os.environ["DEVECO_NODE_HOME"]) / "bin/node").resolve(strict=True)
    if not sdk.is_relative_to(temporary.resolve()) or not node.is_relative_to(sdk.parent):
        raise ContractError("SDK/Node must belong to the existing hosted CPP bootstrap.")
    return sdk, node, {"bootstrap": record, "selectedMetadata": metadata,
                       "selectedMetadataPath": str(metadata_path), "lockedDefaultApi": lock["expectedApiVersion"]}


def bundled_packages(tools: Path) -> dict[str, dict]:
    expected = {"@ohos/hvigor": "bin/hvigor.js", "@ohos/hvigor-ohos-plugin": "index.js"}
    found: dict[str, list[dict]] = {name: [] for name in expected}
    for manifest in sorted(tools.rglob("package.json")):
        try:
            document = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        name = document.get("name") if isinstance(document, dict) else None
        if not isinstance(name, str) or name not in expected:
            continue
        directory = manifest.parent.resolve()
        entry = (directory / expected[name]).resolve()
        if (not directory.is_relative_to(tools) or not entry.is_relative_to(directory)
                or not entry.is_file() or not isinstance(document.get("version"), str)):
            raise ContractError(f"Invalid SDK-bundled package: {manifest}")
        found[name].append({"directory": str(directory), "entry": str(entry),
                            "version": document["version"],
                            "manifestSha256": hashlib.sha256(manifest.read_bytes()).hexdigest()})
    if any(len(items) != 1 for items in found.values()):
        raise ContractError(f"Expected exactly one of each SDK-bundled Hvigor package, found {found}")
    return {name: items[0] for name, items in found.items()}


def _logged_run(command: list[str], cwd: Path, environment: dict[str, str], log: Path) -> None:
    try:
        with log.open("wb") as stream:
            subprocess.run(command, cwd=cwd, env=environment, stdout=stream,
                           stderr=subprocess.STDOUT, check=True, timeout=900)
    finally:
        if log.exists():
            sys.stdout.buffer.write(log.read_bytes())
            sys.stdout.buffer.flush()


def arkts_compile(core: Path, consumer: Path, evidence: Path) -> None:
    if os.environ.get("RUNNER_OS") != "Linux" or os.environ.get("RUNNER_ARCH") != "X64":
        raise ContractError("Use the existing Linux X64 OHOS installer runner.")
    verify_core(core)
    verify_synced(consumer)
    output = _temporary_output(evidence)
    project = output / "project"
    records = stage_compile_fixture(core, consumer, project)
    sdk, node, metadata = selected_sdk(Path(os.environ["RUNNER_TEMP"]).resolve(strict=True))
    packages = bundled_packages(sdk.parent)
    node_modules = project / "node_modules/@ohos"
    node_modules.mkdir(parents=True)
    for name, package in packages.items():
        (node_modules / name.split("/")[1]).symlink_to(package["directory"], target_is_directory=True)
    _json(output / "compiler-inputs.json", {**_receipt(), "sources": records, "sdk": metadata,
                                           "bundledPackages": packages, "productionRouteAdded": False})
    (output / "sdk-pkg.json").write_bytes((sdk / "default/sdk-pkg.json").read_bytes())
    product = json.loads((project / "build-profile.json5").read_text(encoding="utf-8"))["app"]["products"][0]
    print(f"Real selected SDK: {metadata['selectedMetadata']['data']}; "
          f"unchanged CPP targetSdkVersion: {product['targetSdkVersion']}", flush=True)
    version = subprocess.run([str(node), "--version"], check=True, stdout=subprocess.PIPE, timeout=30).stdout
    (output / "node-version.txt").write_bytes(version)
    # No registry install, SDK substitute, existing build cache or package-manager
    # recovery is permitted in this compile fixture.
    deny_directory = output / "no-package-install"
    deny_directory.mkdir()
    deny = deny_directory / "deny"
    deny.write_text("#!/usr/bin/env bash\nprintf 'Unexpected package-manager invocation: %s\\n' \"$0 $*\" >&2\nexit 1\n",
                    encoding="utf-8")
    deny.chmod(0o755)
    for name in ("npm", "npx", "ohpm", "pnpm", "yarn", "corepack"):
        (deny_directory / name).symlink_to(deny)
    environment = {**os.environ, "DEVECO_SDK_HOME": str(sdk), "HOS_SDK_HOME": str(sdk),
                   "OHOS_NDK_HOME": str(sdk / "default/openharmony"),
                   "NODE_PATH": str(project / "node_modules"),
                   "XDG_CACHE_HOME": str(output / "compiler-state/cache"),
                   "HVIGOR_USER_HOME": str(output / "compiler-state/hvigor"),
                   "npm_config_cache": str(output / "compiler-state/npm"),
                   "npm_config_offline": "true", "npm_config_registry": "http://127.0.0.1:9",
                   "ohpmBin": str(deny_directory / "ohpm"),
                   "PATH": f"{deny_directory}:{node.parent}:{sdk.parent / 'bin'}:{os.environ['PATH']}"}
    environment.pop("NODE_OPTIONS", None)
    for key in ("XDG_CACHE_HOME", "HVIGOR_USER_HOME", "npm_config_cache"):
        Path(environment[key]).mkdir(parents=True)
    _logged_run(
        [str(node), packages["@ohos/hvigor"]["entry"], "assembleHap", "--mode", "module",
         "-p", "module=entry@default", "-p", "product=default", "--analyze=normal", "--parallel", "--incremental"],
        project, environment, output / "assembleHap.log",
    )
    hap = project / "entry/build/default/outputs/default/entry-default-unsigned.hap"
    if not hap.is_file() or hap.stat().st_size == 0:
        raise ContractError("Real ArkTS compile did not produce its unsigned fixture HAP.")
    verify_core(core)
    verify_synced(consumer)
    # Supplemental behavior coverage consumes the actual synced Core and CPP
    # adapter. TypeScript transpilation never substitutes for the HAP compile.
    typescript = sdk / "default/openharmony/ets/build-tools/ets-loader/node_modules/typescript/lib/typescript.js"
    if not typescript.is_file() or not typescript.resolve().is_relative_to(sdk):
        raise ContractError(f"Missing TypeScript module in the selected SDK: {typescript}")
    _logged_run([str(node), str(PROJECT / "native/toolchain/tests/ohos-arkts-native-path-regression.cjs"),
                 str(typescript)], PROJECT, environment, output / "adapter-regression.log")
    record = _receipt()
    record.update({"validation": "real selected-SDK ArkTS HAP compilation and hosted adapter behavior",
                   "sdkApi": metadata["selectedMetadata"]["data"]["apiVersion"],
                   "productTarget": product["targetSdkVersion"], "hap": str(hap),
                   "hapSha256": hashlib.sha256(hap.read_bytes()).hexdigest(),
                   "signing": "unsigned compile fixture", "productionRouteAdded": False,
                   "productionCapabilitiesPublished": False})
    _json(output / "compile-result.json", record)
    print("Real synced Core and CPP adapter compiled with the selected SDK; no device/runtime acceptance claimed.")


def main(argv: list[str] | None = None) -> int:
    try:
        require_hosted(os.environ)
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("mode", choices=("source-check", "canonicalizer-smoke", "arkts-compile"))
        parser.add_argument("--core-root", required=True, type=Path)
        parser.add_argument("--evidence-dir", required=True, type=Path)
        parser.add_argument("--consumer-root", type=Path)
        parser.add_argument("--package-config", type=Path)
        parser.add_argument("--dart", type=Path)
        args = parser.parse_args(argv)
        core = args.core_root.resolve(strict=True)
        if args.mode == "canonicalizer-smoke":
            if args.package_config is None or args.dart is None:
                parser.error("canonicalizer-smoke requires --package-config and --dart")
            canonicalizer_smoke(core, args.package_config, args.dart, args.evidence_dir)
        else:
            if args.consumer_root is None:
                parser.error(f"{args.mode} requires --consumer-root")
            operation = source_check if args.mode == "source-check" else arkts_compile
            operation(core, args.consumer_root.resolve(strict=True), args.evidence_dir)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Core interop contract failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
