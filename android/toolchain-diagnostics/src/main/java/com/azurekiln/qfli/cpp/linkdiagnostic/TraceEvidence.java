package com.azurekiln.qfli.cpp.linkdiagnostic;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/** Consume only observed native events. Missing coverage is not a successful negative observation. */
final class TraceEvidence {
    private TraceEvidence() {}

    static boolean verify(JSONObject trace, File request, File driver, File natives,
            int uid, int api, long pageSize, String variant, Map<String, File> linkInputs,
            JSONArray errors, JSONObject result) throws Exception {
        DiagnosticFiles.require(trace.getString("schema").equals("gate-d-load-trace/1")
                && trace.getBoolean("diagnosticOnly") && trace.getString("variant").equals(variant),
                "Native trace identity mismatch");
        JSONObject coverage = trace.getJSONObject("coverage");
        for (String field : Arrays.asList("exec", "load", "descendants", "reads")) {
            DiagnosticFiles.require(coverage.get(field) instanceof Boolean, "Native coverage flag is not boolean");
        }
        DiagnosticFiles.require("ptrace-syscall".equals(coverage.getString("mechanism"))
                && "all-file-backed-mappings".equals(coverage.getString("loadScope")),
                "Native observation mechanism differs from pinned tracer");
        if (!Boolean.FALSE.equals(coverage.get("load")) || !Boolean.FALSE.equals(trace.get("complete"))) {
            result.put("traceViolation", true);
            throw new java.io.IOException("Pinned native tracer cannot claim complete/load coverage");
        }
        JSONArray reasons = trace.getJSONArray("reasons");
        DiagnosticFiles.require(reasons.length() > 0 && reasons.length() <= 48, "Native reasons are empty/oversized");
        boolean loadUnavailable = false;
        for (int index = 0; index < reasons.length(); index++) {
            String value = reasons.getString(index);
            DiagnosticFiles.require(!value.isEmpty() && value.length() <= 160, "Invalid native incompleteness reason");
            loadUnavailable |= value.equals("dlopen-load-events-unavailable");
            if (value.equals("trace-cleanup-incomplete") || value.startsWith("cleanup-wait:")) {
                result.put("cleanupIncomplete", true);
            }
        }
        DiagnosticFiles.require(loadUnavailable && trace.getString("incompleteReason").equals(reasons.getString(0)),
                "Native incompleteness does not match pinned tracer");
        boolean complete = false;
        errors.put("Native observation incomplete: " + trace.getString("incompleteReason"));
        result.put("nativeCoverage", coverage).put("nativeComplete", false)
                .put("nativeIncompleteReason", trace.getString("incompleteReason"));
        JSONObject process = trace.getJSONObject("process");
        long rootPid = process.getLong("pid");
        long observedUid = process.getLong("uid");
        long observedApi = process.getLong("api");
        long observedPages = process.getLong("pageSize");
        boolean identityAvailable = rootPid > 0 && observedUid >= 0 && observedApi > 0 && observedPages > 0;
        if ((observedUid >= 0 && observedUid != uid) || (observedApi > 0 && observedApi != api)
                || (observedPages > 0 && observedPages != pageSize)) {
            result.put("traceViolation", true);
            throw new java.io.IOException("Observed tracee UID/API/page size differs from ordinary app");
        }
        if (!identityAvailable) {
            DiagnosticFiles.require(!coverage.getBoolean("exec") && !coverage.getBoolean("descendants")
                    && !coverage.getBoolean("reads"), "Coverage claimed without stopped tracee identity");
            errors.put("Stopped tracee identity was not observed");
        }
        JSONArray events = trace.getJSONArray("events");
        DiagnosticFiles.require(events.length() <= 250000, "Native trace exceeds event cap");
        if (events.length() == 0) {
            DiagnosticFiles.require(!coverage.getBoolean("exec") && !coverage.getBoolean("descendants")
                    && !coverage.getBoolean("reads"), "Coverage claimed without observed events");
            errors.put("Native process events were not observed");
            return false;
        }
        Map<Long, String> executables = new HashMap<>();
        Set<String> loaded = new HashSet<>();
        Set<String> consumed = new HashSet<>();
        Set<Long> exited = new HashSet<>();
        Set<String> allowedExecutables = new HashSet<>(Arrays.asList(driver.getAbsolutePath(),
                new File(natives, "libqfli_clang.so").getAbsolutePath(),
                new File(natives, "libqfli-ld.lld-.so").getAbsolutePath(),
                new File(natives, "libqfli_executor.so").getAbsolutePath()));
        boolean driverEntered = false;
        boolean driverExited = false;
        boolean actualLinker = false;
        boolean unsafe = false;
        Set<Long> helperPids = new HashSet<>();
        Set<String> privateReadMaps = new HashSet<>();
        Set<String> observedLinkerReads = new HashSet<>();
        String nativeRoot = natives.getAbsolutePath() + "/";
        for (int index = 0; index < events.length(); index++) {
            JSONObject event = events.getJSONObject(index);
            DiagnosticFiles.require(event.getInt("seq") == index && event.getBoolean("observed")
                    && event.getLong("pid") > 0, "Native trace sequence/observation marker invalid");
            long pid = event.getLong("pid");
            String kind = event.getString("kind");
            if (kind.equals("process")) {
                String purpose = event.getString("purpose");
                DiagnosticFiles.require(event.getLong("parentPid") > 0
                        && (purpose.equals("diagnostic-resolution") || purpose.equals("fixture-descendant")),
                        "Unexpected observed child-process purpose");
                if (purpose.equals("diagnostic-resolution")) helperPids.add(pid);
                String inheritedExecutable = executables.get(event.getLong("parentPid"));
                if (inheritedExecutable != null) executables.put(pid, inheritedExecutable);
            } else if (kind.equals("exec")) {
                String path = event.getString("path");
                DiagnosticFiles.require(path.startsWith("/") && !exited.contains(pid), "Invalid observed exec identity");
                if (path.contains("libqfli_link_") || !allowedExecutables.contains(path)) {
                    errors.put("Unexpected/private-link executable observed: " + path);
                    unsafe = true;
                    result.put("traceViolation", true);
                }
                JSONArray argv = event.getJSONArray("argv");
                DiagnosticFiles.require(argv.length() > 0 && argv.length() <= 4096, "Unbounded/empty observed argv");
                for (int n = 0; n < argv.length(); n++) {
                    if (argv.getString(n).contains("libqfli_link_")) {
                        errors.put("Private link input named in observed exec argv");
                        unsafe = true;
                        result.put("traceViolation", true);
                    }
                }
                executables.put(pid, path);
                if (path.equals(driver.getAbsolutePath())) {
                    DiagnosticFiles.require(pid == rootPid && argv.length() == 3
                            && argv.getString(0).equals(driver.getAbsolutePath())
                            && argv.getString(1).equals("--qfli-request")
                            && argv.getString(2).equals(request.getAbsolutePath()),
                            "Observed driver invocation differs from the generated private request");
                    driverEntered = true;
                }
                actualLinker |= path.equals(nativeRoot + "libqfli-ld.lld-.so");
            } else if (kind.equals("map")) {
                String file = event.getString("file");
                long length = event.getLong("length");
                long offset = event.getLong("offset");
                long protection = event.getLong("protection");
                DiagnosticFiles.require(file.startsWith("/") && length > 0 && offset >= 0
                        && protection >= 0 && protection <= 7 && event.has("address"),
                        "Invalid observed file-backed mapping");
                if (file.contains("libqfli_link_")) {
                    String executable = executables.get(pid);
                    // LLD legitimately mmaps an ELF input as data. It must never
                    // be an executable map or a runtime-process load target.
                    privateReadMaps.add(pid + ":" + file);
                    if ((protection & 4) != 0 || !((nativeRoot + "libqfli-ld.lld-.so").equals(executable))) {
                        errors.put("Private link input mapped as runtime/executable payload: " + file);
                        unsafe = true;
                        result.put("traceViolation", true);
                    }
                }
                String basename = new File(file).getName();
                if (Arrays.asList("libc.so", "libm.so", "libdl.so", "liblog.so").contains(basename)) {
                    if (file.startsWith("/system/lib64/") || file.startsWith("/apex/")) {
                        loaded.add(basename);
                    } else {
                        // Original sysroot stubs may be RO linker data, never
                        // platform runtime resolutions. Do not count them.
                        String executable = executables.get(pid);
                        if ((protection & 4) != 0 || !(nativeRoot + "libqfli-ld.lld-.so").equals(executable)) {
                            errors.put("Platform library resolved from a nonplatform runtime root: " + file);
                            unsafe = true;
                            result.put("traceViolation", true);
                        }
                    }
                } else if (basename.equals("libc++_shared.so")) {
                    if (file.equals(nativeRoot + "libc++_shared.so")) loaded.add(basename);
                    else {
                        String executable = executables.get(pid);
                        if ((protection & 4) != 0 || !(nativeRoot + "libqfli-ld.lld-.so").equals(executable)) {
                            errors.put("C++ runtime loaded outside the approved installed file: " + file);
                            unsafe = true;
                            result.put("traceViolation", true);
                        }
                    }
                }
            } else if (kind.equals("linker-read")) {
                String path = event.getString("path");
                DiagnosticFiles.require(path.startsWith("/") && event.getLong("bytes") > 0
                        && event.getLong("offset") >= 0, "Invalid observed linker read");
                if (!(nativeRoot + "libqfli-ld.lld-.so").equals(executables.get(pid))) {
                    errors.put("Linker-read event has no matching observed LLD executable");
                    complete = false;
                } else {
                    String access = event.getString("access");
                    DiagnosticFiles.require(access.equals("read") || access.equals("pread") || access.equals("mmap"),
                            "Unrecognized observed linker access");
                    observedLinkerReads.add(pid + ":" + path);
                    for (Map.Entry<String, File> binding : linkInputs.entrySet()) {
                        String expected = variant.equals("mapped") ? binding.getValue().getAbsolutePath()
                                : new File(request.getParentFile(), "assets/" + binding.getKey()).getAbsolutePath();
                        if (path.equals(expected)) consumed.add(binding.getKey());
                    }
                }
            } else if (kind.equals("exit")) {
                DiagnosticFiles.require(exited.add(pid), "Duplicate observed process exit");
                int code = event.getInt("code");
                int signal = event.getInt("signal");
                DiagnosticFiles.require(code >= 0 && code <= 255 && signal >= 0 && signal <= 127,
                        "Invalid observed process exit status");
                if (pid == rootPid && driverEntered) {
                    result.put("driverExitCode", code).put("driverExitSignal", signal);
                    if (code != 0 || signal != 0) {
                        result.put("driverFailed", true);
                        errors.put("Observed driver exited with code=" + code + " signal=" + signal);
                    }
                    driverExited = true;
                }
            } else {
                throw new java.io.IOException("Unknown native trace event: " + kind);
            }
        }
        if (!observedLinkerReads.containsAll(privateReadMaps)) {
            complete = false;
            errors.put("Private read-only mappings lack matching observed LLD input access");
        }
        for (Long helper : helperPids) {
            if (!exited.contains(helper)) { complete = false; errors.put("Diagnostic helper exit was not observed"); }
        }
        for (String library : Arrays.asList("libc.so", "libm.so", "libdl.so", "liblog.so", "libc++_shared.so")) {
            if (!loaded.contains(library)) { complete = false; errors.put("Actual runtime resolution not observed: " + library); }
        }
        if (!driverEntered || !driverExited || !actualLinker) {
            complete = false;
            errors.put("Actual driver/LLD execution or terminal observation missing");
        }
        // Record the complete closure actually consumed, not an assertion that
        // every packaged stub must be read by a particular source program.
        if (consumed.isEmpty()) {
            complete = false;
            errors.put("No original link-input consumption was observed");
        }
        for (Long pid : executables.keySet()) {
            if (!exited.contains(pid)) { complete = false; errors.put("Observed executable has no observed exit: " + pid); }
        }
        result.put("traceViolation", unsafe);
        result.put("observedLibraryNames", new JSONArray(loaded));
        result.put("observedLinkInputs", new JSONArray(consumed));
        return complete && !unsafe;
    }
}
