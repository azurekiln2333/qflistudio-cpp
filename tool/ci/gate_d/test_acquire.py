"""Hosted negative authentication and extraction cases; no network fixtures."""
from __future__ import annotations

import contextlib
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


class GhFetchTests(unittest.TestCase):
    """Exercise actual retry/supervision control flow without a network or child."""

    def setUp(self):
        self.reset_fetch()

    def reset_fetch(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / "response"
        self.endpoint = f"repos/{acquire.REPOSITORY}/actions/jobs/145373664031/logs"
        # The default endpoint is a job-log route, so its literal argv opts in.
        self.expected_command = ["gh", "api", "--allow-escape-sequences", "--method", "GET", self.endpoint]
        self.now = 1000.0
        self.commands = []
        self.processes = []
        self.starts = []
        self.sleeps = []
        self.scenarios = []
        self.seen_files = []

    def sleep(self, seconds):
        self.assertGreaterEqual(seconds, 0)
        self.assertLessEqual(self.now + seconds, 1300.0)
        self.sleeps.append(seconds)
        self.now += seconds

    def popen(self, command, *, stdout, stderr):
        self.commands.append(list(command))
        self.starts.append(self.now)
        self.assertLess(self.now, 1300.0)
        if self.processes:
            self.processes[-1].wait.assert_called_once_with()
        # Every retry must reuse, clear and rewind both files before launch.
        self.assertEqual((stdout.tell(), stderr.tell()), (0, 0))
        stdout.flush()
        stderr.flush()
        self.assertEqual(self.target.read_bytes(), b"")
        self.assertEqual(stderr.read(), b"")
        self.seen_files.append((stdout, stderr))
        scenario = self.scenarios[len(self.commands) - 1]
        stdout.write(scenario.get("stdout", b""))
        stdout.flush()
        stderr.write(scenario.get("stderr", b""))
        stderr.flush()
        process = mock.Mock()
        process.returncode = None
        completes = self.now + scenario.get("duration", 0)

        def poll():
            if scenario.get("poll_error"):
                raise OSError("https://signed.invalid/?token=poll-secret")
            if process.returncode is None and not scenario.get("hang") and self.now >= completes:
                # A child can write its last bytes immediately before exit.
                # The monitor must check caps even when poll reports completion.
                stdout.write(scenario.get("final_stdout", b""))
                stdout.flush()
                stderr.write(scenario.get("final_stderr", b""))
                stderr.flush()
                process.returncode = scenario.get("code", 0)
            return process.returncode

        def kill():
            process.returncode = -9
            if scenario.get("kill_error"):
                raise OSError("https://signed.invalid/?token=kill-secret")

        def wait():
            self.assertIsNotNone(process.returncode, "a running attempt must be killed before reap")
            if scenario.get("wait_error"):
                raise OSError("https://signed.invalid/?token=wait-secret")
            return process.returncode

        process.poll.side_effect = poll
        process.kill.side_effect = kill
        process.wait.side_effect = wait
        self.processes.append(process)
        return process

    def fetch(self, scenarios, *, maximum=4096, error_cap=None):
        self.scenarios = scenarios
        patches = [mock.patch.object(acquire.subprocess, "Popen", side_effect=self.popen),
                   mock.patch.object(acquire.time, "monotonic", side_effect=lambda: self.now),
                   mock.patch.object(acquire.time, "sleep", side_effect=self.sleep)]
        if error_cap is not None:
            patches.append(mock.patch.object(acquire, "MAX_API_BYTES", error_cap))
        # ExitStack enters only existing standard-library mocks, not a subprocess.
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            acquire.gh_to_file(self.endpoint, self.target, maximum)

    def use_endpoint(self, endpoint, *, escape):
        """Declare the endpoint and its exact expected argv independently."""
        prefix = ["gh", "api", "--allow-escape-sequences", "--method", "GET"] if escape else \
                 ["gh", "api", "--method", "GET"]
        self.endpoint = endpoint
        self.expected_command = prefix + [endpoint]

    def assert_exact_gets_and_reaped(self, count):
        self.assertEqual(self.commands, [self.expected_command] * count)
        self.assertEqual(len(self.processes), count)
        for process in self.processes:
            process.wait.assert_called_once_with()
        for stdout, stderr in self.seen_files[1:]:
            self.assertIs(stdout, self.seen_files[0][0])
            self.assertIs(stderr, self.seen_files[0][1])

    def test_partial_transient_output_is_replaced_not_appended_or_parsed(self):
        final = job_log().encode()
        for error in (b"gh: unavailable (HTTP 503)\n",
                      b'Get "https://signed.invalid/x?token=secret": unexpected EOF\n',
                      b"read tcp: connection reset by peer\n", b"gh: rate limited (HTTP 429)\n"):
            with self.subTest(error=error):
                self.reset_fetch()
                self.fetch([{"code": 1, "stdout": b"FAILED-PARTIAL-BYTES" * 200, "stderr": error},
                            {"stdout": final}])
                self.assertEqual(self.target.read_bytes(), final)
                upload = acquire.authenticate_log(self.target.read_text(), job_record("x86_64", 102), "x86_64", SOURCE)
                self.assertEqual(upload["id"], "55")
                self.assert_exact_gets_and_reaped(2)
                self.assertEqual(self.sleeps, [1.0])
                for process in self.processes:
                    process.kill.assert_not_called()

    def test_permanent_http_auth_validation_and_unknown_errors_are_not_retried(self):
        errors = [(b"gh: forbidden (HTTP 403)\n", "http-permanent", "403"),
                  (b"gh: auth required (HTTP 401)\n", "http-permanent", "401"),
                  (b"gh: not found (HTTP 404)\n", "http-permanent", "404"),
                  (b"gh: Validation Failed (HTTP 422)\n", "http-permanent", "422"),
                  (b"gh auth login required: connection reset by peer\n", "auth-validation-or-certificate", "unknown"),
                  (b"validation failed: unexpected EOF\n", "auth-validation-or-certificate", "unknown"),
                  (b"x509: certificate signed by unknown authority\n", "auth-validation-or-certificate", "unknown"),
                  (b"validation rejected while upstream HTTP 503\n", "auth-validation-or-certificate", "503"),
                  (b"invalid token: unexpected EOF\n", "auth-validation-or-certificate", "unknown"),
                  (b"response too large (HTTP 503)\n", "response-size", "503"),
                  (b"HTTP 302: unexpected EOF\n", "http-permanent", "302"),
                  (b"HTTP 200: connection reset by peer\n", "http-permanent", "200"),
                  (b"unknown failure\n", "unclassified", "unknown")]
        for raw, category, status in errors:
            with self.subTest(raw=raw):
                self.reset_fetch()
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}])
                self.assertIn("category=" + category, str(caught.exception))
                self.assertIn("http=" + status, str(caught.exception))
                self.assertIn("exit=1; attempts=1", str(caught.exception))
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_three_transient_attempts_are_bounded_with_original_endpoint(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "stdout": b"partial", "stderr": b"gh: bad gateway (HTTP 502)\n"}] * 3)
        self.assertIn("category=http-transient; http=502; exit=1; attempts=3", str(caught.exception))
        self.assert_exact_gets_and_reaped(3)
        self.assertEqual(self.sleeps, [1.0, 2.0])
        self.assertLessEqual(self.now, 1300)

    def test_third_attempt_success_clears_both_previous_responses(self):
        self.fetch([{"code": 1, "stdout": b"first partial" * 100, "stderr": b"HTTP 503\n" + b"x" * 1024},
                    {"code": 1, "stdout": b"second partial", "stderr": b"unexpected EOF\n"},
                    {"stdout": b"exact final bytes"}])
        self.assertEqual(self.target.read_bytes(), b"exact final bytes")
        self.assert_exact_gets_and_reaped(3)
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_deadline_during_backoff_does_not_launch_a_second_attempt(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "duration": 299.5, "stderr": b"gh: unavailable (HTTP 503)\n"}])
        self.assertIn("category=deadline", str(caught.exception))
        self.assertIn("attempts=1", str(caught.exception))
        self.assert_exact_gets_and_reaped(1)
        self.assertLessEqual(self.now, 1300)
        self.assertLessEqual(self.sleeps[-1], 1.0)

    def test_retry_does_not_reset_deadline_and_hung_child_is_killed_and_reaped(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "duration": 297, "stderr": b"dial tcp: i/o timeout\n"},
                        {"hang": True, "stdout": b"second partial"}])
        self.assertIn("category=deadline", str(caught.exception))
        self.assertIn("exit=-9; attempts=2", str(caught.exception))
        self.assert_exact_gets_and_reaped(2)
        self.processes[0].kill.assert_not_called()
        self.processes[1].kill.assert_called_once_with()
        self.assertLessEqual(self.now, 1300)
        self.assertLess(self.now - self.starts[1], 3)

    def test_exit_after_original_deadline_cannot_be_success(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"duration": 300.1, "stdout": b"late success"}])
        self.assertIn("category=deadline", str(caught.exception))
        self.assert_exact_gets_and_reaped(1)
        self.processes[0].kill.assert_called_once_with()

    def test_completed_child_at_deadline_cannot_be_success(self):
        with self.assertRaisesRegex(InputError, "category=deadline; http=unknown; exit=0; attempts=1"):
            self.fetch([{"duration": 300, "stdout": b"too late"}])
        self.assert_exact_gets_and_reaped(1)
        self.processes[0].kill.assert_not_called()

    def test_response_and_stderr_cap_breaches_never_retry_even_transient_exit(self):
        for channel in ("stdout", "stderr"):
            for running in (False, True):
                with self.subTest(channel=channel, running=running):
                    self.reset_fetch()
                    scenario = {"code": 1, "hang": running}
                    scenario[channel if running else "final_" + channel] = b"HTTP 503\n" + b"x" * 56
                    with self.assertRaises(InputError) as caught:
                        self.fetch([scenario], maximum=64, error_cap=64)
                    self.assertIn("category=byte-cap", str(caught.exception))
                    self.assert_exact_gets_and_reaped(1)
                    self.assertEqual(self.sleeps, [])
                    if running:
                        self.processes[0].kill.assert_called_once_with()
                    else:
                        self.processes[0].kill.assert_not_called()

    def test_zero_exit_still_checks_both_response_and_error_caps(self):
        for channel in ("stdout", "stderr"):
            with self.subTest(channel=channel):
                self.reset_fetch()
                with self.assertRaisesRegex(InputError, "category=byte-cap; http=unknown; exit=0; attempts=1"):
                    self.fetch([{"final_" + channel: b"x" * 65}], maximum=64, error_cap=64)
                self.assert_exact_gets_and_reaped(1)
                self.processes[0].kill.assert_not_called()

    def test_response_and_stderr_at_exact_caps_are_accepted(self):
        self.fetch([{"final_stdout": b"x" * 64, "final_stderr": b"y" * 64}], maximum=64, error_cap=64)
        self.assertEqual(self.target.read_bytes(), b"x" * 64)
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])

    def test_safe_final_diagnostic_never_contains_signed_urls_tokens_or_raw_stderr(self):
        secret = b'https://signed.invalid/logs?sig=TOPSECRET&token=ghs_sensitive'
        raw = b'Get "' + secret + b'": connection reset by peer\nAuthorization: Bearer abc-secret\n'
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "stderr": raw}] * 3)
        message = str(caught.exception)
        self.assertEqual(message, "GitHub API request failed (endpoint=job_logs; "
                                  "category=transport-reset; http=unknown; exit=1; attempts=3).")
        for text in ("TOPSECRET", "ghs_sensitive", "abc-secret", "Authorization", "https://", "signed.invalid",
                     self.endpoint, "145373664031", "logs?sig"):
            self.assertNotIn(text, message)
        self.assert_exact_gets_and_reaped(3)

    def test_terminal_http_and_unclassified_errors_keep_finite_endpoint_label(self):
        for endpoint, label, raw, category, status in (
                (f"repos/{acquire.REPOSITORY}/actions/jobs/145373664031/logs", "job_logs",
                 b'gh: request failure\n'
                 b'https://pipelines.actions.githubusercontent.com/secret?token=ghs_x\n', "unclassified", "unknown"),
                (f"repos/{acquire.REPOSITORY}/actions/artifacts/55", "artifact",
                 b'gh: Not Found (HTTP 404)\n'
                 b'{"message":"Not Found","documentation_url":"https://api.github.com/actions/artifacts/55"}\n',
                 "http-permanent", "404")):
            with self.subTest(endpoint=label):
                self.reset_fetch()
                self.use_endpoint(endpoint, escape=label == "job_logs")
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}])
                self.assertEqual(str(caught.exception),
                                 f"GitHub API request failed (endpoint={label}; category={category}; "
                                 f"http={status}; exit=1; attempts=1).")
                for text in ("ghs_x", "api.github.com", "documentation_url", endpoint, "55"):
                    self.assertNotIn(text, str(caught.exception))
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_retry_attempts_keep_original_finite_endpoint_label(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "stderr": b"connection reset by peer\n"}] * 3)
        self.assertEqual(str(caught.exception),
                         "GitHub API request failed (endpoint=job_logs; category=transport-reset; "
                         "http=unknown; exit=1; attempts=3).")
        self.assert_exact_gets_and_reaped(3)
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_unknown_terminal_errors_have_no_retry_and_sanitized_message(self):
        for raw in (b"unknown failure\n", b"gh: cannot parse response\n",
                    b'Get "https://signed.invalid/?token=ghs_x": malformed status\n'):
            with self.subTest(raw=raw):
                self.reset_fetch()
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}])
                message = str(caught.exception)
                self.assertEqual(message,
                                 "GitHub API request failed (endpoint=job_logs; category=unclassified; "
                                 "http=unknown; exit=1; attempts=1).")
                for text in ("ghs_x", "signed.invalid", "malformed status", "cannot parse", self.endpoint):
                    self.assertNotIn(text, message)
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_blank_stderr_is_diagnostic_empty_and_never_retried(self):
        for raw in (b"", b"\n", b" \t\r\n"):
            with self.subTest(raw=raw):
                self.reset_fetch()
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}])
                self.assertEqual(str(caught.exception),
                                 "GitHub API request failed (endpoint=job_logs; category=diagnostic-empty; "
                                 "http=unknown; exit=1; attempts=1).")
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_all_five_request_shapes_map_to_finite_labels_and_reject_other_text(self):
        shapes = ((f"repos/{acquire.REPOSITORY}/actions/runs/42/attempts/1", "run"),
                  (self.endpoint, "job_logs"),
                  (f"repos/{acquire.REPOSITORY}/actions/runs/42/attempts/1/jobs?per_page=100&page=3", "jobs"),
                  (f"repos/{acquire.REPOSITORY}/actions/artifacts/55", "artifact"),
                  (f"repos/{acquire.REPOSITORY}/actions/artifacts/55/zip", "artifact_zip"))
        for endpoint, label in shapes:
            with self.subTest(label=label):
                self.reset_fetch()
                self.use_endpoint(endpoint, escape=label == "job_logs")
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": b"unrecognized failure\n"}])
                message = str(caught.exception)
                self.assertEqual(message,
                                 f"GitHub API request failed (endpoint={label}; category=unclassified; "
                                 "http=unknown; exit=1; attempts=1).")
                for text in (endpoint, "145373664031", "/zip", "?per_page", "runs/42"):
                    self.assertNotIn(text, message)
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])
        for endpoint in ("", "https://signed.invalid/?token=ghs", "repos/x/../../../secret",
                         "repos/x/actions/jobs/1/logs?token=secret", "repos/x/actions/jobs/1\nsecret",
                         "repos/x/actions/jobs/1/logs ", "actions/artifacts/55",
                         "repos/other/repo/actions/artifacts/55",
                         f"repos/{acquire.REPOSITORY}/actions/artifacts/055",
                         "repos/x/actions/runs/42/attempts/1",
                         f"repos/{acquire.REPOSITORY}/actions/runs/42/attempts/1/jobs?per_page=100&page=0",
                         f"repos/{acquire.REPOSITORY}/actions/runs/42/attempts/1/jobs?per_page=100&page=3&x=1"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(acquire.endpoint_label(endpoint), "unknown")
                error = acquire.gh_failure("unclassified", None, 1, 1, endpoint)
                self.assertEqual(str(error), "GitHub API request failed (endpoint=unknown; category=unclassified; "
                                              "http=unknown; exit=1; attempts=1).")
                for text in ("secret", "https://"):
                    self.assertNotIn(text, str(error))

    def test_timeout_retry_attempts_keep_finite_endpoint_label_and_original_limits(self):
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "duration": 297, "stderr": b"dial tcp: i/o timeout\n"},
                        {"hang": True, "stdout": b"second partial"}])
        self.assertEqual(str(caught.exception),
                         "GitHub API request failed (endpoint=job_logs; category=deadline; "
                         "http=unknown; exit=-9; attempts=2).")
        self.assert_exact_gets_and_reaped(2)
        self.assertLessEqual(self.now, 1300.0)
        self.assertLess(self.now - self.starts[1], 3)

    def test_retry_attempts_keep_finite_endpoint_label_on_deadline_and_caps(self):
        with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=http-transient; http=502; "
                                    "exit=1; attempts=3"):
            self.fetch([{"code": 1, "stdout": b"partial", "stderr": b"gh: bad gateway (HTTP 502)\n"}] * 3)
        self.assert_exact_gets_and_reaped(3)
        self.assertEqual(self.sleeps, [1.0, 2.0])
        self.reset_fetch()
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "duration": 299.5, "stderr": b"gh: unavailable (HTTP 503)\n"}])
        self.assertEqual(str(caught.exception),
                         "GitHub API request failed (endpoint=job_logs; category=deadline; "
                         "http=503; exit=1; attempts=1).")
        self.assert_exact_gets_and_reaped(1)
        self.assertLessEqual(self.sleeps[-1], 1.0)
        self.reset_fetch()
        with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=byte-cap; http=unknown; "
                                    "exit=1; attempts=1"):
            self.fetch([{"code": 1, "final_stderr": b"x" * 65}], maximum=64, error_cap=64)
        self.assert_exact_gets_and_reaped(1)

    def test_dns_failures_are_retried_with_finite_category_and_no_leak(self):
        for raw in (b'dial tcp: lookup api.github.com: no such host\n',
                    b'Get "https://signed.invalid/?token=ghs_dns": dial tcp: lookup api.github.com: no such host\n',
                    b'Get "https://signed.invalid/?token=ghs_dns": could not resolve host: api.github.com\n'):
            with self.subTest(raw=raw):
                self.reset_fetch()
                final = job_log().encode()
                self.fetch([{"code": 1, "stdout": b"PARTIAL", "stderr": raw}, {"stdout": final}])
                self.assertEqual(self.target.read_bytes(), final)
                self.assert_exact_gets_and_reaped(2)
                self.assertEqual(self.sleeps, [1.0])
                self.reset_fetch()
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}] * 3)
                self.assertEqual(str(caught.exception),
                                 "GitHub API request failed (endpoint=job_logs; category=transport-dns-temporary; "
                                 "http=unknown; exit=1; attempts=3).")
                message = str(caught.exception)
                for text in ("signed.invalid", "ghs_dns", "api.github.com", "no such host", "resolve host"):
                    self.assertNotIn(text, message)
                self.assert_exact_gets_and_reaped(3)
                self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_dns_markers_keep_terminal_guards_and_http_priority(self):
        # 403 still wins over a DNS phrase, and terminal exits are never retried.
        with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=http-permanent; http=403"):
            self.fetch([{"code": 1, "stderr": b"forbidden HTTP 403: no such host\n"}])
        self.assert_exact_gets_and_reaped(1)
        self.reset_fetch()
        for code, category in ((4, "authentication"), (2, "cli-exit")):
            with self.subTest(code=code):
                self.reset_fetch()
                with self.assertRaisesRegex(InputError, f"endpoint=job_logs; category={category}; http=unknown; exit={code}; attempts=1"):
                    self.fetch([{"code": code, "stderr": b"no such host\n"}])
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])
        self.reset_fetch()
        with self.assertRaisesRegex(InputError, "category=diagnostic-truncated"):
            self.fetch([{"code": 1, "stderr": b"no such host\n" + b"x" * 65536}])
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])

    def test_log_failures_stay_unknown_terminal_without_retry(self):
        for raw in (b'gh: log redirect failed\n',
                    b'error: failed to copy log to destination: write error\n',
                    b'Get "https://pipelines.actions.githubusercontent.com": random failure\n'):
            with self.subTest(raw=raw):
                self.reset_fetch()
                with self.assertRaises(InputError) as caught:
                    self.fetch([{"code": 1, "stderr": raw}])
                self.assertEqual(str(caught.exception),
                                 "GitHub API request failed (endpoint=job_logs; category=unclassified; "
                                 "http=unknown; exit=1; attempts=1).")
                for text in ("pipelines.actions.githubusercontent.com", "write error", "https://"):
                    self.assertNotIn(text, str(caught.exception))
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_escape_sequences_flag_is_scoped_to_the_exact_job_log_route(self):
        repo = acquire.REPOSITORY
        plain = ["gh", "api", "--method", "GET"]
        opted = ["gh", "api", "--allow-escape-sequences", "--method", "GET"]
        cases = (
            (f"repos/{repo}/actions/jobs/155667016809/logs", opted),
            (f"repos/{repo}/actions/artifacts/55/zip", plain),
            (f"repos/{repo}/actions/runs/42/attempts/1", plain),
            (f"repos/{repo}/actions/runs/42/attempts/1/jobs?per_page=100&page=1", plain),
            (f"repos/{repo}/actions/artifacts/55", plain),
            ("https://signed.invalid/?token=ghs_x", plain),
            (f"repos/{repo}/actions/jobs/1/logs?token=secret", plain),
            (f"repos/{repo}/actions/jobs/1/zip", plain),
        )
        for endpoint, prefix in cases:
            with self.subTest(endpoint=endpoint):
                self.reset_fetch()
                self.use_endpoint(endpoint, escape=prefix is opted)
                self.scenarios = [{"code": 1, "stderr": b"the response contains terminal escape sequences\n"}]
                with mock.patch.object(acquire.subprocess, "Popen", side_effect=self.popen), \
                        mock.patch.object(acquire.time, "monotonic", side_effect=lambda: self.now), \
                        mock.patch.object(acquire.time, "sleep", side_effect=self.sleep):
                    with self.assertRaises(InputError):
                        acquire.gh_to_file(self.endpoint, self.target, 4096)
                self.assertEqual(self.commands, [prefix + [endpoint]])
                self.assertEqual(self.commands[0].index("--method") + 1, self.commands[0].index("GET"))

    def test_ansi_log_bytes_are_consumed_opaque_for_authentication(self):
        self.use_endpoint("repos/" + acquire.REPOSITORY + "/actions/jobs/145373664031/logs", escape=True)
        rows = job_log().splitlines(keepends=True)
        # Mirror a real runner log: ANSI-coloured command echo plus raw CR/NUL.
        rows.insert(2, "2026-12-04T00:00:01.0002000Z \x1b[36;1mset -euo pipefail\x1b[0m\r\x00\n")
        ansi_log = "".join(rows).encode("utf-8")
        self.scenarios = [{"stdout": ansi_log}]
        with mock.patch.object(acquire.subprocess, "Popen", side_effect=self.popen), \
                mock.patch.object(acquire.time, "monotonic", side_effect=lambda: self.now), \
                mock.patch.object(acquire.time, "sleep", side_effect=self.sleep):
            acquire.gh_to_file(self.endpoint, self.target, 4096)
        self.assertEqual(self.target.read_bytes(), ansi_log)
        self.assert_exact_gets_and_reaped(1)
        # Literal expectation, independent of the helper's own prefix choice.
        self.assertEqual(self.commands, [["gh", "api", "--allow-escape-sequences", "--method", "GET",
                                          "repos/" + acquire.REPOSITORY + "/actions/jobs/145373664031/logs"]])
        upload = acquire.authenticate_log(self.target.read_text(), job_record("x86_64", 102), "x86_64", SOURCE)
        self.assertEqual((upload["id"], upload["sha256"]), ("55", "b" * 64))

    def test_escape_sequence_refusal_is_terminal_unclassified_and_redacted(self):
        self.use_endpoint(f"repos/{acquire.REPOSITORY}/actions/jobs/155667016809/logs", escape=True)
        raw = (b'the response contains terminal escape sequences; pass --allow-escape-sequences '
               b'to output it anyway\nhttps://signed.invalid/?token=ghs_esc\n')
        with self.assertRaises(InputError) as caught:
            self.fetch([{"code": 1, "stderr": raw}])
        message = str(caught.exception)
        self.assertEqual(message,
                         "GitHub API request failed (endpoint=job_logs; category=unclassified; "
                         "http=unknown; exit=1; attempts=1).")
        for text in ("ghs_esc", "signed.invalid", "allow-escape-sequences", "terminal escape"):
            self.assertNotIn(text, message)
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])

    def test_http403_wins_over_transient_words_or_other_http_status(self):
        with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=http-permanent; http=403"):
            self.fetch([{"code": 1, "stderr": b"gh: forbidden (HTTP 403)\nupstream HTTP 503: unexpected EOF\n"}])
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])

    def test_launch_error_is_safe_and_not_retried(self):
        with mock.patch.object(acquire.subprocess, "Popen", side_effect=OSError("secret-token")) as popen:
            with self.assertRaises(InputError) as caught:
                acquire.gh_to_file(self.endpoint, self.target, 64)
        popen.assert_called_once()
        self.assertIn("endpoint=job_logs; category=launch-error; http=unknown; exit=not-started; attempts=1",
                      str(caught.exception))
        self.assertNotIn("secret-token", str(caught.exception))

    def test_http_statuses_and_transport_categories_are_recognized_without_raw_text(self):
        cases = [(b"gh: too many requests (HTTP 429)", "http-transient", 429),
                 (b"HTTP/1.1 500 Internal Server Error", "http-transient", 500),
                 (b"HTTP/2 503 Service Unavailable", "http-transient", 503),
                 (b"net/http: TLS handshake timeout", "transport-timeout", None),
                 (b"dial tcp: temporary failure in name resolution", "transport-dns-temporary", None),
                 (b"dial tcp: lookup api.github.com: no such host", "transport-dns-temporary", None),
                 (b"Get \"https://x.invalid\": could not resolve host: api.github.com", "transport-dns-temporary", None),
                 (b"http2: client connection lost", "transport-reset", None),
                 (b"http2: server sent GOAWAY and closed the connection", "transport-http2", None),
                 (b"http2: stream error: INTERNAL_ERROR", "transport-http2", None),
                 (b"dial tcp: connect: connection refused", "transport-refused", None),
                 (b'Get "https://example.invalid": EOF\n', "transport-eof", None)]
        for raw, category, status in cases:
            with self.subTest(raw=raw):
                self.assertEqual(acquire.classify_gh_failure(raw), (True, category, status))

    def test_signalled_child_is_not_retried_despite_transient_diagnostic(self):
        with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=process-signal; http=unknown; exit=-15; attempts=1"):
            self.fetch([{"code": -15, "stderr": b"upstream HTTP 503\n"}])
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])

    def test_authentication_cancel_and_other_cli_exits_never_retry(self):
        for code, category in ((4, "authentication"), (2, "cli-exit"), (7, "cli-exit")):
            with self.subTest(code=code):
                self.reset_fetch()
                with self.assertRaisesRegex(InputError, f"endpoint=job_logs; category={category}; http=unknown; exit={code}; attempts=1"):
                    self.fetch([{"code": code, "stderr": b"upstream HTTP 503: connection reset by peer\n"}])
                self.assert_exact_gets_and_reaped(1)
                self.assertEqual(self.sleeps, [])

    def test_local_monitor_io_failure_kills_and_reaps_without_unsafe_diagnostic(self):
        self.scenarios = [{"hang": True}]
        real_fstat = acquire.os.fstat

        def monitor_failure(fd):
            if self.processes:
                raise OSError("https://signed.invalid/?token=secret")
            return real_fstat(fd)

        with mock.patch.object(acquire.subprocess, "Popen", side_effect=self.popen), \
                mock.patch.object(acquire.time, "monotonic", side_effect=lambda: self.now), \
                mock.patch.object(acquire.os, "fstat", side_effect=monitor_failure):
            with self.assertRaises(InputError) as caught:
                acquire.gh_to_file(self.endpoint, self.target, 4096)
        self.assertIn("endpoint=job_logs; category=local-io; http=unknown; exit=-9; attempts=1", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))
        self.assert_exact_gets_and_reaped(1)
        self.processes[0].kill.assert_called_once_with()

    def test_poll_and_cleanup_io_failures_are_safe_reaped_and_not_retried(self):
        for error in ("poll_error", "kill_error", "wait_error"):
            with self.subTest(error=error):
                self.reset_fetch()
                scenario = {"poll_error": True, error: True}
                with self.assertRaises(InputError) as caught:
                    self.fetch([scenario])
                self.assertEqual(str(caught.exception), "GitHub API request failed (endpoint=job_logs; category=local-io; http=unknown; exit=-9; attempts=1).")
                self.assert_exact_gets_and_reaped(1)
                self.processes[0].kill.assert_called_once_with()
                self.assertEqual(self.sleeps, [])

    def test_expired_initial_deadline_does_not_launch_a_child(self):
        with mock.patch.object(acquire.subprocess, "Popen") as popen, \
                mock.patch.object(acquire.time, "monotonic", side_effect=[1000.0, 1300.0]):
            with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=deadline; http=unknown; exit=not-started; attempts=0"):
                acquire.gh_to_file(self.endpoint, self.target, 4096)
        popen.assert_not_called()

    def test_deadline_expired_while_preparing_files_does_not_launch_a_child(self):
        with mock.patch.object(acquire.subprocess, "Popen") as popen, \
                mock.patch.object(acquire.time, "monotonic", side_effect=[1000.0, 1000.0, 1300.0]):
            with self.assertRaisesRegex(InputError, "endpoint=job_logs; category=deadline; http=unknown; exit=not-started; attempts=0"):
                acquire.gh_to_file(self.endpoint, self.target, 4096)
        popen.assert_not_called()

    def test_failure_classification_is_bounded_and_ignores_unknown_suffix(self):
        retry, category, status = acquire.classify_gh_failure(b"x" * 65536 + b"HTTP 503")
        self.assertEqual((retry, category, status), (False, "diagnostic-truncated", None))

    def test_truncated_diagnostic_is_not_retried_even_with_transient_prefix(self):
        with self.assertRaisesRegex(InputError, "category=diagnostic-truncated"):
            self.fetch([{"code": 1, "stderr": b"HTTP 503\n" + b"x" * 65536}])
        self.assert_exact_gets_and_reaped(1)
        self.assertEqual(self.sleeps, [])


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
