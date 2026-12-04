package com.azurekiln.qfli.cpp.linkdiagnostic;

import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/** Requests prove loader entry only. Missing observation never proves an absent load. */
final class TraceEvidence {
    private static final String SCHEMA = "gate-d-load-trace/2";
    private static final String MECHANISM = "ptrace-syscall+hardware-loader-entry";
    private static final String LOAD_SCOPE = "__loader_dlopen+__loader_android_dlopen_ext";
    private static final String LINKER_PATH = "(?:/system/bin/linker64|/apex/com\\.android\\.runtime(?:@[0-9]+)?/bin/linker64)";
    private static final String[] ENTRYPOINTS = {"__loader_dlopen", "__loader_android_dlopen_ext"};
    private static final String[] RUNTIMES = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libc++_shared.so"};
    private static final String[] PRIVATE_NAMES = {"libqfli_link_crtbegin.so", "libqfli_link_crtend.so",
            "libqfli_link_stub_libc.so", "libqfli_link_stub_libm.so", "libqfli_link_stub_libdl.so"};
    private static final String[] ORIGINAL_NAMES = {"crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so", "libdl.so"};
    private static final String[] COVERAGE_FLAGS = {"exec", "load", "descendants", "reads"};
    private static final int MAX_EVENTS = 250000;
    private static final long UINT32_MAX = 0xffff_ffffL;
    // Android JSONObject does not retain exact uint64 values above signed long.
    // Such observations are unsupported, never rounded into positive evidence.
    private static final long MAX_EXACT = Long.MAX_VALUE;
    private static final String[] TRACE_FIELDS = {"schema", "diagnosticOnly", "variant", "process", "events",
            "coverage", "complete", "incompleteReason", "reasons"};
    private static final String[] EXTINFO_FIELDS = {"pointer", "isNull", "flags", "flagsReadError", "libraryFd",
            "libraryFdReadError", "libraryFdPath", "libraryFdDeviceMajor", "libraryFdDeviceMinor", "libraryFdInode",
            "libraryFdIdentityError", "libraryFdOffset", "libraryFdOffsetReadError"};
    private static final String[] FD_FIELDS = {"libraryFd", "libraryFdReadError", "libraryFdPath",
            "libraryFdDeviceMajor", "libraryFdDeviceMinor", "libraryFdInode", "libraryFdIdentityError"};
    private static final String[] FD_IDENTITY_FIELDS = {"libraryFdPath", "libraryFdDeviceMajor",
            "libraryFdDeviceMinor", "libraryFdInode", "libraryFdIdentityError"};

    private TraceEvidence() {}

    static boolean verify(JSONObject trace, File request, File driver, File natives,
            int uid, int api, long pageSize, String variant, Map<String, File> linkInputs,
            JSONArray errors, JSONObject result) throws Exception {
        Review review = new Review(errors, result);
        String nativeRoot = natives.getAbsolutePath() + "/";
        String lld = nativeRoot + "libqfli-ld.lld-.so";
        Set<String> forbiddenPaths = new HashSet<>();
        Set<FileIdentity> privateIdentities = new HashSet<>();
        Set<String> expectedReads = new HashSet<>();
        Set<String> privateNames = new HashSet<>();
        if (linkInputs == null || linkInputs.size() != PRIVATE_NAMES.length
                || !(variant.equals("baseline") || variant.equals("mapped"))) {
            review.problem("Private input inventory/variant differs from the pinned five inputs");
        }
        if (linkInputs != null) {
            for (Map.Entry<String, File> binding : linkInputs.entrySet()) {
                File installed = binding.getValue();
                String relative = binding.getKey();
                if (installed == null || relative == null) {
                    review.problem("Private input binding lacks its path/file");
                    continue;
                }
                String name = installed.getName();
                int index = Arrays.asList(PRIVATE_NAMES).indexOf(name);
                String expected = index < 0 ? null : "sysroot/usr/lib/x86_64-linux-android/21/" + ORIGINAL_NAMES[index];
                if (expected == null || !expected.equals(relative) || !privateNames.add(name)
                        || !installed.getAbsolutePath().equals(nativeRoot + name)) {
                    review.problem("Unexpected/duplicate private input binding: " + name);
                }
                File original = new File(request.getParentFile(), "assets/" + relative);
                forbiddenPaths.add(installed.getAbsolutePath());
                forbiddenPaths.add(original.getAbsolutePath());
                expectedReads.add(variant.equals("mapped") ? installed.getAbsolutePath() : original.getAbsolutePath());
                snapshotPrivateIdentity(installed, privateIdentities, review);
                if (variant.equals("baseline")) snapshotPrivateIdentity(original, privateIdentities, review);
            }
        }
        if (!privateNames.equals(new HashSet<>(Arrays.asList(PRIVATE_NAMES)))) {
            review.problem("Private input basename inventory is not the exact pinned set");
        }
        JSONArray events = trace == null ? null : trace.optJSONArray("events");
        if (events == null) review.problem("Native trace has no events array");
        int eventCount = events == null ? 0 : Math.min(events.length(), MAX_EVENTS);
        if (events != null && events.length() > MAX_EVENTS) review.problem("Native trace exceeds the event cap");

        // Scan observed bytes and FD identities before rejecting a header or any
        // later record. Errors, failed attempts, and an LLD caller do not exempt
        // a private input from the runtime-load prohibition.
        for (int index = 0; index < eventCount; index++) {
            Object row = events.opt(index);
            if (!(row instanceof JSONObject)) continue;
            JSONObject event = (JSONObject) row;
            if (!Boolean.TRUE.equals(event.opt("observed"))) continue;
            Object kind = event.opt("kind");
            if ("load-request".equals(kind)) {
                JSONObject filename = event.optJSONObject("filename");
                Object hex = filename == null ? null : filename.opt("bytesHex");
                if (hex instanceof String && privateLinkHexTarget((String) hex, forbiddenPaths)) {
                    review.unsafe("Private link input named in observed loader request");
                }
                JSONObject info = event.optJSONObject("extinfo");
                if (info != null) {
                    Object path = info.opt("libraryFdPath");
                    if (path instanceof String && privateLinkTarget(utf8((String) path), forbiddenPaths)) {
                        review.unsafe("Private link input FD path used in observed loader request");
                    }
                    if (matchesPrivateIdentity(info, privateIdentities)) {
                        review.unsafe("Private link input FD identity used in observed loader request");
                    }
                }
            } else if ("exec".equals(kind)) {
                Object path = event.opt("path");
                if (path instanceof String && privateLinkTarget(utf8((String) path), forbiddenPaths)) {
                    review.unsafe("Private link input used as an observed executable");
                }
                JSONArray argv = event.optJSONArray("argv");
                if (argv != null) {
                    for (int arg = 0; arg < argv.length(); arg++) {
                        Object value = argv.opt(arg);
                        // Actual LLD argv legitimately names original CRT/stubs.
                        if (value instanceof String && ((String) value).contains("libqfli_link_")) {
                            review.unsafe("Private installed link alias named in observed exec argv");
                        }
                    }
                }
            } else if ("map".equals(kind)) {
                Object path = event.opt("file");
                Object protection = event.opt("protection");
                if (path instanceof String && exactInteger(protection) && ((Number) protection).longValue() >= 0
                        && (((Number) protection).longValue() & 4L) != 0
                        && privateLinkTarget(utf8((String) path), forbiddenPaths)) {
                    review.unsafe("Private link input mapped executable");
                }
            }
        }
        // Cleanup evidence stays sticky even when another header field is bad.
        JSONArray rawReasons = trace == null ? null : trace.optJSONArray("reasons");
        if (rawReasons != null) {
            for (int index = 0; index < Math.min(rawReasons.length(), 48); index++) {
                Object value = rawReasons.opt(index);
                if (value instanceof String && cleanupReason((String) value)) result.put("cleanupIncomplete", true);
            }
        }

        boolean claimedComplete = false;
        boolean identityAvailable = false;
        boolean allCoverage = false;
        long rootPid = 0;
        List<String> reasons = new ArrayList<>();
        try {
            require(trace != null, "Trace document is absent");
            keys(trace, TRACE_FIELDS);
            require(SCHEMA.equals(text(trace, "schema")) && bool(trace, "diagnosticOnly")
                    && variant.equals(text(trace, "variant")), "Native trace schema/identity differs from trace/2");
        } catch (Exception error) { review.problem(message(error)); }
        try {
            JSONObject process = object(trace, "process");
            keys(process, "pid", "uid", "api", "pageSize");
            rootPid = integer(process.get("pid"), "root PID", -1, Integer.MAX_VALUE);
            long observedUid = integer(process.get("uid"), "trace UID", -1, UINT32_MAX);
            long observedApi = integer(process.get("api"), "trace API", -1, Integer.MAX_VALUE);
            long observedPages = integer(process.get("pageSize"), "trace page size", 0, MAX_EXACT);
            identityAvailable = rootPid > 0 && observedUid >= 0 && observedApi > 0 && observedPages > 0;
            if ((observedUid >= 0 && observedUid != uid) || (observedApi > 0 && observedApi != api)
                    || (observedPages > 0 && observedPages != pageSize)) {
                review.unsafe("Observed tracee UID/API/page size differs from the ordinary app");
            }
            if (!identityAvailable) review.gap("Stopped tracee identity was not fully observed");
        } catch (Exception error) { review.problem(message(error)); }
        try {
            JSONObject coverage = object(trace, "coverage");
            keys(coverage, "exec", "load", "descendants", "reads", "mechanism", "loadScope");
            allCoverage = true;
            boolean anyCoverage = false;
            for (String field : COVERAGE_FLAGS) {
                boolean flag = bool(coverage, field);
                allCoverage &= flag;
                anyCoverage |= flag;
            }
            require(MECHANISM.equals(text(coverage, "mechanism")) && LOAD_SCOPE.equals(text(coverage, "loadScope")),
                    "Unsupported native observation mechanism/scope");
            require(identityAvailable || !anyCoverage, "Coverage claimed without stopped tracee identity");
            result.put("nativeCoverage", coverage);
        } catch (Exception error) { review.problem(message(error)); }
        try {
            claimedComplete = bool(trace, "complete");
            JSONArray rows = array(trace, "reasons");
            require(rows.length() <= 48, "Native reasons exceed their cap");
            Set<String> unique = new HashSet<>();
            for (int index = 0; index < rows.length(); index++) {
                Object value = rows.opt(index);
                require(value instanceof String && !((String) value).isEmpty() && ((String) value).length() <= 159
                        && unique.add((String) value), "Invalid/duplicate native reason");
                reasons.add((String) value);
                review.gap("Native observation incomplete: " + value);
            }
            Object first = trace.get("incompleteReason");
            require(claimedComplete ? reasons.isEmpty() && jsonNull(first)
                    : !reasons.isEmpty() && reasons.get(0).equals(first), "Native complete/reasons/incompleteReason disagree");
            result.put("nativeIncompleteReason", first);
        } catch (Exception error) { review.problem(message(error)); }

        Map<Long, TaskState> tasks = new HashMap<>();
        Set<Long> ambiguousPids = new HashSet<>();
        Set<String> libraries = new HashSet<>();
        Set<String> consumed = new HashSet<>();
        Set<String> helperRequests = new HashSet<>();
        List<PrivateMap> privateMaps = new ArrayList<>();
        Map<String, TreeMap<Long, Long>> reads = new HashMap<>();
        Map<String, Long> symbolOffsets = null;
        LinkerIdentity stableIdentity = null;
        boolean initialArm = false;
        boolean rootExec = false;
        boolean rootExit = false;
        boolean rootSucceeded = false;
        boolean actualLld = false;
        Long helperPid = null;
        int preExecRootChildren = 0;
        int liveTasks = 0;
        if (rootPid > 0) {
            tasks.put(rootPid, new TaskState(rootPid, null, "initial-root"));
            liveTasks = 1;
        }
        for (int index = 0; index < eventCount; index++) {
            Object row = events.opt(index);
            if (!(row instanceof JSONObject)) {
                review.problem("Native event is not an object: " + index);
                continue;
            }
            JSONObject event = (JSONObject) row;
            try {
                require(integer(event.get("seq"), "event sequence", 0, MAX_EVENTS) == index
                        && bool(event, "observed"), "Native event sequence/observation marker is invalid");
                long pid = integer(event.get("pid"), "event PID", 1, Integer.MAX_VALUE);
                String kind = text(event, "kind");
                require(!ambiguousPids.contains(pid), "PID reuse has no trace generation identity");
                if (kind.equals("process")) {
                    keys(event, "seq", "kind", "pid", "observed", "parentPid", "purpose");
                    long parentPid = integer(event.get("parentPid"), "parent PID", 1, Integer.MAX_VALUE);
                    TaskState parent = tasks.get(parentPid);
                    require(parent != null && parent.live, "Observed child has no live parent");
                    if (tasks.containsKey(pid)) {
                        ambiguousPids.add(pid);
                        throw new IOException("PID reuse/duplicate process identity cannot be correlated");
                    }
                    require(liveTasks < 512, "Live tracee registry exceeds the native limit");
                    String purpose = text(event, "purpose");
                    require(purpose.equals("diagnostic-resolution") || purpose.equals("fixture-descendant"), "Unknown child purpose");
                    if (parentPid == rootPid && !rootExec) preExecRootChildren++;
                    if (purpose.equals("diagnostic-resolution")) {
                        require(parentPid == rootPid && !rootExec && preExecRootChildren == 1 && helperPid == null,
                                "Diagnostic helper is not the first pre-exec root child");
                        helperPid = pid;
                    } else if (!rootExec) review.gap("Fixture descendant observed before primary driver exec");
                    if (parent.arm == null) review.gap("Child created before parent loader arm");
                    tasks.put(pid, new TaskState(pid, parent.executable, "newborn"));
                    liveTasks++;
                    continue;
                }
                TaskState task = tasks.get(pid);
                require(task != null && task.live, "Event has no live registered PID: " + kind);
                if (kind.equals("loader-arm")) {
                    keys(event, "seq", "kind", "pid", "observed", "reason", "linker", "slots", "dr7");
                    String reason = text(event, "reason");
                    require(reason.equals(task.pendingArm) && contains(new String[]{"initial-root", "newborn", "exec"}, reason),
                            "Loader arm lifecycle/reason mismatch");
                    require(integer(event.get("dr7"), "loader DR7", 0, UINT32_MAX) == 5, "Loader DR7 is not exact readback 5");
                    JSONObject linker = object(event, "linker");
                    keys(linker, "path", "loadBias", "size", "inode", "deviceMajor", "deviceMinor", "buildId", "sha256");
                    String path = absolutePath(text(linker, "path"));
                    require(path.matches(LINKER_PATH), "Loader interpreter is outside the canonical platform paths");
                    long bias = integer(linker.get("loadBias"), "linker load bias", 1, MAX_EXACT);
                    long size = integer(linker.get("size"), "linker file size", 1, 64L * 1024 * 1024);
                    long inode = integer(linker.get("inode"), "linker inode", 1, MAX_EXACT);
                    long major = integer(linker.get("deviceMajor"), "linker device major", 0, UINT32_MAX);
                    long minor = integer(linker.get("deviceMinor"), "linker device minor", 0, UINT32_MAX);
                    String buildId = text(linker, "buildId");
                    String sha = text(linker, "sha256");
                    require(buildId.matches("(?:[0-9a-f]{2}){1,64}") && sha.matches("[0-9a-f]{64}"), "Invalid linker build ID/hash");
                    LinkerIdentity identity = new LinkerIdentity(path, size, inode, major, minor, buildId, sha);
                    require(stableIdentity == null || stableIdentity.equals(identity), "Linker content identity changed between arms");
                    boolean baseMapped = false;
                    for (MapEvent mapping : task.maps) {
                        if (mapping.path.equals(path) && mapping.address == bias && mapping.offset == 0) baseMapped = true;
                    }
                    require(baseMapped, "Loader arm lacks its offset-zero interpreter-base map");
                    JSONArray slots = array(event, "slots");
                    require(slots.length() == 2, "Loader arm must contain exactly two slots");
                    Map<String, Long> addresses = new HashMap<>();
                    Map<String, Long> offsets = new HashMap<>();
                    for (int slot = 0; slot < 2; slot++) {
                        Object value = slots.opt(slot);
                        require(value instanceof JSONObject, "Loader slot is not an object");
                        JSONObject descriptor = (JSONObject) value;
                        keys(descriptor, "slot", "entrypoint", "address");
                        require(integer(descriptor.get("slot"), "loader slot", 0, 1) == slot
                                && ENTRYPOINTS[slot].equals(text(descriptor, "entrypoint")), "Loader slot/entrypoint mismatch");
                        long address = integer(descriptor.get("address"), "loader entry address", 1, MAX_EXACT);
                        require(address >= bias, "Loader entry precedes interpreter load bias");
                        boolean codeMapped = false;
                        for (MapEvent mapping : task.maps) {
                            if (!mapping.path.equals(path) || (mapping.protection & 4L) == 0 || address < mapping.address
                                    || address - mapping.address >= mapping.length) continue;
                            long delta = address - mapping.address;
                            if (mapping.offset <= MAX_EXACT - delta && mapping.offset + delta < size) codeMapped = true;
                        }
                        require(codeMapped, "Loader entry lacks an executable linker map/file offset");
                        addresses.put(ENTRYPOINTS[slot], address);
                        offsets.put(ENTRYPOINTS[slot], address - bias);
                    }
                    require(!addresses.get(ENTRYPOINTS[0]).equals(addresses.get(ENTRYPOINTS[1])), "Loader slots share an address");
                    // ELF virtual offsets can exceed file size. Compare actual
                    // map file offsets above, never address - loadBias < size.
                    require(symbolOffsets == null || symbolOffsets.equals(offsets), "Loader symbol offsets changed between arms");
                    if (reason.equals("initial-root")) {
                        require(pid == rootPid && !initialArm, "Duplicate/nonroot initial loader arm");
                        initialArm = true;
                    }
                    stableIdentity = identity;
                    symbolOffsets = offsets;
                    task.arm = addresses;
                    task.pendingArm = null;
                    task.armedEver = true;
                } else if (kind.equals("load-request")) {
                    LoadRequest observed = verifyLoadRequest(event, task.arm, review);
                    if (helperPid != null && pid == helperPid && observed.filename != null && observed.terminated) {
                        for (String library : RUNTIMES) {
                            String expected = library.equals("libc++_shared.so") ? nativeRoot + library : library;
                            if (Arrays.equals(observed.filename, utf8(expected))) helperRequests.add(library);
                        }
                    }
                } else if (kind.equals("exec")) {
                    boolean priorArm = task.arm != null;
                    task.arm = null;
                    task.pendingArm = "exec";
                    task.maps.clear();
                    keys(event, "seq", "kind", "pid", "observed", "path", "argv");
                    String path = absolutePath(text(event, "path"));
                    JSONArray argv = array(event, "argv");
                    require(argv.length() > 0 && argv.length() <= 4096, "Observed argv is empty/oversized");
                    List<String> arguments = new ArrayList<>();
                    long bytes = 0;
                    for (int arg = 0; arg < argv.length(); arg++) {
                        Object value = argv.opt(arg);
                        require(value instanceof String && ((String) value).indexOf('\0') < 0, "Invalid observed argv element");
                        arguments.add((String) value);
                        bytes += utf8((String) value).length + 1L;
                        require(bytes < 65536, "Observed argv exceeds the native byte cap");
                    }
                    if (!priorArm) review.gap("Exec occurred without the preceding loader arm");
                    if (pid == rootPid) {
                        require(!rootExec && path.equals(driver.getAbsolutePath()) && arguments.equals(Arrays.asList(
                                driver.getAbsolutePath(), "--qfli-request", request.getAbsolutePath())), "Observed driver invocation differs from private request");
                        if (helperPid == null || tasks.get(helperPid).live) review.gap("Driver exec preceded completed diagnostic helper");
                        rootExec = true;
                    } else if (helperPid != null && pid == helperPid) {
                        review.problem("Diagnostic resolution helper unexpectedly executed a program");
                    } else if (!contains(new String[]{nativeRoot + "libqfli_clang.so", lld, nativeRoot + "libqfli_executor.so"}, path)) {
                        review.unsafe("Unexpected observed child executable: " + path);
                    }
                    task.executable = path;
                    actualLld |= path.equals(lld);
                } else if (kind.equals("map")) {
                    keys(event, "seq", "kind", "pid", "observed", "file", "address", "length", "offset", "protection", "source");
                    String path = absolutePath(text(event, "file"));
                    long address = integer(event.get("address"), "map address", 0, MAX_EXACT);
                    long length = integer(event.get("length"), "map length", 1, MAX_EXACT);
                    long offset = integer(event.get("offset"), "map offset", 0, MAX_EXACT);
                    long protection = integer(event.get("protection"), "map protection", 0, 7);
                    require(address <= MAX_EXACT - length && offset <= MAX_EXACT - length, "Map range overflow");
                    String source = text(event, "source");
                    require(contains(new String[]{"stopped-initial-root", "stopped-fork-inheritance", "stopped-exec",
                            "mmap-syscall-exit", "mprotect-syscall-exit"}, source), "Unknown mapping source");
                    if (source.startsWith("stopped-")) {
                        String expected = "initial-root".equals(task.pendingArm) ? "stopped-initial-root"
                                : "newborn".equals(task.pendingArm) ? "stopped-fork-inheritance"
                                : "exec".equals(task.pendingArm) ? "stopped-exec" : null;
                        require(source.equals(expected), "Map snapshot violates arm/exec lifecycle");
                    } else if (task.arm == null) review.gap("Syscall map occurred before loader rearm");
                    task.maps.add(new MapEvent(path, address, length, offset, protection));
                    String basename = basename(path);
                    boolean runtime = contains(RUNTIMES, basename);
                    boolean approved = runtime && (basename.equals("libc++_shared.so") ? path.equals(nativeRoot + basename)
                            : path.startsWith("/system/lib64/") || path.startsWith("/apex/"));
                    boolean privateTarget = privateLinkTarget(utf8(path), forbiddenPaths);
                    boolean sysrootStub = runtime && !approved && lld.equals(task.executable) && protection == 1
                            && path.contains("sysroot/") && contains(new String[]{"libc.so", "libm.so", "libdl.so"}, basename);
                    if (privateTarget || sysrootStub) {
                        if (!lld.equals(task.executable) || protection != 1) review.unsafe("Private input mapped outside actual LLD RO data: " + path);
                        privateMaps.add(new PrivateMap(pid, path, offset, length));
                    } else if (runtime && !approved) {
                        review.unsafe("Runtime library mapped from an unapproved file: " + path);
                    } else if (approved && protection == 5) {
                        libraries.add(basename);
                    } else if (approved && (protection & 4L) != 0) {
                        review.unsafe("Approved runtime mapping is not exact RX: " + path);
                    } else if (approved) {
                        review.gap("Approved runtime mapping lacks RX coverage: " + path);
                    }
                } else if (kind.equals("linker-read")) {
                    keys(event, "seq", "kind", "pid", "observed", "path", "bytes", "offset", "access");
                    String path = absolutePath(text(event, "path"));
                    long bytes = integer(event.get("bytes"), "linker-read bytes", 1, MAX_EXACT);
                    long offset = integer(event.get("offset"), "linker-read offset", 0, MAX_EXACT);
                    require(offset <= MAX_EXACT - bytes && contains(new String[]{"read", "pread", "mmap"}, text(event, "access")), "Invalid linker-read range/access");
                    require(lld.equals(task.executable), "Linker-read has no actual observed LLD executable");
                    if (task.arm == null) review.gap("Linker read occurred before loader rearm");
                    addRead(reads.computeIfAbsent(readKey(pid, path), unused -> new TreeMap<>()), offset, offset + bytes);
                    if (expectedReads.contains(path)) consumed.add(path);
                } else if (kind.equals("exit")) {
                    keys(event, "seq", "kind", "pid", "observed", "code", "signal");
                    int code = (int) integer(event.get("code"), "exit code", 0, 255);
                    int signal = (int) integer(event.get("signal"), "exit signal", 0, 127);
                    if (task.arm == null) review.gap("PID exited without its current loader arm");
                    task.live = false;
                    task.arm = null;
                    task.pendingArm = null;
                    liveTasks--;
                    if (code != 0 || signal != 0) {
                        review.gap("Observed PID exited unsuccessfully: " + pid);
                        if (pid == rootPid && rootExec) {
                            result.put("driverFailed", true);
                            review.unsafe("Actual app-origin driver exited unsuccessfully");
                        }
                    }
                    if (pid == rootPid) {
                        rootExit = true;
                        rootSucceeded = code == 0 && signal == 0;
                        if (rootExec) result.put("driverExitCode", code).put("driverExitSignal", signal);
                    }
                } else throw new IOException("Unknown native trace event kind: " + kind);
            } catch (Exception error) {
                review.problem("Native event " + index + ": " + message(error));
            }
        }
        for (PrivateMap mapping : privateMaps) {
            TreeMap<Long, Long> ranges = reads.get(readKey(mapping.pid, mapping.path));
            Map.Entry<Long, Long> overlap = ranges == null ? null : ranges.floorEntry(mapping.offset + mapping.length - 1);
            if (overlap == null || overlap.getValue() <= mapping.offset) {
                review.gap("Private RO mapping lacks an overlapping same-PID/path LLD read: " + mapping.path);
            }
        }
        for (TaskState task : tasks.values()) {
            if (task.live || !task.armedEver || task.pendingArm != null) review.gap("Incomplete observed PID arm/exit lifecycle: " + task.pid);
            if (task.live) result.put("cleanupIncomplete", true);
        }
        if (!initialArm || !rootExec || !rootExit || !rootSucceeded || !actualLld) {
            review.gap("Initial arm, exact driver/LLD exec, or successful terminal observation is missing");
        }
        if (helperPid == null) review.gap("Diagnostic loader helper is missing");
        Set<String> expectedLibraries = new HashSet<>(Arrays.asList(RUNTIMES));
        if (!helperRequests.equals(expectedLibraries)) review.gap("Fixed helper loader-entry requests are missing");
        if (!libraries.equals(expectedLibraries)) review.gap("Approved runtime RX mappings are missing");
        // This probe need not consume all five original CRT/stubs (no -ldl).
        // Report the positive observed closure, not invented input consumption.
        if (consumed.isEmpty()) review.gap("No declared input read was observed in actual LLD");
        result.put("observedLibraryNames", sortedJson(libraries)).put("observedLinkInputs", sortedJson(consumed))
                .put("observedHelperRequests", sortedJson(helperRequests));
        boolean complete = claimedComplete && identityAvailable && allCoverage && reasons.isEmpty() && review.clean();
        if (complete) result.put("nativeComplete", true);
        return complete;
    }

    private static LoadRequest verifyLoadRequest(JSONObject event, Map<String, Long> arm, Review review) throws Exception {
        keys(event, "seq", "kind", "pid", "observed", "entrypoint", "pc", "filename", "flags", "caller", "callerReadError", "extinfo");
        String entrypoint = text(event, "entrypoint");
        require(contains(ENTRYPOINTS, entrypoint) && arm != null && arm.containsKey(entrypoint), "Load request has no live armed loader entrypoint");
        require(integer(event.get("pc"), "loader PC", 1, MAX_EXACT) == arm.get(entrypoint), "Load request PC differs from its armed slot");
        integer(event.get("flags"), "loader flags", 0, UINT32_MAX);
        observationError(event.get("callerReadError"), "callerReadError", review);
        Object callerError = event.get("callerReadError");
        if (jsonNull(callerError)) {
            integer(event.get("caller"), "loader caller", 0, MAX_EXACT);
        } else {
            require(jsonNull(event.get("caller")), "Unobserved loader caller has an invented address");
        }
        JSONObject filename = object(event, "filename");
        keys(filename, "pointer", "isNull", "terminated", "bytesHex", "readError");
        long pointer = integer(filename.get("pointer"), "filename pointer", 0, MAX_EXACT);
        require(bool(filename, "isNull") == (pointer == 0), "Filename null fact differs from pointer");
        boolean terminated = bool(filename, "terminated");
        String hex = text(filename, "bytesHex");
        require(hex.length() <= 8192 && (hex.length() & 1) == 0, "Filename hex exceeds its 4096-byte bound");
        byte[] raw = decodeHex(hex, true);
        for (byte value : raw) require(value != 0, "Filename bytes include a NUL terminator");
        Object error = filename.get("readError");
        observationError(error, "filename.readError", review);
        if (pointer == 0) require(!terminated && raw.length == 0 && jsonNull(error), "Null filename has invented byte/termination/error facts");
        else if (terminated) require(raw.length < 4096 && jsonNull(error), "Terminated filename has contradictory bounds/error");
        else require(!jsonNull(error), "Unterminated filename lacks an observation error");
        Object info = event.get("extinfo");
        if (entrypoint.equals(ENTRYPOINTS[0])) require(jsonNull(info), "Ordinary dlopen has invented extinfo");
        else {
            require(info instanceof JSONObject, "Android loader request lacks its extinfo object");
            verifyExtinfo((JSONObject) info, review);
        }
        return new LoadRequest(pointer == 0 ? null : raw, terminated);
    }

    private static void verifyExtinfo(JSONObject info, Review review) throws Exception {
        keys(info, EXTINFO_FIELDS);
        long pointer = integer(info.get("pointer"), "extinfo pointer", 0, MAX_EXACT);
        require(bool(info, "isNull") == (pointer == 0), "Extinfo null fact differs from pointer");
        for (String key : new String[]{"flagsReadError", "libraryFdReadError", "libraryFdIdentityError", "libraryFdOffsetReadError"}) {
            observationError(info.get(key), "extinfo." + key, review);
        }
        if (pointer == 0) {
            for (String key : EXTINFO_FIELDS) if (!key.equals("pointer") && !key.equals("isNull")) require(jsonNull(info.get(key)), "Null extinfo has invented observations");
            return;
        }
        Object flagsValue = info.get("flags");
        if (jsonNull(flagsValue)) {
            require(!jsonNull(info.get("flagsReadError")), "Unobserved extinfo flags lack an error");
            for (String key : EXTINFO_FIELDS) {
                if (!contains(new String[]{"pointer", "isNull", "flags", "flagsReadError"}, key)) require(jsonNull(info.get(key)), "Unobserved flags have dependent extinfo facts");
            }
            return;
        }
        long flags = integer(flagsValue, "extinfo flags", 0, MAX_EXACT);
        require(jsonNull(info.get("flagsReadError")), "Observed extinfo flags also claim a read error");
        if ((flags & 0x10L) == 0) {
            for (String key : FD_FIELDS) require(jsonNull(info.get(key)), "Unused library FD field is not null");
        } else if (jsonNull(info.get("libraryFd"))) {
            require(!jsonNull(info.get("libraryFdReadError")), "Unobserved library FD lacks its read error");
            for (String key : FD_IDENTITY_FIELDS) require(jsonNull(info.get(key)), "Unobserved library FD has invented identity");
        } else {
            integer(info.get("libraryFd"), "library FD", Integer.MIN_VALUE, Integer.MAX_VALUE);
            require(jsonNull(info.get("libraryFdReadError")), "Observed library FD also claims a read error");
            Object path = info.get("libraryFdPath");
            if (!jsonNull(path)) require(path instanceof String && !((String) path).isEmpty() && ((String) path).length() < 4096
                    && ((String) path).indexOf('\0') < 0, "Invalid observed library FD path");
            Object major = info.get("libraryFdDeviceMajor");
            Object minor = info.get("libraryFdDeviceMinor");
            Object inode = info.get("libraryFdInode");
            boolean empty = jsonNull(major) && jsonNull(minor) && jsonNull(inode);
            boolean full = !jsonNull(major) && !jsonNull(minor) && !jsonNull(inode);
            require(empty || full, "Partial observed library FD device/inode identity");
            if (full) {
                integer(major, "FD device major", 0, UINT32_MAX);
                integer(minor, "FD device minor", 0, UINT32_MAX);
                integer(inode, "FD inode", 0, MAX_EXACT);
            }
            if (jsonNull(path) || empty) require(!jsonNull(info.get("libraryFdIdentityError")), "Missing FD identity lacks an observation error");
            // No post hoc stat(path): only the native entry-time /proc/TID/fd
            // observation can identify the FD. Partial evidence cannot pass.
        }
        // OFFSET is observed independently of USE_LIBRARY_FD, as in native ABI.
        if ((flags & 0x20L) == 0) require(jsonNull(info.get("libraryFdOffset")) && jsonNull(info.get("libraryFdOffsetReadError")), "Unused FD offset is not null");
        else if (jsonNull(info.get("libraryFdOffset"))) require(!jsonNull(info.get("libraryFdOffsetReadError")), "Unobserved FD offset lacks its read error");
        else {
            integer(info.get("libraryFdOffset"), "FD offset", Long.MIN_VALUE, Long.MAX_VALUE);
            require(jsonNull(info.get("libraryFdOffsetReadError")), "Observed FD offset also claims a read error");
        }
    }

    private static void observationError(Object value, String label, Review review) throws Exception {
        if (jsonNull(value)) return;
        require(value instanceof String && !((String) value).isEmpty() && ((String) value).length() <= 159, "Invalid observation error: " + label);
        String pattern;
        switch (label) {
            case "filename.readError": pattern = "loader-filename-(?:read:errno=[0-9]+|unterminated)"; break;
            case "extinfo.flagsReadError": pattern = "loader-extinfo-flags-read:errno=[0-9]+"; break;
            case "extinfo.libraryFdReadError": pattern = "loader-extinfo-library-fd-read:errno=[0-9]+"; break;
            case "extinfo.libraryFdIdentityError": pattern = "loader-extinfo-library-fd-(?:stat|path):errno=[0-9]+"; break;
            case "extinfo.libraryFdOffsetReadError": pattern = "loader-extinfo-library-fd-offset-read:errno=[0-9]+"; break;
            default: throw new IOException("Unsupported observer error field: " + label);
        }
        require(((String) value).matches(pattern), "Unsupported native observation error: " + label);
        review.gap(label + ": " + value);
    }

    private static void snapshotPrivateIdentity(File file, Set<FileIdentity> identities, Review review) throws Exception {
        try {
            StructStat stat = Os.stat(file.getAbsolutePath());
            require(OsConstants.S_ISREG(stat.st_mode) && stat.st_ino > 0, "Private input is not an observed regular file");
            identities.add(new FileIdentity(((stat.st_dev >>> 8) & 0xfffL) | ((stat.st_dev >>> 32) & 0xfffff000L),
                    (stat.st_dev & 0xffL) | ((stat.st_dev >>> 12) & 0xffffff00L), stat.st_ino));
        } catch (Exception error) { review.gap("Private input stat identity is unavailable: " + file.getName()); }
    }

    private static boolean matchesPrivateIdentity(JSONObject info, Set<FileIdentity> identities) {
        try {
            return identities.contains(new FileIdentity(integer(info.get("libraryFdDeviceMajor"), "FD major", 0, UINT32_MAX),
                    integer(info.get("libraryFdDeviceMinor"), "FD minor", 0, UINT32_MAX), integer(info.get("libraryFdInode"), "FD inode", 1, MAX_EXACT)));
        } catch (Exception unavailable) { return false; }
    }

    private static boolean privateLinkHexTarget(String hex, Set<String> expectedPaths) {
        int chars = Math.min(hex.length(), 8192) & ~1;
        try { return privateLinkTarget(decodeHex(hex.substring(0, chars), false), expectedPaths); }
        catch (IOException impossible) { return false; }
    }

    private static byte[] decodeHex(String hex, boolean exact) throws IOException {
        byte[] output = new byte[hex.length() / 2];
        int count = 0;
        for (int index = 0; index + 1 < hex.length(); index += 2) {
            int high = hexDigit(hex.charAt(index));
            int low = hexDigit(hex.charAt(index + 1));
            if (high < 0 || low < 0) {
                require(!exact, "Filename hex is not canonical lowercase ASCII");
                break;
            }
            output[count++] = (byte) ((high << 4) | low);
        }
        return Arrays.copyOf(output, count);
    }

    private static int hexDigit(char value) {
        if (value >= '0' && value <= '9') return value - '0';
        if (value >= 'a' && value <= 'f') return value - 'a' + 10;
        return -1;
    }

    private static boolean privateLinkTarget(byte[] raw, Set<String> expectedPaths) {
        String bytes = new String(raw, StandardCharsets.ISO_8859_1);
        if (bytes.endsWith(" (deleted)")) bytes = bytes.substring(0, bytes.length() - 10);
        if (bytes.contains("libqfli_link_") || bytes.contains("crtbegin_so.o") || bytes.contains("crtend_so.o")) return true;
        for (String path : expectedPaths) if (Arrays.equals(raw, utf8(path)) || bytes.equals(path)) return true;
        String basename = basename(bytes);
        return bytes.contains("sysroot/") && contains(new String[]{"libc.so", "libm.so", "libdl.so"}, basename);
    }

    private static void addRead(TreeMap<Long, Long> ranges, long start, long end) {
        Map.Entry<Long, Long> before = ranges.floorEntry(start);
        if (before != null && before.getValue() >= start) {
            start = before.getKey();
            end = Math.max(end, before.getValue());
            ranges.remove(before.getKey());
        }
        Map.Entry<Long, Long> next;
        while ((next = ranges.ceilingEntry(start)) != null && next.getKey() <= end) {
            end = Math.max(end, next.getValue());
            ranges.remove(next.getKey());
        }
        ranges.put(start, end);
    }

    private static boolean exactInteger(Object value) { return value instanceof Integer || value instanceof Long; }
    private static long integer(Object value, String label, long minimum, long maximum) throws IOException {
        require(exactInteger(value), "Non-exact integer: " + label);
        long number = ((Number) value).longValue();
        require(number >= minimum && number <= maximum, "Integer outside bounds: " + label);
        return number;
    }
    private static boolean bool(JSONObject object, String key) throws Exception {
        require(object != null && object.get(key) instanceof Boolean, "Nonboolean field: " + key);
        return (Boolean) object.get(key);
    }
    private static String text(JSONObject object, String key) throws Exception {
        require(object != null && object.get(key) instanceof String, "Nonstring field: " + key);
        return (String) object.get(key);
    }
    private static JSONObject object(JSONObject parent, String key) throws Exception {
        require(parent != null && parent.get(key) instanceof JSONObject, "Nonobject field: " + key);
        return (JSONObject) parent.get(key);
    }
    private static JSONArray array(JSONObject parent, String key) throws Exception {
        require(parent != null && parent.get(key) instanceof JSONArray, "Nonarray field: " + key);
        return (JSONArray) parent.get(key);
    }
    private static void keys(JSONObject object, String... expected) throws Exception {
        Set<String> names = new HashSet<>();
        java.util.Iterator<String> iterator = object.keys();
        while (iterator.hasNext()) names.add(iterator.next());
        require(names.size() == expected.length && names.containsAll(Arrays.asList(expected)), "Unknown/missing trace/2 fields");
    }
    private static String absolutePath(String path) throws IOException {
        require(path.startsWith("/") && path.length() < 4096 && path.indexOf('\0') < 0, "Invalid absolute observation path");
        String[] parts = path.split("/", -1);
        for (int index = 1; index < parts.length; index++) require(!parts[index].isEmpty() && !parts[index].equals(".")
                && !parts[index].equals(".."), "Noncanonical observation path");
        return path;
    }
    private static boolean contains(String[] values, String expected) { return Arrays.asList(values).contains(expected); }
    private static boolean jsonNull(Object value) { return value == null || value == JSONObject.NULL; }
    private static byte[] utf8(String value) { return value.getBytes(StandardCharsets.UTF_8); }
    private static String basename(String path) { return path.substring(path.lastIndexOf('/') + 1); }
    private static String readKey(long pid, String path) { return pid + "\0" + path; }
    private static boolean cleanupReason(String reason) {
        return reason.equals("trace-cleanup-incomplete") || reason.startsWith("cleanup-wait:")
                || reason.equals("tracee-exit-unobserved") || reason.equals("tracee-required-forced-cleanup");
    }
    private static JSONArray sortedJson(Set<String> values) {
        List<String> sorted = new ArrayList<>(values);
        Collections.sort(sorted);
        return new JSONArray(sorted);
    }
    private static String message(Exception error) { return error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage(); }
    private static void require(boolean condition, String reason) throws IOException { if (!condition) throw new IOException(reason); }

    private static final class Review {
        final JSONArray errors;
        final JSONObject result;
        final Set<String> messages = new LinkedHashSet<>();
        boolean invalid, incomplete, unsafe;
        Review(JSONArray errors, JSONObject result) throws Exception {
            this.errors = errors;
            this.result = result;
            result.put("nativeComplete", false);
        }
        void problem(String value) { invalid = true; note("Native trace invalid: " + value); }
        void gap(String value) { incomplete = true; note(value); }
        void unsafe(String value) throws Exception {
            unsafe = true;
            result.put("traceViolation", true);
            note(value);
        }
        void note(String value) {
            if (messages.size() < 128 && messages.add(value)) errors.put(value.length() > 1024 ? value.substring(0, 1024) : value);
        }
        boolean clean() { return !invalid && !incomplete && !unsafe; }
    }
    private static final class TaskState {
        final long pid;
        boolean live = true, armedEver;
        String executable, pendingArm;
        Map<String, Long> arm;
        final List<MapEvent> maps = new ArrayList<>();
        TaskState(long pid, String executable, String pendingArm) { this.pid = pid; this.executable = executable; this.pendingArm = pendingArm; }
    }
    private static final class MapEvent {
        final String path;
        final long address, length, offset, protection;
        MapEvent(String path, long address, long length, long offset, long protection) {
            this.path = path; this.address = address; this.length = length; this.offset = offset; this.protection = protection;
        }
    }
    private static final class PrivateMap {
        final long pid, offset, length;
        final String path;
        PrivateMap(long pid, String path, long offset, long length) { this.pid = pid; this.path = path; this.offset = offset; this.length = length; }
    }
    private static final class LoadRequest {
        final byte[] filename;
        final boolean terminated;
        LoadRequest(byte[] filename, boolean terminated) { this.filename = filename; this.terminated = terminated; }
    }
    private static final class FileIdentity {
        final long major, minor, inode;
        FileIdentity(long major, long minor, long inode) { this.major = major; this.minor = minor; this.inode = inode; }
        @Override public boolean equals(Object other) {
            if (!(other instanceof FileIdentity)) return false;
            FileIdentity value = (FileIdentity) other;
            return major == value.major && minor == value.minor && inode == value.inode;
        }
        @Override public int hashCode() { return Arrays.hashCode(new long[]{major, minor, inode}); }
    }
    private static final class LinkerIdentity {
        final String path, buildId, sha;
        final long size, inode, major, minor;
        LinkerIdentity(String path, long size, long inode, long major, long minor, String buildId, String sha) {
            this.path = path; this.size = size; this.inode = inode; this.major = major; this.minor = minor; this.buildId = buildId; this.sha = sha;
        }
        @Override public boolean equals(Object other) {
            if (!(other instanceof LinkerIdentity)) return false;
            LinkerIdentity value = (LinkerIdentity) other;
            return path.equals(value.path) && size == value.size && inode == value.inode && major == value.major
                    && minor == value.minor && buildId.equals(value.buildId) && sha.equals(value.sha);
        }
        @Override public int hashCode() { return Arrays.hashCode(new Object[]{path, size, inode, major, minor, buildId, sha}); }
    }
}
