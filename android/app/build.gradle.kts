plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }
val runRoot = "D:/DrawingAI_runs/android-transcriber-2026-11-09"
android {
    namespace = "ru.transcription.calls"
    compileSdk = 35
    defaultConfig {
        applicationId = "ru.transcription.calls"
        minSdk = 31
        targetSdk = 35
        versionCode = 3
        versionName = "0.3.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    signingConfigs.getByName("debug") {
        storeFile = file(providers.gradleProperty("debugKeystore").orElse("$runRoot/signing/debug.keystore").get())
    }
    buildTypes { release { isMinifyEnabled = false } }
    buildFeatures { buildConfig = true; aidl = true }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    sourceSets.getByName("main") {
        assets.srcDir(providers.gradleProperty("modelDir").orElse("$runRoot/model").get())
        assets.srcDir(providers.gradleProperty("fontDir").orElse("D:/DrawingAI_runs/transcriber-app-2026-11-01/app/assets/fonts").get())
    }
    sourceSets.getByName("androidTest").assets.srcDir(layout.buildDirectory.dir("generated/testAudio"))
    androidResources { noCompress += listOf("onnx", "txt") }
    packaging { jniLibs { useLegacyPackaging = false } }
    testOptions { unitTests.isReturnDefaultValues = true }
}
val prepareTestAudio by tasks.registering(Copy::class) {
    from(providers.gradleProperty("fixtureWav").orElse("$runRoot/asr-check/example.wav"))
    into(layout.buildDirectory.dir("generated/testAudio"))
    rename { "fixture.wav" }
}
tasks.matching { it.name == "preDebugAndroidTestBuild" }.configureEach { dependsOn(prepareTestAudio) }
dependencies {
    implementation(files(providers.gradleProperty("sherpaAar").orElse("$runRoot/deps/sherpa-onnx-2.0.1.aar").get()))
    implementation("androidx.work:work-runtime-ktx:2.10.0")
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")
    implementation("com.google.android.gms:play-services-auth:22.0.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
