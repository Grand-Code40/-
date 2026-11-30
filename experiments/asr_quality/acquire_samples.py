"""Acquire a small, frozen Russian ASR evaluation set without model inference.

All downloaded data is kept under D:\\DrawingAI_runs. Only public upstream
metadata and audio are used. No Hugging Face cache, token, or datasets package
is needed. Run with the existing ASR Python environment for imageio_ffmpeg.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import subprocess
import tarfile
import time
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


ROOT_DEFAULT = Path(r"D:\DrawingAI_runs\asr-quality-2026-11-02")
SEED = 20261102
FLEURS_REV = "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
FLEURS_PREFIX_COUNT = 32
FLEURS_COUNT = 12
FLEURS_BASE = (
    f"https://huggingface.co/datasets/google/fleurs/resolve/{FLEURS_REV}/data/ru_ru/"
)
OPENSTT_BASE = "https://azureopendatastorage.blob.core.windows.net/openstt/"
OPENSTT_REPO = "https://github.com/snakers4/open_stt"
OPENSTT_LICENSE = "CC-BY-NC (upstream does not specify a version)"
OPENSTT_PROVENANCE = (
    "Original OpenSTT manual validation annotation, credited to ActiveBC in "
    "the upstream README; not the ASR-labelled training data."
)
FLEURS_PROVENANCE = (
    "Human-authored FLORES source sentence, read by a native speaker; another "
    "worker checked that the recording matches the sentence. FLEURS paper "
    "sections 2.1 and 2.2; original SRC RAW retained as reference."
)
USER_AGENT = "local-transcriber-public-asr-evaluation/1.0"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def request(url: str):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=45
    )


def download(url: str, target: Path, limit: int = 8 * 1024 * 1024) -> Path:
    """Download one bounded public resource; interrupted files are never reused."""
    if target.is_file() and target.stat().st_size:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".partial")
    for attempt in range(3):
        try:
            with request(url) as response, temporary.open("wb") as output:
                length = response.headers.get("Content-Length")
                if length and int(length) > limit:
                    raise ValueError(f"Resource exceeds {limit} bytes: {url}")
                size = 0
                for block in iter(lambda: response.read(64 * 1024), b""):
                    size += len(block)
                    if size > limit:
                        raise ValueError(f"Resource exceeds {limit} bytes: {url}")
                    output.write(block)
            temporary.replace(target)
            return target
        except (OSError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    raise AssertionError("unreachable")


def prepare_selection(root: Path) -> dict:
    lock = root / "selection.json"
    if lock.exists():
        selection = json.loads(lock.read_text(encoding="utf-8"))
        if selection["seed"] != SEED:
            raise ValueError("Existing selection uses a different seed")
        return selection
    selections = []
    metadata = []
    for subset, domain, minimum in (
        ("asr_calls_2_val", "phone", 10.0),
        ("public_youtube700_val", "youtube", 5.0),
    ):
        url = OPENSTT_BASE + f"ru_open_stt_opus/manifests/{subset}.csv"
        path = download(url, root / "sources" / f"{subset}.csv")
        rows = []
        for row in csv.reader(path.read_text(encoding="utf-8").splitlines()):
            if len(row) != 3:
                raise ValueError(f"Malformed OpenSTT CSV row: {row!r}")
            audio, text, seconds = row
            duration = float(seconds)
            if minimum <= duration <= 30:
                rows.append({"audio_member": audio, "text_member": text, "duration_seconds": duration})
        rows.sort(key=lambda item: item["audio_member"])
        chosen = random.Random(f"{SEED}:{subset}").sample(rows, 8)
        for row in sorted(chosen, key=lambda item: item["audio_member"]):
            selections.append({
                "id": f"openstt_{domain}_{Path(row['audio_member']).stem}",
                "dataset": "OpenSTT", "subset": subset, "domain": domain,
                "split": "validation", **row,
            })
        metadata.append({
            "dataset": subset, "url": url, "local_path": str(path), "sha256": sha256(path),
            "selection_rule": f"Seeded sample of 8 from all rows with {minimum:g} <= duration <= 30 seconds; paths sorted first",
            "eligible_count": len(rows),
        })

    tsv_url = FLEURS_BASE + "test.tsv"
    tsv = download(tsv_url, root / "sources" / "fleurs_ru_ru_test.tsv")
    # Quoting is disabled: quotation marks are ordinary transcript characters.
    rows = list(csv.reader(io.StringIO(tsv.read_text(encoding="utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE))
    if any(len(row) != 7 for row in rows):
        raise ValueError("Unexpected FLEURS TSV schema")
    prefix = sorted(rows, key=lambda row: row[1])[:FLEURS_PREFIX_COUNT]
    eligible = [row for row in prefix if 10 <= int(row[5]) / 16000 <= 30]
    chosen = random.Random(f"{SEED}:fleurs_ru_ru").sample(eligible, FLEURS_COUNT)
    for row in sorted(chosen, key=lambda row: row[1]):
        selections.append({
            "id": f"fleurs_ru_ru_{Path(row[1]).stem}", "dataset": "FLEURS",
            "subset": "ru_ru", "domain": "read_speech", "split": "test",
            "audio_member": f"test/{row[1]}", "sentence_id": row[0],
            "duration_seconds": int(row[5]) / 16000, "reference": row[2],
            "upstream_normalized_reference": row[3], "gender_metadata": row[6],
        })
    metadata.append({
        "dataset": "FLEURS ru_ru test", "url": tsv_url, "local_path": str(tsv),
        "sha256": sha256(tsv), "source_revision": FLEURS_REV,
        "selection_rule": f"Seeded sample of {FLEURS_COUNT} rows with 10 <= duration <= 30 seconds from first {FLEURS_PREFIX_COUNT} lexically sorted filenames; prefix chosen only to bound transfer size",
        "full_split_count": len(rows), "eligible_prefix_count": len(eligible),
    })
    selection = {
        "schema_version": 1, "seed": SEED,
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        "selection_timing": "Frozen before audio transcription or any model hypotheses",
        "metadata": metadata, "samples": selections,
        "sample_count": len(selections),
        "total_duration_seconds": round(sum(row["duration_seconds"] for row in selections), 6),
    }
    write_json(lock, selection)
    print(f"Selection frozen: {lock} ({len(selections)} clips, {selection['total_duration_seconds']:.2f} s)", flush=True)
    return selection


def audio_info(path: Path) -> dict:
    with wave.open(str(path), "rb") as audio:
        info = {
            "sample_rate": audio.getframerate(), "channels": audio.getnchannels(),
            "sample_width_bytes": audio.getsampwidth(),
            "duration_seconds": audio.getnframes() / audio.getframerate(),
        }
        if (info["sample_rate"], info["channels"], info["sample_width_bytes"]) != (16000, 1, 2):
            raise ValueError(f"Expected PCM16 mono 16kHz: {path}: {info}")
        if not audio.getnframes():
            raise ValueError(f"Empty audio: {path}")
    return info


def acquire_openstt(root: Path, row: dict) -> dict:
    base = OPENSTT_BASE + "ru_open_stt_opus_unpacked/"
    audio_url, text_url = base + row["audio_member"], base + row["text_member"]
    audio = download(audio_url, root / "audio" / (row["id"] + ".wav"))
    reference_path = download(text_url, root / "references" / (row["id"] + ".txt"), limit=64 * 1024)
    reference = reference_path.read_text(encoding="utf-8-sig").strip()
    if not reference:
        raise ValueError(f"Empty reference: {reference_path}")
    info = audio_info(audio)
    # OpenSTT paths encode the first 15 hex characters of SHA-1 of PCM bytes.
    # Validate the actual samples, not just a rounded manifest duration.
    with wave.open(str(audio), "rb") as stream:
        pcm_id = hashlib.sha1(stream.readframes(stream.getnframes())).hexdigest()[:15]
    parts = Path(row["audio_member"]).parts
    expected_pcm_id = "".join(parts[1:3]) + Path(row["audio_member"]).stem
    if pcm_id != expected_pcm_id:
        raise ValueError(f"OpenSTT PCM hash does not match original ID: {row['id']}")
    if abs(info["duration_seconds"] - row["duration_seconds"]) > 0.1:
        raise ValueError(f"Duration mismatch: {row['id']}")
    return {
        **row, **info, "source_url": audio_url, "reference_url": text_url,
        "metadata_duration_seconds": row["duration_seconds"],
        "duration_difference_seconds": round(info["duration_seconds"] - row["duration_seconds"], 6),
        "upstream_pcm_sha1_prefix_verified": pcm_id,
        "dataset_url": OPENSTT_REPO, "reference": reference,
        "reference_provenance": OPENSTT_PROVENANCE, "license": OPENSTT_LICENSE,
        "license_url": OPENSTT_REPO + "/blob/master/LICENSE",
        "local_audio_path": str(audio), "local_reference_path": str(reference_path),
        "sha256": sha256(audio), "reference_sha256": sha256(reference_path),
    }


class BoundedReader:
    def __init__(self, source, limit: int):
        self.source, self.limit, self.bytes_read = source, limit, 0

    def read(self, size: int = -1) -> bytes:
        if size < 0 or self.bytes_read + size > self.limit:
            raise ValueError("FLEURS prefix exceeded fixed transfer budget")
        block = self.source.read(size)
        self.bytes_read += len(block)
        return block


def prefetch_fleurs_prefix(root: Path, prefix_mib: int = 20) -> Path:
    """Fetch a bounded prefix as checked, disjoint 2 MiB HTTP ranges."""
    if prefix_mib < 2 or prefix_mib > 32 or prefix_mib % 2:
        raise ValueError("Prefix must be an even number of MiB between 2 and 32")
    archive_url = FLEURS_BASE + "audio/test.tar.gz"
    chunk_bytes = 2 * 1024 * 1024
    chunk_count = prefix_mib // 2
    chunks = root / "sources" / "fleurs_prefix_ranges"
    chunks.mkdir(parents=True, exist_ok=True)
    def one(index: int) -> Path:
        start, end = index * chunk_bytes, (index + 1) * chunk_bytes - 1
        target = chunks / f"{index:02d}.bin"
        if target.exists() and target.stat().st_size == chunk_bytes:
            return target
        partial = target.with_suffix(".partial")
        received = partial.stat().st_size if partial.exists() else 0
        if not 0 <= received < chunk_bytes:
            received = 0
        request_start = start + received
        req = urllib.request.Request(archive_url, headers={
            "User-Agent": USER_AGENT, "Range": f"bytes={request_start}-{end}",
        })
        with urllib.request.urlopen(req, timeout=45) as response:
            content_range = response.headers.get("Content-Range", "")
            if response.status != 206 or content_range != f"bytes {request_start}-{end}/433142634":
                raise ValueError(f"Server ignored bounded range: {response.status} {content_range}")
            if int(response.headers.get("Content-Length", "-1")) != chunk_bytes - received:
                raise ValueError("Unexpected HTTP range length")
            with partial.open("ab" if received else "wb") as output:
                remaining = chunk_bytes - received
                while remaining:
                    block = response.read(min(64 * 1024, remaining))
                    if not block:
                        raise ValueError("Truncated HTTP range")
                    output.write(block)
                    remaining -= len(block)
            if response.read(1):
                raise ValueError("HTTP range response exceeded requested length")
        partial.replace(target)
        print(f"FLEURS range {index + 1}/{chunk_count} ready: {start}-{end}", flush=True)
        return target
    with ThreadPoolExecutor(max_workers=8) as executor:
        parts = list(executor.map(one, range(chunk_count)))
    destination = root / "sources" / f"fleurs_first_{prefix_mib}MiB.tar.gz.prefix"
    temporary = destination.with_suffix(".partial")
    with temporary.open("wb") as output:
        for part in parts:
            with part.open("rb") as source:
                for block in iter(lambda: source.read(64 * 1024), b""):
                    output.write(block)
    temporary.replace(destination)
    write_json(root / "sources" / "fleurs_range_transfer.json", {
        "url": archive_url, "bytes_read": prefix_mib * 1024 * 1024,
        "full_archive_saved": False, "maximum_parallel_requests": 8, "range_count": chunk_count,
        "content_range_checked": True, "content_length_checked": True,
        "prefix_path": str(destination), "prefix_sha256": sha256(destination),
        "parts": [{"path": str(part), "bytes": part.stat().st_size, "sha256": sha256(part)} for part in parts],
    })
    print(f"FLEURS bounded prefix ready: {destination}", flush=True)
    return destination


def acquire_fleurs(root: Path, rows: list[dict], ffmpeg: str | None, prefix: Path | None = None) -> list[dict]:
    raw_dir = root / "original_audio" / "fleurs"
    raw_dir.mkdir(parents=True, exist_ok=True)
    wanted = {row["audio_member"]: row for row in rows if not (raw_dir / Path(row["audio_member"]).name).is_file()}
    archive_url = FLEURS_BASE + "audio/test.tar.gz"
    if wanted:
        with (prefix.open("rb") if prefix else request(archive_url)) as response:
            bounded = BoundedReader(response, 32 * 1024 * 1024)
            with tarfile.open(fileobj=bounded, mode="r|gz") as archive:
                for member in archive:
                    if member.name not in wanted:
                        continue
                    if not member.isfile() or member.size > 4 * 1024 * 1024:
                        raise ValueError(f"Unexpected selected member: {member.name}")
                    target = raw_dir / Path(member.name).name
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise ValueError(f"Cannot read selected member: {member.name}")
                    data = stream.read()
                    if len(data) != member.size:
                        raise ValueError(f"Truncated selected member: {member.name}")
                    target.write_bytes(data)
                    del wanted[member.name]
                    print(f"FLEURS: acquired {member.name}; {len(wanted)} remaining; read {bounded.bytes_read / 1048576:.2f} MiB", flush=True)
                    if not wanted:
                        break
            write_json(root / "sources" / "fleurs_transfer.json", {
                "url": archive_url, "bytes_read": bounded.bytes_read,
                "full_archive_saved": False, "limit_bytes": bounded.limit,
                "read_source": str(prefix) if prefix else archive_url,
                "network_stream": prefix is None,
            })
        if wanted:
            raise ValueError(f"Selected FLEURS members not found: {list(wanted)}")
    if ffmpeg is None:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    result = []
    for row in rows:
        raw = raw_dir / Path(row["audio_member"]).name
        audio = root / "audio" / (row["id"] + ".wav")
        audio.parent.mkdir(parents=True, exist_ok=True)
        if not audio.is_file():
            subprocess.run([
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(raw), "-map", "0:a:0", "-ar", "16000", "-ac", "1",
                "-c:a", "pcm_s16le", str(audio),
            ], check=True)
        info = audio_info(audio)
        if abs(info["duration_seconds"] - row["duration_seconds"]) > 1 / 16000:
            raise ValueError(f"FLEURS duration mismatch: {row['id']}")
        result.append({
            **row, **info, "source_url": archive_url + "#" + row["audio_member"],
            "reference_url": FLEURS_BASE + "test.tsv", "source_revision": FLEURS_REV,
            "dataset_url": "https://huggingface.co/datasets/google/fleurs",
            "reference_provenance": FLEURS_PROVENANCE,
            "reference_provenance_url": "https://arxiv.org/abs/2205.12446",
            "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "local_audio_path": str(audio), "original_audio_path": str(raw),
            "sha256": sha256(audio), "original_audio_sha256": sha256(raw),
            "conversion": "Original 16kHz float WAV converted to 16kHz mono PCM16 with FFmpeg; no trim or denoise",
        })
    return result


def save_manifest(root: Path, selection: dict, samples: list[dict], complete: bool) -> None:
    write_json(root / "manifest.json", {
        "schema_version": 1, "complete": complete,
        "selection_path": str(root / "selection.json"),
        "selection_sha256": sha256(root / "selection.json"),
        "seed": SEED, "sources": selection["metadata"],
        "planned_sample_count": len(selection["samples"]),
        "sample_count": len(samples),
        "total_duration_seconds": round(sum(row["duration_seconds"] for row in samples), 6),
        "limitations": [
            "Small diagnostic sample, not an estimate of full-dataset or meeting accuracy.",
            "Phone and YouTube clips are short manually segmented utterances; not a long meeting or diarization test.",
            "FLEURS is read speech; bounded filename prefix is not a uniform full-test sample.",
            "Public benchmarks may have appeared in model training; no claim of contamination-free testing.",
            "References are upstream human references, not manually re-audited word by word in this experiment.",
        ],
        "samples": samples,
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT_DEFAULT)
    parser.add_argument("--ffmpeg", default=None)
    parser.add_argument("--select-only", action="store_true")
    parser.add_argument("--prefetch-fleurs-prefix", action="store_true")
    parser.add_argument("--prefix-mib", type=int, default=20)
    parser.add_argument("--fleurs-prefix", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    allowed = Path(r"D:\DrawingAI_runs").resolve()
    if root == allowed or not root.is_relative_to(allowed):
        raise ValueError("Artifacts must be in a task subdirectory of D:\\DrawingAI_runs")
    root.mkdir(parents=True, exist_ok=True)
    selection = prepare_selection(root)
    if args.select_only:
        return
    if args.prefetch_fleurs_prefix:
        prefetch_fleurs_prefix(root, args.prefix_mib)
        return
    docs = [
        ("https://raw.githubusercontent.com/snakers4/open_stt/master/README.md", "OpenSTT_README.md"),
        ("https://raw.githubusercontent.com/snakers4/open_stt/master/LICENSE", "OpenSTT_LICENSE.txt"),
        (f"https://huggingface.co/datasets/google/fleurs/raw/{FLEURS_REV}/README.md", "FLEURS_README.md"),
    ]
    for url, name in docs:
        download(url, root / "sources" / name)
    phone_and_youtube = [row for row in selection["samples"] if row["dataset"] == "OpenSTT"]
    samples = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        for sample in executor.map(lambda row: acquire_openstt(root, row), phone_and_youtube):
            samples.append(sample)
            save_manifest(root, selection, samples, complete=False)
            print(f"Ready {sample['id']}: {sample['duration_seconds']:.2f} s", flush=True)
    snapshot = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    snapshot.update({"complete": True, "planned_sample_count": len(samples), "scope": "OpenSTT subset of frozen 28-clip selection"})
    if not (root / "manifest_openstt.json").exists():
        write_json(root / "manifest_openstt.json", snapshot)
    print(f"OpenSTT snapshot ready: {root / 'manifest_openstt.json'}", flush=True)
    samples.extend(acquire_fleurs(root, [row for row in selection["samples"] if row["dataset"] == "FLEURS"], args.ffmpeg, args.fleurs_prefix))
    save_manifest(root, selection, samples, complete=True)
    fleurs_samples = [row for row in samples if row["dataset"] == "FLEURS"]
    fleurs_snapshot = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    fleurs_snapshot.update({
        "planned_sample_count": len(fleurs_samples), "sample_count": len(fleurs_samples),
        "total_duration_seconds": round(sum(row["duration_seconds"] for row in fleurs_samples), 6),
        "scope": "FLEURS subset of frozen 28-clip selection", "samples": fleurs_samples,
    })
    write_json(root / "manifest_fleurs.json", fleurs_snapshot)
    print(f"Complete: {root / 'manifest.json'}; {len(samples)} clips, {sum(row['duration_seconds'] for row in samples):.2f} s", flush=True)


if __name__ == "__main__":
    main()
