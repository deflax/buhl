"""Durably publish small JSON files on the destination filesystem."""

from collections.abc import Callable
import json
import os
from pathlib import Path
import tempfile


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _make_directory(path: Path) -> None:
    if not path.is_dir():
        _make_directory(path.parent)
        path.mkdir(exist_ok=True)
        _sync_directory(path.parent)


def write_json(destination: Path, data: object, *, publish: Callable[[Path], None] | None = None) -> None:
    _make_directory(destination.parent)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=".vcpi-", delete=False) as output:
            temporary = Path(output.name)
            json.dump(data, output, indent=2)
            _ = output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        if publish is None:
            _ = temporary.replace(destination)
        else:
            publish(temporary)
            temporary.unlink(missing_ok=True)
        temporary = None
        _sync_directory(destination.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
