plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "dev.ultron.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "dev.ultron.app"
        minSdk = 26            // Android 8: the floor for a foreground service + WebSocket
        targetSdk = 34
        versionCode = 400
        versionName = "0.4.0"

        // The APK carries its own CPython plus the whole package. That is why it
        // is large and why it works with the laptop switched off.
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
        python {
            version = "3.11"
            buildPython("python3.11")
            pip {
                // Only what the agent cannot start without. Everything else is
                // optional and detected at runtime, which keeps the APK and the
                // build time honest.
                install("httpx>=0.27")
                install("pyyaml>=6")
            }
        }
    }

    buildFeatures {
        viewBinding = true
    }

    // Ship the Python package and the PWA web UI inside the APK.
    sourceSets["main"].assets.srcDirs("src/main/assets", "../src/ultron/web")

    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.webkit:webkit:1.11.0")
}
