import pytest

from jsync.utils import dehumanize_rate, elapsed_time, parse_bytes_token, transfer_rate


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("575", 575),
        ("575B", 575),
        ("123,456", 123456),
        ("123,456B", 123456),
        ("  42B  ", 42),
    ],
)
def test_parse_bytes_token(token, expected):
    assert parse_bytes_token(token) == expected


def test_parse_bytes_token_rejects_garbage():
    with pytest.raises(ValueError, match="invalid literal"):
        parse_bytes_token("12MB")


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        ("", 0),
        ("   ", 0),
        ("12345", 12345.0),
        ("12.5", 12.5),
        ("1,024", 1024.0),
        ("12345 bytes/sec", 12345.0),
        ("1B/s", 1.0),
        ("1KB/s", 1000.0),
        ("136.61kB/s", 136.61 * 1000),
        ("231.89MB/s", 231.89 * 1000 * 1000),
        ("2GB/s", 2 * 1000**3),
    ],
)
def test_dehumanize_rate(rate, expected):
    assert dehumanize_rate(rate) == expected


def test_dehumanize_rate_rejects_unknown_format():
    with pytest.raises(Exception, match="Wrong rate format"):
        dehumanize_rate("fast")


@pytest.mark.parametrize(
    ("total", "size", "rate"),
    [
        (0, 10, 1),
        (100, 0, 1),
        (100, 150, 1),
        (100, 50, 0),
        (100, 50, None),
    ],
)
def test_elapsed_time_blank_when_eta_is_unknown(total, size, rate):
    assert elapsed_time(total, size, rate) == ""


def test_elapsed_time_formats_remaining_duration():
    assert elapsed_time(100, 50, 1) == "  0:00:50"
    assert elapsed_time(7200, 3600, 1) == "  1:00:00"


def test_transfer_rate_none_is_dash():
    assert transfer_rate(None) == "-"


def test_transfer_rate_appends_per_second():
    assert transfer_rate(0).endswith("/s")
    assert transfer_rate(500).endswith("/s")
    assert transfer_rate(2048).endswith("/s")
