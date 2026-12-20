import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption

plugins {
    id("com.android.application")
}

fun requiredProperty(name: String): String =
    providers.gradleProperty(name).orNull?.takeIf { it.isNotBlank() }
        ?: throw GradleException("Required Gradle property is missing: -P$name=<value>")

val toolchainInputDirectory = File(requiredProperty("qfliToolchainInputDir")).also {
    require(it.isAbsolute) { "qfliToolchainInputDir must be an absolute path." }
}.toPath().normalize()

val toolchainVersionName = requiredProperty("qfliToolchainVersionName").also {
    require(Regex("[0-9][A-Za-z0-9._-]{0,63}").matches(it)) {
        "qfliToolchainVersionName must match [0-9][A-Za-z0-9._-]{0,63}."
    }
}
val toolchainVersionCodeText = requiredProperty("qfliToolchainVersionCode")
val toolchainVersionCode = toolchainVersionCodeText.toIntOrNull()?.takeIf {
    Regex("[1-9][0-9]*").matches(toolchainVersionCodeText) && it in 1..2100000000
} ?: throw GradleException("qfliToolchainVersionCode must be a decimal integer in 1..2100000000.")

val toolchainAbis = listOf("arm64-v8a", "x86_64")
val toolchainJniDirectory = toolchainInputDirectory.resolve("jniLibs").toFile()
val toolchainAssetsDirectory = toolchainInputDirectory.resolve("assets").toFile()
val toolchainResourcesDirectory = toolchainInputDirectory.resolve("res").toFile()

android {
    namespace = "com.azurekiln.qfli.cpp.toolchain"
    compileSdk = 36
    ndkVersion = "27.0.12077973"

    defaultConfig {
        applicationId = "com.azurekiln.qfli.cpp.toolchain"
        minSdk = 24
        targetSdk = 36
        versionCode = toolchainVersionCode
        versionName = toolchainVersionName
        ndk {
            abiFilters.addAll(toolchainAbis)
        }
    }

    // These are the only generated inputs. Never fall back to the Flutter app.
    sourceSets.getByName("main") {
        manifest.srcFile("src/main/AndroidManifest.xml")
        java.setSrcDirs(emptyList<String>())
        jniLibs.setSrcDirs(listOf(toolchainJniDirectory))
        assets.setSrcDirs(listOf(toolchainAssetsDirectory))
        res.setSrcDirs(listOf(toolchainResourcesDirectory))
    }

    splits {
        abi {
            isEnable = false
        }
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
            // The installed manifest hashes the staged native bytes, including runtimes.
            keepDebugSymbols.add("**/*.so")
        }
    }

    buildFeatures {
        buildConfig = false
        resValues = false
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildTypes {
        getByName("release") {
            // AGP generates R classes for manifest metadata even with no Java sources.
            // Shrink those unused classes so this native-only APK ships without DEX.
            isMinifyEnabled = true
            isShrinkResources = false
            signingConfig = null
        }
    }
}

val validateToolchainInputs = tasks.register("validateToolchainInputs") {
    group = "verification"
    description = "Require the staged dual-ABI driver, assets and metadata resources."
    inputs.dir(toolchainJniDirectory)
    inputs.dir(toolchainAssetsDirectory)
    inputs.dir(toolchainResourcesDirectory)
    inputs.property("toolchainVersionName", toolchainVersionName)
    inputs.property("toolchainVersionCode", toolchainVersionCode)

    doLast {
        val requiredDirectories = listOf("", "jniLibs", "assets", "res") +
            toolchainAbis.map { "jniLibs/$it" }
        for (relative in requiredDirectories) {
            val directory = toolchainInputDirectory.resolve(relative)
            check(Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
                "Missing or non-directory toolchain input: $directory"
            }
        }
        val requiredFiles = toolchainAbis.map { "jniLibs/$it/libqfli_toolchain.so" } + listOf(
            "assets/qfli-toolchain/manifest.json",
            "assets/qfli-toolchain/capabilities.json",
            "res/values/qfli_toolchain_metadata.xml",
        )
        for (relative in requiredFiles) {
            val file = toolchainInputDirectory.resolve(relative)
            check(Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) && Files.size(file) > 0) {
                "Missing, empty or non-regular toolchain input: $file"
            }
        }
        // Staging and hosted package gates own schema, version, ELF and hash validation.
    }
}

tasks.matching { it.name == "preBuild" }.configureEach {
    dependsOn(validateToolchainInputs)
}
