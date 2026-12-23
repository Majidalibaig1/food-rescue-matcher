"""Download only mongod.exe from the official MongoDB zip.

The full archive is 776 MB, mostly debug symbols. HTTP range requests let us
read its index and fetch the one file the project needs.
"""
import io
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

URL = "https://fastdl.mongodb.org/windows/mongodb-windows-x86_64-8.0.4.zip"
CHUNK = 4 * 1024 * 1024


def fetch(start: int, end: int) -> bytes:
    """Return bytes start..end-1 of the archive."""
    for attempt in range(4):
        try:
            request = urllib.request.Request(URL, headers={"Range": f"bytes={start}-{end - 1}"})
            with urllib.request.urlopen(request, timeout=60) as response:
                if response.status != 206:
                    raise OSError("server ignored the range request")
                data = response.read()
            if len(data) == end - start:
                return data
        except OSError:
            if attempt == 3:
                raise
    raise OSError("incomplete download")


class RemoteFile(io.RawIOBase):
    """Read-only, seekable view of the remote archive."""

    def __init__(self) -> None:
        request = urllib.request.Request(URL, method="HEAD")
        with urllib.request.urlopen(request, timeout=60) as response:
            self.size = int(response.headers["Content-Length"])
        self.position = 0
        self.blocks: dict[int, bytes] = {}

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = 0) -> int:
        self.position = offset + (0, self.position, self.size)[whence]
        return self.position

    def preload(self, start: int, end: int) -> None:
        missing = [b for b in range(start // CHUNK, (end - 1) // CHUNK + 1) if b not in self.blocks]
        with ThreadPoolExecutor(4) as pool:
            parts = pool.map(lambda b: fetch(b * CHUNK, min((b + 1) * CHUNK, self.size)), missing)
            self.blocks.update(zip(missing, parts))

    def read(self, size: int = -1) -> bytes:
        end = self.size if size < 0 else min(self.position + size, self.size)
        if end <= self.position:
            return b""
        self.preload(self.position, end)
        first = self.position // CHUNK
        joined = b"".join(self.blocks[b] for b in range(first, (end - 1) // CHUNK + 1))
        data = joined[self.position - first * CHUNK:end - first * CHUNK]
        self.position = end
        return data


def download(target: Path) -> None:
    remote = RemoteFile()
    with zipfile.ZipFile(remote) as archive:
        info = next(i for i in archive.infolist() if i.filename.endswith("/bin/mongod.exe"))
        print(f"Downloading mongod.exe ({info.compress_size / 1e6:.0f} MB)...", flush=True)
        remote.preload(info.header_offset, info.header_offset + info.compress_size + 1024)
        data = archive.read(info)  # zipfile verifies the CRC-32 here
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    partial.write_bytes(data)
    partial.replace(target)


if __name__ == "__main__":
    download(Path(sys.argv[1]))
