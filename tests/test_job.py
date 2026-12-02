import asyncio
from unittest.mock import MagicMock

import pytest

from jsync.job import Job
from jsync.rsync import RSync


def make_job(files=None, total_size=0, rsync=None):
    progress = MagicMock()
    progress.add_task.return_value = 7
    job = Job(
        id=3,
        files=files if files is not None else [],
        progress=progress,
        rsync=rsync or RSync("/data/photos", "/backup"),
        callback=MagicMock(),
        total_size=total_size,
    )
    return job


def test_start_announces_command_and_seeds_total():
    job = make_job(files=["a"], total_size=2048)

    job.start()

    assert job.running is True
    assert job.active() is True
    assert job.total == 2048
    job.progress.start_task.assert_called_once_with(job.task)
    job.progress.update.assert_called_once_with(job.task, total=2048, completed=0, rate=0)
    job.callback.assert_called_once_with(0, job)
    message = job.progress.console.print.call_args.args[0]
    assert "Starting job #3" in message
    assert "in 1 files" in message


def test_start_without_known_total_does_not_seed_progress():
    job = make_job(files=["a"], total_size=0)

    job.start()

    job.progress.update.assert_not_called()
    job.callback.assert_not_called()


def test_process_progress_uses_itemize_total_and_reports_delta():
    job = make_job(total_size=5000)
    job.size = 1000

    job.process_progress(
        "    4538368 100%  136.61kB/s    0:00:32 (xfr#554, to-chk=0/557)"
    )

    assert job.size == 4538368
    assert job.percent == 100
    assert job.total == 5000
    assert job.rate == pytest.approx(136.61 * 1000)
    job.callback.assert_called_once_with(4538368 - 1000, job)
    update = job.progress.update.call_args.kwargs
    assert update["total"] == 5000
    assert update["completed"] == 4538368
    assert update["rate"] == job.rate


def test_process_progress_estimates_from_file_count_under_ten_percent():
    job = make_job(total_size=0)

    job.process_progress(
        "      1000   0%    4.73MB/s    1:05:31 (xfr#2, to-chk=8/10)"
    )

    # 2/10 files -> 20%, so the displayed total is size * 100 / 20.
    assert job.percent == 0
    assert job.progress.update.call_args.kwargs["total"] == 5000
    job.callback.assert_called_once_with(1000, job)


def test_process_progress_estimates_total_from_percent():
    job = make_job(total_size=0)

    job.process_progress("      2500  25%    1kB/s    0:00:01")

    assert job.progress.update.call_args.kwargs["total"] == 10000
    assert job.percent == 25
    assert job.rate == 1000


def test_process_progress_keeps_zero_delta_until_there_is_movement():
    job = make_job(total_size=0)

    job.process_progress("         0   0%    0B/s    0:00:00")

    assert job.size == 0
    job.callback.assert_called_once_with(None, job)


def test_process_progress_ignores_malformed_lines():
    job = make_job()

    job.process_progress("12 5%")
    job.process_progress("  12 xx% bad 0:00:00")

    job.progress.update.assert_not_called()
    job.callback.assert_not_called()
    assert job.file == ""


def test_process_progress_prints_current_filename():
    job = make_job()

    job.process_progress("folder/IMG_7440.xmp")

    assert job.file == "folder/IMG_7440.xmp"
    job.progress.console.print.assert_called_once()
    job.progress.update.assert_called_once_with(job.task, filename="folder/IMG_7440.xmp")


def test_process_error_prints_complete_lines_and_keeps_a_partial():
    job = make_job()

    job.process_error("disk ")
    job.process_error("full\nnext")

    assert job.error_buf == "next"
    printed = job.progress.console.print.call_args.args[0]
    assert "disk full" in printed
    assert "3" in printed

    job.process_error(" line\n")

    assert job.error_buf == ""
    assert job.progress.console.print.call_count == 2


def test_transfer_skips_empty_file_list():
    job = make_job(files=[])
    job.rsync.transfer = MagicMock()

    asyncio.run(job.transfer())

    job.rsync.transfer.assert_not_called()
    message = job.progress.console.print.call_args.args[0]
    assert "Nothing to do" in message


def test_transfer_marks_job_done():
    job = make_job(files=["a.txt"])

    async def transfer(files, progress_callback, error_callback):
        progress_callback("a.txt")
        error_callback("warn\n")
        return None

    job.rsync.transfer = transfer

    asyncio.run(job.transfer())

    job.progress.update.assert_called_with(job.task, filename="done", rate=None, eta="")


def test_transfer_records_failure_and_reraises():
    job = make_job(files=["a.txt"])

    async def transfer(files, progress_callback, error_callback):
        raise RuntimeError("rsync failed")

    job.rsync.transfer = transfer

    with pytest.raises(RuntimeError, match="rsync failed"):
        asyncio.run(job.transfer())

    update = job.progress.update.call_args.kwargs
    assert "rsync failed" in update["filename"]
    assert update["eta"] == "-failed-"
    assert update["rate"] is None
