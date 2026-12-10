"""Filesystem-backed agent discovery.

Each ``*.py`` module in the configured agents folder is imported and inspected.
The following conventions are supported, in priority order:

1. ``AGENT`` exported as a class or zero-argument factory.
2. ``create_agent`` as a zero-argument factory.
3. Classes defined in the module that expose ``run``, ``ainvoke`` or
   ``invoke``. Classes named ``*Agent`` or with a non-empty ``name`` attribute
   are preferred; a single unnamed candidate is also accepted.

``base.py`` and ``_*.py`` modules are ignored.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import inspect
import logging
import re
import sys
import threading
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.adapters.outbound.agents.agent_handles import wrap_agent
from app.application.ports.agent_catalog import (
    AgentCatalogPort,
    AgentDescriptor,
    ResolvedAgent,
)
from app.domain.errors import AgentLoadError, AgentNotFoundError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _AgentEntry:
    descriptor: AgentDescriptor
    aliases: tuple[str, ...]
    factory: Callable[[], Any] | None
    error: str | None = None


@dataclass(slots=True)
class _LoadedFile:
    path: Path
    mtime_ns: int | None
    module: types.ModuleType | None
    module_name: str | None
    error: str | None


class FileSystemAgentCatalog(AgentCatalogPort):
    """Discover agents by importing modules from a directory."""

    def __init__(self, agents_dir: Path) -> None:
        self._agents_dir = agents_dir.resolve()
        self._cache: dict[Path, _LoadedFile] = {}
        self._lock = threading.RLock()
        self._missing_dir_logged = False
        self._ensure_sys_path(self._agents_dir.parent)
        self._ensure_sys_path(self._agents_dir.parent.parent)

    # ------------------------------------------------------------------
    # Public port
    # ------------------------------------------------------------------
    def list_agents(self) -> list[AgentDescriptor]:
        with self._lock:
            entries = self._scan()
            seen: set[str] = set()
            descriptors: list[AgentDescriptor] = []
            for entry in entries:
                if entry.error or entry.factory is None:
                    continue
                if entry.descriptor.name in seen:
                    continue
                seen.add(entry.descriptor.name)
                descriptors.append(entry.descriptor)
            descriptors.sort(key=lambda descriptor: descriptor.name.casefold())
            return descriptors

    def resolve(self, name: str) -> ResolvedAgent:
        requested = (name or "").strip()
        if not requested:
            raise AgentNotFoundError(name)

        with self._lock:
            entries = self._scan()
            aliases: dict[str, _AgentEntry] = {}
            for entry in entries:
                for alias in (entry.descriptor.name, *entry.aliases):
                    if alias and alias not in aliases:
                        aliases[alias] = entry

            entry = aliases.get(requested)
            if entry is None:
                folded = requested.casefold()
                matches = {
                    id(candidate): candidate
                    for alias, candidate in aliases.items()
                    if alias.casefold() == folded
                }
                if len(matches) == 1:
                    entry = next(iter(matches.values()))

            if entry is None:
                raise AgentNotFoundError(requested)
            if entry.error or entry.factory is None:
                raise AgentLoadError(
                    entry.descriptor.name,
                    entry.error or "No usable agent definition was found.",
                )

            return ResolvedAgent(
                name=entry.descriptor.name,
                description=entry.descriptor.description,
                source=entry.descriptor.source,
                factory=entry.factory,
            )

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    def _scan(self) -> list[_AgentEntry]:
        if not self._agents_dir.exists() or not self._agents_dir.is_dir():
            if not self._missing_dir_logged:
                logger.warning("Agents directory does not exist: %s", self._agents_dir)
                self._missing_dir_logged = True
            return []

        self._missing_dir_logged = False
        seen_paths: set[Path] = set()
        entries: list[_AgentEntry] = []

        for path in sorted(self._agents_dir.glob("*.py")):
            if self._should_skip(path):
                continue
            seen_paths.add(path)
            loaded = self._load_module(path)
            if loaded.error:
                entries.append(
                    _AgentEntry(
                        descriptor=AgentDescriptor(
                            name=path.stem,
                            description=None,
                            source=path.name,
                        ),
                        aliases=(path.stem,),
                        factory=None,
                        error=loaded.error,
                    )
                )
                continue
            if loaded.module is not None:
                entries.extend(self._entries_from_module(loaded))

        for stale_path in set(self._cache) - seen_paths:
            stale = self._cache.pop(stale_path)
            if stale.module_name:
                sys.modules.pop(stale.module_name, None)

        return entries

    @staticmethod
    def _should_skip(path: Path) -> bool:
        return path.name.startswith("_") or path.stem == "base" or not path.is_file()

    def _load_module(self, path: Path) -> _LoadedFile:
        try:
            stat = path.stat()
        except OSError as exc:
            return _LoadedFile(
                path=path,
                mtime_ns=None,
                module=None,
                module_name=None,
                error=f"{path.name}: could not read file: {exc}",
            )

        cached = self._cache.get(path)
        if cached is not None and cached.mtime_ns == stat.st_mtime_ns:
            return cached

        module_name, import_root = self._module_identity(path)
        if import_root is not None:
            self._ensure_sys_path(import_root)

        try:
            if import_root is not None:
                module = self._import_packaged_module(
                    module_name,
                    path,
                    reload_existing=cached is not None,
                )
            else:
                module = self._import_standalone_module(module_name, path)
            loaded = _LoadedFile(
                path=path,
                mtime_ns=stat.st_mtime_ns,
                module=module,
                module_name=module_name,
                error=None,
            )
        except Exception as exc:
            if module_name:
                sys.modules.pop(module_name, None)
            logger.warning(
                "Could not import agent module %s: %s: %s",
                path.name,
                type(exc).__name__,
                exc,
            )
            logger.debug("Agent module import failure for %s", path, exc_info=True)
            loaded = _LoadedFile(
                path=path,
                mtime_ns=stat.st_mtime_ns,
                module=None,
                module_name=module_name,
                error=(
                    f"{path.name} could not be imported: {type(exc).__name__}: {exc}"
                ),
            )

        self._cache[path] = loaded
        return loaded

    @staticmethod
    def _import_packaged_module(
        module_name: str, path: Path, *, reload_existing: bool
    ) -> types.ModuleType:
        importlib.invalidate_caches()
        existing = sys.modules.get(module_name)
        if existing is not None:
            existing_file = getattr(existing, "__file__", None)
            if existing_file is None or Path(existing_file).resolve() != path:
                sys.modules.pop(module_name, None)
                existing = None
        if existing is not None:
            # A helper module may already have been imported as a dependency of
            # an agent module. Reuse it on first discovery; only reload when it
            # is already in our cache and its mtime changed.
            return importlib.reload(existing) if reload_existing else existing
        return importlib.import_module(module_name)

    @staticmethod
    def _import_standalone_module(module_name: str, path: Path) -> types.ModuleType:
        sys.modules.pop(module_name, None)
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot create an import spec for {path.name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        return module

    def _module_identity(self, path: Path) -> tuple[str, Path | None]:
        """Return (module name, sys.path root) for a file.

        Regular packages are imported normally so relative imports and the
        project's existing ``src.agents``/``src.tools`` style keep working.
        Standalone agent files are loaded with a unique synthetic module name.
        """
        components = [path.stem]
        current = path.parent
        while current.parent != current and (current / "__init__.py").is_file():
            components.append(current.name)
            current = current.parent

        if len(components) > 1 and all(
            component.isidentifier() for component in components
        ):
            return ".".join(reversed(components)), current

        safe_stem = re.sub(r"\W", "_", path.stem) or "agent"
        digest = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:12]
        return f"_5uai_agent_{digest}_{safe_stem}", None

    @staticmethod
    def _ensure_sys_path(path: Path) -> None:
        if path.parent == path:  # never add the filesystem root
            return
        value = str(path)
        if value not in sys.path:
            sys.path.insert(0, value)

    # ------------------------------------------------------------------
    # Module -> agent definitions
    # ------------------------------------------------------------------
    def _entries_from_module(self, loaded: _LoadedFile) -> list[_AgentEntry]:
        module = loaded.module
        path = loaded.path
        if module is None:
            return []

        module_name = _clean_str(getattr(module, "AGENT_NAME", None))
        module_description = _clean_str(
            getattr(module, "DESCRIPTION", None)
        ) or _first_line(module.__doc__)

        explicit = getattr(module, "AGENT", None)
        if explicit is not None:
            return [
                self._entry_from_export(
                    path=path,
                    export=explicit,
                    module_name=module_name,
                    module_description=module_description,
                )
            ]

        create_agent = getattr(module, "create_agent", None)
        if callable(create_agent):
            name = module_name or path.stem
            description = module_description or _first_line(
                getattr(create_agent, "__doc__", None)
            )
            return [
                self._make_entry(
                    path=path,
                    name=name,
                    description=description,
                    aliases={path.stem},
                    raw_factory=create_agent,
                )
            ]

        classes = self._agent_classes(module)
        if not classes:
            return []

        single = len(classes) == 1
        entries: list[_AgentEntry] = []
        for cls in classes:
            class_name = _class_name(cls)
            name = class_name or (module_name if single else None) or cls.__name__
            description = (
                _class_description(cls)
                or module_description
                or _first_line(cls.__doc__)
            )
            aliases = {cls.__name__, name}
            if single:
                aliases.add(path.stem)
                if module_name:
                    aliases.add(module_name)
            entries.append(
                self._make_entry(
                    path=path,
                    name=name,
                    description=description,
                    aliases=aliases,
                    raw_factory=cls,
                )
            )
        return entries

    def _entry_from_export(
        self,
        *,
        path: Path,
        export: Any,
        module_name: str | None,
        module_description: str | None,
    ) -> _AgentEntry:
        if inspect.isclass(export):
            name = module_name or _class_name(export) or path.stem
            description = (
                _class_description(export)
                or module_description
                or _first_line(export.__doc__)
            )
            aliases = {path.stem, export.__name__}
            return self._make_entry(
                path=path,
                name=name,
                description=description,
                aliases=aliases,
                raw_factory=export,
            )

        if callable(export):
            name = module_name or path.stem
            description = module_description or _first_line(
                getattr(export, "__doc__", None)
            )
            return self._make_entry(
                path=path,
                name=name,
                description=description,
                aliases={path.stem},
                raw_factory=export,
            )

        return _AgentEntry(
            descriptor=AgentDescriptor(
                name=module_name or path.stem,
                description=module_description,
                source=path.name,
            ),
            aliases=(path.stem,),
            factory=None,
            error=(
                f"{path.name}: AGENT must be a class or a zero-argument "
                "factory, not a shared instance."
            ),
        )

    def _make_entry(
        self,
        *,
        path: Path,
        name: str,
        description: str | None,
        aliases: set[str],
        raw_factory: Callable[[], Any],
    ) -> _AgentEntry:
        canonical = _clean_str(name) or path.stem
        descriptor = AgentDescriptor(
            name=canonical,
            description=description,
            source=path.name,
        )

        async def factory() -> Any:
            try:
                instance = raw_factory()
                if inspect.isawaitable(instance):
                    instance = await instance
            except AgentLoadError:
                raise
            except Exception as exc:
                raise AgentLoadError(
                    canonical,
                    f"factory failed: {type(exc).__name__}: {exc}",
                ) from exc
            return wrap_agent(instance, agent_name=canonical, source=path.name)

        clean_aliases = tuple(
            sorted({alias for alias in aliases if alias} | {canonical})
        )
        return _AgentEntry(
            descriptor=descriptor,
            aliases=clean_aliases,
            factory=factory,
        )

    @staticmethod
    def _agent_classes(module: types.ModuleType) -> list[type[Any]]:
        candidates: list[type[Any]] = []
        seen: set[type[Any]] = set()
        for value in vars(module).values():
            if not inspect.isclass(value) or value in seen:
                continue
            seen.add(value)
            if value.__module__ != module.__name__:
                continue
            if value.__name__.startswith("_"):
                continue
            if inspect.isabstract(value):
                continue
            if not any(
                callable(getattr(value, attribute, None))
                for attribute in ("run", "ainvoke", "invoke")
            ):
                continue
            candidates.append(value)

        preferred = [
            candidate
            for candidate in candidates
            if candidate.__name__.endswith("Agent")
            or _class_name(candidate) is not None
        ]
        if preferred:
            return sorted(preferred, key=lambda cls: cls.__name__)
        if len(candidates) == 1:
            return candidates
        return []


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _first_line(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    for line in value.strip().splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return None


def _class_name(cls: type[Any]) -> str | None:
    return _clean_str(getattr(cls, "name", None))


def _class_description(cls: type[Any]) -> str | None:
    return _clean_str(getattr(cls, "description", None)) or _first_line(cls.__doc__)
