plugins {
    id("com.android.application")
}

android {
    namespace = "com.drsamonline.appbuilder"
    // AGP 9 is built for API 36 and requires Build Tools 36.0.0 (see build.yml).
    compileSdk = 36

    defaultConfig {
        applicationId = "com.drsamonline.appbuilder"
        minSdk = 24
        // Deliberately below compileSdk: raising targetSdk changes runtime behaviour
        // (edge-to-edge, storage) in every wrapped app at once. Separate decision.
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
    }

    // Debug-grade signing key committed in the kit so successive builds can be
    // installed over each other.  Swap in your own via repository secrets by
    // setting KEYSTORE_FILE / KEYSTORE_PASSWORD / KEY_ALIAS / KEY_PASSWORD.
    signingConfigs {
        create("release") {
            val ksPath = System.getenv("KEYSTORE_FILE")
            storeFile = if (ksPath != null) file(ksPath) else rootProject.file("../keystore/debug.keystore")
            storePassword = System.getenv("KEYSTORE_PASSWORD") ?: "android"
            keyAlias = System.getenv("KEY_ALIAS") ?: "androiddebugkey"
            keyPassword = System.getenv("KEY_PASSWORD") ?: "android"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
