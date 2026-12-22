import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Signed like :app, with the same key: the two only talk to each other when their keys match.
val signing = Properties().apply {
    val f = File(System.getProperty("user.home"), ".syncpad/signing.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}
val publicBuild = project.hasProperty("public")

// Always SyncPad's own version, so a release has one number to change.
val appBuild = rootDir.resolve("app/build.gradle.kts").readText()
fun fromApp(pattern: String) = Regex(pattern).find(appBuild)?.groupValues?.get(1) ?: error("No $pattern in app/build.gradle.kts")

android {
    if (publicBuild) signingConfigs.create("public") {
        storeFile = File(signing.getProperty("store") ?: error("No ~/.syncpad/signing.properties"))
        storePassword = signing.getProperty("password")
        keyAlias = signing.getProperty("alias")
        keyPassword = signing.getProperty("password")
    }
    namespace = "dev.syncpad.control"
    compileSdk = 36
    defaultConfig {
        applicationId = "dev.syncpad.control"
        minSdk = 28
        targetSdk = 36
        versionCode = fromApp("""versionCode = (\d+)""").toInt()
        versionName = fromApp("versionName = \"([\\d.]+)\"")
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            signingConfig = signingConfigs.getByName(if (publicBuild) "public" else "debug")
        }
    }
    // What the two apps say to each other is one file, kept in SyncPad.
    sourceSets["main"].java.srcDir("../app/src/main/java/dev/syncpad/app/control/wire")
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlin { jvmToolchain(17) }
    packaging { resources.excludes += listOf("kotlin/**", "META-INF/**", "DebugProbesKt.bin", "kotlin-tooling-metadata.json") }
    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            all {
                it.javaLauncher.set(javaToolchains.launcherFor { languageVersion.set(JavaLanguageVersion.of(21)) })
                it.systemProperty("syncpad.shots", rootDir.resolve("control/build/shots").path)
                it.systemProperty("robolectric.graphicsMode", "NATIVE")
                it.systemProperty("robolectric.pixelCopyRenderMode", "hardware")
                it.testLogging {
                    events("passed", "failed", "standardOut")
                    exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
                }
            }
        }
    }
}

dependencies {
    compileOnly("androidx.annotation:annotation:1.9.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16")
}
