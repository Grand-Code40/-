plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
}
val outputRoot = providers.gradleProperty("outputRoot").orElse("D:/DrawingAI_runs/android-transcriber-2026-11-09/build")
allprojects { layout.buildDirectory.set(file("${outputRoot.get()}/${project.name}")) }
