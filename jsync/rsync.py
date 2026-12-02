"""Python class to wrap running of rsync binary in asynchroneous way"""

import asyncio
import os
import re
import sys
from dataclasses import dataclass

from .utils import parse_bytes_token


@dataclass
class FileInfo:
    """Information about a file to be synced"""
    filename: str
    attrs: str
    size: int
    index: int = 0
    is_dir: bool = False


class RSync:
    rsync_cmd = 'rsync'
    args_transfer = [
        '--files-from=-',
        '--dirs',  # Process directories, but don't recurse into them from --files-from
        '--info=progress2',
        '--no-verbose',
        '--no-human-readable',
        '-v',
    ]

    args_itemize = [
        '--dry-run',
        '--itemize-changes',
        '--out-format=%i %l %n',
        '--no-verbose',
        '--no-human-readable',
        '--info=progress2',
    ]

    def __init__(self, *args, debug: bool = False) -> None:
        # Force byte-only output regardless of user's shorthand flags.
        # `-h/--human-readable` affects both progress and `%l` formatting.
        human_flags = {'-h', '--human-readable', '--humanreadable'}
        self.debug = debug or os.environ.get("JSYNC_DEBUG", "") not in ("", "0", "false", "False")
        self.opts = [a for a in args if a and a[0] == '-' and a not in human_flags]
        self.args = list(filter(lambda x: x[0] != '-', args))
        self.args_transfer = self.opts + RSync.args_transfer
        self.args_itemize = self.opts + RSync.args_itemize

    def sources(self):
        """all source aguments"""
        return self.args[0:-1]

    def destination(self):
        """destination argiment"""
        return self.args[-1]

    def source(self):
        """common source argument"""
        ret = []
        srcs = self.sources()
        for i in range(0, len(srcs[0].split('/'))):
            p = srcs[0].split('/')[i]
            for s in srcs[1:]:
                if p != s.split('/')[i]:
                    return '/'.join(ret[0:-1])

            ret.append(p)

        if len(ret) > 1:
            return '/'.join(ret[0:-1])

        return '.'

    def get_readlinecr(self):
        async def readlinecr(self):
            """overrides StreamReader.readline to make \r delimiter"""
            sep = b'\r'
            seplen = len(sep)
            try:
                line = await self.readuntil(sep)
            except asyncio.exceptions.IncompleteReadError as e:
                return e.partial
            except asyncio.exceptions.LimitOverrunError as e:
                if self._buffer.startswith(sep, e.consumed):
                    del self._buffer[: e.consumed + seplen]
                else:
                    self._buffer.clear()
                self._maybe_resume_transport()
                raise ValueError(e.args[0]) from e
            return line

        return readlinecr

    def _skip_info_line(self, line: str) -> bool:
        if line in (
            "sending incremental file list",
            "building file list ... done",
            "receiving file list ... done",
        ) or line.startswith("created directory "):
            return True
        if re.match(r"sent \S+ bytes  received \S+ bytes  \S+ bytes/sec", line):
            return True
        if re.match(r"total size is \S+  speedup is \S+", line):
            return True
        return False

    def _looks_like_progress(self, line: str) -> bool:
        s = line.lstrip()
        return bool(s and s[0].isdigit() and "%" in line)

    async def _read_stream_lines(self, stream, on_line, debug_prefix: str):
        buf = ""
        while chunk := await stream.read(n=4096):
            text = chunk.decode(errors="replace")
            buf += text
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop()  # last part might be incomplete
            for line in parts:
                if not line or self._skip_info_line(line):
                    continue
                if self.debug:
                    print(f"[jsync-debug] {debug_prefix}: {line!r}", file=sys.stderr)
                on_line(line)

        if buf and not self._skip_info_line(buf):
            if self.debug:
                print(f"[jsync-debug] {debug_prefix}: {buf!r}", file=sys.stderr)
            on_line(buf)

    def itemize_command(self):
        return [self.rsync_cmd] + self.args + self.args_itemize

    async def read_listing(self, proc, files, callback):
        while buf := await proc.stdout.readline():
            for line in re.split(r'[\r\n]+', buf.decode()):
                if line:
                    cdir = 'created directory '
                    if line[0] == ' ':
                        callback(line)
                    elif line.startswith(cdir):
                        callback(line)
                    else:
                        # Format: %i %l %n -> ">f++++++++++ 259678 filename"
                        # First 12 chars are attributes, then size, then filename
                        attr = line[:12]
                        rest = line[13:].strip()

                        # Check if this is a directory (attributes start with 'd' or 'cd')
                        is_dir = attr[0] == 'd' or attr.startswith('cd')

                        # Parse size and filename
                        # Split by space, first part is size, rest is filename
                        parts = rest.split(None, 1)
                        if len(parts) >= 2:
                            size_str, filename = parts[0], parts[1]
                            try:
                                size = parse_bytes_token(size_str)
                            except Exception:
                                size = 0
                        else:
                            # Fallback for old format (no size)
                            filename = rest
                            size = 0

                        # cut trailing slash
                        # (due to different meaning in rsync files-from)
                        if filename[-1] == '/':
                            filename = filename[0:-1]

                        # Use current length of files list as index to preserve original order
                        index = len(files)
                        files.append(
                            FileInfo(
                                filename=filename,
                                attrs=attr,
                                size=size,
                                index=index,
                                is_dir=is_dir,
                            )
                        )

        proc._transport.get_pipe_transport(1).close()

    async def itemize(self, progress_callback, error_callback):
        proc = await asyncio.create_subprocess_exec(
            *self.itemize_command(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        def stderr_dispatch(line: str):
            if self._looks_like_progress(line):
                progress_callback(line)
            else:
                error_callback(line)

        files = []
        await asyncio.gather(
            self.read_listing(proc, files, progress_callback),
            self._read_stream_lines(proc.stderr, stderr_dispatch, "stderr"),
        )

        await proc.wait()

        if proc.returncode != 0:
            raise Exception(
                f'Error collecting list of files for synchronization: rc={proc.returncode}'
            )

        return files

    async def feed_input(self, proc, files):
        for f in files:
            proc.stdin.write((f.filename + '\n').encode('utf-8'))
            await proc.stdin.drain()

        proc.stdin.close()

    async def read_progress(self, proc, callback):
        await self._read_stream_lines(proc.stdout, callback, "stdout")
        proc._transport.get_pipe_transport(1).close()

    async def read_errors(self, proc, callback):
        def dispatch(line: str):
            # Many rsync builds print progress to stderr; route those to progress callback
            # in transfer() (this method is still used in itemize()).
            callback(line)

        await self._read_stream_lines(proc.stderr, dispatch, "stderr")
        proc._transport.get_pipe_transport(2).close()

    def transfer_command(self):
        return [self.rsync_cmd] + self.args_transfer + [self.source(), self.destination()]

    async def transfer(self, files, progress_callback, error_callback):
        proc = await asyncio.create_subprocess_exec(
            *self.transfer_command(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        def stderr_dispatch(line: str):
            if self._looks_like_progress(line):
                progress_callback(line)
            else:
                error_callback(line)

        await asyncio.gather(
            self.feed_input(proc, files),
            self.read_progress(proc, progress_callback),
            self._read_stream_lines(proc.stderr, stderr_dispatch, "stderr"),
        )

        await proc.wait()

        if proc.returncode > 0:
            print(f'rsync processes exited with rc={proc.returncode}')
            raise Exception(f'Error running rsync: rc={proc.returncode}')
        elif proc.returncode < 0:
            print(f'rsync processes exited due to signal {-proc.returncode}')
            raise Exception(f'Error running rsync: signal {-proc.returncode}')
