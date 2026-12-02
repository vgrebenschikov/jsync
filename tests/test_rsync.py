import asyncio

import pytest

from jsync.rsync import RSync
from tests.helpers import FakeProc, install_subprocess


def test_constructor_strips_human_readable_flags_and_splits_positionals():
    rsync = RSync(
        "-a",
        "-h",
        "--human-readable",
        "--humanreadable",
        "-v",
        "src/a",
        "src/b",
        "dst",
    )

    assert rsync.opts == ["-a", "-v"]
    assert rsync.args == ["src/a", "src/b", "dst"]
    assert rsync.sources() == ["src/a", "src/b"]
    assert rsync.destination() == "dst"
    assert "-h" not in rsync.args_transfer
    assert "--dry-run" in rsync.args_itemize
    assert "--files-from=-" in rsync.args_transfer


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("false", False),
        ("False", False),
        ("1", True),
        ("yes", True),
    ],
)
def test_debug_follows_flag_or_environment(monkeypatch, env, expected):
    monkeypatch.delenv("JSYNC_DEBUG", raising=False)
    if env is not None:
        monkeypatch.setenv("JSYNC_DEBUG", env)

    assert RSync("src", "dst").debug is expected
    assert RSync("src", "dst", debug=True).debug is True


def test_source_is_parent_of_a_single_path():
    assert RSync("/data/photos", "dst").source() == "/data"
    assert RSync("foo", "dst").source() == "."


def test_source_is_parent_of_the_common_prefix():
    assert RSync("a/b/c", "a/b/d", "dst").source() == "a"
    assert RSync("/data/photos/a", "/data/photos/b", "/backup").source() == "/data"


def test_commands_include_user_options_and_endpoints():
    rsync = RSync("-a", "/data/photos", "/backup")

    assert rsync.itemize_command() == [
        "rsync",
        "/data/photos",
        "/backup",
        "-a",
        "--dry-run",
        "--itemize-changes",
        "--out-format=%i %l %n",
        "--no-verbose",
        "--no-human-readable",
        "--info=progress2",
    ]
    assert rsync.transfer_command() == [
        "rsync",
        "-a",
        "--files-from=-",
        "--dirs",
        "--info=progress2",
        "--no-verbose",
        "--no-human-readable",
        "-v",
        "/data",
        "/backup",
    ]


@pytest.mark.parametrize(
    ("line", "skipped"),
    [
        ("sending incremental file list", True),
        ("building file list ... done", True),
        ("receiving file list ... done", True),
        ("created directory /tmp/out", True),
        ("sent 1 bytes  received 2 bytes  3 bytes/sec", True),
        ("total size is 10  speedup is 1.5", True),
        (">f++++++++++ 10 file.txt", False),
        ("", False),
    ],
)
def test_skip_info_line(line, skipped):
    assert RSync("src", "dst")._skip_info_line(line) is skipped


def test_looks_like_progress():
    rsync = RSync("src", "dst")

    assert rsync._looks_like_progress("  100  10%  1kB/s  0:00:01")
    assert not rsync._looks_like_progress("file.txt")
    assert not rsync._looks_like_progress("")


def test_read_stream_lines_splits_chunks_and_flushes_tail(capsys):
    rsync = RSync("src", "dst", debug=True)
    seen = []

    class Stream:
        def __init__(self):
            self.chunks = [b"keep\r\nskip\n", b"created directory /tmp/x\n", b"tail"]

        async def read(self, n=4096):
            if not self.chunks:
                return b""
            return self.chunks.pop(0)

    asyncio.run(rsync._read_stream_lines(Stream(), seen.append, "stdout"))

    assert seen == ["keep", "skip", "tail"]
    err = capsys.readouterr().err
    assert "[jsync-debug] stdout: 'keep'" in err
    assert "created directory" not in err


def test_read_listing_parses_itemize_records_and_callbacks():
    proc = FakeProc(
        stdout_lines=[
            b">f++++++++++ 259678 folder/file.txt\n",
            b"cd++++++++++ 0 dir/\r\n",
            b">f++++++++++ nope spaced name\n",
            b">f++++++++++ onlyname\n",
            b" created directory /tmp/out\n",
            b"created directory /tmp/other\n",
            b"",
        ]
    )
    notes = []

    files = []
    asyncio.run(RSync("src", "dst").read_listing(proc, files, notes.append))

    assert [(f.filename, f.size, f.is_dir, f.index, f.attrs) for f in files] == [
        ("folder/file.txt", 259678, False, 0, ">f++++++++++"),
        ("dir", 0, True, 1, "cd++++++++++"),
        ("spaced name", 0, False, 2, ">f++++++++++"),
        ("onlyname", 0, False, 3, ">f++++++++++"),
    ]
    assert notes == [" created directory /tmp/out", "created directory /tmp/other"]
    assert proc._transport.pipes[1].closed


def test_itemize_returns_files_and_routes_stderr(monkeypatch):
    proc = FakeProc(
        stdout_lines=[b">f++++++++++ 10 a.txt\n", b""],
        stderr_chunks=[b"  10 100% 1kB/s 0:00:00\nboom\n"],
        returncode=0,
    )
    create = install_subprocess(monkeypatch, proc)
    progress = []
    errors = []
    rsync = RSync("-a", "src", "dst")

    files = asyncio.run(rsync.itemize(progress.append, errors.append))

    assert proc.waited
    assert [f.filename for f in files] == ["a.txt"]
    assert progress == ["  10 100% 1kB/s 0:00:00"]
    assert errors == ["boom"]
    assert create.kwargs["stdout"] is not None
    assert create.kwargs["stderr"] is not None


def test_itemize_raises_on_nonzero_status(monkeypatch):
    proc = FakeProc(stdout_lines=[b""], stderr_chunks=[b""], returncode=12)
    install_subprocess(monkeypatch, proc)

    with pytest.raises(Exception, match="rc=12"):
        asyncio.run(RSync("src", "dst").itemize(lambda line: None, lambda line: None))


def test_transfer_feeds_files_and_dispatches_output(monkeypatch):
    from jsync.rsync import FileInfo

    proc = FakeProc(
        stdout_chunks=[b"photo.jpg\n  10 100% 1kB/s 0:00:00\n"],
        stderr_chunks=[b"  4 40% 1kB/s 0:00:01\ndisk full\n"],
        returncode=0,
    )
    create = install_subprocess(monkeypatch, proc)
    progress = []
    errors = []
    files = [FileInfo("photo.jpg", ">f++++++++++", 10), FileInfo("note.txt", ">f++++++++++", 2)]

    asyncio.run(RSync("/data/photos", "/backup").transfer(files, progress.append, errors.append))

    assert proc.stdin.closed
    assert proc.stdin.data == b"photo.jpg\nnote.txt\n"
    assert progress == ["photo.jpg", "  10 100% 1kB/s 0:00:00", "  4 40% 1kB/s 0:00:01"]
    assert errors == ["disk full"]
    assert proc._transport.pipes[1].closed
    assert create.args[0] == "rsync"
    assert create.args[-2:] == ("/data", "/backup")


def test_transfer_raises_on_exit_code(monkeypatch, capsys):
    proc = FakeProc(stdout_chunks=[b""], stderr_chunks=[b""], returncode=23)
    install_subprocess(monkeypatch, proc)

    with pytest.raises(Exception, match="rc=23"):
        asyncio.run(RSync("src", "dst").transfer([], lambda line: None, lambda line: None))

    assert "rc=23" in capsys.readouterr().out


def test_read_errors_forwards_lines_and_closes_stderr():
    proc = FakeProc(stderr_chunks=[b"warn\n"])
    seen = []

    asyncio.run(RSync("src", "dst").read_errors(proc, seen.append))

    assert seen == ["warn"]
    assert proc._transport.pipes[2].closed


def test_transfer_raises_on_signal(monkeypatch, capsys):
    proc = FakeProc(stdout_chunks=[b""], stderr_chunks=[b""], returncode=-15)
    install_subprocess(monkeypatch, proc)

    with pytest.raises(Exception, match="signal 15"):
        asyncio.run(RSync("src", "dst").transfer([], lambda line: None, lambda line: None))

    assert "signal 15" in capsys.readouterr().out


def test_readlinecr_returns_delimited_line():
    rsync = RSync("src", "dst")
    readlinecr = rsync.get_readlinecr()

    class Reader:
        async def readuntil(self, sep):
            assert sep == b"\r"
            return b"line\r"

    assert asyncio.run(readlinecr(Reader())) == b"line\r"


def test_readlinecr_returns_partial_on_eof():
    readlinecr = RSync("src", "dst").get_readlinecr()

    class Reader:
        async def readuntil(self, sep):
            raise asyncio.IncompleteReadError(partial=b"tail", expected=4)

    assert asyncio.run(readlinecr(Reader())) == b"tail"


def test_readlinecr_drops_consumed_separator_when_buffer_overruns():
    readlinecr = RSync("src", "dst").get_readlinecr()

    class Reader:
        def __init__(self):
            self._buffer = bytearray(b"abc\rdef")
            self.resumed = False

        async def readuntil(self, sep):
            raise asyncio.LimitOverrunError("too long", 3)

        def _maybe_resume_transport(self):
            self.resumed = True

    reader = Reader()
    with pytest.raises(ValueError, match="too long"):
        asyncio.run(readlinecr(reader))

    assert bytes(reader._buffer) == b"def"
    assert reader.resumed


def test_readlinecr_clears_buffer_when_separator_is_missing():
    readlinecr = RSync("src", "dst").get_readlinecr()

    class Reader:
        def __init__(self):
            self._buffer = bytearray(b"abcdef")

        async def readuntil(self, sep):
            raise asyncio.LimitOverrunError("too long", 2)

        def _maybe_resume_transport(self):
            return None

    reader = Reader()
    with pytest.raises(ValueError, match="too long"):
        asyncio.run(readlinecr(reader))

    assert reader._buffer == bytearray()
