package com.azurekiln.qfli.cpp.linkdiagnostic;

import android.content.res.AssetManager;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** App-private bounded I/O. This class never installs or executes a payload. */
final class DiagnosticFiles {
    static final long MAX_ASSET_BYTES = 2147483648L;
    static final int MAX_PROFILE_BYTES = 32 * 1024 * 1024;
    static final int MAX_TRACE_BYTES = 128 * 1024 * 1024;
    static final int MAX_TRACE_PARSE_BYTES = 32 * 1024 * 1024;
    static final int MAX_LOG_BYTES = 2 * 1024 * 1024;
    private static final int BUFFER_BYTES = 65536;

    private DiagnosticFiles() {}

    static void require(boolean condition, String message) throws IOException {
        if (!condition) throw new IOException(message);
    }

    static String relativeName(String name) throws IOException {
        require(name != null && !name.isEmpty() && !name.startsWith("/")
                && name.indexOf('\\') < 0 && name.indexOf('\0') < 0,
                "Invalid relative path");
        String[] segments = name.split("/", -1);
        for (String segment : segments) {
            require(!segment.isEmpty() && !segment.equals(".") && !segment.equals(".."),
                    "Invalid relative path segment: " + name);
        }
        return name;
    }

    static File child(File root, String name) throws Exception {
        File target = new File(root, relativeName(name));
        String prefix = root.getCanonicalPath() + File.separator;
        require(target.getCanonicalPath().startsWith(prefix), "Path escaped private root");
        return target;
    }

    static void freshDirectory(File directory) throws Exception {
        require(!directory.exists() && directory.mkdirs(), "Directory must be fresh: " + directory);
        Os.chmod(directory.getAbsolutePath(), 0700);
    }

    static byte[] read(InputStream input, int maximum) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[BUFFER_BYTES];
        int count;
        while ((count = input.read(buffer)) != -1) {
            require(count > 0 && count <= maximum - output.size(), "Input exceeds bounded read");
            output.write(buffer, 0, count);
        }
        return output.toByteArray();
    }

    static byte[] readFile(File file, int maximum) throws Exception {
        StructStat stat = Os.lstat(file.getAbsolutePath());
        require(OsConstants.S_ISREG(stat.st_mode) && stat.st_size <= maximum,
                "Evidence is not a bounded regular file: " + file);
        try (InputStream input = new FileInputStream(file)) {
            return read(input, maximum);
        }
    }

    static byte[] readAsset(AssetManager assets, String name) throws Exception {
        try (InputStream input = assets.open(name)) {
            return read(input, MAX_PROFILE_BYTES);
        }
    }

    static JSONObject json(byte[] bytes) throws Exception {
        return new JSONObject(new String(bytes, StandardCharsets.UTF_8));
    }

    static void writeNew(File file, byte[] bytes) throws Exception {
        require(file.createNewFile(), "File must be fresh: " + file);
        Os.chmod(file.getAbsolutePath(), 0600);
        try (FileOutputStream output = new FileOutputStream(file)) {
            output.write(bytes);
            output.getFD().sync();
        }
    }

    static void writeJson(File file, JSONObject document) throws Exception {
        writeNew(file, (document.toString(2) + "\n").getBytes(StandardCharsets.UTF_8));
    }

    static String hex(byte[] bytes) {
        StringBuilder value = new StringBuilder(bytes.length * 2);
        for (byte item : bytes) value.append(String.format(java.util.Locale.ROOT, "%02x", item & 255));
        return value.toString();
    }

    static String hash(byte[] bytes) throws Exception {
        return hex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }

    static JSONObject descriptor(File file, String path, long maximum) throws Exception {
        StructStat stat = Os.lstat(file.getAbsolutePath());
        require(OsConstants.S_ISREG(stat.st_mode) && stat.st_size >= 0 && stat.st_size <= maximum,
                "Not a bounded regular file: " + path);
        String digest;
        try (InputStream input = new FileInputStream(file)) {
            digest = hashStream(input, stat.st_size);
        }
        require(Os.lstat(file.getAbsolutePath()).st_size == stat.st_size, "File changed while hashing");
        return new JSONObject().put("path", path).put("size", stat.st_size).put("sha256", digest);
    }

    static String hashStream(InputStream input, long expectedSize) throws Exception {
        require(expectedSize >= 0 && expectedSize <= MAX_ASSET_BYTES, "Invalid declared byte length");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long length = 0;
        byte[] buffer = new byte[BUFFER_BYTES];
        int count;
        while ((count = input.read(buffer)) != -1) {
            require(count > 0 && count <= expectedSize - length, "Length exceeds declared bytes");
            length += count;
            digest.update(buffer, 0, count);
        }
        require(length == expectedSize, "Truncated declared bytes");
        return hex(digest.digest());
    }

    static void verifyRecord(JSONObject actual, JSONObject expected) throws Exception {
        require(expected.getLong("size") == actual.getLong("size")
                && expected.getString("sha256").matches("[0-9a-f]{64}")
                && expected.getString("sha256").equals(actual.getString("sha256")),
                "Size/hash mismatch: " + actual.optString("path"));
    }

    static void verifyAsset(AssetManager assets, String asset, JSONObject expected) throws Exception {
        require(expected.getString("path").equals("assets/" + asset), "Resource asset path mismatch");
        try (InputStream input = assets.open(asset)) {
            String actual = hashStream(input, expected.getLong("size"));
            require(actual.equals(expected.getString("sha256")), "Original resource ZIP hash mismatch");
        }
    }

    /** Materialize unchanged ZIP bytes; mapped mode replaces only the five pinned leaf paths. */
    static void materialize(AssetManager assets, String asset, File destination,
            JSONArray inventory, Map<String, File> mappings) throws Exception {
        require(inventory.length() > 0 && inventory.length() <= 100000, "Invalid resource inventory count");
        Map<String, JSONObject> records = new HashMap<>();
        long expectedBytes = 0;
        for (int index = 0; index < inventory.length(); index++) {
            JSONObject record = inventory.getJSONObject(index);
            String name = relativeName(record.getString("path"));
            require(records.put(name, record) == null, "Duplicate resource record: " + name);
            long size = record.getLong("size");
            require(size >= 0 && size <= MAX_ASSET_BYTES - expectedBytes, "Resource inventory exceeds bound");
            expectedBytes += size;
        }
        require(records.keySet().containsAll(mappings.keySet()), "Mapped path absent from original inventory");
        freshDirectory(destination);
        Set<String> seen = new HashSet<>();
        int entries = 0;
        try (ZipInputStream zip = new ZipInputStream(assets.open(asset))) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null) {
                require(++entries <= 200000, "ZIP entry count exceeds bound");
                String name = entry.getName();
                if (entry.isDirectory()) {
                    require(name.endsWith("/"), "Malformed ZIP directory");
                    File directory = child(destination, name.substring(0, name.length() - 1));
                    require(directory.isDirectory() || directory.mkdirs(), "Cannot create ZIP directory");
                    zip.closeEntry();
                    continue;
                }
                name = relativeName(name);
                JSONObject record = records.get(name);
                require(record != null && seen.add(name), "Unexpected/duplicate ZIP regular member: " + name);
                long size = record.getLong("size");
                File output = child(destination, name);
                File parent = output.getParentFile();
                require(parent.isDirectory() || parent.mkdirs(), "Cannot create resource parent");
                File mapping = mappings.get(name);
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                long length = 0;
                byte[] buffer = new byte[BUFFER_BYTES];
                FileOutputStream stream = null;
                if (mapping == null) {
                    require(output.createNewFile(), "ZIP target already exists");
                    stream = new FileOutputStream(output);
                }
                try {
                    int count;
                    while ((count = zip.read(buffer)) != -1) {
                        require(count > 0 && count <= size - length, "ZIP member exceeds declared length");
                        length += count;
                        digest.update(buffer, 0, count);
                        if (stream != null) stream.write(buffer, 0, count);
                    }
                } finally {
                    if (stream != null) stream.close();
                }
                require(length == size && hex(digest.digest()).equals(record.getString("sha256")),
                        "ZIP member bytes differ: " + name);
                if (mapping != null) {
                    verifyRecord(descriptor(mapping, mapping.getAbsolutePath(), MAX_ASSET_BYTES), record);
                    Os.symlink(mapping.getAbsolutePath(), output.getAbsolutePath());
                    require(Os.readlink(output.getAbsolutePath()).equals(mapping.getAbsolutePath()),
                            "Mapped link does not bind the installed immutable target");
                }
                zip.closeEntry();
            }
        }
        require(seen.equals(records.keySet()), "ZIP inventory is incomplete");
    }
}
