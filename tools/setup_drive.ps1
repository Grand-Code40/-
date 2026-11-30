param(
    [switch]$Launch,
    [switch]$CheckOnly
)
# No action is performed at application startup. The Connect button uses -Launch.
# Without -Launch this prepares/verifies the installer only; it never signs in.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$appRoot = 'D:\DrawingAI_runs\transcriber-app-2026-11-01'
$cachePath = Join-Path $appRoot 'cache\google-drive'
$downloadRoot = Join-Path $appRoot 'drive-setup'
$installer = Join-Path $downloadRoot 'GoogleDriveSetup.exe'
$installerUrl = 'https://dl.google.com/drive-file-stream/GoogleDriveSetup.exe'

function Write-Event([string]$stage, [string]$message) {
    Write-Output ('@@' + (@{stage=$stage; message=$message} | ConvertTo-Json -Compress))
}

function Get-DriveExecutable {
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
        if (-not $base) { continue }
        foreach ($name in @('Drive File Stream', 'DriveFS')) {
            $root = Join-Path $base ('Google\' + $name)
            if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
            $versions = @(Get-ChildItem -LiteralPath $root -Directory | Sort-Object {
                try { [version]$_.Name } catch { [version]'0.0' }
            } -Descending)
            foreach ($folder in @($versions.FullName) + @($root)) {
                $candidate = Join-Path $folder 'GoogleDriveFS.exe'
                if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
            }
        }
    }
    return $null
}

function Get-Setting([string]$key, [string]$name) {
    if (Test-Path -LiteralPath $key) {
        $value = (Get-ItemProperty -LiteralPath $key -Name $name -ErrorAction SilentlyContinue).$name
        if ($value -is [string] -and $value.Trim()) {
            return [Environment]::ExpandEnvironmentVariables($value)
        }
    }
    return $null
}

function Test-CacheOnRuns([string]$path) {
    if (-not $path) { return $false }
    try {
        $full = [IO.Path]::GetFullPath($path).TrimEnd('\')
        return $full.StartsWith('D:\DrawingAI_runs\', [StringComparison]::OrdinalIgnoreCase)
    } catch { return $false }
}

function Assert-GoogleSignature([string]$path) {
    $signature = Get-AuthenticodeSignature -LiteralPath $path
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
        $signature.SignerCertificate.Subject -notmatch '(^|,\s*)O=Google (LLC|Inc\.?)(,|$)') {
        throw 'Не удалось проверить цифровую подпись Google. Установщик не запущен.'
    }
}

try {
    $client = Get-DriveExecutable
    $override = Get-Setting 'HKLM:\Software\Policies\Google\DriveFS' 'ContentCachePath'
    $effective = $override
    if (-not $effective) { $effective = Get-Setting 'HKCU:\Software\Google\DriveFS' 'ContentCachePath' }
    if (-not $effective) { $effective = Get-Setting 'HKLM:\Software\Google\DriveFS' 'ContentCachePath' }
    if ($CheckOnly) {
        Write-Output ('@@' + (@{stage='drive_setup_status'; installed=[bool]$client;
                             cache_on_d=[bool](Test-CacheOnRuns $effective)} | ConvertTo-Json -Compress))
        exit 0
    }
    if (-not (Test-Path -LiteralPath 'D:\' -PathType Container)) {
        throw 'Диск D: недоступен. Подключение Google Диска остановлено.'
    }
    if ((Get-Volume -DriveLetter D).FileSystem -ne 'NTFS') {
        throw 'Для кеша Google Диска нужен локальный раздел D: с NTFS.'
    }
    foreach ($folder in @($downloadRoot, (Join-Path $appRoot 'temp'))) {
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
    }
    $env:TEMP = Join-Path $appRoot 'temp'
    $env:TMP = $env:TEMP
    if ($client) {
        Assert-GoogleSignature $client
    } else {
        if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
            Write-Event 'drive_setup_downloading' 'Скачивается официальный установщик Google Диска.'
            $partial = Join-Path $downloadRoot 'GoogleDriveSetup.download.exe'
            # The exact owned path is under the fixed D: download directory.
            if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
            try {
                Invoke-WebRequest -Uri $installerUrl -OutFile $partial -UseBasicParsing -TimeoutSec 120
                Assert-GoogleSignature $partial
                Move-Item -LiteralPath $partial -Destination $installer
            } catch {
                if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
                throw
            }
        }
        Assert-GoogleSignature $installer
    }
    if (-not $Launch) {
        Write-Event 'drive_setup_prepared' 'Установщик проверен. Установка и вход в аккаунт не запускались.'
        exit 0
    }
    if ($override -and -not (Test-CacheOnRuns $override)) {
        throw 'Администратор закрепил кеш Google Диска вне D:\DrawingAI_runs. Измените эту политику перед подключением.'
    }
    if (Test-CacheOnRuns $effective) {
        $cachePath = [IO.Path]::GetFullPath($effective)
    } else {
        if (Get-Process -Name GoogleDriveFS -ErrorAction SilentlyContinue) {
            throw 'Закройте Google Диск через его меню и снова нажмите «Подключить»: сначала нужно перенести кеш на D:.'
        }
        New-Item -Path 'HKCU:\Software\Google\DriveFS' -Force | Out-Null
        New-ItemProperty -LiteralPath 'HKCU:\Software\Google\DriveFS' -Name ContentCachePath `
            -Value $cachePath -PropertyType String -Force | Out-Null
    }
    New-Item -ItemType Directory -Path $cachePath -Force | Out-Null
    Write-Event 'drive_setup_launching' 'Открывается Google Диск. Завершите установку и войдите в свой аккаунт.'
    # Interactive UI is explicitly requested by the Connect button. Return at once;
    # this application never owns or terminates the Google installer/client.
    if ($client) {
        Start-Process -FilePath $client -WorkingDirectory (Split-Path -Parent $client) -WindowStyle Normal | Out-Null
    } else {
        Start-Process -FilePath $installer -WorkingDirectory $downloadRoot -WindowStyle Normal | Out-Null
    }
    Write-Event 'drive_setup_launched' 'После входа вернитесь сюда и выберите папку внутри «Мой диск».'
    exit 0
} catch {
    Write-Output $_.Exception.Message
    exit 1
}
