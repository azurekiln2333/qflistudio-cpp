package com.azurekiln.qfli.cpp.linkdiagnostic;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.os.SystemClock;
import android.system.Os;
import android.system.OsConstants;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.TimeUnit;

/** Isolated Gate D diagnostic only. No production receiver, candidate or Gate N claim. */
public final class GateDInstrumentation extends Instrumentation {
    private static final String PACKAGE = "com.azurekiln.qfli.cpp.linkdiagnostic";
    private static final String REPOSITORY = "azurekiln2333/qflistudio-cpp";
    private static final String SCHEMA = "gate-d-device-receipt/1";
    private static final String INPUT_ASSET = "gate-d/input-profiles/x86_64.json";
    private static final String DRIVER_ASSET = "gate-d/driver-profile.json";
    private static final String ZIP_ASSET = "qfli_toolchain/x86_64.zip";
    private static final String[] ORIGINALS = { "libqfli_clang.so", "libqfli-ld.lld-.so",
            "libqfli_executor.so", "libc++_shared.so" };
    private static final String[] LINKS = { "libqfli_link_crtbegin.so", "libqfli_link_crtend.so",
            "libqfli_link_stub_libc.so", "libqfli_link_stub_libm.so", "libqfli_link_stub_libdl.so" };
    private static final String[] DRIVERS = { "libqfli_toolchain.so", "libqfli_gate_d_mapped.so",
            "libqfli_gate_d_trace.so" };
    private static final String[] DRIVER_ROLES = { "baseline-driver", "mapped-driver", "trace-wrapper" };
    private Bundle arguments;
    private final JSONObject receipt = new JSONObject();
    private final JSONObject checks = new JSONObject();
    private final JSONArray errors = new JSONArray();
    private final JSONArray limitations = new JSONArray();
    private final JSONArray installed = new JSONArray();
    private final JSONArray cases = new JSONArray();
    private final JSONArray evidence = new JSONArray();
    private final Map<String, File> mappings = new HashMap<>();
    private File files;
    private File nativeDirectory;
    private File work;
    private String challenge = "";
    private long pageSize;
    private long started;
    private JSONObject input;
    private JSONObject drivers;
    private JSONObject source;
    private JSONObject producer;
    private boolean failed;
    private boolean incomplete;
    private boolean mayContinue = true;

    @Override public void onCreate(Bundle supplied) {
        arguments = supplied == null ? new Bundle() : new Bundle(supplied);
        super.onCreate(supplied);
        start();
    }

    @Override public void onStart() {
        if ("true".equals(arguments.getString("traceEvidenceRegressionOnly"))) {
            TraceEvidenceRegression.run(this, getTargetContext(), arguments);
            return;
        }
        started = SystemClock.elapsedRealtime();
        String status = "inconclusive";
        try {
            Context context = getTargetContext();
            files = context.getFilesDir().getCanonicalFile();
            challenge = argument("challenge", "[0-9a-f]{32}");
            DiagnosticFiles.require("gate-d-device.json".equals(arguments.getString("receipt")),
                    "Only the fixed private receipt filename is accepted");
            source = new JSONObject().put("repository", REPOSITORY)
                    .put("sha", argument("sourceSha", "[0-9a-f]{40}"));
            producer = new JSONObject().put("runId", argument("runId", "[0-9]+"))
                    .put("attempt", Integer.parseInt(argument("runAttempt", "[1-9][0-9]*")))
                    .put("jobId", argument("jobId", "[0-9]+"));
            initializeReceipt();
            work = DiagnosticFiles.child(files, "gate-d/" + challenge);
            DiagnosticFiles.freshDirectory(work);
            verifyDevice(context);
            checkpoint();
            loadProfiles(context);
            verifyInstalled();
            checks.put("installedBytes", true).put("driverBytes", true);
            DiagnosticFiles.verifyAsset(context.getAssets(), ZIP_ASSET, input.getJSONObject("resourceZip"));
            checks.put("resourceBytes", true);
            checkpoint();
            for (String variant : new String[] { "baseline", "mapped" }) {
                for (String language : new String[] { "c", "cpp" }) {
                    if (!mayContinue || SystemClock.elapsedRealtime() - started >= 540000) {
                        incomplete = true;
                        skippedCase(variant, language, "Prior process cleanup unconfirmed or whole-suite budget exhausted");
                    } else {
                        runCase(context, variant, language);
                    }
                    checkpoint();
                }
            }
            boolean probes = cases.length() == 4;
            boolean traces = probes;
            for (int index = 0; index < cases.length(); index++) {
                JSONObject item = cases.getJSONObject(index);
                probes &= item.optBoolean("probePassed", false);
                traces &= item.optBoolean("traceComplete", false);
            }
            checks.put("probes", probes).put("tracing", traces);
            if (!probes || !traces) incomplete = true;
            status = failed ? "failed" : incomplete ? "inconclusive" : "passed";
        } catch (Throwable error) {
            failed = true;
            errors.put(error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage()));
            status = "failed";
        } finally {
            try {
                receipt.put("status", status).put("finishedElapsedMs", SystemClock.elapsedRealtime())
                        .put("durationMs", SystemClock.elapsedRealtime() - started);
                if (files != null) persistReceipt();
            } catch (Throwable error) {
                status = "inconclusive";
            }
            Bundle result = new Bundle();
            result.putString("schema", SCHEMA);
            result.putString("status", status);
            result.putString("receipt", "files/gate-d-device.json");
            result.putString("challenge", challenge);
            finish("passed".equals(status) ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
        }
    }

    private String argument(String key, String pattern) throws Exception {
        String value = arguments.getString(key);
        DiagnosticFiles.require(value != null && value.matches(pattern), "Invalid instrumentation argument: " + key);
        return value;
    }

    private void initializeReceipt() throws Exception {
        for (String check : new String[] { "deviceProfile", "installedBytes", "resourceBytes",
                "driverBytes", "probes", "tracing" }) checks.put(check, false);
        receipt.put("schema", SCHEMA).put("diagnosticOnly", true).put("status", "inconclusive")
                .put("profile", argument("profile", "D1|D2")).put("challenge", challenge)
                .put("source", source).put("producer", producer).put("checks", checks)
                .put("installedFiles", installed).put("cases", cases).put("evidence", evidence)
                .put("errors", errors).put("limitations", limitations).put("nextUidVerified", false)
                .put("productionEligible", false).put("startedElapsedMs", started);
        limitations.put("Gate D only; no Next-UID, candidate, grant, signing, production eligibility or release proof.");
        limitations.put("ARM64 evidence is build/static packaging only; this receipt runs x86_64 exclusively.");
        limitations.put("Job IDs are recorded independently; the hosted coordinator authenticates API job/run bindings.");
    }

    private void verifyDevice(Context context) throws Exception {
        ApplicationInfo application = context.getApplicationInfo();
        pageSize = Os.sysconf(OsConstants._SC_PAGESIZE);
        int uid = Process.myUid();
        boolean x64 = Process.is64Bit() && Arrays.asList(Build.SUPPORTED_64_BIT_ABIS).contains("x86_64")
                && "x86_64".equals(System.getProperty("os.arch"));
        nativeDirectory = new File(application.nativeLibraryDir).getCanonicalFile();
        JSONObject device = new JSONObject().put("api", Build.VERSION.SDK_INT).put("pageSize", pageSize)
                .put("abi", x64 ? "x86_64" : String.valueOf(System.getProperty("os.arch")))
                .put("uid", uid).put("pid", Process.myPid()).put("packageName", context.getPackageName())
                .put("nativeLibraryDir", nativeDirectory.getAbsolutePath()).put("fingerprint", Build.FINGERPRINT);
        receipt.put("device", device);
        DiagnosticFiles.require(PACKAGE.equals(context.getPackageName()) && application.uid == uid
                && uid >= 10000 && uid % 100000 >= 10000 && uid % 100000 < 20000,
                "Instrumentation is not running as its ordinary installed application UID");
        DiagnosticFiles.require((application.flags & ApplicationInfo.FLAG_SYSTEM) == 0
                && (application.flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0,
                "Expected ordinary diagnostic debug application, not a system package");
        DiagnosticFiles.require(x64 && nativeDirectory.isDirectory(), "Actual application process is not x86_64");
        String profile = receipt.getString("profile");
        int expectedApi = Integer.parseInt(argument("expectedApi", "29|35"));
        long expectedPages = Long.parseLong(argument("expectedPageSize", "4096|16384"));
        if (profile.equals("D1")) {
            DiagnosticFiles.require(expectedApi == 29 && expectedPages == 4096
                    && Build.VERSION.SDK_INT == 29 && pageSize == 4096, "D1 requires actual API29/4096");
        } else {
            DiagnosticFiles.require(expectedApi == 35 && expectedPages == 16384
                    && Build.VERSION.SDK_INT >= 35 && pageSize == 16384, "D2 requires actual API>=35/16384");
        }
        checks.put("deviceProfile", true);
    }

    private void loadProfiles(Context context) throws Exception {
        JSONObject inputIdentity = InputProfileReader.descriptor(context.getAssets(), INPUT_ASSET);
        input = InputProfileReader.read(context.getAssets(), INPUT_ASSET);
        JSONObject secondIdentity = InputProfileReader.descriptor(context.getAssets(), INPUT_ASSET);
        DiagnosticFiles.require(inputIdentity.getLong("size") == secondIdentity.getLong("size")
                && inputIdentity.getString("sha256").equals(secondIdentity.getString("sha256")),
                "Input profile changed during streaming read");
        byte[] driverBytes = DiagnosticFiles.readAsset(context.getAssets(), DRIVER_ASSET);
        drivers = DiagnosticFiles.json(driverBytes);
        DiagnosticFiles.require(input.getString("schema").equals("gate-d-input-profile/1")
                && input.getBoolean("diagnosticOnly") && input.getString("abi").equals("x86_64"),
                "Unexpected independent input profile");
        DiagnosticFiles.require(drivers.getString("schema").equals("gate-d-driver-profile/1")
                && drivers.getBoolean("diagnosticOnly"), "Unexpected independent driver profile");
        verifyIdentity(input);
        verifyIdentity(drivers);
        inputIdentity.put("source", input.getJSONObject("source")).put("producer", input.getJSONObject("producer"));
        receipt.put("inputProfile", inputIdentity);
        receipt.put("driverProfile", profileDescriptor(DRIVER_ASSET, driverBytes, drivers));
    }

    private JSONObject profileDescriptor(String asset, byte[] bytes, JSONObject document) throws Exception {
        return new JSONObject().put("asset", asset).put("size", bytes.length)
                .put("sha256", DiagnosticFiles.hash(bytes)).put("source", document.getJSONObject("source"))
                .put("producer", document.getJSONObject("producer"));
    }

    private void verifyIdentity(JSONObject document) throws Exception {
        JSONObject expectedSource = document.getJSONObject("source");
        JSONObject expectedProducer = document.getJSONObject("producer");
        DiagnosticFiles.require(REPOSITORY.equals(expectedSource.getString("repository"))
                && source.getString("sha").equals(expectedSource.getString("sha"))
                && producer.getString("runId").equals(expectedProducer.getString("runId"))
                && producer.getInt("attempt") == expectedProducer.getInt("attempt")
                && expectedProducer.getString("jobId").matches("[0-9]+"),
                "Embedded profile source/run/attempt differs from invocation");
    }

    private File installedFile(String name) throws Exception {
        DiagnosticFiles.require(name.matches("lib[A-Za-z0-9_+.-]+\\.so"), "Invalid installed basename");
        File file = new File(nativeDirectory, name);
        DiagnosticFiles.require(file.getCanonicalFile().equals(file.getAbsoluteFile()), "Installed file is linked");
        return file;
    }

    private void verifyInstalled() throws Exception {
        Set<String> expected = new HashSet<>();
        JSONArray nativeRows = input.getJSONArray("nativeFiles");
        DiagnosticFiles.require(nativeRows.length() == ORIGINALS.length, "Expected exactly four original natives");
        Set<String> originalNames = new HashSet<>(Arrays.asList(ORIGINALS));
        for (int index = 0; index < nativeRows.length(); index++) {
            JSONObject row = nativeRows.getJSONObject(index);
            String name = row.getString("file");
            DiagnosticFiles.require(originalNames.remove(name)
                    && row.getString("path").equals("jniLibs/x86_64/" + name),
                    "Unexpected/duplicate original native");
            verifyNative(row, "input-profile", expected);
            JSONObject elf = row.getJSONObject("profile");
            DiagnosticFiles.require(elf.getString("kind").equals("elf"), "Missing independent native ELF profile");
            JSONArray needed = elf.getJSONArray("needed");
            for (int n = 0; n < needed.length(); n++) {
                String dependency = needed.getString(n);
                DiagnosticFiles.require(!dependency.contains("libqfli_link_") && dependency.indexOf('/') < 0,
                        "Approved native DT_NEEDED targets a private link input/path");
            }
            for (String key : new String[] { "rpath", "runpath" }) {
                JSONArray paths = elf.getJSONArray(key);
                DiagnosticFiles.require(paths.length() == 0, "Approved runtime has an unreviewed runtime search path");
            }
        }
        JSONArray linkRows = input.getJSONArray("linkInputs");
        DiagnosticFiles.require(linkRows.length() == LINKS.length, "Expected exactly five original link inputs");
        Set<String> linkNames = new HashSet<>(Arrays.asList(LINKS));
        Set<String> linkPaths = new HashSet<>();
        for (int index = 0; index < linkRows.length(); index++) {
            JSONObject row = linkRows.getJSONObject(index);
            String name = row.getString("file");
            String path = DiagnosticFiles.relativeName(row.getString("path"));
            String originalName = name.equals(LINKS[0]) ? "crtbegin_so.o"
                    : name.equals(LINKS[1]) ? "crtend_so.o"
                    : name.equals(LINKS[2]) ? "libc.so" : name.equals(LINKS[3]) ? "libm.so" : "libdl.so";
            DiagnosticFiles.require(linkNames.remove(name) && linkPaths.add(path)
                    && path.equals("sysroot/usr/lib/x86_64-linux-android/21/" + originalName)
                    && row.getInt("api") == 21 && row.getString("triple").equals("x86_64-linux-android"),
                    "Invalid/duplicate link-input binding");
            verifyNative(row, "input-profile", expected);
            mappings.put(path, installedFile(name));
        }
        JSONArray diagnosticRows = drivers.getJSONArray("files");
        DiagnosticFiles.require(diagnosticRows.length() == 6, "Expected all three diagnostic outputs for both ABIs");
        Map<String, String> roles = new HashMap<>();
        for (int index = 0; index < DRIVERS.length; index++) roles.put(DRIVERS[index], DRIVER_ROLES[index]);
        Set<String> allRows = new HashSet<>();
        for (int index = 0; index < diagnosticRows.length(); index++) {
            JSONObject row = diagnosticRows.getJSONObject(index);
            String abi = row.getString("abi");
            String name = row.getString("file");
            DiagnosticFiles.require((abi.equals("x86_64") || abi.equals("arm64-v8a"))
                    && roles.containsKey(name) && roles.get(name).equals(row.getString("role"))
                    && allRows.add(abi + "/" + name), "Invalid diagnostic profile row");
            if (abi.equals("x86_64")) verifyNative(row, "driver-profile", expected);
        }
        Set<String> actual = new HashSet<>();
        File[] nativeFiles = nativeDirectory.listFiles();
        DiagnosticFiles.require(nativeFiles != null, "Cannot enumerate installed native directory");
        for (File file : nativeFiles) {
            if (file.getName().endsWith(".so")) actual.add(file.getName());
        }
        DiagnosticFiles.require(actual.equals(expected) && expected.size() == 12,
                "Installed native basename inventory differs from independent profiles");
    }

    private void verifyNative(JSONObject row, String origin, Set<String> names) throws Exception {
        String name = row.getString("file");
        DiagnosticFiles.require(row.getString("abi").equals("x86_64") && names.add(name),
                "Duplicate/wrong-ABI installed row");
        JSONObject actual = DiagnosticFiles.descriptor(installedFile(name),
                installedFile(name).getAbsolutePath(), DiagnosticFiles.MAX_ASSET_BYTES);
        DiagnosticFiles.verifyRecord(actual, row);
        actual.put("file", name).put("abi", "x86_64").put("role", row.getString("role"))
                .put("origin", origin);
        installed.put(actual);
    }

    private void skippedCase(String variant, String language, String reason) throws Exception {
        JSONObject item = newCase(variant, language);
        item.getJSONArray("errors").put(reason);
        cases.put(item);
    }

    private JSONObject newCase(String variant, String language) throws Exception {
        return new JSONObject().put("id", variant + "-" + language).put("variant", variant)
                .put("language", language).put("status", "inconclusive").put("exitCode", -1)
                .put("request", "").put("stdout", "").put("stderr", "").put("trace", "")
                .put("expectedOutput", expectedOutput(language)).put("observedOutput", "")
                .put("traceComplete", false).put("probePassed", false).put("errors", new JSONArray());
    }

    private String expectedOutput(String language) {
        return (language.equals("cpp") ? "GATE_D_CPP_OK" : "GATE_D_C_OK")
                + " uid=" + Process.myUid() + " pagesize=" + pageSize + "\n";
    }

    private String probeSource(String language) {
        if (language.equals("cpp")) {
            return "#include <iostream>\n#include <string>\n#include <vector>\n#include <unistd.h>\n"
                    + "extern \"C\" int main(int argc, char **argv) { (void)argc; (void)argv; "
                    + "std::vector<std::string> words{\"GATE_D_CPP_OK\"}; "
                    + "std::cout << words.at(0) << \" uid=\" << getuid() << \" pagesize=\" "
                    + "<< sysconf(_SC_PAGESIZE) << std::endl; return 0; }\n";
        }
        return "#include <stdio.h>\n#include <unistd.h>\n"
                + "int main(int argc, char **argv) { (void)argc; (void)argv; "
                + "printf(\"GATE_D_C_OK uid=%lu pagesize=%ld\\n\", (unsigned long)getuid(), "
                + "sysconf(_SC_PAGESIZE)); return 0; }\n";
    }

    private void runCase(Context context, String variant, String language) throws Exception {
        JSONObject item = newCase(variant, language);
        cases.put(item);
        JSONArray caseErrors = item.getJSONArray("errors");
        File directory = DiagnosticFiles.child(work, item.getString("id"));
        DiagnosticFiles.freshDirectory(directory);
        java.lang.Process child = null;
        try {
            File assets = new File(directory, "assets");
            Map<String, File> links = variant.equals("mapped") ? mappings : new HashMap<String, File>();
            DiagnosticFiles.materialize(context.getAssets(), ZIP_ASSET, assets,
                    input.getJSONArray("resourceMembers"), links);
            File project = new File(directory, "project");
            File output = new File(directory, "output");
            DiagnosticFiles.freshDirectory(project);
            DiagnosticFiles.freshDirectory(output);
            String entry = language.equals("cpp") ? "main.cpp" : "main.c";
            File sourceFile = new File(project, entry);
            DiagnosticFiles.writeNew(sourceFile, probeSource(language).getBytes(StandardCharsets.UTF_8));
            File requestFile = new File(directory, "request.json");
            JSONObject lease = new JSONObject().put("packageName", PACKAGE).put("longVersionCode",
                    Long.toString(context.getPackageManager().getPackageInfo(PACKAGE, 0).getLongVersionCode()))
                    .put("abi", "x86_64").put("manifestSha256", receipt.getJSONObject("inputProfile").getString("sha256"));
            JSONObject request = new JSONObject().put("protocol", "qfli-toolchain/1").put("sessionId", challenge)
                    .put("action", "run").put("language", language).put("projectRoot", project.getAbsolutePath())
                    .put("entry", entry).put("outputDir", output.getAbsolutePath()).put("assetsRoot", assets.getAbsolutePath())
                    .put("timeoutMs", 120000).put("stdinPresent", false).put("argv", new JSONArray()).put("lease", lease);
            DiagnosticFiles.writeJson(requestFile, request);
            File stdout = new File(directory, "driver.jsonl");
            File stderr = new File(directory, "driver.stderr");
            File trace = new File(directory, "trace.json");
            File wrapperOut = new File(directory, "wrapper.stdout");
            File wrapperErr = new File(directory, "wrapper.stderr");
            item.put("request", relative(requestFile)).put("stdout", relative(stdout))
                    .put("stderr", relative(stderr)).put("trace", relative(trace))
                    .put("source", relative(sourceFile)).put("assetsRoot", assets.getAbsolutePath());
            String driverName = variant.equals("baseline") ? DRIVERS[0] : DRIVERS[1];
            List<String> command = Arrays.asList(installedFile(DRIVERS[2]).getAbsolutePath(),
                    "--driver", installedFile(driverName).getAbsolutePath(),
                    "--request", requestFile.getAbsolutePath(), "--trace", trace.getAbsolutePath(),
                    "--stdout", stdout.getAbsolutePath(), "--stderr", stderr.getAbsolutePath(),
                    "--timeout-ms", "120000");
            item.put("command", new JSONArray(command));
            ProcessBuilder builder = new ProcessBuilder(command).directory(directory)
                    .redirectOutput(wrapperOut).redirectError(wrapperErr);
            Map<String, String> environment = builder.environment();
            environment.clear();
            environment.put("PATH", "/system/bin");
            environment.put("LD_LIBRARY_PATH", nativeDirectory.getAbsolutePath());
            environment.put("HOME", directory.getAbsolutePath());
            environment.put("TMPDIR", directory.getAbsolutePath());
            environment.put("LANG", "C.UTF-8");
            child = builder.start();
            child.getOutputStream().close();
            if (!child.waitFor(130000, TimeUnit.MILLISECONDS)) {
                child.destroy();
                if (!child.waitFor(1000, TimeUnit.MILLISECONDS)) child.destroyForcibly();
                boolean wrapperExited = child.waitFor(4000, TimeUnit.MILLISECONDS);
                mayContinue = false; // Wrapper death alone never proves descendants were reaped.
                incomplete = true;
                caseErrors.put("Wrapper timeout; descendant cleanup unconfirmed; further launches disabled");
                item.put("wrapperExited", wrapperExited);
            } else {
                item.put("exitCode", child.exitValue());
            }
            addIfPresent(sourceFile, 65536, caseErrors);
            addIfPresent(requestFile, 65536, caseErrors);
            addIfPresent(stdout, DiagnosticFiles.MAX_LOG_BYTES, caseErrors);
            addIfPresent(stderr, DiagnosticFiles.MAX_LOG_BYTES, caseErrors);
            boolean traceRetained = addIfPresent(trace, DiagnosticFiles.MAX_TRACE_BYTES, caseErrors);
            addIfPresent(wrapperOut, DiagnosticFiles.MAX_LOG_BYTES, caseErrors);
            addIfPresent(wrapperErr, DiagnosticFiles.MAX_LOG_BYTES, caseErrors);
            if (stdout.isFile() && stdout.length() > 0) {
                try {
                    DriverObservation observation = readDriverOutput(stdout, request);
                    item.put("observedOutput", observation.text);
                    boolean probePassed = observation.complete && !observation.failed
                            && observation.text.equals(item.getString("expectedOutput"));
                    item.put("probePassed", probePassed);
                    if (observation.failed || (observation.complete && !probePassed)) {
                        item.put("driverFailed", true);
                        caseErrors.put("Observed driver/probe did not match fixed successful output");
                    } else if (!observation.complete) {
                        incomplete = true;
                        caseErrors.put("Driver output was truncated");
                    }
                } catch (Exception error) {
                    incomplete = true;
                    caseErrors.put("Driver output observation unavailable: " + error.getMessage());
                }
            } else {
                incomplete = true;
                caseErrors.put("Driver stdout was not observed");
            }
            if (trace.isFile()) {
                if (trace.length() > DiagnosticFiles.MAX_TRACE_PARSE_BYTES) {
                    incomplete = true;
                    caseErrors.put(traceRetained
                            ? "Raw trace retained; app semantic parsing is limited to 32 MiB"
                            : "Trace exceeds app semantic parsing cap; raw evidence was not retained");
                } else {
                    try {
                        JSONObject observation = DiagnosticFiles.json(
                                DiagnosticFiles.readFile(trace, DiagnosticFiles.MAX_TRACE_PARSE_BYTES));
                        boolean tracePassed = TraceEvidence.verify(observation, requestFile, installedFile(driverName),
                                nativeDirectory, Process.myUid(), Build.VERSION.SDK_INT, pageSize, variant,
                                mappings, caseErrors, item);
                        item.put("traceComplete", tracePassed);
                        if (!tracePassed) incomplete = true;
                    } catch (Exception error) {
                        incomplete = true;
                        caseErrors.put("Native trace observation unavailable: " + error.getMessage());
                    }
                }
            } else {
                incomplete = true;
                caseErrors.put("Native exec/load trace unavailable");
            }
            // Confirm unchanged installed bytes after each real child run.
            for (int index = 0; index < installed.length(); index++) {
                JSONObject before = installed.getJSONObject(index);
                DiagnosticFiles.verifyRecord(DiagnosticFiles.descriptor(installedFile(before.getString("file")),
                        before.getString("path"), DiagnosticFiles.MAX_ASSET_BYTES), before);
            }
        } catch (Throwable error) {
            incomplete = true;
            caseErrors.put(error.getClass().getSimpleName() + ": " + String.valueOf(error.getMessage()));
        } finally {
            if (item.optBoolean("cleanupIncomplete", false)) {
                mayContinue = false;
                caseErrors.put("Native descendant cleanup incomplete; further launches disabled");
            }
            if (child != null && child.isAlive()) {
                mayContinue = false;
                incomplete = true;
                caseErrors.put("Wrapper remains active; further launches disabled");
                child.destroy();
                try {
                    if (!child.waitFor(3000, TimeUnit.MILLISECONDS)) child.destroyForcibly();
                    item.put("wrapperExited", child.waitFor(2000, TimeUnit.MILLISECONDS));
                } catch (InterruptedException error) {
                    Thread.currentThread().interrupt();
                    child.destroyForcibly();
                    caseErrors.put("Interrupted while waiting for wrapper cleanup");
                }
            }
            boolean caseFailed = item.optBoolean("traceViolation", false) || item.optBoolean("driverFailed", false);
            failed |= caseFailed;
            item.put("status", caseFailed ? "failed"
                    : item.getBoolean("probePassed") && item.getBoolean("traceComplete") ? "passed" : "inconclusive");
        }
    }

    private static final class DriverObservation {
        String text;
        boolean failed;
        boolean complete;
    }

    private DriverObservation readDriverOutput(File file, JSONObject request) throws Exception {
        String raw = new String(DiagnosticFiles.readFile(file, DiagnosticFiles.MAX_LOG_BYTES), StandardCharsets.UTF_8);
        DiagnosticFiles.require(raw.endsWith("\n"), "Truncated driver JSONL");
        String[] lines = raw.split("\n");
        StringBuilder output = new StringBuilder();
        boolean accepted = false;
        boolean terminal = false;
        boolean terminalFailed = false;
        boolean truncated = false;
        int sequence = 1;
        for (String line : lines) {
            DiagnosticFiles.require(!line.isEmpty() && line.getBytes(StandardCharsets.UTF_8).length <= 65536
                    && !terminal, "Malformed driver JSONL framing");
            JSONObject event = new JSONObject(line);
            DiagnosticFiles.require(event.getString("protocol").equals("qfli-toolchain/1")
                    && event.getString("sessionId").equals(challenge)
                    && event.getInt("seq") == sequence++, "Driver event correlation/sequence mismatch");
            String kind = event.getString("event");
            if (!accepted) {
                DiagnosticFiles.require(kind.equals("accepted"), "Driver did not accept exact probe");
                JSONObject lease = event.getJSONObject("lease");
                JSONObject expected = request.getJSONObject("lease");
                for (String key : new String[] { "packageName", "longVersionCode", "abi", "manifestSha256" }) {
                    DiagnosticFiles.require(lease.getString(key).equals(expected.getString(key)), "Driver lease echo mismatch");
                }
                accepted = true;
            } else if (kind.equals("stdout")) {
                output.append(event.getString("text"));
            } else if (kind.equals("stderr")) {
                event.getString("text");
            } else if (kind.equals("done") || kind.equals("error")) {
                int code = event.getInt("exitCode");
                DiagnosticFiles.require(code >= 0 && code <= 255 && event.get("outputTruncated") instanceof Boolean,
                        "Invalid driver terminal fields");
                if (kind.equals("error")) {
                    event.getString("code");
                    event.getString("text");
                }
                terminalFailed = kind.equals("error") || code != 0;
                truncated = event.getBoolean("outputTruncated");
                terminal = true;
            } else {
                throw new java.io.IOException("Driver returned unexpected/failure event: " + kind);
            }
        }
        DiagnosticFiles.require(accepted && terminal, "Driver terminal/accepted event missing");
        DriverObservation observation = new DriverObservation();
        observation.text = output.toString();
        observation.failed = terminalFailed;
        observation.complete = !truncated;
        return observation;
    }

    private String relative(File file) throws Exception {
        String prefix = files.getCanonicalPath() + File.separator;
        String path = file.getCanonicalPath();
        DiagnosticFiles.require(path.startsWith(prefix), "Evidence escaped application files directory");
        return path.substring(prefix.length()).replace(File.separatorChar, '/');
    }

    private boolean addIfPresent(File file, int maximum, JSONArray caseErrors) {
        try {
            if (file.exists()) {
                evidence.put(DiagnosticFiles.descriptor(file, relative(file), maximum));
                return true;
            }
        } catch (Exception error) {
            incomplete = true;
            caseErrors.put("Evidence unavailable for " + file.getName() + ": " + error.getMessage());
        }
        return false;
    }

    private void checkpoint() throws Exception {
        receipt.put("status", "inconclusive").put("durationMs", SystemClock.elapsedRealtime() - started);
        persistReceipt();
    }

    private void persistReceipt() throws Exception {
        // AtomicFile replaces only this diagnostic's fixed app-private receipt.
        android.util.AtomicFile target = new android.util.AtomicFile(new File(files, "gate-d-device.json"));
        java.io.FileOutputStream stream = target.startWrite();
        try {
            stream.write((receipt.toString(2) + "\n").getBytes(StandardCharsets.UTF_8));
            target.finishWrite(stream);
        } catch (Exception error) {
            target.failWrite(stream);
            throw error;
        }
    }
}
