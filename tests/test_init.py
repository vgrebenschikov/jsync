import importlib.metadata as importlib_metadata

import jsync


def test_public_api():
    assert jsync.__all__ == ["RSync", "Syncer", "synchronize"]
    assert jsync.__version__


def test_version_uses_distribution_name(monkeypatch):
    def version(dist):
        if dist == "py-jsync":
            return "1.2.3"
        raise importlib_metadata.PackageNotFoundError

    monkeypatch.setattr(jsync.importlib_metadata, "version", version)

    assert jsync._get_version() == "1.2.3"


def test_version_falls_back_to_import_package_name(monkeypatch):
    def version(dist):
        if dist == "jsync":
            return "9.9.9"
        raise importlib_metadata.PackageNotFoundError

    monkeypatch.setattr(jsync.importlib_metadata, "version", version)

    assert jsync._get_version() == "9.9.9"


def test_version_fallback_when_package_is_not_installed(monkeypatch):
    def version(dist):
        raise importlib_metadata.PackageNotFoundError

    monkeypatch.setattr(jsync.importlib_metadata, "version", version)

    assert jsync._get_version() == "0.0.0"
