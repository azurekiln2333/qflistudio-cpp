package com.azurekiln.qfli.cpp.linkdiagnostic;

import android.content.res.AssetManager;
import android.util.JsonReader;
import android.util.JsonToken;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.FilterInputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/** Hash the entire original profile; stream past large, independently collected ELF tables. */
final class InputProfileReader {
    static final long MAX_BYTES = 512L * 1024 * 1024;
    private static final int MAX_ROWS = 100000;

    private InputProfileReader() {}

    static JSONObject descriptor(AssetManager assets, String name) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long length = 0;
        try (InputStream stream = assets.open(name)) {
            byte[] buffer = new byte[65536];
            int count;
            while ((count = stream.read(buffer)) != -1) {
                DiagnosticFiles.require(count > 0 && count <= MAX_BYTES - length,
                        "Complete input profile exceeds 512 MiB cap");
                length += count;
                digest.update(buffer, 0, count);
            }
        }
        return new JSONObject().put("asset", name).put("size", length)
                .put("sha256", DiagnosticFiles.hex(digest.digest()));
    }

    static JSONObject read(AssetManager assets, String name) throws Exception {
        try (InputStream raw = assets.open(name);
                InputStream bounded = new FilterInputStream(raw) {
                    long count;
                    @Override public int read() throws java.io.IOException {
                        int value = super.read();
                        if (value >= 0 && ++count > MAX_BYTES) throw new java.io.IOException("Profile read cap");
                        return value;
                    }
                    @Override public int read(byte[] bytes, int offset, int length) throws java.io.IOException {
                        int result = in.read(bytes, offset, length);
                        if (result > 0 && (count += result) > MAX_BYTES) throw new java.io.IOException("Profile read cap");
                        return result;
                    }
                };
                JsonReader reader = new JsonReader(new InputStreamReader(bounded, StandardCharsets.UTF_8))) {
            reader.setLenient(false);
            JSONObject result = object(reader, "root");
            DiagnosticFiles.require(reader.peek() == JsonToken.END_DOCUMENT, "Trailing input profile JSON");
            return result;
        }
    }

    private static Set<String> fields(String kind) {
        switch (kind) {
            case "root": return new HashSet<>(Arrays.asList("schema", "diagnosticOnly", "abi", "source",
                    "producer", "nativeFiles", "linkInputs", "resourceMembers", "resourceZip"));
            case "source": return new HashSet<>(Arrays.asList("repository", "sha"));
            case "producer": return new HashSet<>(Arrays.asList("runId", "attempt", "jobId"));
            case "native": return new HashSet<>(Arrays.asList("path", "file", "abi", "role", "size", "sha256", "profile"));
            case "link": return new HashSet<>(Arrays.asList("path", "file", "abi", "api", "triple", "role", "format", "size", "sha256"));
            case "profile": return new HashSet<>(Arrays.asList("kind", "needed", "rpath", "runpath"));
            default: return new HashSet<>(Arrays.asList("path", "size", "sha256"));
        }
    }

    private static JSONObject object(JsonReader reader, String kind) throws Exception {
        JSONObject result = new JSONObject();
        Set<String> wanted = fields(kind);
        Set<String> seen = new HashSet<>();
        reader.beginObject();
        while (reader.hasNext()) {
            String key = reader.nextName();
            DiagnosticFiles.require(key.length() <= 4096 && seen.add(key), "Duplicate/oversized input profile key");
            if (!wanted.contains(key)) {
                reader.skipValue();
            } else if (key.equals("source") || key.equals("producer") || key.equals("profile")) {
                result.put(key, object(reader, key));
            } else if (key.equals("resourceZip")) {
                result.put(key, object(reader, "resource"));
            } else if (key.equals("nativeFiles") || key.equals("linkInputs") || key.equals("resourceMembers")) {
                String rowKind = key.equals("nativeFiles") ? "native" : key.equals("linkInputs") ? "link" : "resource";
                JSONArray rows = new JSONArray();
                reader.beginArray();
                while (reader.hasNext()) {
                    DiagnosticFiles.require(rows.length() < MAX_ROWS, "Input profile row count exceeds cap");
                    rows.put(object(reader, rowKind));
                }
                reader.endArray();
                result.put(key, rows);
            } else if (key.equals("needed") || key.equals("rpath") || key.equals("runpath")) {
                JSONArray values = new JSONArray();
                reader.beginArray();
                while (reader.hasNext()) {
                    DiagnosticFiles.require(values.length() < 4096, "ELF dynamic string count exceeds cap");
                    String value = reader.nextString();
                    DiagnosticFiles.require(value.length() <= 4096, "ELF dynamic string exceeds cap");
                    values.put(value);
                }
                reader.endArray();
                result.put(key, values);
            } else if (reader.peek() == JsonToken.BOOLEAN) {
                result.put(key, reader.nextBoolean());
            } else if (reader.peek() == JsonToken.NUMBER) {
                result.put(key, reader.nextLong());
            } else {
                String value = reader.nextString();
                DiagnosticFiles.require(value.length() <= 8192, "Input profile scalar exceeds cap");
                result.put(key, value);
            }
        }
        reader.endObject();
        return result;
    }
}
