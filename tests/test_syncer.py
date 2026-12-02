import asyncio
import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from jsync.columns import FlexiColumn
from jsync.rsync import FileInfo, RSync
from jsync.syncer import Syncer
from jsync.utils import elapsed_time


def _files():
    return [
        FileInfo("a", ">f++++++++++", 10, index=0),
        FileInfo("b", ">f++++++++++", 100, index=1),
        FileInfo("c", ">f++++++++++", 50, index=2),
        FileInfo("d", ">f++++++++++", 50, index=3),
    ]


def test_itemize_balances_files_by_size(monkeypatch):
    rsync = RSync("src", "dst")

    async def itemize(progress_callback, error_callback):
        return _files()

    rsync.itemize = itemize
    progress = MagicMock()
    progress.add_task.return_value = 1
    monkeypatch.setattr("jsync.syncer.Progress", lambda *args, **kwargs: progress)
    syncer = Syncer(2, rsync)

    asyncio.run(syncer.itemize())

    assert [[f.filename for f in job.files] for job in syncer.jobs] == [
        ["a", "b"],
        ["c", "d"],
    ]
    assert [job.total_size for job in syncer.jobs] == [110, 100]
    assert [job.id for job in syncer.jobs] == [1, 2]
    progress.update.assert_any_call(syncer.master, total=4)


def test_itemize_leaves_spare_jobs_empty(monkeypatch):
    rsync = RSync("src", "dst")

    async def itemize(progress_callback, error_callback):
        return [FileInfo("only", ">f++++++++++", 5, index=0)]

    rsync.itemize = itemize
    monkeypatch.setattr("jsync.syncer.Progress", lambda *args, **kwargs: MagicMock())

    syncer = Syncer(3, rsync)
    asyncio.run(syncer.itemize())

    assert [len(job.files) for job in syncer.jobs] == [1, 0, 0]
    assert syncer.jobs[0].files[0].filename == "only"


def test_itemize_rejects_empty_listing():
    rsync = RSync("src", "dst")

    async def itemize(progress_callback, error_callback):
        return []

    rsync.itemize = itemize
    syncer = Syncer(2, rsync)

    with pytest.raises(Exception, match="Nothing to do"):
        asyncio.run(syncer.itemize())

    assert syncer.jobs == []


def test_process_progress_sums_jobs():
    syncer = Syncer(2, RSync("src", "dst"))
    syncer.progress = MagicMock()
    syncer.master = 4
    syncer.jobs = [
        SimpleNamespace(rate=10, size=100, total_size=200, total=0),
        SimpleNamespace(rate=5, size=50, total_size=0, total=80),
    ]

    syncer.process_progress(None, syncer.jobs[0])

    syncer.progress.update.assert_called_once_with(
        4,
        rate=15,
        total=280,
        completed=150,
        eta=elapsed_time(280, 150, 15),
    )


def test_process_progress_initializes_display(monkeypatch):
    syncer = Syncer(1, RSync("src", "dst"))
    created = {}

    def init():
        created["called"] = True
        syncer.progress = MagicMock()
        syncer.master = 1
        syncer.jobs = []

    monkeypatch.setattr(syncer, "init_progress", init)

    syncer.process_progress(0, None)

    assert created["called"] is True


def test_process_itemize_progress_sets_and_advances_master():
    syncer = Syncer(1, RSync("src", "dst"))
    task = SimpleNamespace(total=0, completed=0)
    syncer.progress = MagicMock()
    syncer.progress._tasks = {8: task}
    syncer.master = 8

    syncer.process_itemize_progress(
        "1234  50%  10.00MB/s  0:00:01 (xfr#3, ir-chk=100/200)"
    )
    syncer.progress.update.assert_called_once_with(8, total=200, completed=3)

    task.total = 200
    task.completed = 3
    syncer.process_itemize_progress(
        "1500  60%  10.00MB/s  0:00:01 (xfr#4, ir-chk=90/200)"
    )
    syncer.progress.advance.assert_called_once_with(8, advance=1)


def test_process_itemize_progress_ignores_unrelated_lines():
    syncer = Syncer(1, RSync("src", "dst"))
    syncer.progress = MagicMock()
    syncer.master = 1

    syncer.process_itemize_progress("not a progress line")
    syncer.process_itemize_progress("10  1%  1kB/s  0:00:01 (xfr#1, to-chk=1/2)")

    syncer.progress.update.assert_not_called()
    syncer.progress.advance.assert_not_called()


def test_process_itemize_error_prints():
    syncer = Syncer(1, RSync("src", "dst"))
    syncer.progress = MagicMock()

    syncer.process_itemize_error("permission denied")

    message = syncer.progress.console.print.call_args.args[0]
    assert "permission denied" in message


def test_init_progress_columns_render_job_fields():
    syncer = Syncer(1, RSync("src", "dst"))
    buf = io.StringIO()
    syncer.console = Console(file=buf, force_terminal=False, width=120)
    syncer.init_progress()
    try:
        task = SimpleNamespace(
            completed=2048,
            total=4096,
            fields={
                "eta": "  0:00:01",
                "rate": 1000,
                "style": "",
                "filename": "a.txt",
            },
        )
        rendered = [
            column.func(task)
            for column in syncer.progress.columns
            if isinstance(column, FlexiColumn)
        ]
    finally:
        syncer.progress.stop()

    assert any("a.txt" in text for text in rendered)
    assert any("/" in text for text in rendered)


def test_operations_create_progress_on_demand(monkeypatch):
    syncer = Syncer(1, RSync("src", "dst"))
    created = []

    def init():
        created.append("init")
        syncer.progress = MagicMock()
        syncer.master = 1
        syncer.progress._tasks = {1: SimpleNamespace(total=0, completed=0)}

    monkeypatch.setattr(syncer, "init_progress", init)
    syncer.jobs = []

    syncer.process_itemize_progress("scanning")
    syncer.progress = None
    syncer.process_itemize_error("permission denied")
    error_progress = syncer.progress
    syncer.progress = None
    syncer.start()
    start_progress = syncer.progress
    syncer.progress = None
    asyncio.run(syncer.transfer())

    assert created == ["init", "init", "init", "init"]
    error_progress.console.print.assert_called_once()
    start_progress.start.assert_called_once_with()
    syncer.progress.start_task.assert_called_once_with(1)
    syncer = Syncer(1, RSync("src", "dst"))
    syncer.progress = MagicMock()

    with syncer as entered:
        assert entered is syncer

    syncer.progress.stop.assert_called_once_with()


def test_context_manager_without_progress_is_quiet():
    syncer = Syncer(1, RSync("src", "dst"))

    with syncer:
        pass


def test_start_and_active():
    syncer = Syncer(1, RSync("src", "dst"))
    syncer.progress = MagicMock()
    running = SimpleNamespace(active=lambda: True)
    idle = SimpleNamespace(active=lambda: False)
    syncer.jobs = [idle]
    assert syncer.active() is False

    syncer.jobs = [idle, running]
    assert syncer.active() is True

    syncer.start()
    syncer.progress.start.assert_called_once_with()


def test_transfer_runs_jobs_and_raises_when_any_fail():
    syncer = Syncer(1, RSync("src", "dst"))
    syncer.progress = MagicMock()
    syncer.master = 1

    ok = SimpleNamespace(
        id=1,
        error_buf="",
        start=MagicMock(),
        transfer=lambda: _done(),
    )
    bad = SimpleNamespace(
        id=2,
        error_buf="stderr text",
        start=MagicMock(),
        transfer=lambda: _fail(),
    )
    syncer.jobs = [ok, bad]

    with pytest.raises(Exception, match="1 rsyncs failed"):
        asyncio.run(syncer.transfer())

    ok.start.assert_called_once_with()
    bad.start.assert_called_once_with()
    syncer.progress.start_task.assert_called_once_with(1)
    message = syncer.progress.console.print.call_args.args[0]
    assert "Job #2" in message
    assert "broke" in message


async def _done():
    return None


async def _fail():
    raise RuntimeError("broke")
