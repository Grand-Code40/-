"""Provision the pinned CPU build of NeMo-Speech.cpp and its voice model."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diarization import CPU_RUNTIME, MODEL, MODEL_BYTES, RUNTIME, UTF8_EXECUTABLE, check_installation
from runtime_paths import DIARIZATION_HOME
from tools.setup_artifacts import download_verified, publish_directory, sha256

RELEASE_TAG = 'v0.3.0'
RELEASE_ROOT = f'https://github.com/NVIDIA/NeMo-Speech.cpp/releases/download/{RELEASE_TAG}'
RUNTIME_SHA = '4ed9740e361e4653f56c3dce7d1e81883a1c8b831c1bd7d01567fff1130b5b05'
MODEL_REVISION = 'f667ed73aee57d40cc39428eb768b4fd87a0a29e'
MODEL_ROOT = f'https://huggingface.co/nvidia/Nemotron-3-Diarization/resolve/{MODEL_REVISION}'
MODEL_SHA = '08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1'
UTF8_MANIFEST = b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/>
    </requestedPrivileges></security>
  </trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>
    </windowsSettings>
  </application>
</assembly>'''


def usable_runtime(exe):
    if not exe.is_file():
        return False
    try:
        probe = subprocess.run([str(exe), 'help', 'diarize'], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and b'--preset' in probe.stdout + probe.stderr


def install_runtime(home, staging):
    relative = Path(CPU_RUNTIME)
    package = relative.parent.parent.name
    archive = staging / f'{package}.zip'
    download_verified(f'{RELEASE_ROOT}/{archive.name}', archive, RUNTIME_SHA)
    with ZipFile(archive) as release:
        release.extractall(staging)
    if not usable_runtime(staging / package / relative.parent.name / relative.name):
        raise RuntimeError('Не удалось запустить NeMo-Speech.cpp и проверить команду разделения голосов.')
    target = home / relative.parent.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    publish_directory(staging / package, target)


def set_utf8_manifest(exe):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.BeginUpdateResourceW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL)
    kernel.BeginUpdateResourceW.restype = wintypes.HANDLE
    kernel.UpdateResourceW.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      wintypes.WORD, ctypes.c_void_p, wintypes.DWORD)
    kernel.UpdateResourceW.restype = wintypes.BOOL
    kernel.EndUpdateResourceW.argtypes = (wintypes.HANDLE, wintypes.BOOL)
    kernel.EndUpdateResourceW.restype = wintypes.BOOL
    handle = kernel.BeginUpdateResourceW(str(exe), False)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    # Resource 1 is the process manifest. Keep the vendor's asInvoker privileges.
    saved = kernel.UpdateResourceW(handle, 24, 1, 1033, ctypes.c_char_p(UTF8_MANIFEST), len(UTF8_MANIFEST))
    error = ctypes.get_last_error()
    if not kernel.EndUpdateResourceW(handle, not saved):
        raise ctypes.WinError(ctypes.get_last_error())
    if not saved:
        raise ctypes.WinError(error)


def install_utf8_runtime(original):
    target = original.with_name(UTF8_EXECUTABLE)
    if usable_utf8_runtime(target):
        return
    # NeMo converts its absolute audio and model paths through the process ANSI code page.
    with NamedTemporaryFile(prefix='nemo-setup-', suffix='.exe', dir=original.parent, delete=False) as output:
        staged = Path(output.name)
    try:
        shutil.copyfile(original, staged)
        set_utf8_manifest(staged)
        if not usable_utf8_runtime(staged):
            raise RuntimeError('Не удалось запустить NeMo-Speech.cpp с поддержкой путей UTF-8.')
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def usable_utf8_runtime(exe):
    if not usable_runtime(exe):
        return False
    sentinel = '\u6d4b\u8bd5'
    try:
        probe = subprocess.run([str(exe), 'help', sentinel], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return sentinel.encode('utf-8') in probe.stdout + probe.stderr


def install_model(home, staging):
    model = home / MODEL
    if model.is_file() and model.stat().st_size == MODEL_BYTES and sha256(model) == MODEL_SHA:
        return
    downloaded = staging / model.name
    download_verified(f'{MODEL_ROOT}/{model.name}?download=true', downloaded, MODEL_SHA)
    if downloaded.stat().st_size != MODEL_BYTES:
        raise RuntimeError(f'Неверный размер модели {model.name}.')
    model.parent.mkdir(parents=True, exist_ok=True)
    downloaded.replace(model)


def main():
    home = DIARIZATION_HOME
    home.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='setup-', dir=home) as temporary:
        staging = Path(temporary)
        runtime = home / CPU_RUNTIME
        if not usable_runtime(runtime):
            legacy = home / RUNTIME
            if not runtime.exists() and usable_runtime(legacy):
                runtime = legacy
            else:
                install_runtime(home, staging)
        install_utf8_runtime(runtime)
        install_model(home, staging)
    check_installation(home)
    print(f'Разделение голосов готово: {home}')


if __name__ == '__main__':
    main()
