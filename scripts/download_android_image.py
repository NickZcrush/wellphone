from __future__ import annotations

import argparse
import hashlib
import ssl
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--sha1", required=True)
    parser.add_argument("--dest", required=True)
    parser.add_argument("--part-dir", required=True)
    parser.add_argument("--parts", type=int, default=12)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--engine", choices=["curl", "urllib"], default="curl")
    parser.add_argument("--proxy", default=None, help="Optional HTTP proxy, for example http://127.0.0.1:1082")
    parser.add_argument("--chunk-mib", type=int, default=16, help="Maximum bytes per HTTP range request, in MiB")
    args = parser.parse_args()

    dest = Path(args.dest)
    part_dir = Path(args.part_dir)
    part_dir.mkdir(parents=True, exist_ok=True)
    ctx = ssl.create_default_context()
    ranges = list(byte_ranges(args.size, args.parts))

    def part_path(i: int) -> Path:
        return part_dir / f"part-{i:02d}"

    def part_have(i: int, start: int, end: int) -> int:
        path = part_path(i)
        if not path.exists():
            return 0
        size = path.stat().st_size
        expected = end - start + 1
        if size > expected:
            path.unlink()
            return 0
        return size

    def download_part(i: int, start: int, end: int) -> int:
        path = part_path(i)
        expected = end - start + 1
        failures = 0
        while True:
            have = part_have(i, start, end)
            if have == expected:
                return i
            request_end = min(end, start + have + args.chunk_mib * 1024 * 1024 - 1)
            try:
                if args.engine == "curl":
                    curl_range(args.url, path, part_dir, i, start + have, request_end, args.proxy)
                else:
                    urllib_range(args.url, path, start + have, request_end, ctx, args.proxy)
                failures = 0
            except Exception as exc:
                failures += 1
                wait = min(45, 5 + failures * 3)
                print(
                    f"part {i:02d} retry after {part_have(i, start, end) / 1024 / 1024:.1f} MiB: "
                    f"{exc}; wait {wait}s",
                    flush=True,
                )
                time.sleep(wait)

    start_time = time.time()
    start_downloaded = sum(part_have(i, start, end) for i, start, end in ranges)
    print(
        f"resuming at {start_downloaded / 1024 / 1024:.1f}/{args.size / 1024 / 1024:.1f} MiB "
        f"with {args.workers} workers",
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(download_part, *item) for item in ranges]
        while True:
            done = sum(1 for future in futures if future.done())
            downloaded = sum(part_have(i, start, end) for i, start, end in ranges)
            elapsed = max(1, time.time() - start_time)
            recent = max(0.1, (downloaded - start_downloaded) / elapsed)
            eta = (args.size - downloaded) / recent
            print(
                f"progress {downloaded / args.size * 100:5.1f}% "
                f"{downloaded / 1024 / 1024:7.1f}/{args.size / 1024 / 1024:.1f} MiB "
                f"parts={done}/{len(futures)} rate={recent / 1024:.1f} KiB/s eta={eta / 60:.1f} min",
                flush=True,
            )
            if done == len(futures):
                for future in futures:
                    future.result()
                break
            time.sleep(30)

    print("joining parts...", flush=True)
    with dest.open("wb") as out:
        for i, start, end in ranges:
            path = part_path(i)
            if path.stat().st_size != end - start + 1:
                raise SystemExit(f"part {i:02d} incomplete")
            with path.open("rb") as inp:
                while True:
                    data = inp.read(1024 * 1024)
                    if not data:
                        break
                    out.write(data)

    actual = sha1_file(dest)
    print(f"sha1 {actual}", flush=True)
    if actual != args.sha1:
        raise SystemExit(f"SHA1 mismatch: expected {args.sha1}, got {actual}")
    print(f"downloaded {dest}", flush=True)
    return 0


def byte_ranges(size: int, parts: int):
    chunk = (size + parts - 1) // parts
    for i in range(parts):
        start = i * chunk
        end = min(size - 1, start + chunk - 1)
        if start <= end:
            yield i, start, end


def urllib_range(url: str, path: Path, start: int, end: int, ctx: ssl.SSLContext, proxy: str | None) -> None:
    request = urllib.request.Request(
        url,
        headers={
            "Range": f"bytes={start}-{end}",
            "User-Agent": "wellphone-sdk-downloader/1.0",
            "Connection": "close",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy})) if proxy else None
    open_url = opener.open if opener else urllib.request.urlopen
    with open_url(request, timeout=75, context=ctx) if opener is None else open_url(request, timeout=75) as response:
        status = getattr(response, "status", None)
        if status != 206:
            raise RuntimeError(f"expected HTTP 206, got {status}")
        with path.open("ab") as out:
            while True:
                data = response.read(1024 * 256)
                if not data:
                    break
                out.write(data)


def curl_range(url: str, path: Path, part_dir: Path, part_index: int, start: int, end: int, proxy: str | None) -> None:
    tmp = part_dir / f"part-{part_index:02d}.curltmp"
    headers = part_dir / f"part-{part_index:02d}.headers"
    tmp.unlink(missing_ok=True)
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
        str(tmp),
    ]
    if proxy:
        cmd[1:1] = ["--proxy", proxy]
    proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not headers_contain_206(headers):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"curl did not receive HTTP 206: {headers.read_text(errors='ignore') if headers.exists() else proc.stderr}")
    if tmp.exists() and tmp.stat().st_size > 0:
        with path.open("ab") as out, tmp.open("rb") as inp:
            while True:
                data = inp.read(1024 * 1024)
                if not data:
                    break
                out.write(data)
    tmp.unlink(missing_ok=True)
    headers.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"curl exit {proc.returncode}")


def headers_contain_206(path: Path) -> bool:
    if not path.exists():
        return False
    for line in path.read_text(errors="ignore").splitlines():
        if line.startswith("HTTP/") and " 206 " in line:
            return True
    return False


def sha1_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as inp:
        while True:
            data = inp.read(1024 * 1024)
            if not data:
                break
            digest.update(data)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
