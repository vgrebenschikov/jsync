"""Small stand-ins for asyncio subprocess pipes used by RSync."""


class FakePipe:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeTransport:
    def __init__(self):
        self.pipes = {1: FakePipe(), 2: FakePipe()}

    def get_pipe_transport(self, fd):
        return self.pipes[fd]


class FakeStdin:
    def __init__(self):
        self.data = bytearray()
        self.closed = False

    def write(self, data):
        self.data.extend(data)

    async def drain(self):
        return None

    def close(self):
        self.closed = True


class FakeStream:
    def __init__(self, reads=None, lines=None):
        self._reads = list(reads or [])
        self._lines = list(lines or [])

    async def read(self, n=4096):
        if not self._reads:
            return b""
        return self._reads.pop(0)

    async def readline(self):
        if not self._lines:
            return b""
        return self._lines.pop(0)


class FakeProc:
    def __init__(self, stdout_lines=None, stderr_chunks=None, stdout_chunks=None, returncode=0):
        self.stdout = FakeStream(reads=stdout_chunks, lines=stdout_lines)
        self.stderr = FakeStream(reads=stderr_chunks)
        self.stdin = FakeStdin()
        self.returncode = returncode
        self._transport = FakeTransport()
        self.waited = False

    async def wait(self):
        self.waited = True
        return self.returncode


def install_subprocess(monkeypatch, proc):
    async def create(*args, **kwargs):
        create.args = args
        create.kwargs = kwargs
        return proc

    monkeypatch.setattr("jsync.rsync.asyncio.create_subprocess_exec", create)
    return create
