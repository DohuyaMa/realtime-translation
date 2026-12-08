"""Status and logging component for the real-time translation system."""

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QCheckBox,
    QPushButton,
    QLabel,
    QSplitter,
    QPlainTextEdit,
    QGroupBox,
    QToolButton,
)
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QTextBlock
from typing import List, Optional, Tuple
import datetime
from loguru import logger

SHOW_SOUND_TEXT = "Показувати звук (фонетика)"
SOUND_PREFIX = "    Звук: "
SOUND_NONE = "(без фонетики)"
SOUND_EMPTY = "(нічого не почула)"

# One look for the three text panels (recognized, translated, log) and the
# status line: theme colours only, so light and dark themes both work.
PANEL_STYLE = (
    "QPlainTextEdit, QLabel#statusLine {"
    " border: 1px solid palette(mid); border-radius: 4px; padding: 4px;"
    " background: palette(base); color: palette(text); }"
)

LOG_HEIGHT = 140


def _now() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def _entry_time(block: QTextBlock) -> Optional[str]:
    """``HH:MM:SS`` of the entry ``block`` belongs to: entries start with
    ``[HH:MM:SS]``, their continuation lines (the sound line) do not."""
    while block.isValid():
        text = block.text()
        if text.startswith("[") and len(text) >= 10 and text[9] == "]":
            return text[1:9]
        block = block.previous()
    return None


def _top_block(view: QPlainTextEdit) -> QTextBlock:
    return view.cursorForPosition(QPoint(0, 0)).block()


def _block_at_or_after(view: QPlainTextEdit, ts: str) -> Optional[QTextBlock]:
    """First entry of ``view`` at ``ts`` or later; the last entry if none."""
    block = view.document().firstBlock()
    last = None
    while block.isValid():
        entry = _entry_time(block) if block.text().startswith("[") else None
        if entry is not None:
            if entry >= ts:
                return block
            last = block
        block = block.next()
    return last


def _at_bottom(view: QPlainTextEdit) -> bool:
    bar = view.verticalScrollBar()
    return bar.value() >= bar.maximum()


def _to_bottom(view: QPlainTextEdit) -> None:
    view.verticalScrollBar().setValue(view.verticalScrollBar().maximum())


class StatusLogger(QWidget):
    """Widget with three panels: recognized text, translated text, and system log."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._messages: List[Tuple] = []
        self._max_messages = 1000
        # (time, whisper text, rt-phonetic's transcript of the unit or None)
        self._recognized: List[Tuple[str, str, Optional[str]]] = []
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setStyleSheet(PANEL_STYLE)

        # ── Top: recognized | translated, same look, scrolled together ──
        text_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.recognized_view = self._text_panel(
            text_splitter,
            "Розпізнаний текст (Original)",
            "Тут з'явиться розпізнана мова…",
        )
        self.translated_view = self._text_panel(
            text_splitter, "Переклад (Translated)", "Тут з'явиться переклад…"
        )
        text_splitter.setSizes([1, 1])
        self._syncing = False
        self.recognized_view.verticalScrollBar().valueChanged.connect(
            lambda _v: self._sync_scroll(self.recognized_view, self.translated_view)
        )
        self.translated_view.verticalScrollBar().valueChanged.connect(
            lambda _v: self._sync_scroll(self.translated_view, self.recognized_view)
        )

        # whisper's words not translated yet (uncommitted tail + words not in
        # a unit yet): grey, never spoken (spec 2026-10-31, owner decision 2);
        # full width under both panels so the two panels stay aligned
        self.tail_label = QLabel("")
        self.tail_label.setWordWrap(True)
        self.tail_label.setStyleSheet("color: gray;")
        self.tail_label.setToolTip("Ще не перекладено: whisper може його уточнити")

        texts = QWidget()
        texts_layout = QVBoxLayout(texts)
        texts_layout.setContentsMargins(0, 0, 0, 0)
        texts_layout.addWidget(text_splitter, 1)
        texts_layout.addWidget(self.tail_label)

        # ── Bottom: system log, same panel look ────────────────────────
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        # header: toggle + the current status line, always visible
        header = QHBoxLayout()
        self.log_toggle = QToolButton()
        self.log_toggle.setText("System Log")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.log_toggle.setAutoRaise(True)
        self.log_toggle.toggled.connect(self.set_log_expanded)
        self.status_area = QLabel("Ready")
        self.status_area.setObjectName("statusLine")
        header.addWidget(self.log_toggle)
        header.addWidget(self.status_area, 1)
        log_layout.addLayout(header)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(LOG_HEIGHT)
        log_layout.addWidget(self.log_view)
        self.set_log_expanded(False)

        # ── Buttons and the sound toggle ───────────────────────────────
        btn_row = QHBoxLayout()
        # rt-phonetic's letters of the same unit under whisper's line
        self.show_sound = QCheckBox(SHOW_SOUND_TEXT)
        self.show_sound.setChecked(True)
        self.show_sound.setToolTip(
            "Під кожною фразою whisper - що почула фонетика (буква за буквою,"
            " без словника) у тому ж аудіо; саме це LLM перекладає"
        )
        self.show_sound.toggled.connect(lambda _on: self._render_recognized())
        clear_btn = QPushButton("Clear All")
        clear_btn.clicked.connect(self.clear_all)
        copy_btn = QPushButton("Copy Log")
        copy_btn.clicked.connect(self.copy_log)
        btn_row.addWidget(self.show_sound)
        btn_row.addStretch()
        btn_row.addWidget(clear_btn)
        btn_row.addWidget(copy_btn)

        layout.addWidget(texts, 1)
        layout.addWidget(log_box)
        layout.addLayout(btn_row)

    def set_log_expanded(self, expanded: bool) -> None:
        """System log folded to its header (default) or shown."""
        self.log_view.setVisible(expanded)
        self.log_toggle.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        if self.log_toggle.isChecked() != expanded:
            self.log_toggle.setChecked(expanded)

    @staticmethod
    def _text_panel(parent: QSplitter, title: str, placeholder: str):
        box = QGroupBox(title)
        box_layout = QVBoxLayout(box)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlaceholderText(placeholder)
        box_layout.addWidget(view)
        parent.addWidget(box)
        return view

    def _sync_scroll(self, source: QPlainTextEdit, target: QPlainTextEdit) -> None:
        """Scroll ``target`` to the entry with the time of ``source``'s top
        visible entry (recognized and translated scroll together)."""
        if self._syncing:
            return
        self._syncing = True
        try:
            if _at_bottom(source):
                _to_bottom(target)
                return
            ts = _entry_time(_top_block(source))
            block = _block_at_or_after(target, ts) if ts else None
            if block is not None:
                bar = target.verticalScrollBar()
                bar.setValue(min(block.firstLineNumber(), bar.maximum()))
        finally:
            self._syncing = False

    # ── Public API ─────────────────────────────────────────────────────

    def set_status(self, message: str):
        self.status_area.setText(message)

    def add_recognized(self, text: str, sound: Optional[str] = None):
        """Append a recognized phrase (whisper) and, when shown, rt-phonetic's
        transcript of the same audio (``sound``; None = no phonetic check)."""
        ts = _now()
        follow = _at_bottom(self.recognized_view)
        self._recognized.append((ts, text, sound))
        if len(self._recognized) > self._max_messages:
            self._recognized = self._recognized[-self._max_messages :]
            self._render_recognized()
            return
        self.recognized_view.appendPlainText(self._recognized_lines(ts, text, sound))
        if follow:
            self._scroll_recognized()

    def _recognized_lines(self, ts: str, text: str, sound: Optional[str]) -> str:
        line = f"[{ts}] {text}"
        if not self.show_sound.isChecked():
            return line
        if sound is None:
            return f"{line}\n{SOUND_PREFIX}{SOUND_NONE}"
        return f"{line}\n{SOUND_PREFIX}{sound or SOUND_EMPTY}"

    def _render_recognized(self) -> None:
        """Rebuild the panel (the «Показувати звук» toggle changed)."""
        self.recognized_view.setPlainText(
            "\n".join(self._recognized_lines(*r) for r in self._recognized)
        )
        self._scroll_recognized()

    def _scroll_recognized(self) -> None:
        _to_bottom(self.recognized_view)

    def add_translated(self, text: str):
        """Append a translated segment to the top-right panel; follows the
        bottom only when the panel is already there (reading history stays)."""
        follow = _at_bottom(self.translated_view)
        self.translated_view.appendPlainText(f"[{_now()}] {text}")
        if follow:
            _to_bottom(self.translated_view)

    def add_log_message(self, message: str, level: str = "INFO"):
        ts = _now()
        self.log_view.appendPlainText(f"[{ts}] {level}: {message}")
        lines = self.log_view.toPlainText().split("\n")
        if len(lines) > 500:
            self.log_view.setPlainText("\n".join(lines[-500:]))
        self.log_view.verticalScrollBar().setValue(
            self.log_view.verticalScrollBar().maximum()
        )
        self._messages.append((ts, level, message))
        if len(self._messages) > self._max_messages:
            self._messages = self._messages[-self._max_messages :]

    def add_info(self, message: str):
        self.add_log_message(message, "INFO")

    def add_warning(self, message: str):
        self.add_log_message(message, "WARN")

    def add_error(self, message: str):
        self.add_log_message(message, "ERROR")

    def add_debug(self, message: str):
        self.add_log_message(message, "DEBUG")

    def set_tail(self, text: str) -> None:
        """The grey not-yet-translated tail under the recognized text."""
        if self.tail_label.text() != text:
            self.tail_label.setText(text)

    def clear_all(self):
        self._recognized.clear()
        self.tail_label.setText("")
        self.recognized_view.clear()
        self.translated_view.clear()
        self.log_view.clear()
        self._messages.clear()

    def copy_log(self):
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(self.log_view.toPlainText())

    def get_recent_messages(self, count: int = 10) -> List[Tuple]:
        return self._messages[-count:]


class StatusManager:
    """Bridge between backend events and the StatusLogger widget."""

    def __init__(self, status_logger: StatusLogger = None):
        self.status_logger = status_logger
        self._last_status = ""

    def set_status(self, message: str):
        self._last_status = message
        if self.status_logger:
            self.status_logger.set_status(message)

    def log_recognized(self, text: str, sound: Optional[str] = None):
        if self.status_logger:
            self.status_logger.add_recognized(text, sound)

    def set_tail(self, text: str):
        if self.status_logger:
            self.status_logger.set_tail(text)

    def log_translated(self, text: str):
        if self.status_logger:
            self.status_logger.add_translated(text)

    def log_info(self, message: str):
        if self.status_logger:
            self.status_logger.add_info(message)
        logger.info(message)

    def log_warning(self, message: str):
        if self.status_logger:
            self.status_logger.add_warning(message)
        logger.warning(message)

    def log_error(self, message: str):
        if self.status_logger:
            self.status_logger.add_error(message)
        logger.error(message)

    def log_debug(self, message: str):
        if self.status_logger:
            self.status_logger.add_debug(message)
        logger.debug(message)
