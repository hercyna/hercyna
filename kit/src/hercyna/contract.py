"""The two methods a store needs, and how the kit loads and runs it."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class Record:
    id: str
    date: str  # YYYY-MM-DD
    text: str  # the full record line, as the benchmark shows it


class StoreError(Exception):
    """The store file cannot be used. The message says what to change."""


def _is_store(obj: Any) -> bool:
    return inspect.isclass(obj) and all(callable(getattr(obj, m, None)) for m in ("add", "search"))


def load_store(spec: str) -> tuple[Callable[[], Any], Path, str]:
    """`my_store.py` or `my_store.py:MyStore` to `(class, path, name)`."""
    head, colon, tail = spec.rpartition(":")
    file, name = (head, tail) if colon and head.endswith(".py") else (spec, "")
    path = Path(file)
    if not path.is_file():
        raise StoreError(f"{file} is not a file. Make one with: hercyna init {path.stem or 'my_store'}")
    module_spec = importlib.util.spec_from_file_location(path.stem, path)
    if module_spec is None or module_spec.loader is None:
        raise StoreError(f"{file} is not a Python file")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[path.stem] = module
    sys.path.insert(0, str(path.resolve().parent))
    module_spec.loader.exec_module(module)
    if name:
        found = getattr(module, name, None)
        if not _is_store(found):
            raise StoreError(f"{name} in {file} needs the two methods add and search")
        return found, path, name
    classes = [c for c in vars(module).values() if _is_store(c) and c.__module__ == module.__name__]
    if not classes:
        raise StoreError(f"{file} has no class with the two methods add and search")
    if len(classes) > 1:
        names = ", ".join(c.__name__ for c in classes)
        raise StoreError(f"{file} has more than one store: {names}. Name one, for example {file}:{classes[0].__name__}")
    return classes[0], path, classes[0].__name__


def as_text(found: Any) -> str:
    """What `search` returned, as one view. A list becomes one line for each item."""
    if found is None:
        return ""
    if isinstance(found, str):
        return found
    if isinstance(found, (list, tuple)) and all(isinstance(x, str) for x in found):
        return "\n".join(found)
    raise TypeError(f"search returned {type(found).__name__}. Return a string or a list of strings")


def run_case(store_class: Callable[[], Any], records: list[Record], query: str, as_of: str) -> str:
    """One fresh store, one history, one request."""
    store = store_class()
    try:
        store.add(records)
        return as_text(store.search(query, as_of))
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()
