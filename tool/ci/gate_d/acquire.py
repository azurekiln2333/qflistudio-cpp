#!/usr/bin/env python3
"""Acquire only native artifacts uploaded by this run's successful ABI jobs.

The parent run can still be running. Its API head SHA is recorded separately
from the actual checkout SHA of the reusable workflow and package manifests.
Artifact names never select an artifact: the exact successful upload-step log
supplies the ID, digest and size that the artifact API and bytes must match.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

from gate_d_input_package import (
    CHUNK, MAX_ENTRIES, MAX_FILE_BYTES, MAX_TOTAL_BYTES, InputError,
    inspect_package, no_symlink_path, read_regular, read_zip_member,
    relative_path, require, strict_json, zip_members,
)
from collect_inputs import package_manifest

REPOSITORY = "azurekiln2333/qflistudio-cpp"
REPO = Path(__file__).resolve().parents[3]
ABIS = ("arm64-v8a", "x86_64")
MAX_ARCHIVE_BYTES = 512 << 20
MAX_LOG_BYTES = 64 << 20
MAX_API_BYTES = 8 << 20

# Finite labels only; a diagnostic never echoes endpoint text, names or IDs.
# Each pattern is a direct fullmatch for one request this module issues.
ENDPOINT_SHAPES = (
    ("run", re.compile("repos/" + re.escape(REPOSITORY) +
                        r"/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*")),
    ("jobs", re.compile("repos/" + re.escape(REPOSITORY) +
                         r"/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*"
                         r"/jobs\?per_page=100&page=[1-9][0-9]*")),
    ("job_logs", re.compile("repos/" + re.escape(REPOSITORY) + r"/actions/jobs/[1-9][0-9]*/logs")),
    ("artifact", re.compile("repos/" + re.escape(REPOSITORY) + r"/actions/artifacts/[1-9][0-9]*")),
    ("artifact_zip", re.compile("repos/" + re.escape(REPOSITORY) + r"/actions/artifacts/[1-9][0-9]*/zip")),
)


def endpoint_label(endpoint: object) -> str:
    """Map one of this module's five request shapes to a finite label."""
    if isinstance(endpoint, str):
        for label, pattern in ENDPOINT_SHAPES:
            if pattern.fullmatch(endpoint):
                return label
    return "unknown"


def decimal(value: object, label: str) -> str:
    require(type(value) in (str, int) and
            re.fullmatch(r"[1-9][0-9]*", str(value)) is not None, f"invalid {label}")
    return str(value)


def sha(value: object, label: str) -> str:
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None,
            f"invalid {label}")
    return value


def classify_gh_failure(raw: bytes) -> tuple[bool, str, int | None]:
    """Return only allowlisted diagnostics; never return gh's URLs or stderr."""
    # Classification itself is bounded independently of the existing stderr
    # file cap. An unrecognized/truncated diagnostic fails without a retry.
    if len(raw) > 65536:
        return False, "diagnostic-truncated", None
    if not raw.strip():
        # Blank stderr carries no evidence; distinguishing it from a filled
        # but unrecognized diagnostic keeps the failure categories finite.
        return False, "diagnostic-empty", None
    text = raw.lower()
    statuses = [int(match) for match in re.findall(rb"\bhttp(?:/[0-9]+(?:\.[0-9]+)?)?[ \t]+([1-5][0-9]{2})\b", text)]
    status = statuses[-1] if statuses else None
    permanent = [value for value in statuses if 400 <= value < 500 and value != 429]
    if permanent:
        return False, "http-permanent", permanent[-1]
    if any(marker in text for marker in (b"response too large", b"payload too large", b"request entity too large",
                                        b"response exceeded byte cap", b"maximum response size", b"response size limit")):
        return False, "response-size", status
    if any(marker in text for marker in (b"bad credentials", b"requires authentication", b"authentication required",
                                        b"authentication failed", b"invalid token", b"token expired", b"unauthorized",
                                        b"forbidden", b"permission denied", b"gh auth login", b"not logged in",
                                        b"not logged into", b"validation", b"invalid request", b"unknown flag",
                                        b"certificate signed by unknown authority", b"certificate verify failed",
                                        b"failed to verify certificate", b"certificate has expired")):
        return False, "auth-validation-or-certificate", status
    if status is not None:
        return (True, "http-transient", status) if status == 429 or status >= 500 else (False, "http-permanent", status)
    categories = (
        ("transport-reset", (b"connection reset by peer", b"http2: client connection lost",
                             b"server closed idle connection")),
        ("transport-timeout", (b"i/o timeout", b"tls handshake timeout", b"connection timed out",
                               b"context deadline exceeded")),
        ("transport-dns-temporary", (b"temporary failure in name resolution", b"server misbehaving",
                                     b"no such host", b"could not resolve host")),
        ("transport-refused", (b"connection refused",)),
        ("transport-http2", (b"http2: server sent goaway", b"http2: stream error")),
    )
    for category, markers in categories:
        if any(marker in text for marker in markers):
            return True, category, None
    if re.search(rb"(?:^|:[ \t]+)(?:unexpected )?eof(?:\r?\n|$)", text):
        return True, "transport-eof", None
    return False, "unclassified", None


def gh_failure(category: str, status: int | None, code: int | None, attempts: int,
               endpoint: object = None) -> InputError:
    # Every value is an internal category, number or finite endpoint label.
    # Do not add stderr/exception text: gh may include a signed redirect URL.
    http = str(status) if status is not None else "unknown"
    exit_code = str(code) if code is not None else "not-started"
    return InputError(f"GitHub API request failed (endpoint={endpoint_label(endpoint)}; "
                      f"category={category}; http={http}; exit={exit_code}; attempts={attempts}).")


def gh_to_file(endpoint: str, target: Path, maximum: int) -> None:
    """Retry only an exact idempotent GET within one 300-second budget."""
    deadline = time.monotonic() + 300
    last_status = last_code = None
    with target.open("xb") as output, tempfile.TemporaryFile() as errors:
        for attempt in range(1, 4):
            if time.monotonic() >= deadline:
                raise gh_failure("deadline", last_status, last_code, attempt - 1, endpoint)
            # Reuse the same descriptors, but never append or parse the failed
            # attempt's partial stdout/stderr as part of a later response.
            try:
                output.seek(0)
                output.truncate(0)
                errors.seek(0)
                errors.truncate(0)
            except OSError:
                raise gh_failure("local-io", last_status, last_code, attempt - 1, endpoint) from None
            if time.monotonic() >= deadline:
                raise gh_failure("deadline", last_status, last_code, attempt - 1, endpoint)
            last_status = None
            # gh 2.106+ CopyGuardedContent refuses ANSI-containing text even
            # when stdout is a file. Only the job-log GET opts into the
            # documented flag; its stdout is bound exclusively to the fresh
            # binary file and is never printed. The flag precedes the
            # --method/GET pair. Every other GET keeps the plain argv.
            command = ["gh", "api", "--method", "GET", endpoint]
            if endpoint_label(endpoint) == "job_logs":
                command = ["gh", "api", "--allow-escape-sequences", "--method", "GET", endpoint]
            try:
                process = subprocess.Popen(command, stdout=output, stderr=errors)
            except OSError:
                raise gh_failure("launch-error", None, None, attempt, endpoint) from None
            failure = None
            try:
                while True:
                    code = process.poll()
                    if os.fstat(output.fileno()).st_size > maximum or os.fstat(errors.fileno()).st_size > MAX_API_BYTES:
                        failure = "byte-cap"
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        failure = "deadline"
                        break
                    if code is not None:
                        break
                    time.sleep(min(0.1, remaining))
            except OSError:
                failure = "local-io"
            finally:
                try:
                    try:
                        if process.returncode is None:
                            # gh is our direct child. Kill a still-running fetch
                            # before reaping it or starting another attempt.
                            process.kill()
                    finally:
                        # Reap even when kill races with exit or reports an
                        # error. Never expose local exception text to callers.
                        process.wait()
                except OSError:
                    failure = failure or "local-io"
            last_code = process.returncode
            if failure is not None:
                raise gh_failure(failure, last_status, last_code, attempt, endpoint)
            if time.monotonic() >= deadline:
                raise gh_failure("deadline", None, last_code, attempt, endpoint)
            if last_code == 0:
                return
            if last_code < 0:
                raise gh_failure("process-signal", None, last_code, attempt, endpoint)
            if last_code != 1:
                # gh reserves exit 4 for authentication and exit 2 for cancel.
                # Only its generic request-failure exit is eligible for retry.
                category = "authentication" if last_code == 4 else "cli-exit"
                raise gh_failure(category, None, last_code, attempt, endpoint)
            try:
                errors.seek(0)
                retry, category, last_status = classify_gh_failure(errors.read(65537))
            except OSError:
                raise gh_failure("local-io", None, last_code, attempt, endpoint) from None
            if not retry or attempt == 3:
                raise gh_failure(category, last_status, last_code, attempt, endpoint)
            # Both sleeps and every subsequent launch share the original
            # deadline. No per-attempt timeout or retry on a cap/local error.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise gh_failure("deadline", last_status, last_code, attempt, endpoint)
            time.sleep(min(float(attempt), remaining))


def api(endpoint: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="gate-d-api-", dir=os.environ["RUNNER_TEMP"]) as scratch:
        target = Path(scratch) / "response.json"
        gh_to_file(f"repos/{REPOSITORY}/{endpoint}", target, MAX_API_BYTES)
        return strict_json(read_regular(target, maximum=MAX_API_BYTES, retain=True)[1], endpoint)


def authenticate_run(run: dict, run_id: str, attempt: int, checkout: str) -> dict:
    require(decimal(run.get("id"), "API run ID") == run_id and
            type(run.get("run_attempt")) is int and run["run_attempt"] == attempt,
            "API run/attempt differs from requested producer")
    require(run.get("repository", {}).get("full_name") == REPOSITORY, "wrong producer repository")
    sha(run.get("head_sha"), "API run head SHA")
    require(run.get("path") in (".github/workflows/app-installers.yml",
                                 ".github/workflows/android-link-input-diagnostic.yml"),
            "unexpected parent producer workflow")
    workflows = run.get("referenced_workflows")
    require(isinstance(workflows, list), "missing reusable workflow identity")
    prefix = f"{REPOSITORY}/.github/workflows/native-artifacts.yml@"
    native = [item for item in workflows if isinstance(item, dict) and
              isinstance(item.get("path"), str) and item["path"].startswith(prefix)]
    require(len(native) == 1 and native[0].get("sha") == checkout,
            "native reusable workflow does not bind actual checkout SHA")
    return native[0]


def successful_step(job: dict, name: str) -> dict:
    rows = [item for item in job.get("steps", []) if item.get("name") == name]
    require(len(rows) == 1 and rows[0].get("status") == "completed" and
            rows[0].get("conclusion") == "success", f"missing successful step: {name}")
    return rows[0]


def select_jobs(jobs: list[dict], run: dict, attempt: int) -> dict[str, dict]:
    result = {}
    ids = [decimal(job.get("id"), "job ID") for job in jobs]
    require(len(ids) == len(set(ids)), "duplicate API job ID")
    for abi in ABIS:
        matches = [job for job in jobs if isinstance(job.get("name"), str) and
                   re.search(r"(?:^| / )Android " + re.escape(abi) + r"$", job["name"])]
        require(len(matches) == 1, f"expected one native producer job: {abi}")
        job = matches[0]
        require(job.get("run_id") == run["id"] and
                type(job.get("run_attempt")) is int and job["run_attempt"] == attempt and
                job.get("head_sha") == run["head_sha"] and
                job.get("status") == "completed" and job.get("conclusion") == "success",
                f"native producer job is not a successful current-attempt job: {abi}")
        for name in ("Build and validate the native toolchain", "Package download", "Upload native package"):
            successful_step(job, name)
        result[abi] = job
    return result


def step_lines(log: str, step: dict) -> list[str]:
    start = datetime.fromisoformat(step["started_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(step["completed_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    result = []
    for line in log.splitlines():
        stamp, separator, text = line.partition(" ")
        if not separator:
            continue
        try:
            observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if observed.tzinfo is not None and start <= observed < end:
            result.append(text)
    require(bool(result), "authenticated job log omits requested step output")
    return result


def upload_step_lines(log: str, step: dict, name: str) -> list[str]:
    """Bind output to the named upload action, not overlapping API seconds.

    Jobs API step times have whole-second precision. Two adjacent uploads can
    therefore share both the completion/start second and a digest window.
    The runner's action configuration group provides the missing boundary.
    Keep the API interval as an independent check on the selected transaction.
    """
    start = datetime.fromisoformat(step["started_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(step["completed_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    rows = []
    for line in log.splitlines():
        stamp, separator, text = line.partition(" ")
        if not separator:
            continue
        try:
            observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if observed.tzinfo is not None:
            rows.append((observed, text))
    groups = [index for index, (_, text) in enumerate(rows) if text.startswith("##[group]")]
    selected = []
    for position, begin in enumerate(groups):
        stamp, header = rows[begin]
        if re.fullmatch(r"##\[group\]Run actions/upload-artifact@[0-9a-f]{40}", header) is None:
            continue
        limit = groups[position + 1] if position + 1 < len(groups) else len(rows)
        closed = [index for index in range(begin + 1, limit) if rows[index][1] == "##[endgroup]"]
        require(len(closed) == 1, "upload action configuration group is malformed")
        configuration = [text for _, text in rows[begin + 1:closed[0]]]
        names = [line[len("  name: "):] for line in configuration if line.startswith("  name: ")]
        if name not in names:
            continue
        require(names == [name] and configuration.count("with:") == 1,
                "upload action artifact name is ambiguous")
        require(start <= stamp < end, "named upload action is outside authenticated step")
        output = rows[closed[0] + 1:limit]
        # Lines after the action may describe the next step without a group.
        # Only the named action's authenticated timestamp interval is retained;
        # the following group has already ended this transaction exactly.
        selected.append([text for observed, text in output if start <= observed < end])
    require(len(selected) == 1 and bool(selected[0]),
            "authenticated log lacks one named upload action transaction")
    return selected[0]


def authenticate_log(log: str, job: dict, abi: str, checkout: str) -> dict:
    checkout_steps = [step for step in job.get("steps", []) if
                      step.get("name", "").startswith("Run actions/checkout@")]
    require(len(checkout_steps) == 1, "expected one checkout step")
    step = successful_step(job, checkout_steps[0]["name"])
    checkout_lines = step_lines(log, step)
    observed = []
    for index, line in enumerate(checkout_lines[:-1]):
        if re.fullmatch(r"\[command\].*[/\\]git log -1 --format=%H", line):
            observed.append(checkout_lines[index + 1])
    require(observed == [checkout], "producer checkout log differs from actual hosted checkout")
    name = f"qfli-native-android-{abi}"
    lines = upload_step_lines(log, successful_step(job, "Upload native package"), name)
    final, complete, digests = [], [], []
    for line in lines:
        match = re.fullmatch(r"Artifact " + re.escape(name) +
                            r" successfully finalized\. Artifact ID ([1-9][0-9]*)", line)
        if match:
            final.append(match[1])
        match = re.fullmatch(r"Artifact " + re.escape(name) +
                            r" has been successfully uploaded! Final size is ([1-9][0-9]*) bytes\. Artifact ID is ([1-9][0-9]*)", line)
        if match:
            complete.append((match[2], int(match[1])))
        match = re.fullmatch(r"SHA256 digest of uploaded artifact is ([0-9a-f]{64})", line)
        if match:
            digests.append(match[1])
    require(len(final) == len(complete) == len(digests) == 1 and final[0] == complete[0][0],
            "upload step lacks one unambiguous finalized artifact identity")
    return {"id": final[0], "name": name, "size": complete[0][1], "sha256": digests[0]}


def authenticate_artifact(artifact: dict, upload: dict, run: dict) -> dict:
    require(decimal(artifact.get("id"), "artifact ID") == upload["id"] and
            artifact.get("name") == upload["name"] and artifact.get("expired") is False,
            "artifact API identity differs from successful upload")
    require(type(artifact.get("size_in_bytes")) is int and
            0 < artifact["size_in_bytes"] == upload["size"] <= MAX_ARCHIVE_BYTES and
            artifact.get("digest") == "sha256:" + upload["sha256"],
            "artifact API digest/size differs from successful upload")
    workflow = artifact.get("workflow_run", {})
    require(workflow.get("id") == run["id"] and workflow.get("head_sha") == run["head_sha"],
            "artifact belongs to a different run/head")
    return upload


def unpack_outer(outer: Path, scratch: Path, abi: str) -> tuple[Path, dict]:
    filename = f"qfli-native-android-{abi}.tar.gz"
    with zipfile.ZipFile(outer) as archive:
        entries = zip_members(archive, maximum=MAX_ARCHIVE_BYTES)
        require(len(archive.infolist()) == 2 and
                {entry.filename for entry in entries} == {filename, filename + ".sha256"},
                "outer artifact must contain only the exact archive and checksum")
        checksum = archive.getinfo(filename + ".sha256")
        require(checksum.file_size <= 4096, "oversized inner archive checksum")
        raw = archive.read(checksum)
        match = re.fullmatch(rb"([0-9a-f]{64})  " + re.escape(filename.encode()) + rb"\n", raw)
        require(match is not None, "inner archive checksum names the wrong member")
        target = scratch / filename
        metadata = read_zip_member(archive, archive.getinfo(filename), target, maximum=MAX_ARCHIVE_BYTES)
        require(metadata["sha256"] == match[1].decode(), "inner archive checksum mismatch")
    return target, metadata


def extract_package(archive_path: Path, output: Path, abi: str) -> dict[str, dict]:
    require(not output.exists() and not output.is_symlink(), "package output must be fresh")
    no_symlink_path(output.parent, directory=True)
    output.mkdir()
    seen, regular, extracted = set(), set(), {}
    total = 0
    with gzip.open(archive_path, "rb") as decoded:
        with tarfile.open(fileobj=decoded, mode="r:") as archive:
            for entry in archive:
                name = relative_path(entry.name.rstrip("/") if entry.isdir() else entry.name)
                require(name not in seen and len(seen) < MAX_ENTRIES, "duplicate/excessive tar member")
                require(entry.isdir() or entry.isreg(), f"special/link tar member: {name}")
                require(not entry.issparse() and not entry.linkname and
                        set(entry.pax_headers) <= {"mtime", "atime", "ctime"},
                        f"unsupported tar sparse/path metadata: {name}")
                require(not any("/".join(name.split("/")[:index]) in regular
                                for index in range(1, len(name.split("/")))), "tar file/ancestor collision")
                require(0 <= entry.size <= MAX_FILE_BYTES, "tar member exceeds byte cap")
                total += entry.size
                require(total <= MAX_TOTAL_BYTES, "tar package exceeds total byte cap")
                seen.add(name)
                target = output / name
                if entry.isdir():
                    require(entry.size == 0, "nonempty tar directory")
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                require(not any(item.startswith(name + "/") for item in seen), "tar reverse ancestor collision")
                regular.add(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                digest, size = hashlib.sha256(), 0
                with archive.extractfile(entry) as source, target.open("xb") as destination:
                    while block := source.read(CHUNK):
                        size += len(block)
                        require(size <= entry.size, "tar expanded past declared extent")
                        digest.update(block)
                        destination.write(block)
                require(size == entry.size, "tar member shorter than declared extent")
                extracted[name] = {"path": name, "size": size, "sha256": digest.hexdigest()}
            decoded.seek(archive.offset)
            trailer = decoded.read((1 << 20) + 1)
            require(1024 <= len(trailer) <= 1 << 20 and not any(trailer),
                    "tar has missing terminators or unindexed trailing bytes")
    members = inspect_package(output, abi)
    require(members == extracted, "extracted package differs from original tar inventory")
    return members


def acquire(run_id: str, attempt: int, checkout: str, output: Path) -> dict:
    require(output.is_absolute() and not output.exists() and not output.is_symlink(),
            "output directory must be fresh and absolute")
    no_symlink_path(output.parent, directory=True)
    run = api(f"actions/runs/{run_id}/attempts/{attempt}")
    workflow = authenticate_run(run, run_id, attempt, checkout)
    jobs = []
    for page in range(1, 11):
        response = api(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page={page}")
        batch = response.get("jobs")
        require(isinstance(batch, list) and len(batch) <= 100, "invalid jobs API page")
        jobs.extend(batch)
        if len(batch) < 100:
            require(response.get("total_count") == len(jobs), "incomplete attempt job inventory")
            break
    else:
        raise InputError("attempt has too many jobs")
    selected = select_jobs(jobs, run, attempt)
    output.mkdir()
    (output / "packages").mkdir()
    (output / "evidence").mkdir()
    records = {}
    for abi, job in selected.items():
        root = output / "evidence" / abi
        root.mkdir()
        job_id = decimal(job["id"], "job ID")
        log_file = root / "job.log"
        gh_to_file(f"repos/{REPOSITORY}/actions/jobs/{job_id}/logs", log_file, MAX_LOG_BYTES)
        log_metadata, log_raw = read_regular(log_file, maximum=MAX_LOG_BYTES, retain=True)
        upload = authenticate_log(log_raw.decode("utf-8"), job, abi, checkout)
        artifact = api(f"actions/artifacts/{upload['id']}")
        authenticate_artifact(artifact, upload, run)
        outer = root / "artifact.zip"
        gh_to_file(f"repos/{REPOSITORY}/actions/artifacts/{upload['id']}/zip", outer, upload["size"])
        outer_identity, _ = read_regular(outer, maximum=MAX_ARCHIVE_BYTES)
        require(outer_identity == {key: upload[key] for key in ("size", "sha256")},
                "downloaded archive differs from authenticated API/log digest and size")
        inner, inner_identity = unpack_outer(outer, root, abi)
        package = output / "packages" / abi
        members = extract_package(inner, package, abi)
        manifest, producer = package_manifest(package, members, abi, checkout, run_id, attempt, job_id)
        require(manifest["packagerSha256"] == read_regular(REPO / "native/toolchain/package-ci-artifact.py")[0]["sha256"],
                "package was produced by different packager source")
        records[abi] = {"job": job, "jobLog": log_metadata, "artifact": artifact,
                        "upload": upload, "outerArchive": outer_identity, "innerArchive": inner_identity,
                        "producer": producer, "members": list(members.values())}
    record = {"schema": "gate-d-producer/1", "diagnosticOnly": True,
              "source": {"repository": REPOSITORY, "sha": checkout},
              "runId": run_id, "attempt": attempt, "apiHeadSha": run["head_sha"],
              "run": run, "referencedWorkflow": workflow,
              "abiJobs": {abi: str(selected[abi]["id"]) for abi in ABIS}, "abis": records,
              "nextUidVerified": False, "productionEligible": False}
    (output / "producer.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--attempt", required=True, type=int)
    parser.add_argument("--checkout-sha", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        run_id = decimal(args.run, "run ID")
        require(args.attempt > 0, "attempt must be positive")
        checkout = sha(args.checkout_sha, "checkout SHA")
        require(os.environ.get("GITHUB_ACTIONS") == "true" and
                os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted", "hosted Actions runner required")
        require(os.environ.get("GITHUB_REPOSITORY") == REPOSITORY and
                os.environ.get("GITHUB_RUN_ID") == run_id and
                os.environ.get("GITHUB_RUN_ATTEMPT") == str(args.attempt), "current runner run/attempt mismatch")
        actual = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=True,
                                capture_output=True, text=True).stdout.strip()
        require(actual == checkout == os.environ.get("GITHUB_SHA"),
                "actual checkout, requested SHA and GITHUB_SHA differ")
        acquire(run_id, args.attempt, checkout, args.output_dir)
        return 0
    except (InputError, OSError, ValueError, KeyError, TypeError, MemoryError, RecursionError,
            subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        print(f"Gate D acquisition rejected: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
