import importlib.metadata as importlib_metadata

from jsync.jsync import synchronize
from jsync.rsync import RSync
from jsync.syncer import Syncer


def _get_version() -> str:
    # Distribution name can differ from import package name (e.g. "py-jsync" vs "jsync").
    for dist in ("py-jsync", "jsync"):
        try:
            return importlib_metadata.version(dist)
        except importlib_metadata.PackageNotFoundError:
            continue
    return "0.0.0"


__version__ = _get_version()

__all__ = ["RSync", "Syncer", "synchronize"]
