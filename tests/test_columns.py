from types import SimpleNamespace

from rich.text import Text

from jsync.columns import FlexiColumn


def _task():
    return SimpleNamespace(completed=4, total=10)


def test_flexi_column_renders_markup():
    column = FlexiColumn(lambda task: f"{task.completed}/{task.total}", style="cyan")

    text = column.render(_task())

    assert isinstance(text, Text)
    assert text.plain == "4/10"


def test_flexi_column_renders_plain_text_and_highlighter():
    seen = {}

    class Marker:
        def highlight(self, text):
            seen["text"] = text.plain

    column = FlexiColumn(
        lambda task: "plain",
        markup=False,
        highlighter=Marker(),
        justify="right",
    )

    text = column.render(_task())

    assert text.plain == "plain"
    assert seen["text"] == "plain"
