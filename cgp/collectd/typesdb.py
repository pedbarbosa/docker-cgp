"""collectd's types.db: the data sources of each type, e.g. if_octets: rx, tx."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from ..settings import DATA_DIR, Settings

log = logging.getLogger(__name__)

_TYPE_RE = re.compile(r"^(?P<type>\w+)\s+(?P<sources>.*)")
_SOURCE_RE = re.compile(r"^(?P<name>\w+):(?P<kind>\w+):(?P<min>[-\dU.]+):(?P<max>[\dU.]+)")


class TypesDB:
    def __init__(self, settings: Settings):
        files = list(settings.typesdb) or [Path()]
        # CGP's own copy when collectd's isn't there
        if not files[0].is_file():
            files[0] = DATA_DIR / "types.db"
        self.files = files
        self._stamp: tuple | None = None
        self._types: dict[str, list[str]] = {}

    def _parse(self) -> dict[str, list[str]]:
        types: dict[str, list[str]] = {}
        for path in self.files:
            if not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not (m := _TYPE_RE.match(line)):
                    continue
                sources = []
                for source in m["sources"].split(", "):
                    if d := _SOURCE_RE.match(source):
                        sources.append(d["name"])
                    else:
                        log.error('Data source "%s" of type "%s" in %s did not match', source, m["type"], path)
                types[m["type"]] = sources
        return types

    def data_sources(self, type_: str | None) -> list[str] | None:
        stamp = tuple(f.stat().st_mtime if f.is_file() else None for f in self.files)
        if stamp != self._stamp:
            self._types, self._stamp = self._parse(), stamp
        return self._types.get(type_ or "") or None
