"""Resolve D2 for setup and rendering. Print only its absolute path on stdout."""

import hashlib
from http.client import HTTPException
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen


VERSION = "0.11.0"
RELEASE = f"https://github.com/d2lang/d2/releases/download/v{VERSION}"
# GitHub release asset digests, pinned alongside VERSION.
SHA256 = {
    "linux-amd64": "ea30b3d25ff70632f54f57d53970c8e782d50ae5448f3328897feea1fc280460",
    "linux-arm64": "8720aed8dde8b69508fb6d4dd860db1788bf22732cd2e08c127c1e7cdff59d8e",
    "macos-amd64": "bc9c3629aa76873f99049e6e2b82302856b2f99f44db8ddeaec3bb4a11d9994b",
    "macos-arm64": "d36b9d028b62578224aae55c102a1919ef9dc77fb404723e488456aebafa676b",
    "windows-amd64": "a6a0c400a561bd10d4cecea772a3f61b301314ff5b22714de36a1073e50a2440",
    "windows-arm64": "48f9d0223d96d818316d22219870cccf2db93cd68e488103b29142ac89319b2d",
}


def version(path):
    try:
        result = subprocess.run([str(path), "--version"], capture_output=True,
                                timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(rb"\b[vV]?(\d+\.\d+\.\d+)\b", result.stdout + result.stderr)
    return match[1].decode() if match else None


def install(target, key):
    url = f"{RELEASE}/d2-v{VERSION}-{key}.tar.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        archive = Path(folder) / "release.tar.gz"
        digest = hashlib.sha256()
        with urlopen(url, timeout=60) as response, archive.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != SHA256[key]:
            raise RuntimeError(f"SHA-256 mismatch for {url}")

        binary = Path(folder) / target.name
        with tarfile.open(archive, "r:gz") as package:
            for member in package:
                if member.isfile() and Path(member.name).name == target.name:
                    with package.extractfile(member) as source, binary.open("wb") as output:
                        shutil.copyfileobj(source, output)
                    break
            else:
                raise RuntimeError(f"Missing {target.name} in {url}")
        binary.chmod(0o755)
        if version(binary) != VERSION:
            raise RuntimeError(f"Cannot verify D2 {VERSION} for {key}")
        binary.replace(target)


def ensure_d2():
    local = shutil.which("d2")
    if local and version(local) == VERSION:
        return Path(local).absolute(), "system"

    system = platform.system().lower()
    machine = platform.machine().lower()
    os_name = "macos" if system == "darwin" else system
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(machine, machine)
    key = f"{os_name}-{arch}"
    if key not in SHA256:
        raise RuntimeError(f"Unsupported platform {key}. Provide D2 {VERSION} on PATH.")
    name = "d2.exe" if system == "windows" else "d2"
    target = Path.home() / ".bottack" / "tools" / "d2" / VERSION / key / name
    if version(target) == VERSION:
        return target, "cached"
    install(target, key)
    return target, "installed"


if __name__ == "__main__":
    try:
        executable, status = ensure_d2()
    except (OSError, HTTPException, RuntimeError, tarfile.TarError, EOFError) as error:
        sys.exit(f"D2 setup failed: {error}")
    print(f"D2 {VERSION} ({status})", file=sys.stderr)
    print(executable)
