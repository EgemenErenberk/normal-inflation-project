"""Pin immutable publication generations and coordinate reader-safe retention."""
from contextlib import contextmanager
from contextvars import ContextVar
import os

from ..engine.publication_metadata import resolve_version, version_path


@contextmanager
def lease(root, *, exclusive=False):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "readers.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if exclusive else msvcrt.LK_RLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


@contextmanager
def pinned(root, requested=None):
    with lease(root):
        if requested is not None:
            selected = version_path(root, requested)
            if not (selected / "publication.json").is_file():
                raise FileNotFoundError("Publication generation is no longer retained")
        else:
            selected = resolve_version(root) if (root / "current.json").is_file() else None
        yield selected

ARTIFACT_PATHS = {"CATEGORY_INDEX_PATH": "category-inflation.json",
                  "PRELIMINARY_BASKET_PATH": "preliminary", "BASKET_INDEX_PATH": "basket.parquet"}
generation = ContextVar("inflation_publication_generation", default=None)


def artifact(settings, name):
    if not settings.PUBLICATION_ROOT:
        return getattr(settings, name)
    selected = generation.get()
    return str(selected / ARTIFACT_PATHS[name]) if selected else ""
