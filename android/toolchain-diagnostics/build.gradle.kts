import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption

plugins {
    id("com.android.application")
}

val gateDInputDirectory = providers.gradleProperty("gateDInputDir").orNull
    ?.takeIf { it.isNotBlank() }?.let { File(it) }
    ?: throw GradleException("Supply -PgateDInputDir=<absolute fresh Gate D stage directory>.")
require(gateDInputDirectory.isAbsolute) { "gateDInputDir must be absolute." }
val gateDRoot = gateDInputDirectory.toPath().normalize()
val gateDAbis = listOf("arm64-v8a", "x86_64")
val originalNames = listOf(
    "libqfli_clang.so", "libqfli-ld.lld-.so", "libqfli_executor.so", "libc++_shared.so",
    "libqfli_link_crtbegin.so", "libqfli_link_crtend.so",
    "libqfli_link_stub_libc.so", "libqfli_link_stub_libm.so", "libqfli_link_stub_libdl.so",
)

android {
    namespace = "com.azurekiln.qfli.cpp.linkdiagnostic"
    compileSdk = 36
    ndkVersion = "27.0.12077973"

    defaultConfig {
        applicationId = "com.azurekiln.qfli.cpp.linkdiagnostic"
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "0.0.1-gate-d"
        ndk { abiFilters.addAll(gateDAbis) }
    }

    sourceSets.getByName("main") {
        manifest.srcFile("src/main/AndroidManifest.xml")
        java.setSrcDirs(listOf("src/main/java"))
        jniLibs.setSrcDirs(listOf(gateDRoot.resolve("jniLibs").toFile()))
        assets.setSrcDirs(listOf(gateDRoot.resolve("assets").toFile()))
    }

    splits { abi { isEnable = false } }
    packaging {
        jniLibs {
            useLegacyPackaging = true
            // CRT/stub/tool bytes are diagnostic subjects, never AGP strip inputs.
            keepDebugSymbols.add("**/*.so")
        }
    }
    buildFeatures { buildConfig = false; resValues = false }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildTypes {
        getByName("debug") {
            isDebuggable = true
            isMinifyEnabled = false
            isShrinkResources = false
        }
        getByName("release") {
            signingConfig = null
            isMinifyEnabled = false
            isShrinkResources = false
        }
    }
}

// This target is deliberately not a release producer or an extension candidate.
androidComponents {
    beforeVariants(selector().withBuildType("release")) { it.enable = false }
}

val validateGateDInputs = tasks.register("validateGateDInputs") {
    group = "verification"
    inputs.dir(gateDRoot.resolve("jniLibs").toFile())
    inputs.dir(gateDRoot.resolve("assets").toFile())
    inputs.file(gateDRoot.resolve("stage-evidence.json").toFile())
    doLast {
        val required = mutableListOf(
            "stage-evidence.json", "assets/gate-d/driver-profile.json",
        )
        for (abi in gateDAbis) {
            required.add("assets/gate-d/input-profiles/$abi.json")
            required.add("assets/qfli_toolchain/$abi.zip")
            val names = originalNames + listOf(
                "libqfli_toolchain.so", "libqfli_gate_d_mapped.so", "libqfli_gate_d_trace.so",
            )
            for (name in names) required.add("jniLibs/$abi/$name")
        }
        for (relative in required) {
            val file = gateDRoot.resolve(relative)
            check(Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) && Files.size(file) > 0) {
                "Missing/empty/nonregular diagnostic input: $file"
            }
        }
        // stage_apk.py and its post-APK comparison own hashes, exact inventories
        // and ELF facts. No production ET_REL exception is introduced here.
    }
}

tasks.matching { it.name == "preBuild" }.configureEach { dependsOn(validateGateDInputs) }
