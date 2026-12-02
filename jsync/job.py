import random
import re

from humanize import naturalsize
from rich.progress import Progress, TaskID

from .rsync import RSync
from .utils import dehumanize_rate, elapsed_time, parse_bytes_token


class Job:
    id: int
    files: list
    progress: Progress
    task: TaskID
    color: int
    running: bool
    rsync: RSync
    file: str
    size: int
    total: int
    total_size: int
    percent: float
    rate: float
    callback: callable
    error_buf: str

    def __init__(
        self,
        id: int,
        files: list,
        progress: Progress,
        rsync: RSync,
        callback: callable,
        total_size: int = 0,
    ) -> None:
        self.id = id
        self.files = files
        self.progress = progress
        self.rsync = rsync
        self.running = False
        self.color = random.randint(20, 230)
        self.rate = 0
        self.file = ''
        self.percent = 0
        self.size = 0
        self.total = 0
        self.total_size = total_size
        self.callback = callback
        self.error_buf = ''
        self.task = progress.add_task(
            f"rsync [bold yellow]#{id}",
            rate=0,
            filename='',
            percent='',
            eta='',
            total=0,
            style=f'[color({self.color})]',
        )

    def start(self):
        self.progress.start_task(self.task)
        cmd = ' '.join(self.rsync.transfer_command())
        num_files = len(self.files)
        total_size_str = naturalsize(self.total_size, gnu=True)
        self.progress.console.print(
            f"[bright_cyan]Starting job #{self.id}:[/bright_cyan] {cmd} "
            f"({total_size_str} in {num_files:,} files)",
            highlight=False,
        )
        # Set an initial total immediately (from itemize), so progress UI does not stay 0B/0B
        # until the first progress2 line arrives.
        if self.total_size:
            self.total = self.total_size
            self.progress.update(
                self.task,
                total=self.total_size,
                completed=0,
                rate=0,
            )
            # Kick master progress to include this job's total right away.
            self.callback(0, self)
        self.running = True

    def active(self):
        return self.running

    def process_progress(self, line):
        # file transferred:
        #   folder1/folder2/IMG_7440.xmp
        # progress reported:
        #  123455332   0%  263.33MB/s    0:00:00 (xfr#2, to-chk=22854/22861)
        #     123345   0%    4.73MB/s    1:05:31
        #    4538368 100%  136.61kB/s    0:00:32 (xfr#554, to-chk=0/557)
        percent = 0
        delta = None
        s = line.lstrip()
        if s and s[0].isdigit() and '%' in line:
            try:
                ndone = ntotal = None
                if m := re.search(r'\(xfr#(\d+), to-chk=(\d+)/(\d+)\)', line):
                    ndone = int(m.group(1))
                    ntotal = int(m.group(3))

                parts = line.split()
                if len(parts) < 4:
                    return
                size, percent, rate, eta = parts[:4]

                size = parse_bytes_token(size)
                percent = int(percent.replace('%', ''))
                self.rate = dehumanize_rate(rate)
            except Exception:
                # Don't crash the whole transfer due to an unexpected rsync progress format.
                return

            if percent < 10 and ntotal:
                # within 10% - use number of files to estimate progress
                size_percent = 100 * ndone / ntotal
            else:
                size_percent = percent

            if size_percent > 0:
                self.percent = percent
                delta = size - self.size
            else:
                percent = total = 0

            self.size = size
            # Prefer byte-accurate total computed from itemize stage.
            if self.total_size:
                total = self.total_size
                self.total = total
            elif size_percent > 0:
                total = int(size * 100 / size_percent)
            else:
                total = self.total

            # print(
            #   f'({self.id}) {line} total={total} size={size} '
            #   f'percent={percent}%({size_percent:4.2f}%) '
            #   f'delta={delta} scan={ndone}/{ntotal}'
            # )

            self.progress.update(
                self.task,
                total=total,
                completed=size,
                rate=self.rate,
                eta=elapsed_time(total, size, self.rate),
            )

            # Update progress on current file
            self.callback(delta, self)
        else:
            self.file = line
            self.progress.console.print(
                f"[color({self.color})]{line}",
                highlight=False,
            )
            self.progress.update(self.task, filename=self.file)

    def process_error(self, err):
        self.error_buf += err

        errors = self.error_buf.split('\n')
        self.error_buf = errors.pop()  # last part - not finished line, keep it

        for e in errors:
            self.progress.console.print(f"[red][bold]{self.id}[/bold][/red] Error: {e}")

    async def transfer(self):
        if not self.files:
            self.progress.console.print(
                f"[bright_red]Job {self.id}: Nothing to do - no files",
                highlight=False,
            )
            return

        try:
            await self.rsync.transfer(
                self.files,
                progress_callback=self.process_progress,
                error_callback=self.process_error,
            )

            self.progress.update(self.task, filename='done', rate=None, eta='')

        except Exception as e:
            self.progress.update(
                self.task,
                filename=f'rsync error: {e}',
                rate=None,
                eta='-failed-',
            )
            raise
