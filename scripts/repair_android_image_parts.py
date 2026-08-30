from __future__ import annotations

import argparse
import hashlib
import subprocess
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--sha1", required=True)
    parser.add_argument("--dest", required=True)
    parser.add_argument("--part-dir", required=True)
    parser.add_argument("--proxy", default=None)
    parser.add_argument("--parts", type=int, default=12)
    parser.add_argument("--chunk-mib", type=int, default=16)
    parser.add_argument("--start-part", type=int, default=0)
    parser.add_argument("--stop-after-first-repair", action="store_true")
    args = parser.parse_args()

    part_dir = Path(args.part_dir)
    dest = Path(args.dest)
    ranges = list(byte_ranges(args.size, args.parts))

    repaired = []
    for index, start, end in ranges:
        if index < args.start_part:
            continue
        part = part_dir / f"part-{index:02d}"
        if not part.exists():
            raise SystemExit(f"missing {part}")
        expected_size = end - start + 1
        if part.stat().st_size != expected_size:
            raise SystemExit(f"{part} has wrong size")

        probe = part_dir / f"part-{index:02d}.probe"
        download_range_chunked(args.url, probe, start, end, args.proxy, args.chunk_mib * 1024 * 1024)
        if probe.stat().st_size != expected_size:
            raise SystemExit(f"{probe} has wrong size")

        old_hash = sha1_file(part)
        new_hash = sha1_file(probe)
        if old_hash == new_hash:
            probe.unlink()
            print(f"part-{index:02d} OK {old_hash}", flush=True)
            continue

        backup = part_dir / f"part-{index:02d}.bad-{old_hash[:8]}"
        backup.unlink(missing_ok=True)
        part.rename(backup)
        probe.rename(part)
        repaired.append(index)
        print(f"part-{index:02d} REPLACED old={old_hash} new={new_hash}", flush=True)
        if args.stop_after_first_repair:
            break

    print("joining parts...", flush=True)
    with dest.open("wb") as out:
        for index, start, end in ranges:
            part = part_dir / f"part-{index:02d}"
            if part.stat().st_size != end - start + 1:
                raise SystemExit(f"part-{index:02d} incomplete")
            with part.open("rb") as inp:
                for chunk in iter(lambda: inp.read(1024 * 1024), b""):
                    out.write(chunk)

    actual = sha1_file(dest)
    print(f"sha1 {actual}", flush=True)
    if repaired:
        print("repaired parts " + ",".join(f"{i:02d}" for i in repaired), flush=True)
    if actual != args.sha1:
        raise SystemExit(f"SHA1 mismatch: expected {args.sha1}, got {actual}")
    print(f"verified {dest}", flush=True)
    return 0


def byte_ranges(size: int, parts: int):
    chunk = (size + parts - 1) // parts
    for index in range(parts):
        start = index * chunk
        end = min(size - 1, start + chunk - 1)
        if start <= end:
            yield index, start, end


def download_range_chunked(url: str, output: Path, start: int, end: int, proxy: str | None, chunk_size: int) -> None:
    expected_size = end - start + 1
    while output.exists() and output.stat().st_size > expected_size:
        output.unlink()
    failures = 0
    while True:
        have = output.stat().st_size if output.exists() else 0
        if have == expected_size:
            return
        request_start = start + have
        request_end = min(end, request_start + chunk_size - 1)
        try:
            download_range(url, output, request_start, request_end, proxy)
            failures = 0
            now_have = output.stat().st_size
            print(f"  probe {now_have / 1024 / 1024:.1f}/{expected_size / 1024 / 1024:.1f} MiB", flush=True)
        except Exception as exc:
            failures += 1
            wait = min(45, 5 + failures * 3)
            print(f"  retry after {have / 1024 / 1024:.1f} MiB: {exc}; wait {wait}s", flush=True)
            time.sleep(wait)


def download_range(url: str, output: Path, start: int, end: int, proxy: str | None) -> None:
    headers = output.with_suffix(output.suffix + ".headers")
    headers.unlink(missing_ok=True)
    cmd = [
        "curl",
        "-L",
        "--fail",
        "--silent",
        "--show-error",
        "--http1.1",
        "--connect-timeout",
        "20",
        "--speed-limit",
        "1024",
        "--speed-time",
        "120",
        "-D",
        str(headers),
        "-r",
        f"{start}-{end}",
        url,
        "-o",
        str(output.with_suffix(output.suffix + ".chunk")),
    ]
    if proxy:
        cmd[1:1] = ["--proxy", proxy]
    proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    header_text = headers.read_text(errors="ignore") if headers.exists() else ""
    headers.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"curl exit {proc.returncode}")
    if not any(line.startswith("HTTP/") and " 206 " in line for line in header_text.splitlines()):
        raise RuntimeError(f"curl did not receive HTTP 206: {header_text}")
    chunk = output.with_suffix(output.suffix + ".chunk")
    with output.open("ab") as out, chunk.open("rb") as inp:
        for data in iter(lambda: inp.read(1024 * 1024), b""):
            out.write(data)
    chunk.unlink(missing_ok=True)


def sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as inp:
        for chunk in iter(lambda: inp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
