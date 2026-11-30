param([string]$RunRoot = 'D:\DrawingAI_runs\android-transcriber-2026-11-09')
$ErrorActionPreference = 'Stop'
$runPath = [IO.Path]::GetFullPath($RunRoot)
if (-not $runPath.StartsWith('D:\DrawingAI_runs\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Сборки и временные файлы разрешены только внутри D:\DrawingAI_runs'
}
$env:TEMP = Join-Path $runPath 'tmp'
$env:TMP = $env:TEMP
$env:JAVA_HOME = Join-Path $runPath 'toolchain\jdk-17'
$env:ANDROID_HOME = Join-Path $runPath 'toolchain\sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:GRADLE_USER_HOME = Join-Path $runPath 'gradle-cache'
$prefs = Join-Path $runPath 'android-prefs'
$env:ANDROID_USER_HOME = Join-Path $prefs '.android'
$env:JAVA_TOOL_OPTIONS = "-Djava.io.tmpdir=$($env:TEMP) -Duser.home=$prefs"
$stage = Join-Path $runPath ('source-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$signing = Join-Path $runPath 'signing'
@($env:TEMP, $prefs, $stage, $signing) | ForEach-Object { New-Item -ItemType Directory -Force -Path $_ | Out-Null }
Get-ChildItem -LiteralPath $PSScriptRoot | Copy-Item -Destination $stage -Recurse -Force
$keystore = Join-Path $signing 'debug.keystore'
if (-not (Test-Path -LiteralPath $keystore)) {
    & (Join-Path $env:JAVA_HOME 'bin\keytool.exe') -genkeypair -keystore $keystore -storepass android -keypass android -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 -dname 'CN=Transcription Android Debug,O=Local,C=RU'
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать debug-ключ' }
}
$gradle = Join-Path $runPath 'toolchain\gradle-8.9\bin\gradle.bat'
& $gradle -p $stage --project-cache-dir (Join-Path $runPath 'project-cache') --no-daemon `
    "-PoutputRoot=$(Join-Path $runPath 'build')" "-PdebugKeystore=$keystore" `
    "-PsherpaAar=$(Join-Path $runPath 'deps\sherpa-onnx-2.0.1.aar')" "-PmodelDir=$(Join-Path $runPath 'model')" `
    "-PfixtureWav=$(Join-Path $runPath 'asr-check\example.wav')" :app:testDebugUnitTest :app:assembleDebug :app:assembleDebugAndroidTest
if ($LASTEXITCODE -ne 0) { throw 'Android-сборка не прошла' }
Write-Output "APK: $(Join-Path $runPath 'build\app\outputs\apk\debug\app-debug.apk')"
Write-Output "Временную копию исходников после проверки можно удалить: $stage"
