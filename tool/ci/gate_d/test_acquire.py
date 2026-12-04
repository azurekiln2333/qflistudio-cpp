"""Hosted negative authentication and extraction cases; no network fixtures."""
from __future__ import annotations

import copy
import gzip
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

import acquire
from gate_d_input_package import InputError
from test_gate_d_input_package import SOURCE, digest, make_package


def run_record():
    return {"id": 42, "run_attempt": 1, "head_sha": "a" * 40, "status": "in_progress",
            "repository": {"full_name": acquire.REPOSITORY},
            "path": ".github/workflows/app-installers.yml",
            "referenced_workflows": [{"path": acquire.REPOSITORY +
                                       "/.github/workflows/native-artifacts.yml@" + SOURCE, "sha": SOURCE}]}


def job_record(abi, job_id):
    names = ["Run actions/checkout@" + "c" * 40, "Build and validate the native toolchain",
             "Package download", "Upload native package"]
    return {"id": job_id, "name": "Build native dependencies / Android " + abi,
            "run_id": 42, "run_attempt": 1, "head_sha": "a" * 40,
            "status": "completed", "conclusion": "success",
            "steps": [{"name": name, "status": "completed", "conclusion": "success",
                       "started_at": f"2026-12-04T00:0{index}:00Z",
                       "completed_at": f"2026-12-04T00:0{index}:30Z"}
                      for index, name in enumerate(names)]}


def job_log(abi="x86_64", checkout=SOURCE):
    name = "qfli-native-android-" + abi
    return (f"2026-12-04T00:00:01.0000000Z [command]/usr/bin/git log -1 --format=%H\n"
            f"2026-12-04T00:00:01.0001000Z {checkout}\n"
            f"2026-12-04T00:03:00.1000000Z ##[group]Run actions/upload-artifact@{'c' * 40}\n"
            f"2026-12-04T00:03:00.1001000Z with:\n"
            f"2026-12-04T00:03:00.1002000Z   name: {name}\n"
            f"2026-12-04T00:03:00.1003000Z ##[endgroup]\n"
            f"2026-12-04T00:03:01Z SHA256 digest of uploaded artifact is {'b' * 64}\n"
            f"2026-12-04T00:03:02Z Artifact {name} successfully finalized. Artifact ID 55\n"
            f"2026-12-04T00:03:03Z Artifact {name} has been successfully uploaded! Final size is 100 bytes. Artifact ID is 55\n")


class AuthenticationTests(unittest.TestCase):
    def test_in_progress_parent_and_distinct_checkout_sha_are_accepted(self):
        run = run_record()
        self.assertEqual(acquire.authenticate_run(run, "42", 1, SOURCE)["sha"], SOURCE)
        jobs = acquire.select_jobs([job_record(abi, index + 101) for index, abi in enumerate(acquire.ABIS)], run, 1)
        self.assertEqual(set(jobs), set(acquire.ABIS))
        upload = acquire.authenticate_log(job_log(), jobs["x86_64"], "x86_64", SOURCE)
        self.assertEqual(upload["id"], "55")
        self.assertEqual(upload["sha256"], "b" * 64)

    def test_run_or_reusable_workflow_identity_mismatch_rejects(self):
        for key, value in (("id", 43), ("run_attempt", 2), ("path", "unrelated.yml"),
                           ("repository", {"full_name": "different/repository"}), ("referenced_workflows", [])):
            run = run_record()
            run[key] = value
            with self.subTest(key=key), self.assertRaises(InputError):
                acquire.authenticate_run(run, "42", 1, SOURCE)
        with self.assertRaises(InputError):
            acquire.authenticate_run(run_record(), "42", 1, "a" * 40)

    def test_old_attempt_running_failed_duplicate_or_missing_native_job_rejects(self):
        for key, value in (("run_attempt", 2), ("run_attempt", True), ("run_id", 43),
                           ("head_sha", SOURCE), ("status", "in_progress"), ("conclusion", "failure")):
            jobs = [job_record(abi, index + 101) for index, abi in enumerate(acquire.ABIS)]
            jobs[0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(InputError):
                acquire.select_jobs(jobs, run_record(), 1)
        jobs = [job_record(abi, index + 101) for index, abi in enumerate(acquire.ABIS)]
        for bad in (jobs[:1], jobs + [copy.deepcopy(jobs[0])]):
            with self.assertRaises(InputError):
                acquire.select_jobs(bad, run_record(), 1)
        jobs[0]["steps"][-1]["conclusion"] = "skipped"
        with self.assertRaises(InputError):
            acquire.select_jobs(jobs, run_record(), 1)

    def test_checkout_log_must_match_actual_merge_not_api_head(self):
        with self.assertRaises(InputError):
            acquire.authenticate_log(job_log(checkout="a" * 40), job_record("x86_64", 102), "x86_64", SOURCE)

    def test_missing_ambiguous_cross_step_and_wrong_named_upload_reject(self):
        original = job_log()
        logs = [original.replace("Artifact ID is 55", "Artifact ID is 56"),
                original.replace("qfli-native-android-x86_64", "logs-android-x86_64"),
                original.replace("00:03:", "00:01:"),
                original + original.splitlines()[-1] + "\n",
                "\n".join(original.splitlines()[:-1])]
        for log in logs:
            with self.subTest(log=log), self.assertRaises(InputError):
                acquire.authenticate_log(log, job_record("x86_64", 102), "x86_64", SOURCE)

    def test_adjacent_upload_digest_in_same_api_second_is_not_native_digest(self):
        job = job_record("x86_64", 102)
        job["steps"][-1]["completed_at"] = "2026-12-04T00:03:03Z"
        following = (f"2026-12-04T00:03:03.1884304Z ##[group]Run actions/upload-artifact@{'c' * 40}\n"
                     "2026-12-04T00:03:03.1884500Z with:\n"
                     "2026-12-04T00:03:03.1884783Z   name: logs-android-x86_64\n"
                     "2026-12-04T00:03:03.1885000Z ##[endgroup]\n"
                     f"2026-12-04T00:03:03.6668689Z SHA256 digest of uploaded artifact is {'d' * 64}\n"
                     "2026-12-04T00:03:03.7000000Z Artifact logs-android-x86_64 successfully finalized. Artifact ID 56\n")
        upload = acquire.authenticate_log(job_log() + following, job, "x86_64", SOURCE)
        self.assertEqual((upload["id"], upload["sha256"]), ("55", "b" * 64))

    def test_previous_upload_digest_in_start_second_is_excluded(self):
        previous = (f"2026-12-04T00:03:00.0100000Z ##[group]Run actions/upload-artifact@{'c' * 40}\n"
                    "2026-12-04T00:03:00.0200000Z with:\n"
                    "2026-12-04T00:03:00.0300000Z   name: previous\n"
                    "2026-12-04T00:03:00.0400000Z ##[endgroup]\n"
                    f"2026-12-04T00:03:00.0500000Z SHA256 digest of uploaded artifact is {'d' * 64}\n")
        original = job_log()
        lines = original.splitlines(keepends=True)
        upload = acquire.authenticate_log("".join(lines[:2]) + previous + "".join(lines[2:]),
                                          job_record("x86_64", 102), "x86_64", SOURCE)
        self.assertEqual(upload["sha256"], "b" * 64)

    def test_upload_transaction_requires_unique_group_name_digest_and_end(self):
        original = job_log()
        rows = original.splitlines(keepends=True)
        variants = [original.replace("##[endgroup]", "missing-end"),
                    original.replace("with:\n", "without:\n"),
                    original.replace("  name: qfli-native", "  name: wrong-qfli-native"),
                    original + "".join(rows[2:]),
                    original + f"2026-12-04T00:03:04Z SHA256 digest of uploaded artifact is {'d' * 64}\n",
                    original.replace(rows[4], rows[4] + rows[4]),
                    original.replace(rows[2], "")]
        for log in variants:
            with self.subTest(log=log), self.assertRaises(InputError):
                acquire.authenticate_log(log, job_record("x86_64", 102), "x86_64", SOURCE)

    def test_exact_api_identity_digest_size_expiry_and_run_are_required(self):
        upload = acquire.authenticate_log(job_log(), job_record("x86_64", 102), "x86_64", SOURCE)
        artifact = {"id": 55, "name": upload["name"], "expired": False,
                    "size_in_bytes": 100, "digest": "sha256:" + "b" * 64,
                    "workflow_run": {"id": 42, "head_sha": "a" * 40}}
        self.assertEqual(acquire.authenticate_artifact(artifact, upload, run_record()), upload)
        for key, value in (("id", 56), ("name", "other"), ("expired", True),
                           ("size_in_bytes", 101), ("digest", "sha256:" + "c" * 64),
                           ("workflow_run", {"id": 42, "head_sha": SOURCE})):
            bad = {**artifact, key: value}
            with self.subTest(key=key), self.assertRaises(InputError):
                acquire.authenticate_artifact(bad, upload, run_record())


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def tar(self, rows):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for entry, content in rows:
                if isinstance(entry, str):
                    info = tarfile.TarInfo(entry)
                    info.size = len(content)
                else:
                    info = entry
                archive.addfile(info, io.BytesIO(content))
        return raw.getvalue()

    def extract(self, raw, ordinal):
        archive = self.root / f"{ordinal}.tar.gz"
        archive.write_bytes(gzip.compress(raw))
        return acquire.extract_package(archive, self.root / f"out-{ordinal}", "x86_64")

    def valid_tar(self):
        return self.tar([("value", b"data"), ("SHA256SUMS-x86_64", (digest(b"data") + "  value\n").encode())])

    def test_valid_tar_hashes_and_exact_inventory(self):
        result = self.extract(self.valid_tar(), "valid")
        self.assertEqual(result["value"]["sha256"], digest(b"data"))
        self.assertEqual((self.root / "out-valid/value").read_bytes(), b"data")

    def test_real_producer_tar_layout_with_pax_timestamps(self):
        source = make_package(self.root / "source", "x86_64")
        path = self.root / "producer.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for item in sorted(source.iterdir()):
                archive.add(item, arcname=item.name)
        members = acquire.extract_package(path, self.root / "unpacked", "x86_64")
        self.assertIn("manifests/build-x86_64.json", members)

    def test_tar_traversal_duplicate_links_and_collisions_reject(self):
        cases = [[("../escape", b"x")], [("value", b"x"), ("value", b"y")],
                 [("a", b"x"), ("a/b", b"y")], [("a/b", b"x"), ("a", b"y")]]
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            item = tarfile.TarInfo("special")
            item.type = kind
            item.linkname = "value" if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE) else ""
            cases.append([(item, b"")])
        for index, rows in enumerate(cases):
            with self.subTest(index=index), self.assertRaises((InputError, OSError)):
                self.extract(self.tar(rows), index)

    def test_tar_checksum_missing_changed_extra_and_trailing_payload_reject(self):
        checksum = (digest(b"data") + "  value\n").encode()
        for index, rows in enumerate(([("value", b"data")],
                                      [("value", b"wrong"), ("SHA256SUMS-x86_64", checksum)],
                                      [("value", b"data"), ("extra", b"x"), ("SHA256SUMS-x86_64", checksum)])):
            with self.subTest(index=index), self.assertRaises(InputError):
                self.extract(self.tar(rows), index)
        with self.assertRaises(InputError):
            self.extract(self.valid_tar() + b"hidden trailing data", "trailing")

    def test_outer_requires_exact_names_hash_and_member_inventory(self):
        name = "qfli-native-android-x86_64.tar.gz"
        inner = gzip.compress(self.valid_tar())
        valid = [(name, inner), (name + ".sha256", (digest(inner) + "  " + name + "\n").encode())]
        for index, rows in enumerate((valid, valid + [("extra", b"x")], valid[:1],
                                      [(name, inner + b"corrupt"), valid[1]])):
            outer = self.root / f"outer-{index}.zip"
            with zipfile.ZipFile(outer, "w") as archive:
                for filename, content in rows:
                    archive.writestr(filename, content)
            destination = self.root / f"inner-{index}"
            destination.mkdir()
            if index == 0:
                extracted, record = acquire.unpack_outer(outer, destination, "x86_64")
                self.assertEqual(extracted.read_bytes(), inner)
                self.assertEqual(record["sha256"], digest(inner))
            else:
                with self.assertRaises(InputError):
                    acquire.unpack_outer(outer, destination, "x86_64")

    def test_complete_acquisition_preserves_binding_and_rejects_changed_download(self):
        jobs = [job_record(abi, index + 101) for index, abi in enumerate(acquire.ABIS)]
        documents = {"actions/runs/42/attempts/1": run_record(),
                     "actions/runs/42/attempts/1/jobs?per_page=100&page=1": {"total_count": 2, "jobs": jobs}}
        responses = {}
        for index, abi in enumerate(acquire.ABIS):
            package = make_package(self.root / (abi + "-source"), abi)
            inner_bytes = io.BytesIO()
            with tarfile.open(fileobj=inner_bytes, mode="w:gz") as archive:
                for path in sorted(package.iterdir()):
                    archive.add(path, arcname=path.name)
            inner = inner_bytes.getvalue()
            filename = f"qfli-native-android-{abi}.tar.gz"
            outer_bytes = io.BytesIO()
            with zipfile.ZipFile(outer_bytes, "w") as archive:
                archive.writestr(filename, inner)
                archive.writestr(filename + ".sha256", digest(inner) + "  " + filename + "\n")
            outer = outer_bytes.getvalue()
            artifact_id = str(55 + index)
            log = job_log(abi).replace("b" * 64, digest(outer)).replace("100 bytes", f"{len(outer)} bytes")
            log = log.replace("Artifact ID 55", "Artifact ID " + artifact_id).replace("Artifact ID is 55", "Artifact ID is " + artifact_id)
            documents[f"actions/artifacts/{artifact_id}"] = {
                "id": int(artifact_id), "name": f"qfli-native-android-{abi}", "expired": False,
                "size_in_bytes": len(outer), "digest": "sha256:" + digest(outer),
                "workflow_run": {"id": 42, "head_sha": "a" * 40}}
            responses[f"repos/{acquire.REPOSITORY}/actions/jobs/{101 + index}/logs"] = log.encode()
            responses[f"repos/{acquire.REPOSITORY}/actions/artifacts/{artifact_id}/zip"] = outer
        def fetch(endpoint, target, maximum):
            self.assertIn(endpoint, responses)
            target.write_bytes(responses[endpoint])
        with mock.patch.object(acquire, "api", side_effect=lambda endpoint: documents[endpoint]), \
                mock.patch.object(acquire, "gh_to_file", side_effect=fetch):
            result = acquire.acquire("42", 1, SOURCE, self.root / "acquired")
            self.assertEqual(result["abiJobs"], {"arm64-v8a": "101", "x86_64": "102"})
            self.assertEqual(result["apiHeadSha"], "a" * 40)
            self.assertEqual(result["source"]["sha"], SOURCE)
            self.assertTrue((self.root / "acquired/packages/x86_64/SHA256SUMS-x86_64").is_file())
            endpoint = f"repos/{acquire.REPOSITORY}/actions/artifacts/55/zip"
            responses[endpoint] += b"changed download"
            with self.assertRaisesRegex(InputError, "downloaded archive differs"):
                acquire.acquire("42", 1, SOURCE, self.root / "tampered")


if __name__ == "__main__":
    unittest.main()
