import asyncio
import sys

import pytest

from jsync.jsync import main, synchronize


class RecordingSyncer:
    instances = []

    def __init__(self, jobs_num, rsync):
        self.jobs_num = jobs_num
        self.rsync = rsync
        self.itemize_called = False
        self.transfer_called = False
        self.fail = False
        RecordingSyncer.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    async def itemize(self):
        self.itemize_called = True

    async def transfer(self):
        self.transfer_called = True
        if self.fail:
            raise RuntimeError("transfer failed")


@pytest.fixture
def syncer(monkeypatch):
    RecordingSyncer.instances.clear()
    monkeypatch.setattr("jsync.jsync.Syncer", RecordingSyncer)
    return RecordingSyncer


def test_main_runs_sync_with_parallel_jobs(syncer):
    asyncio_argv = ["-av", "-j", "4", "src", "dst"]

    asyncio_run(main(asyncio_argv))

    job = syncer.instances[-1]
    assert job.jobs_num == 4
    assert job.itemize_called
    assert job.transfer_called
    assert job.rsync.args == ["src", "dst"]
    assert "-av" in job.rsync.opts
    assert job.rsync.debug is False


def test_main_accepts_jobs_forms(syncer):
    asyncio_run(main(["--jobs", "8", "src", "dst"]))
    assert syncer.instances[-1].jobs_num == 8

    asyncio_run(main(["--jobs=3", "-a", "src", "dst"]))
    assert syncer.instances[-1].jobs_num == 3
    assert syncer.instances[-1].rsync.opts == ["-a"]

    asyncio_run(main(["-j2", "src", "dst"]))
    assert syncer.instances[-1].jobs_num == 2


def test_main_enables_debug(syncer):
    asyncio_run(main(["--debug", "src", "dst"]))

    job = syncer.instances[-1]
    assert job.rsync.debug is True
    assert job.rsync.args == ["src", "dst"]
    assert job.jobs_num == 6


@pytest.mark.parametrize("argv", [["--help"], ["-h"], ["-j"], ["-j", "nope"], ["only-one"]])
def test_main_usage_exits(syncer, capsys, argv):
    with pytest.raises(SystemExit) as exc:
        asyncio_run(main(argv))

    assert exc.value.code == 1
    assert "USAGE" in capsys.readouterr().err
    assert syncer.instances == []


def test_main_reports_transfer_error(monkeypatch, capsys):
    class Failing(RecordingSyncer):
        async def transfer(self):
            self.transfer_called = True
            raise RuntimeError("transfer failed")

    monkeypatch.setattr("jsync.jsync.Syncer", Failing)

    asyncio_run(main(["src", "dst"]))

    err = capsys.readouterr().err
    assert "Error: transfer failed" in err
    assert "Traceback" not in err


def test_main_reports_traceback_when_verbose(monkeypatch, capsys):
    class Failing(RecordingSyncer):
        async def transfer(self):
            raise RuntimeError("transfer failed")

    monkeypatch.setattr("jsync.jsync.Syncer", Failing)

    asyncio_run(main(["-av", "src", "dst"]))

    err = capsys.readouterr().err
    assert "Error: transfer failed" in err
    assert "Traceback" in err
    assert "RuntimeError" in err


def test_synchronize_uses_explicit_arguments(monkeypatch):
    seen = {}

    async def fake_main(argv):
        seen["argv"] = list(argv)

    monkeypatch.setattr("jsync.jsync.main", fake_main)

    synchronize("src", "dst")

    assert seen["argv"] == ["src", "dst"]


def test_synchronize_defaults_to_sys_argv(monkeypatch):
    seen = {}

    async def fake_main(argv):
        seen["argv"] = list(argv)

    monkeypatch.setattr("jsync.jsync.main", fake_main)
    monkeypatch.setattr(sys, "argv", ["jsync", "--jobs=2", "a", "b"])

    synchronize()

    assert seen["argv"] == ["--jobs=2", "a", "b"]


def test_synchronize_swallows_keyboard_interrupt(monkeypatch, capsys):
    def raise_interrupt(coro):
        coro.close()
        raise KeyboardInterrupt

    monkeypatch.setattr("jsync.jsync.asyncio.run", raise_interrupt)

    synchronize("src", "dst")

    assert capsys.readouterr().err.strip() == "Interrupted"


def asyncio_run(coro):
    return asyncio.run(coro)
