// Root build file. Plugins are declared here and applied in :app.
// AGP 9 compiles Kotlin itself (built-in Kotlin), so there is no kotlin-android
// plugin here any more - applying it fails with "the 'org.jetbrains.kotlin.android'
// plugin is no longer required for Kotlin support since AGP 9.0".
plugins {
    id("com.android.application") version "9.5.0" apply false
}
