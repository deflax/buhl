"""Durable raw takes for the working set, separate from plugin checkpoints."""

import json
import os
from pathlib import Path
import re
from typing import final

from vcpi.models import NUM_TRACKS
from vcpi.patterns import LaunchLibrary, Phrase

from .atomic import write_json

_SET_ID = re.compile(r"[0-9a-f]{32}")
_TAKE_NAME = re.compile(r"take-[0-9]{2,30}")


def take_set_id(value: object) -> str:
    if not isinstance(value, str) or not _SET_ID.fullmatch(value):
        raise ValueError("Invalid phrase take set ID.")
    return value


@final
class PhraseTakeStore:
    def __init__(self, checkpoint: Path):
        checkpoint = checkpoint.resolve()
        self._root = checkpoint.with_name(checkpoint.name + ".phrase-takes")
        self._marked_set: str | None = None

    def save(self, library: LaunchLibrary, track: int, phrase: Phrase) -> str:
        # The marker lets a first-run set recover takes even without a session checkpoint.
        if self._marked_set != library.take_set:
            write_json(self._root / "current.json", library.take_set)
            self._marked_set = library.take_set
        directory = self._root / library.take_set / str(track)
        known = library.phrases.get(track, {})
        number = 1
        while True:
            name = f"take-{number:02}"
            path = directory / (name + ".json")
            if name not in known and not path.exists():
                write_json(path, phrase.saved(), publish=lambda temporary: os.link(temporary, path))
                return name
            number += 1

    def recover(self, library: LaunchLibrary) -> None:
        root = self._root / library.take_set
        for track in range(1, NUM_TRACKS + 1):
            known = library.phrases.get(track, {})
            for path in (root / str(track)).glob("take-*.json"):
                if path.stem in known or not _TAKE_NAME.fullmatch(path.stem):
                    continue
                try:
                    with path.open(encoding="utf-8") as source:
                        phrase = json.load(source)
                    if not isinstance(phrase, dict) or phrase.keys() != {"length", "notes"}:
                        raise ValueError("Invalid phrase definition.")
                    library.set_phrase(track, path.stem, phrase["length"], phrase["notes"])
                except (OSError, ValueError) as error:
                    raise ValueError(f"Cannot recover MIDI take {path}: {error}") from error

    def recover_without_checkpoint(self) -> LaunchLibrary | None:
        try:
            with (self._root / "current.json").open(encoding="utf-8") as source:
                library = LaunchLibrary(take_set=take_set_id(json.load(source)))
        except FileNotFoundError:
            return None
        self.recover(library)
        return library
