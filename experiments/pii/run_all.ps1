$ErrorActionPreference='Stop'
$experimentRoot='D:\DrawingAI_runs\pii-comparison-2026-11-01'
$env:TEMP=Join-Path $experimentRoot 'temp'
$env:TMP=$env:TEMP
$env:HF_HOME=Join-Path $experimentRoot 'cache\huggingface'
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$python=Join-Path $experimentRoot '.venv\Scripts\python.exe'
$status=@{phase='waiting';models=@{};updated_at=(Get-Date).ToString('o')}
function Save-Status {
    $status.updated_at=(Get-Date).ToString('o')
    $status | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $experimentRoot 'reports\experiment-status.json') -Encoding utf8
}
foreach ($model in @('llaim','nym','metrika')) {
    $status.models[$model]='waiting'
    if (Test-Path -LiteralPath (Join-Path $experimentRoot ('results\'+$model+'\benchmark.json'))) {
        $status.models[$model]='complete'
    }
}
Save-Status
while (@($status.models.Values | Where-Object { $_ -eq 'waiting' }).Count -gt 0) {
    foreach ($model in @('llaim','nym','metrika')) {
        if ($status.models[$model] -ne 'waiting') { continue }
        if (-not (Test-Path -LiteralPath (Join-Path $experimentRoot 'reports\installation-complete.txt'))) { continue }
        $manifest=Get-Content -LiteralPath (Join-Path $experimentRoot ('reports\'+$model+'-download-manifest.json')) -Raw | ConvertFrom-Json
        $ready=$true
        foreach ($item in $manifest) {
            $path=Join-Path $experimentRoot $item.path
            if (-not (Test-Path -LiteralPath $path)) { $ready=$false; break }
            if ((Get-Item -LiteralPath $path).Length -ne $item.size) { $ready=$false; break }
        }
        if (-not $ready) { continue }
        foreach ($item in $manifest) {
            $path=Join-Path $experimentRoot $item.path
            if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $item.sha256) {
                throw "Checksum mismatch: $path"
            }
        }
        $status.phase='benchmarking'
        $status.models[$model]='running'
        Save-Status
        & $python -B (Join-Path $PSScriptRoot 'benchmark.py') $model 2> (Join-Path $experimentRoot ('reports\benchmark-'+$model+'-errors.log')) | Tee-Object -FilePath (Join-Path $experimentRoot ('reports\benchmark-'+$model+'.log'))
        if ($LASTEXITCODE -eq 0) { $status.models[$model]='complete' } else { $status.models[$model]='failed' }
        $status.phase='waiting'
        Save-Status
    }
    if (@($status.models.Values | Where-Object { $_ -eq 'waiting' }).Count -gt 0) { Start-Sleep -Seconds 20 }
}
if (@($status.models.Values | Where-Object { $_ -ne 'complete' }).Count -eq 0) {
    & $python -B (Join-Path $PSScriptRoot 'report.py')
    if ($LASTEXITCODE -ne 0) { throw 'Report generation failed.' }
    $status.phase='complete'
} else { $status.phase='failed' }
Save-Status
