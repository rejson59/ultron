pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
        maven("https://chaquo.com/maven")   // Chaquopy: the Python runtime for Android
    }
}
rootProject.name = "Ultron"
include(":app")
