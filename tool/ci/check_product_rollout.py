#!/usr/bin/env python3
"""Check the bounded rollout contracts on a GitHub-hosted runner.

The Trellis catalog is generation inventory, not a list of mandatory adapters.
Only the published .agents/.codex files are checked. Catalog hashes establish
recorded provenance; documented rendering and customization are not rejected by
comparing every file with its generation hash.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[2]
PROVENANCE = ".trellis/tasks/12-02-product-rollout/research/template-publication.md"
WORKFLOW = "app-installers.yml"
ANDROID_ABIS = ("arm64-v8a", "x86_64")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"{path.name} must contain a JSON object")
    return value


def python_constants(path: Path, names: tuple[str, ...]) -> dict:
    """Read literal producer constants without importing or running the producer."""
    result = {}
    for node in ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    result[target.id] = ast.literal_eval(node.value)
    require(set(result) == set(names), f"Missing producer constants in {path}")
    return result


def workflow_job(text: str, name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:|\Z)", text, re.M | re.S)
    require(match is not None, f"Missing {name} job in {WORKFLOW}")
    return match.group(1)


def check_release_manifest(root: Path) -> None:
    manifest = read_json(root / ".github/release-artifacts.json")
    require(type(manifest.get("schema")) is int, "Release schema must be integer 1")
    gradle = (root / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    app_ids = re.findall(r'^\s*applicationId\s*=\s*"([^"\n]+)"\s*$', gradle, re.M)
    require(len(app_ids) == 1, "Expected one literal Android applicationId")
    # AppScope/app.json5 currently uses ordinary JSON. No private checkout is needed.
    ohos_app = read_json(root / "ohos/AppScope/app.json5")["app"]
    require(app_ids[0] == "com.azurekiln.qfli.forge", "Unexpected Android applicationId")
    require(ohos_app["bundleName"] == "com.azurekiln.qfli.cpp", "Unexpected OHOS bundleName")

    expected = {
        "schema": 1,
        "branch": "main",
        "android": {
            "workflow": WORKFLOW,
            "artifact": "app-android-*",
            "files": ["qfli-forge-android-*-test-signed.apk"],
            "applicationId": app_ids[0],
        },
        "ohos": {
            "workflow": WORKFLOW,
            "artifact": "app-ohos-arm64-unsigned",
            "bundleName": ohos_app["bundleName"],
            "hap": ["qfli-forge-ohos-arm64-unsigned.hap"],
            "app": ["qfli-forge-ohos-arm64-unsigned.app"],
        },
    }
    require(manifest == expected,
            "Release manifest differs from the approved C++ source contract")

    workflow = (root / ".github/workflows" / WORKFLOW).read_text(encoding="utf-8")
    android = workflow_job(workflow, "android")
    ohos = workflow_job(workflow, "ohos")
    abis = re.findall(r"^\s*- \{abi: ([\w-]+), arch: \w+\}\s*$", android, re.M)
    require(tuple(abis) == ANDROID_ABIS, "Android producer must keep both approved ABI jobs")
    require("name: app-android-${{ matrix.abi }}" in android, "Android upload artifact changed")
    require("name: app-ohos-arm64-unsigned" in ohos, "OHOS upload artifact changed")
    for job, platform in ((android, "Android"), (ohos, "OHOS")):
        require("path: qfli_c/dist/app/" in job, f"{platform} package upload directory changed")
        require("if-no-files-found: error" in job, f"{platform} package upload must reject missing files")

    android_source = (root / "tool/ci/package_app.py").read_text(encoding="utf-8")
    package_function = re.search(r"^def package_android\(.*?(?=^def |\Z)", android_source, re.M | re.S)
    require(package_function is not None, "Android packager is missing")
    filenames = re.findall(
        r"target\s*=\s*output\s*/\s*f['\"]([^'\"]+)['\"]", package_function.group())
    require(filenames == ["qfli-forge-android-{abi}-test-signed.apk"],
            "Android package basename changed")
    producer_abis = python_constants(root / "tool/ci/package_app.py", ("ANDROID_ABIS",))
    require(tuple(producer_abis["ANDROID_ABIS"]) == ANDROID_ABIS, "Android packager ABI contract changed")
    ohos_files = python_constants(root / "tool/ci/ohos_build.py", ("HAP_OUTPUT", "APP_OUTPUT"))
    require(ohos_files["HAP_OUTPUT"] == manifest["ohos"]["hap"][0], "OHOS HAP basename differs")
    require(ohos_files["APP_OUTPUT"] == manifest["ohos"]["app"][0], "OHOS APP basename differs")
    for abi in ANDROID_ABIS:
        require(fnmatch.fnmatchcase(f"app-android-{abi}", manifest["android"]["artifact"]),
                "APK artifact selector misses an ABI")
        require(fnmatch.fnmatchcase(filenames[0].format(abi=abi),
                                   manifest["android"]["files"][0]),
                "APK filename selector misses an ABI")


def hook_commands(value):
    """Visit the command registrations in the published Codex hooks JSON."""
    if isinstance(value, dict):
        if "command" in value:
            yield value["command"]
        for child in value.values():
            yield from hook_commands(child)
    elif isinstance(value, list):
        for child in value:
            yield from hook_commands(child)


def check_templates(root: Path) -> int:
    version = (root / ".trellis/.version").read_text(encoding="utf-8").strip()
    require(version == "0.6.17", "Published adapters require the declared Trellis 0.6.17 provenance")
    provenance_path = root / PROVENANCE
    if not provenance_path.is_file():
        archived = list((root / ".trellis/tasks/archive").glob(
            "*/12-02-product-rollout/research/template-publication.md"))
        require(len(archived) == 1, "Rollout publication provenance is missing or ambiguous")
        provenance_path = archived[0]
    provenance = provenance_path.read_text(encoding="utf-8")
    markers = ("0.6.17", "@mindfoldhq/trellis", "Windows", "python")
    require(all(marker in provenance for marker in markers),
            "Template publication provenance or Windows rendering declaration is missing")
    catalog = read_json(root / ".trellis/.template-hashes.json")
    require(type(catalog.get("__version")) is int and catalog["__version"] == 2,
            "Template catalog must use format 2")
    hashes = catalog.get("hashes")
    require(isinstance(hashes, dict), "Template catalog hashes must be an object")

    published = set()
    for directory in (".agents", ".codex"):
        files = [path for path in (root / directory).rglob("*")
                 if path.is_file() and "__pycache__" not in path.parts]
        require(bool(files), f"No published files in {directory}")
        for path in files:
            relative = path.relative_to(root).as_posix()
            published.add(relative)
            recorded = hashes.get(relative)
            require(isinstance(recorded, str)
                    and re.fullmatch(r"[0-9a-f]{64}", recorded) is not None,
                    f"Published template lacks a generation record: {relative}")
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".py":
                ast.parse(text, filename=relative)
            elif path.suffix == ".json":
                json.loads(text)
            elif path.suffix == ".toml":
                tomllib.loads(text)

    registrations = read_json(root / ".codex/hooks.json")
    commands = list(hook_commands(registrations.get("hooks")))
    require(bool(commands), "Codex hooks.json has no command registrations")
    for command in commands:
        require(isinstance(command, str), "Codex hook command must be a string")
        scripts = [part for part in shlex.split(command) if part.endswith(".py")]
        require(len(scripts) == 1, f"Expected one Python script in Codex hook: {command}")
        require(scripts[0].startswith(".codex/hooks/") and scripts[0] in published,
                f"Codex hook refers to an unpublished script: {scripts[0]}")
    return len(published)


def main() -> int:
    try:
        require(os.environ.get("GITHUB_ACTIONS") == "true", "Run rollout validation only on GitHub-hosted runners")
        count = check_templates(ROOT)
        check_release_manifest(ROOT)
        print(f"Checked {count} published Trellis files and the C++ release manifest contract.")
        print("Trellis 0.6.17 provenance is recorded; generation hashes are inventory, not equality requirements.")
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as error:
        print(f"Product rollout check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
