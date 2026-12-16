import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


class Dialogs:
    """Message boxes recorded instead of shown (a modal box would hang offscreen tests)."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str, str]] = []  # (kind, title, text)
        self.answer: object = None  # for question(); None = Discard

    def text(self) -> str:
        return "\n".join(f"{title}: {text}" for _, title, text in self.shown)


@pytest.fixture(autouse=True)
def dialogs(monkeypatch: pytest.MonkeyPatch) -> Dialogs:
    from PySide6.QtWidgets import QMessageBox

    record = Dialogs()

    def box(kind: str) -> object:
        def show(_parent: object, title: str, text: str, *_a: object, **_k: object) -> object:
            record.shown.append((kind, title, text))
            if kind == "question":
                return record.answer or QMessageBox.StandardButton.Discard
            return QMessageBox.StandardButton.Ok

        return show

    for kind in ("warning", "critical", "information", "question"):
        monkeypatch.setattr(QMessageBox, kind, box(kind))
    return record
