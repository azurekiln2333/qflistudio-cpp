package com.azurekiln.qfli.cpp.linkdiagnostic;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.os.SystemClock;
import android.system.Os;
import android.system.StructStat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Synthetic reducer regressions on Android. No fixture is executed or used as a device receipt. */
final class TraceEvidenceRegression {
    private static final String SCHEMA = "gate-d-trace-evidence-regression/1";
    private static final String ROOT = "trace-evidence-regression/";
    private static final long ROOT_PID = 4242, HELPER_PID = 4250, CLANG_PID = 5000, LLD_PID = 5001;
    private static final long LINKER_BIAS = 0x70000000L;
    private static final String LINKER = "/apex/com.android.runtime/bin/linker64";
    private static final String[] ENTRYPOINTS = {"__loader_dlopen", "__loader_android_dlopen_ext"};
    private static final String[] LIBRARIES = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libc++_shared.so"};
    private static final String[] INSTALLED = {"libqfli_link_crtbegin.so", "libqfli_link_crtend.so",
            "libqfli_link_stub_libc.so", "libqfli_link_stub_libm.so", "libqfli_link_stub_libdl.so"};
    private static final String[] ORIGINALS = {"crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so", "libdl.so"};
    private static final String[] OTHER_CASES = {"missing-rx", "unsafe-x", "unsafe-wx", "unsafe-rwx",
            "unapproved-runtime", "no-loader-arm", "bad-loader-pc", "unsafe-then-malformed", "private-fd-identity"};
    private static final int EXPECTED_TESTS = 28;

    private TraceEvidenceRegression() {}

    static void run(Instrumentation instrumentation, Context context, Bundle arguments) {
        String challenge = arguments.getString("regressionChallenge", "");
        String relative = ROOT + challenge + "/report.json";
        String status = "failed";
        JSONArray tests = new JSONArray();
        JSONArray errors = new JSONArray();
        JSONObject report = new JSONObject();
        File root = null;
        int passed = 0;
        long started = SystemClock.elapsedRealtime();
        try {
            DiagnosticFiles.require(challenge.matches("[0-9a-f]{32}"), "Invalid regression challenge");
            root = DiagnosticFiles.child(context.getFilesDir().getCanonicalFile(), ROOT + challenge);
            DiagnosticFiles.freshDirectory(root);
            report.put("schema", SCHEMA).put("challenge", challenge).put("diagnosticOnly", true)
                    .put("syntheticFixtures", true).put("nativeExecution", false)
                    .put("nextUidVerified", false).put("productionEligible", false)
                    .put("scope", "Android TraceEvidence.verify regressions with synthetic traces and private files only")
                    .put("runtime", new JSONObject().put("uid", Process.myUid()).put("api", Build.VERSION.SDK_INT))
                    .put("tests", tests).put("errors", errors);
            for (String variant : new String[]{"baseline", "mapped"}) {
                List<String> names = new ArrayList<>();
                for (int index = 0; index < INSTALLED.length; index++) names.add("positive-" + index);
                names.addAll(Arrays.asList(OTHER_CASES));
                for (String name : names) {
                    JSONObject test = new JSONObject().put("id", variant + "-" + name).put("passed", false);
                    tests.put(test);
                    try {
                        DiagnosticFiles.require(SystemClock.elapsedRealtime() - started < 60000,
                                "Java regression suite exceeded its 60-second budget");
                        runCase(root, variant, name, test);
                        test.put("passed", true);
                        passed++;
                    } catch (Throwable error) {
                        String message = error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage());
                        test.put("error", message);
                        errors.put(test.getString("id") + ": " + message);
                    }
                }
            }
            status = passed == EXPECTED_TESTS && tests.length() == EXPECTED_TESTS && errors.length() == 0
                    ? "passed" : "failed";
        } catch (Throwable error) {
            errors.put(error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage()));
        } finally {
            try {
                report.put("status", status).put("passed", passed).put("total", tests.length())
                        .put("durationMs", SystemClock.elapsedRealtime() - started);
                if (root != null) DiagnosticFiles.writeJson(new File(root, "report.json"), report);
            } catch (Throwable error) {
                status = "failed";
            }
            Bundle result = new Bundle();
            result.putString("schema", SCHEMA);
            result.putString("status", status);
            result.putString("report", "files/" + relative);
            result.putString("challenge", challenge);
            instrumentation.finish("passed".equals(status) ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
        }
    }

    private static void runCase(File root, String variant, String name, JSONObject test) throws Exception {
        int inputIndex = name.startsWith("positive-") ? Integer.parseInt(name.substring(9)) : 2;
        Fixture fixture = new Fixture(root, variant + "-" + name, variant, inputIndex);
        JSONObject trace = completeTrace(fixture);
        JSONArray events = trace.getJSONArray("events");
        boolean positive = name.startsWith("positive-");
        boolean unsafe = false;
        String expectedError = "";
        if (name.equals("missing-rx")) {
            events = omit(events, "map", HELPER_PID, "file", "/system/lib64/liblog.so", "protection", 5);
            expectedError = "Approved runtime RX mappings are missing";
        } else if (name.startsWith("unsafe-") && !name.equals("unsafe-then-malformed")) {
            int protection = name.equals("unsafe-x") ? 4 : name.equals("unsafe-wx") ? 6 : 7;
            find(events, "map", HELPER_PID, "file", "/system/lib64/liblog.so", "protection", 5)
                    .put("protection", protection);
            unsafe = true;
            expectedError = "Approved runtime mapping is not exact RX";
        } else if (name.equals("unapproved-runtime")) {
            File unapproved = fixture.file("unapproved/liblog.so");
            find(events, "map", HELPER_PID, "file", "/system/lib64/liblog.so", "protection", 5)
                    .put("file", unapproved.getAbsolutePath());
            unsafe = true;
            expectedError = "Runtime library mapped from an unapproved file";
        } else if (name.equals("no-loader-arm")) {
            events = omit(events, "loader-arm", HELPER_PID, "reason", "newborn", null, 0);
            expectedError = "Load request has no live armed loader entrypoint";
        } else if (name.equals("bad-loader-pc")) {
            find(events, "load-request", HELPER_PID, "entrypoint", ENTRYPOINTS[0], null, 0)
                    .put("pc", LINKER_BIAS + 4097);
            expectedError = "Load request PC differs from its armed slot";
        } else if (name.equals("unsafe-then-malformed") || name.equals("private-fd-identity")) {
            JSONObject request;
            if (name.equals("private-fd-identity")) {
                File alias = new File(fixture.root, "innocent-fd-alias.bin");
                Os.link(fixture.consumed.getAbsolutePath(), alias.getAbsolutePath());
                StructStat stat = Os.stat(alias.getAbsolutePath());
                JSONObject info = extinfo().put("pointer", 0x12342000L).put("isNull", false).put("flags", 0x10L)
                        .put("libraryFd", 9).put("libraryFdPath", alias.getAbsolutePath())
                        .put("libraryFdDeviceMajor", ((stat.st_dev >>> 8) & 0xfffL) | ((stat.st_dev >>> 32) & 0xfffff000L))
                        .put("libraryFdDeviceMinor", (stat.st_dev & 0xffL) | ((stat.st_dev >>> 12) & 0xffffff00L))
                        .put("libraryFdInode", stat.st_ino);
                request = loadRequest("libc.so", true).put("extinfo", info);
                expectedError = "Private link input FD identity used in observed loader request";
            } else {
                request = loadRequest(INSTALLED[4], false);
                expectedError = "Private link input named in observed loader request";
            }
            events = insert(events, 5, request);
            if (name.equals("unsafe-then-malformed")) events.put(new JSONObject().put("kind", "map").put("pid", ROOT_PID));
            unsafe = true;
        }
        trace.put("events", resequence(events));
        File traceFile = new File(fixture.root, "synthetic-trace.json");
        DiagnosticFiles.writeJson(traceFile, trace);
        JSONObject parsed = DiagnosticFiles.json(DiagnosticFiles.readFile(traceFile, 1024 * 1024));
        JSONArray errors = new JSONArray();
        JSONObject observation = new JSONObject();
        boolean complete = TraceEvidence.verify(parsed, fixture.request, fixture.driver, fixture.natives,
                Process.myUid(), Build.VERSION.SDK_INT, fixture.pageSize, variant, fixture.linkInputs, errors, observation);
        test.put("trace", fixture.root.getName() + "/synthetic-trace.json").put("errors", errors)
                .put("observation", observation).put("complete", complete)
                .put("reducedStatus", observation.optBoolean("traceViolation", false) ? "failed"
                        : complete ? "passed" : "inconclusive");
        check(complete == positive, "Unexpected reducer completeness");
        check(observation.getBoolean("nativeComplete") == positive, "nativeComplete disagrees with return value");
        check(observation.optBoolean("traceViolation", false) == unsafe, "Unsafe classification differs");
        check(!observation.optBoolean("cleanupIncomplete", false), "Fixture lost a terminal lifecycle");
        JSONArray consumed = observation.getJSONArray("observedLinkInputs");
        check(consumed.length() == 1 && fixture.consumed.getAbsolutePath().equals(consumed.getString(0)),
                "Reducer must report exactly the one consumed input, not all five");
        sameNames(observation.getJSONArray("observedHelperRequests"), LIBRARIES,
                name.equals("no-loader-arm") ? 0 : name.equals("bad-loader-pc") ? 4 : 5);
        if (positive) {
            check(errors.length() == 0, "Valid full fixture produced a reducer error");
            sameNames(observation.getJSONArray("observedLibraryNames"), LIBRARIES, 5);
        } else {
            check(contains(errors, expectedError), "Expected reducer diagnostic was not observed: " + expectedError);
            if (name.equals("missing-rx")) {
                check(!contains(observation.getJSONArray("observedLibraryNames"), "liblog.so"),
                        "R/RW maps must not satisfy the RX runtime closure");
            }
            if (name.equals("unsafe-then-malformed")) {
                check(contains(errors, "Native event"), "Malformed suffix must also be rejected");
                check("failed".equals(test.getString("reducedStatus")), "Malformed suffix erased observed failure");
            }
        }
    }

    private static JSONObject completeTrace(Fixture fixture) throws Exception {
        JSONArray events = new JSONArray();
        arm(events, ROOT_PID, "initial-root");
        events.put(process(HELPER_PID, ROOT_PID, "diagnostic-resolution"));
        arm(events, HELPER_PID, "newborn");
        for (int index = 0; index < LIBRARIES.length; index++) {
            String library = LIBRARIES[index];
            String path = library.equals("libc++_shared.so") ? new File(fixture.natives, library).getAbsolutePath()
                    : "/system/lib64/" + library;
            events.put(loadRequest(library.equals("libc++_shared.so") ? path : library, (index & 1) != 0));
            for (int protection : new int[]{1, 3, 5}) {
                events.put(mapping(HELPER_PID, path, protection, "mmap-syscall-exit",
                        0x60000000L + index * 0x10000L + protection * 4096L, 4096));
            }
        }
        events.put(exit(HELPER_PID));
        events.put(exec(ROOT_PID, fixture.driver, new JSONArray().put(fixture.driver.getAbsolutePath())
                .put("--qfli-request").put(fixture.request.getAbsolutePath())));
        arm(events, ROOT_PID, "exec");
        for (long pid : new long[]{CLANG_PID, LLD_PID}) {
            long parent = pid == CLANG_PID ? ROOT_PID : CLANG_PID;
            File executable = new File(fixture.natives, pid == CLANG_PID ? "libqfli_clang.so" : "libqfli-ld.lld-.so");
            events.put(process(pid, parent, "fixture-descendant"));
            arm(events, pid, "newborn");
            events.put(exec(pid, executable, new JSONArray().put(executable.getAbsolutePath())));
            arm(events, pid, "exec");
        }
        events.put(mapping(LLD_PID, fixture.consumed.getAbsolutePath(), 1, "mmap-syscall-exit", 0x62000000L, 4096));
        events.put(event(LLD_PID, "linker-read").put("path", fixture.consumed.getAbsolutePath())
                .put("bytes", 64).put("offset", 0).put("access", "pread"));
        for (long pid : new long[]{LLD_PID, CLANG_PID, ROOT_PID}) events.put(exit(pid));
        return new JSONObject().put("schema", "gate-d-load-trace/2").put("diagnosticOnly", true)
                .put("variant", fixture.variant).put("process", new JSONObject().put("pid", ROOT_PID)
                        .put("uid", Process.myUid()).put("api", Build.VERSION.SDK_INT).put("pageSize", fixture.pageSize))
                .put("events", events).put("coverage", new JSONObject().put("exec", true).put("load", true)
                        .put("descendants", true).put("reads", true).put("mechanism", "ptrace-syscall+hardware-loader-entry")
                        .put("loadScope", "__loader_dlopen+__loader_android_dlopen_ext"))
                .put("complete", true).put("incompleteReason", JSONObject.NULL).put("reasons", new JSONArray());
    }

    private static JSONObject event(long pid, String kind) throws Exception {
        return new JSONObject().put("pid", pid).put("kind", kind);
    }

    private static JSONObject process(long pid, long parent, String purpose) throws Exception {
        return event(pid, "process").put("parentPid", parent).put("purpose", purpose);
    }

    private static JSONObject exit(long pid) throws Exception {
        return event(pid, "exit").put("code", 0).put("signal", 0);
    }

    private static JSONObject exec(long pid, File executable, JSONArray argv) throws Exception {
        return event(pid, "exec").put("path", executable.getAbsolutePath()).put("argv", argv);
    }

    private static JSONObject mapping(long pid, String path, int protection, String source, long address, long length) throws Exception {
        return event(pid, "map").put("file", path).put("address", address).put("length", length)
                .put("offset", 0).put("protection", protection).put("source", source);
    }

    private static void arm(JSONArray events, long pid, String reason) throws Exception {
        String source = reason.equals("initial-root") ? "stopped-initial-root"
                : reason.equals("newborn") ? "stopped-fork-inheritance" : "stopped-exec";
        events.put(mapping(pid, LINKER, 5, source, LINKER_BIAS, 0x10000));
        JSONArray slots = new JSONArray();
        for (int index = 0; index < ENTRYPOINTS.length; index++) {
            slots.put(new JSONObject().put("slot", index).put("entrypoint", ENTRYPOINTS[index])
                    .put("address", LINKER_BIAS + (index + 1) * 4096L));
        }
        events.put(event(pid, "loader-arm").put("reason", reason).put("dr7", 5)
                .put("linker", new JSONObject().put("path", LINKER).put("loadBias", LINKER_BIAS)
                        .put("size", 1024 * 1024).put("inode", 12345).put("deviceMajor", 7).put("deviceMinor", 1)
                        .put("buildId", DiagnosticFiles.hex(new byte[20]))
                        .put("sha256", DiagnosticFiles.hex(new byte[32]))).put("slots", slots));
    }

    private static JSONObject loadRequest(String filename, boolean android) throws Exception {
        int slot = android ? 1 : 0;
        return event(HELPER_PID, "load-request").put("entrypoint", ENTRYPOINTS[slot])
                .put("pc", LINKER_BIAS + (slot + 1) * 4096L).put("filename", new JSONObject()
                        .put("pointer", 0x12340000L).put("isNull", false).put("terminated", true)
                        .put("bytesHex", DiagnosticFiles.hex(filename.getBytes(StandardCharsets.UTF_8)))
                        .put("readError", JSONObject.NULL))
                .put("flags", 2).put("caller", 0x12341000L).put("callerReadError", JSONObject.NULL)
                .put("extinfo", android ? extinfo() : JSONObject.NULL);
    }

    private static JSONObject extinfo() throws Exception {
        JSONObject info = new JSONObject().put("pointer", 0).put("isNull", true);
        for (String key : new String[]{"flags", "flagsReadError", "libraryFd", "libraryFdReadError",
                "libraryFdPath", "libraryFdDeviceMajor", "libraryFdDeviceMinor", "libraryFdInode",
                "libraryFdIdentityError", "libraryFdOffset", "libraryFdOffsetReadError"}) info.put(key, JSONObject.NULL);
        return info;
    }

    private static JSONArray resequence(JSONArray events) throws Exception {
        for (int index = 0; index < events.length(); index++) events.getJSONObject(index).put("seq", index).put("observed", true);
        return events;
    }

    private static JSONObject find(JSONArray events, String kind, long pid, String field, String value,
            String numberField, int number) throws Exception {
        for (int index = 0; index < events.length(); index++) {
            JSONObject event = events.getJSONObject(index);
            if (kind.equals(event.getString("kind")) && event.getLong("pid") == pid
                    && value.equals(event.optString(field)) && (numberField == null || event.getInt(numberField) == number)) return event;
        }
        throw new IllegalStateException("Fixture event is absent: " + kind + "/" + value);
    }

    private static JSONArray omit(JSONArray events, String kind, long pid, String field, String value,
            String numberField, int number) throws Exception {
        JSONObject removed = find(events, kind, pid, field, value, numberField, number);
        JSONArray output = new JSONArray();
        for (int index = 0; index < events.length(); index++) if (events.getJSONObject(index) != removed) output.put(events.getJSONObject(index));
        return output;
    }

    private static JSONArray insert(JSONArray events, int at, JSONObject event) throws Exception {
        JSONArray output = new JSONArray();
        for (int index = 0; index < events.length(); index++) {
            if (index == at) output.put(event);
            output.put(events.getJSONObject(index));
        }
        return output;
    }

    private static boolean contains(JSONArray values, String fragment) throws Exception {
        for (int index = 0; index < values.length(); index++) if (values.getString(index).contains(fragment)) return true;
        return false;
    }

    private static void sameNames(JSONArray actual, String[] expected, int length) throws Exception {
        check(actual.length() == length, "Unexpected observed runtime/request count");
        for (int index = 0; index < actual.length(); index++) {
            check(Arrays.asList(expected).contains(actual.getString(index)), "Unexpected observed runtime/request name");
        }
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static final class Fixture {
        final File root, natives, request, driver, consumed;
        final String variant;
        final long pageSize;
        final Map<String, File> linkInputs = new LinkedHashMap<>();

        Fixture(File parent, String name, String variant, int inputIndex) throws Exception {
            this.variant = variant;
            root = DiagnosticFiles.child(parent, name);
            DiagnosticFiles.freshDirectory(root);
            natives = DiagnosticFiles.child(root, "synthetic-natives");
            DiagnosticFiles.freshDirectory(natives);
            pageSize = Os.sysconf(android.system.OsConstants._SC_PAGESIZE);
            request = file("request.json");
            driver = file("synthetic-natives/" + (variant.equals("baseline") ? "libqfli_toolchain.so" : "libqfli_gate_d_mapped.so"));
            for (String nativeName : new String[]{"libqfli_clang.so", "libqfli-ld.lld-.so", "libqfli_executor.so", "libc++_shared.so"}) {
                file("synthetic-natives/" + nativeName);
            }
            File selected = null;
            for (int index = 0; index < INSTALLED.length; index++) {
                String relative = "sysroot/usr/lib/x86_64-linux-android/21/" + ORIGINALS[index];
                File installed = file("synthetic-natives/" + INSTALLED[index]);
                File original = file("assets/" + relative);
                linkInputs.put(relative, installed);
                if (index == inputIndex) selected = variant.equals("mapped") ? installed : original;
            }
            check(selected != null, "Fixture input index is outside the pinned inventory");
            consumed = selected;
        }

        File file(String relative) throws Exception {
            File target = DiagnosticFiles.child(root, relative);
            File parent = target.getParentFile();
            DiagnosticFiles.require(parent.isDirectory() || parent.mkdirs(), "Cannot create fixture parent");
            byte[] bytes = new byte[64];
            Arrays.fill(bytes, (byte) 0x51);
            DiagnosticFiles.writeNew(target, bytes);
            return target;
        }
    }
}
