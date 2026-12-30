from pathlib import Path

from aerosentinel.governance import RecoveryError
from aerosentinel.governance.policy import digest
from aerosentinel.lake.storage import sha256


def package_digest(path: Path) -> str:
    if path.is_symlink():
        raise RecoveryError("Model package root is a symbolic link.")
    checksums = {}
    total = 0
    for entry in sorted(path.rglob("*")):
        if entry.is_symlink():
            raise RecoveryError("Model package contains a symbolic link.")
        if entry.is_file():
            total += entry.stat().st_size
            if total > 100_000_000:
                raise RecoveryError("Model package exceeds the local size budget.")
            checksums[entry.relative_to(path).as_posix()] = sha256(entry.read_bytes())
    if "MLmodel" not in checksums:
        raise RecoveryError("Model package is missing MLmodel.")
    return digest(checksums)


def verify_package(path: Path, expected: str) -> None:
    if package_digest(path) != expected:
        raise RecoveryError("Model package checksum mismatch.")
