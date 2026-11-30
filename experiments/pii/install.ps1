$ErrorActionPreference='Stop'
$experimentRoot='D:\DrawingAI_runs\pii-comparison-2026-11-01'
$env:TEMP=Join-Path $experimentRoot 'temp'
$env:TMP=$env:TEMP
$env:UV_CACHE_DIR=Join-Path $experimentRoot 'cache\uv'
$env:PIP_CACHE_DIR=Join-Path $experimentRoot 'cache\pip'
$env:HF_HOME=Join-Path $experimentRoot 'cache\huggingface'
$env:UV_HTTP_TIMEOUT='1200'
$env:UV_CONCURRENT_DOWNLOADS='2'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONUTF8='1'
$python=Join-Path $experimentRoot '.venv\Scripts\python.exe'
$uv='C:\Users\pavel_f8y7ysk\.local\bin\uv.exe'
& $uv pip install --python $python 'torch @ https://download-r2.pytorch.org/whl/cpu/torch-2.14.1%2Bcpu-cp311-cp311-win_amd64.whl#sha256=d14b0c8a66345b7ba43adfa86fc20d89087a0a92e440004755d49d2468ddc6e0' 'gliner2[local]==2.1.0' 'transformers==5.16.1' 'onnxruntime==1.31.1' 'numpy==2.3.5' psutil
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $uv pip check --python $python
if ($LASTEXITCODE -ne 0) { throw 'Dependency validation failed.' }
& $uv pip freeze --python $python | Set-Content -LiteralPath (Join-Path $experimentRoot 'reports\requirements-lock.txt') -Encoding utf8
& $python -B -c 'import torch,transformers,onnxruntime,gliner2; print("Ready:",torch.__version__,transformers.__version__,onnxruntime.__version__)'
if ($LASTEXITCODE -ne 0) { throw 'Runtime import failed.' }
'complete' | Set-Content -LiteralPath (Join-Path $experimentRoot 'reports\installation-complete.txt') -Encoding utf8
