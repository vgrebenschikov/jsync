import re

from humanize import naturalsize


def parse_bytes_token(token: str) -> int:
    """
    Parse rsync byte counters that may include commas and an optional trailing 'B'.

    Examples:
    - "575" -> 575
    - "575B" -> 575
    - "123,456" -> 123456
    - "123,456B" -> 123456
    """
    s = token.strip().replace(',', '')
    if s.endswith('B') and s[:-1].isdigit():
        s = s[:-1]
    return int(s)


def dehumanize_rate(ssize):
    """Converts rate string to number (like 231.89MB/s) of bytes per second"""

    s = ssize.strip().replace(',', '')
    if not s:
        return 0

    # Some rsync builds may emit a plain number for the rate when human-readable is off.
    if s.replace('.', '', 1).isdigit():
        return float(s)

    # Also accept "12345 bytes/sec"
    if m := re.match(r'^([\d\.]+)\s*bytes/sec$', s, flags=re.IGNORECASE):
        return float(m.group(1))

    m = re.match(r'^([\d\.]+)\s*([BKMGTPEZY]?)\s*B/s+$', s, flags=re.IGNORECASE)

    if not m:
        raise Exception(f'Wrong rate format {ssize}')

    u = m.group(2)
    ret = float(m.group(1))

    if u != '':
        for unit in "KMGTPEZY":
            ret *= 1000
            if unit == u.upper():
                break

    return ret


def elapsed_time(total, size, rate):
    # Show ETA only when it can be computed meaningfully.
    if not rate or total <= 0 or size <= 0 or size > total:
        return ''

    sec_remaining = int((total - size) / rate)
    minutes, seconds = divmod(sec_remaining, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:3d}:{minutes:02d}:{seconds:02d}"


def transfer_rate(size):
    if size is None:
        return '-'

    ret = naturalsize(size, gnu=True)
    return ret + ("/s" if ret[-1].lower() == 'b' else "B/s")
