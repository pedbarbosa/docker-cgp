"""What every page, graph and diagnostic needs: settings and collectd's data."""

from __future__ import annotations

from dataclasses import dataclass

from .collectd import DataDir, PluginSpecs, TypesDB
from .settings import Settings


@dataclass(frozen=True)
class Context:
    settings: Settings
    datadir: DataDir
    specs: PluginSpecs
    typesdb: TypesDB

    @classmethod
    def create(cls, settings: Settings | None = None) -> Context:
        settings = settings or Settings.load()
        return cls(settings, DataDir(settings.datadir), PluginSpecs(settings), TypesDB(settings))
