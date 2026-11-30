"""
Question Detail Panel - View and edit questions with answers.
Always-editable fields, 3-state segmented workflow: Pendiente / Revisar / Lista
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QTextEdit, QPlainTextEdit, QPushButton, QLineEdit,
    QGroupBox, QFrame, QSizePolicy, QSpacerItem, QScrollArea,
    QCheckBox
)
from PyQt6.QtCore import pyqtSignal, Qt, QTimer
from PyQt6.QtGui import QUndoStack, QFont
import re

from i18n import tr
from qb.html import sanitize
from qb.schema import READY_DISTRACTORS, answer_shape_problems

from models.question import Question, QuestionStatus
from models.question_diagnostics import analyze_question
from models.quiz_model import QuizModel
from models.undo_commands import (
    ToggleStatusCommand, EditQuestionFieldCommand,
    DeleteAnswerCommand, EditAnswerCommand, ToggleEasyCommand
)
from views.theme import (
    THEME_SYSTEM,
    build_answer_editor_style,
    build_answer_frame_style,
    build_line_edit_style,
    build_muted_label_style,
    build_text_edit_style,
    effective_theme_variant,
)


class AnswerWidget(QFrame):
    """Widget for a single answer with edit and delete controls."""

    delete_requested = pyqtSignal(int)  # answer index
    text_changed = pyqtSignal(int, str)  # answer index, new text
    feedback_changed = pyqtSignal(int, str)  # answer index, new feedback
    reviewed_changed = pyqtSignal(int, bool)  # answer index, correct_reviewed

    def __init__(self, index: int, text: str, fraction: str, is_correct: bool,
                 correct_reviewed: bool = False,
                 feedback: str = "", show_feedback: bool = True,
                 theme_mode: str = THEME_SYSTEM, parent=None):
        super().__init__(parent)
        self._index = index
        self._text = text
        self._feedback = feedback
        self._is_correct = is_correct
        self._correct_reviewed = correct_reviewed
        self._theme_mode = theme_mode
        self._is_updating = False

        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setLineWidth(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # Header row with status icon and delete button
        header = QHBoxLayout()

        icon = "✓" if is_correct else "✗"
        color = "#2E7D32" if is_correct else "#C62828"
        fraction_text = f" ({fraction}%)" if not is_correct else " (correcta)"

        self._header_label = QLabel(f"<b style='color:{color};'>{icon} Respuesta {index + 1}{fraction_text}</b>")
        header.addWidget(self._header_label)

        header.addStretch()

        self._correct_reviewed_cb = None
        if not is_correct:
            self._correct_reviewed_cb = QCheckBox("Correcto-Revisado")
            self._correct_reviewed_cb.setChecked(correct_reviewed)
            self._correct_reviewed_cb.stateChanged.connect(self._on_reviewed_state_changed)
            header.addWidget(self._correct_reviewed_cb)

        self._delete_btn = QPushButton("🗑")
        self._delete_btn.setFixedSize(30, 30)
        self._delete_btn.setToolTip("Eliminar esta respuesta")
        self._delete_btn.setStyleSheet("background-color: #C62828; color: white;")
        self._delete_btn.clicked.connect(lambda: self.delete_requested.emit(self._index))
        header.addWidget(self._delete_btn)
        layout.addLayout(header)

        # Text edit - auto-sizing based on content
        self._text_edit = QTextEdit()
        self._text_edit.setHtml(text)
        self._text_edit.textChanged.connect(self._on_text_changed)
        self._text_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._text_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self._text_edit)

        # Feedback row (label on left, edit on right - same height)
        self._feedback_row = QHBoxLayout()
        self._feedback_row.setSpacing(8)

        self._feedback_label = QLabel("💬")
        self._feedback_label.setStyleSheet("color: #666;")
        self._feedback_label.setFixedWidth(20)
        self._feedback_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._feedback_row.addWidget(self._feedback_label)

        self._feedback_edit = QTextEdit()
        self._feedback_edit.setHtml(feedback)
        self._feedback_edit.setPlaceholderText("Feedback...")
        self._feedback_edit.textChanged.connect(self._on_feedback_changed)
        self._feedback_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._feedback_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._feedback_row.addWidget(self._feedback_edit, 1)

        layout.addLayout(self._feedback_row)

        # Show/hide feedback based on toggle
        self._feedback_label.setVisible(show_feedback)
        self._feedback_edit.setVisible(show_feedback)
        self._apply_styles()

    def _apply_styles(self):
        if not hasattr(self, "_text_edit") or not hasattr(self, "_feedback_edit"):
            return
        theme_variant = effective_theme_variant(self._theme_mode)
        font_size = self.font().pointSize() if self.font().pointSize() > 0 else None
        self.setStyleSheet(build_answer_frame_style(theme_variant, self._is_correct, self._correct_reviewed))
        self._text_edit.setStyleSheet(build_answer_editor_style(theme_variant, self._is_correct, self._correct_reviewed, font_size))
        self._feedback_edit.setStyleSheet(build_text_edit_style(theme_variant, font_size))
        self._feedback_label.setStyleSheet(build_muted_label_style(theme_variant))

    def _on_reviewed_state_changed(self, state: int):
        if self._correct_reviewed_cb:
            checked = self._correct_reviewed_cb.isChecked()
            if checked != self._correct_reviewed:
                self._correct_reviewed = checked
                self._apply_styles()
                self.reviewed_changed.emit(self._index, checked)

    def set_theme_mode(self, theme_mode: str):
        self._theme_mode = theme_mode
        self._apply_styles()

    def _adjust_text_height(self, text_edit: QTextEdit):
        """Adjust text edit height to fit content exactly."""
        doc = text_edit.document()
        # Set text width to available width for proper wrapping
        width = text_edit.viewport().width()
        if width <= 0:
            width = text_edit.width() - 10  # fallback
        if width > 0:
            doc.setTextWidth(width)
        # Get ideal height
        doc_height = doc.size().height()
        # Add minimal padding
        final_height = int(doc_height) + 6
        # Minimum of one line height
        font_metrics = text_edit.fontMetrics()
        min_height = font_metrics.height() + 10
        final_height = max(min_height, final_height)
        text_edit.setFixedHeight(final_height)

    def _on_text_changed(self):
        if self._is_updating:
            return
        self._adjust_text_height(self._text_edit)
        new_text = sanitize(self._text_edit.toHtml())
        if new_text != self._text:
            self._text = new_text
            self.text_changed.emit(self._index, new_text)

    def _on_feedback_changed(self):
        if self._is_updating:
            return
        self._adjust_text_height(self._feedback_edit)
        new_feedback = sanitize(self._feedback_edit.toHtml())
        if new_feedback != self._feedback:
            self._feedback = new_feedback
            self.feedback_changed.emit(self._index, new_feedback)

    def set_feedback_visible(self, visible: bool):
        """Show or hide the feedback section."""
        self._feedback_label.setVisible(visible)
        self._feedback_edit.setVisible(visible)

    def setFont(self, font: QFont):
        """Override to apply font to QTextEdit documents."""
        super().setFont(font)
        if not hasattr(self, "_text_edit") or not hasattr(self, "_feedback_edit"):
            return
        font_size = font.pointSize()
        # Apply to text edits - their documents need font set explicitly
        self._text_edit.setFont(font)
        self._text_edit.document().setDefaultFont(font)
        self._feedback_edit.setFont(font)
        self._feedback_edit.document().setDefaultFont(font)
        self._apply_styles()
        # Refresh heights
        self._adjust_text_height(self._text_edit)
        self._adjust_text_height(self._feedback_edit)


class QuestionDetailPanel(QWidget):
    """Panel for viewing and editing question details.
    3-state segmented workflow: Pendiente / Revisar / Lista (mutually exclusive).
    """

    question_changed = pyqtSignal()
    delete_question_requested = pyqtSignal()
    status_about_to_change = pyqtSignal(object, object)  # (question, new_status)

    def __init__(self, model: QuizModel, undo_stack: QUndoStack, parent=None):
        super().__init__(parent)
        self._model = model
        self._undo_stack = undo_stack
        self._current_question: Question | None = None
        self._answer_widgets: list[AnswerWidget] = []
        self._is_updating = False
        self._show_feedback = True  # Toggle state for feedback visibility
        self._theme_mode = THEME_SYSTEM
        self._block_refresh_on_undo = False

        self._setup_ui()
        self._undo_stack.indexChanged.connect(self._on_undo_stack_changed)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(10)

        # Header with name and actions
        header = QHBoxLayout()

        self._name_label = QLabel(tr("detail.select_question"))
        self._name_label.setStyleSheet("font-weight: bold;")
        self._name_label.setWordWrap(True)
        header.addWidget(self._name_label, 1)

        # Status segmented control - 3 mutually-exclusive states.
        # Exactly one is checked at a time; clicking the active one is a no-op.
        self._pendiente_btn = QPushButton(tr("btn.pending"))
        self._pendiente_btn.setCheckable(True)
        self._pendiente_btn.setMinimumWidth(90)
        self._pendiente_btn.setStyleSheet(
            "QPushButton { background-color: #E0E0E0; color: #333; font-weight: bold; }"
            "QPushButton:checked { background-color: #1565C0; color: white; }"
        )
        self._pendiente_btn.clicked.connect(lambda: self._set_status(QuestionStatus.PENDING))
        self._pendiente_btn.setToolTip(tr("tooltip.pending"))
        header.addWidget(self._pendiente_btn)

        self._revisar_btn = QPushButton(tr("btn.review"))
        self._revisar_btn.setCheckable(True)
        self._revisar_btn.setMinimumWidth(90)
        self._revisar_btn.setStyleSheet(
            "QPushButton { background-color: #E0E0E0; color: #333; font-weight: bold; }"
            "QPushButton:checked { background-color: #F57C00; color: white; }"
        )
        self._revisar_btn.clicked.connect(lambda: self._set_status(QuestionStatus.REVIEW))
        self._revisar_btn.setToolTip(tr("tooltip.review"))
        header.addWidget(self._revisar_btn)

        self._lista_btn = QPushButton(tr("btn.ready"))
        self._lista_btn.setCheckable(True)
        self._lista_btn.setMinimumWidth(90)
        self._lista_btn.setStyleSheet(
            "QPushButton { background-color: #E0E0E0; color: #333; font-weight: bold; }"
            "QPushButton:checked { background-color: #2E7D32; color: white; }"
        )
        self._lista_btn.clicked.connect(lambda: self._set_status(QuestionStatus.READY))
        self._lista_btn.setToolTip(tr("tooltip.ready"))
        header.addWidget(self._lista_btn)

        self._status_buttons = {
            QuestionStatus.PENDING: self._pendiente_btn,
            QuestionStatus.REVIEW: self._revisar_btn,
            QuestionStatus.READY: self._lista_btn,
        }

        self._easy_btn = QPushButton(tr("btn.easy"))
        self._easy_btn.setCheckable(True)
        self._easy_btn.setMinimumWidth(80)
        self._easy_btn.setStyleSheet(
            "QPushButton { background-color: #E0E0E0; color: #333; font-weight: bold; }"
            "QPushButton:checked { background-color: #F9A825; color: white; }"
        )
        self._easy_btn.clicked.connect(self._toggle_easy)
        self._easy_btn.setToolTip("Marcar como fácil (para exportación filtrada)")
        header.addWidget(self._easy_btn)

        self._delete_question_btn = QPushButton(tr("btn.delete"))
        self._delete_question_btn.setStyleSheet("background-color: #C62828; color: white;")
        self._delete_question_btn.clicked.connect(lambda: self.delete_question_requested.emit())
        header.addWidget(self._delete_question_btn)

        layout.addLayout(header)

        # Category row (editable) and source info
        cat_row = QHBoxLayout()
        cat_row.setSpacing(8)

        cat_icon = QLabel("📁")
        cat_icon.setFixedWidth(20)
        cat_row.addWidget(cat_icon)

        self._category_edit = QLineEdit()
        self._category_edit.setPlaceholderText("Categoría (ej: $course$/Tema1/Subtema)")
        self._category_edit.editingFinished.connect(self._on_category_changed)
        cat_row.addWidget(self._category_edit, 1)

        self._source_label = QLabel("")
        cat_row.addWidget(self._source_label)

        layout.addLayout(cat_row)

        # Source reference row (editable)
        ref_row = QHBoxLayout()
        ref_row.setSpacing(8)

        ref_icon = QLabel("🔗")
        ref_icon.setFixedWidth(20)
        ref_row.addWidget(ref_icon)

        self._source_ref_edit = QLineEdit()
        self._source_ref_edit.setPlaceholderText("Referencia al material (ej: NORM-01, CV-03)")
        self._source_ref_edit.editingFinished.connect(self._on_source_ref_changed)
        ref_row.addWidget(self._source_ref_edit, 1)

        layout.addLayout(ref_row)

        # Current status indicator
        self._status_label = QLabel("")
        self._status_label.setStyleSheet("padding: 5px;")
        layout.addWidget(self._status_label)

        self._warning_label = QLabel("")
        self._warning_label.setWordWrap(True)
        self._warning_label.setVisible(False)
        layout.addWidget(self._warning_label)

        # Transient inline hint (replaces blocking warning dialogs); auto-hides.
        self._format_hint_label = QLabel("")
        self._format_hint_label.setWordWrap(True)
        self._format_hint_label.setVisible(False)
        self._format_hint_label.setStyleSheet(
            "padding: 6px 8px; background-color: #FFF3CD; color: #7A5C00; "
            "border: 1px solid #FFE08A; border-radius: 4px;"
        )
        layout.addWidget(self._format_hint_label)
        self._format_hint_timer = QTimer(self)
        self._format_hint_timer.setSingleShot(True)
        self._format_hint_timer.timeout.connect(lambda: self._format_hint_label.setVisible(False))

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(sep)

        # Question text - always editable, auto-sizing
        self._question_group = QGroupBox("Texto de la pregunta")
        question_layout = QVBoxLayout(self._question_group)
        self._question_edit = QTextEdit()
        self._question_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._question_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._question_edit.textChanged.connect(self._on_question_text_changed)
        self._question_edit.textChanged.connect(lambda: self._adjust_textedit_height(self._question_edit, 30, 300))
        question_layout.addWidget(self._question_edit)
        layout.addWidget(self._question_group)

        # Feedback - always editable, auto-sizing
        self._feedback_group = QGroupBox("Feedback general")
        feedback_layout = QVBoxLayout(self._feedback_group)
        self._feedback_edit = QTextEdit()
        self._feedback_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._feedback_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._feedback_edit.textChanged.connect(self._on_feedback_changed)
        self._feedback_edit.textChanged.connect(lambda: self._adjust_textedit_height(self._feedback_edit, 30, 120))
        feedback_layout.addWidget(self._feedback_edit)
        layout.addWidget(self._feedback_group)

        # Notes for "Revisar" status
        self._review_notes_group = QGroupBox("Notas de revisión")
        review_notes_layout = QVBoxLayout(self._review_notes_group)
        
        loop_info = QLabel(
            "<b>Flujo de trabajo:</b> El revisor automático (Stage 5) procesará estas observaciones. "
            "Cualquier corrección resultante requerirá una nueva revisión manual (Stage 4) "
            "antes de poder marcar la pregunta como Lista."
        )
        loop_info.setWordWrap(True)
        loop_info.setStyleSheet("color: #E65100; font-size: 10px; margin-bottom: 2px;")
        review_notes_layout.addWidget(loop_info)
        
        self._review_notes_edit = QTextEdit()
        self._review_notes_edit.setPlaceholderText("Especifica aquí el motivo de revisión o feedback...")
        self._review_notes_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._review_notes_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._review_notes_edit.textChanged.connect(self._on_review_notes_changed)
        self._review_notes_edit.textChanged.connect(lambda: self._adjust_textedit_height(self._review_notes_edit, 30, 120))
        review_notes_layout.addWidget(self._review_notes_edit)
        
        layout.addWidget(self._review_notes_group)

        # Answers section with toggle button
        answers_header = QHBoxLayout()
        answers_title = QLabel(f"<b>{tr('label.answers')}</b>")
        answers_header.addWidget(answers_title)
        answers_header.addStretch()

        self._purge_btn = QPushButton(tr("btn.purge"))
        self._purge_btn.setStyleSheet("background-color: #C62828; color: white;")
        self._purge_btn.clicked.connect(self._on_purge_answers)
        self._purge_btn.setToolTip(tr("tooltip.purge_ready"))
        answers_header.addWidget(self._purge_btn)

        self._toggle_feedback_btn = QPushButton(tr("btn.hide_feedback"))
        self._toggle_feedback_btn.setCheckable(True)
        self._toggle_feedback_btn.setChecked(True)
        self._toggle_feedback_btn.clicked.connect(self._toggle_feedback_visibility)
        answers_header.addWidget(self._toggle_feedback_btn)
        layout.addLayout(answers_header)

        self._answers_group = QGroupBox()
        self._answers_layout = QVBoxLayout(self._answers_group)
        self._answers_layout.setSpacing(8)
        layout.addWidget(self._answers_group, 1)

        layout.addStretch()
        self._apply_theme_styles()

    def _apply_theme_styles(self):
        theme_variant = effective_theme_variant(self._theme_mode)
        font_size = self.font().pointSize() if self.font().pointSize() > 0 else None
        if hasattr(self, "_question_edit"):
            self._question_edit.setStyleSheet(build_text_edit_style(theme_variant, font_size))
        if hasattr(self, "_feedback_edit"):
            self._feedback_edit.setStyleSheet(build_text_edit_style(theme_variant, font_size))
        if hasattr(self, "_review_notes_edit"):
            self._review_notes_edit.setStyleSheet(build_text_edit_style(theme_variant, font_size))
        if hasattr(self, "_category_edit"):
            self._category_edit.setStyleSheet(build_line_edit_style(theme_variant, font_size))
        if hasattr(self, "_source_ref_edit"):
            self._source_ref_edit.setStyleSheet(build_line_edit_style(theme_variant, font_size))
        if hasattr(self, "_source_label"):
            self._source_label.setStyleSheet(build_muted_label_style(theme_variant))
        if hasattr(self, "_warning_label"):
            self._warning_label.setStyleSheet(self._build_warning_label_style(theme_variant))
        for widget in self._answer_widgets:
            widget.set_theme_mode(self._theme_mode)

    def _build_warning_label_style(self, theme_variant: str) -> str:
        if theme_variant == "dark":
            return (
                "padding: 6px; background-color: #5D4037; color: #FFECB3; "
                "border: 1px solid #8D6E63; border-radius: 3px;"
            )
        return (
            "padding: 6px; background-color: #FFF4CE; color: #7A4F01; "
            "border: 1px solid #D6B656; border-radius: 3px;"
        )

    def set_theme_mode(self, theme_mode: str):
        self._theme_mode = theme_mode
        self._apply_theme_styles()

    def setFont(self, font: QFont):
        """Override to apply font to all QTextEdit documents."""
        super().setFont(font)
        # Apply to all QTextEdit widgets
        for text_edit in self.findChildren(QTextEdit):
            self._apply_font_to_text_edit(text_edit, font)
        self._apply_theme_styles()

        # Refresh heights after font change
        if hasattr(self, '_question_edit'):
            self._adjust_textedit_height(self._question_edit)
        if hasattr(self, '_feedback_edit'):
            self._adjust_textedit_height(self._feedback_edit)
        # Refresh answer widgets
        for widget in self._answer_widgets:
            widget.setFont(font)

    def _apply_font_to_text_edit(self, text_edit: QTextEdit, font: QFont):
        """Apply font to QTextEdit and its document, ensuring style persists."""
        text_edit.setFont(font)
        doc = text_edit.document()
        doc.setDefaultFont(font)
        theme_variant = effective_theme_variant(self._theme_mode)
        text_edit.setStyleSheet(build_text_edit_style(theme_variant, font.pointSize()))

    def _adjust_textedit_height(self, text_edit: QTextEdit, min_height: int = 30, max_height: int = 600):
        """Dynamically adjust QTextEdit height based on content."""
        doc = text_edit.document()
        # Set text width to available width for proper wrapping
        width = text_edit.viewport().width()
        if width <= 0:
            width = text_edit.width() - 10
        if width > 0:
            doc.setTextWidth(width)
        # Get ideal height
        doc_height = doc.size().height()
        # Add minimal padding
        target_height = int(doc_height) + 6
        # Minimum of one line height
        font_metrics = text_edit.fontMetrics()
        min_h = max(min_height, font_metrics.height() + 10)
        final_height = max(min_h, min(target_height, max_height))
        text_edit.setFixedHeight(final_height)

    def set_question(self, question: Question | None):
        """Set the question to display."""
        self._current_question = question
        self._refresh_display()

    def _clean_html(self, html: str) -> str:
        """Extract body content if present to avoid fixed body styles."""
        if not html:
            return ""
        # Check if it's a full HTML doc with body
        match = re.search(r"<body[^>]*>(.*?)</body>", html, re.DOTALL | re.IGNORECASE)
        if match:
            return match.group(1).strip()
        return html

    def _refresh_display(self):
        """Refresh the display with current question."""
        self._is_updating = True

        if self._current_question is None:
            self._name_label.setText("Selecciona una pregunta")
            self._category_edit.clear()
            self._category_edit.setEnabled(False)
            if hasattr(self, "_source_ref_edit"):
                self._source_ref_edit.clear()
                self._source_ref_edit.setEnabled(False)
            self._source_label.setText("")
            self._status_label.setText("")
            self._warning_label.clear()
            self._warning_label.setVisible(False)
            self._question_edit.clear()
            self._feedback_edit.clear()
            if hasattr(self, "_review_notes_edit"):
                self._review_notes_edit.clear()
            if hasattr(self, "_review_notes_group"):
                self._review_notes_group.setVisible(False)
            self._clear_answers()
            for status_button in self._status_buttons.values():
                status_button.setEnabled(False)
                status_button.setChecked(False)
            self._easy_btn.setEnabled(False)
            self._easy_btn.setChecked(False)
            self._purge_btn.setEnabled(False)
            self._delete_question_btn.setEnabled(False)
            self._is_updating = False
            return

        q = self._current_question
        self._name_label.setText(q.name)
        self._category_edit.setText(q.category_path or "")
        self._category_edit.setEnabled(True)
        if hasattr(self, "_source_ref_edit"):
            self._source_ref_edit.setText(q.source_ref or "")
            self._source_ref_edit.setEnabled(True)
        self._source_label.setText(self._format_source_label(q))

        # Enable buttons
        self._delete_question_btn.setEnabled(True)
        self._easy_btn.setEnabled(True)
        self._easy_btn.setChecked(q.is_easy)

        # "Eliminar no marcados" is only safe once enough distractors have been
        # marked correct-reviewed to leave a valid question (1 correct + 3 distractors).
        marked_distractors = sum(1 for a in q.answers if a.correct_reviewed and not a.is_correct)
        self._purge_btn.setEnabled(marked_distractors >= 3)
        self._purge_btn.setToolTip(
            tr("tooltip.purge_ready") if marked_distractors >= 3 else tr("tooltip.purge_blocked")
        )

        # Status segmented control: exactly one button reflects the current status.
        # Re-enabled here because the empty-panel branch above disables them.
        for status, status_button in self._status_buttons.items():
            status_button.setEnabled(True)
            status_button.setChecked(q.status == status)

        # Signal whether "Lista" is currently reachable (valid format).
        format_errors = self._validate_format(q)
        self._lista_btn.setToolTip(
            tr("tooltip.ready")
            if not format_errors
            else tr("tooltip.ready_incomplete", errors=" ".join(format_errors))
        )

        # Status indicator text
        if q.status == QuestionStatus.READY:
            easy_suffix = tr("status.ready_easy_suffix") if q.is_easy else ""
            self._status_label.setText(f"{tr('status.ready')}{easy_suffix}")
            self._status_label.setStyleSheet(
                "padding: 5px; background-color: #C8E6C9; "
                "color: #1B5E20; border-radius: 3px; font-weight: bold;"
            )
        elif q.status == QuestionStatus.REVIEW:
            self._status_label.setText(tr("status.review"))
            self._status_label.setStyleSheet(
                "padding: 5px; background-color: #FFE0B2; "
                "color: #E65100; border-radius: 3px; font-weight: bold;"
            )
        else:  # PENDING
            self._status_label.setText(tr("status.pending"))
            self._status_label.setStyleSheet(
                "padding: 5px; background-color: #E3F2FD; "
                "color: #1565C0; border-radius: 3px; font-weight: bold;"
            )

        self._refresh_warning_label()

        # Question text - clean HTML to allow font resizing
        self._question_edit.setHtml(self._clean_html(q.question_text))
        self._apply_font_to_text_edit(self._question_edit, self.font())

        # Feedback - clean HTML
        self._feedback_edit.setHtml(self._clean_html(q.general_feedback or ""))
        self._apply_font_to_text_edit(self._feedback_edit, self.font())

        # Review notes
        notes_visible = (q.status == QuestionStatus.REVIEW or bool(q.review_notes))
        self._review_notes_group.setVisible(notes_visible)
        self._review_notes_edit.setPlainText(q.review_notes or "")
        self._apply_font_to_text_edit(self._review_notes_edit, self.font())
        QTimer.singleShot(0, lambda: self._adjust_textedit_height(self._review_notes_edit, 30, 120))

        # Adjust heights after content is set (use timer to ensure viewport is sized)
        QTimer.singleShot(0, lambda: self._adjust_textedit_height(self._question_edit, 30, 300))
        QTimer.singleShot(0, lambda: self._adjust_textedit_height(self._feedback_edit, 30, 120))

        # Answers
        self._refresh_answers()

        self._is_updating = False

    def _format_source_label(self, question: Question) -> str:
        origin_labels = {
            "stage3_batch": "Stage 3",
            "xml_import": "XML",
            "legacy_state": "Legacy",
        }
        parts: list[str] = []
        if question.origin_kind:
            parts.append(origin_labels.get(question.origin_kind, question.origin_kind))
        if question.source_label:
            parts.append(question.source_label)
        if question.source_ref and question.source_ref not in parts:
            parts.append(question.source_ref)
        if question.generated_by_model:
            parts.append(f"Modelo: {question.generated_by_model}")
        if not parts:
            return ""
        return f"📄 {' | '.join(parts)}"

    def _refresh_warning_label(self):
        if not self._current_question:
            self._warning_label.clear()
            self._warning_label.setVisible(False)
            return

        diagnostics = analyze_question(self._current_question)
        if not diagnostics.has_warnings:
            self._warning_label.clear()
            self._warning_label.setVisible(False)
            return

        warning_text = " ".join(diagnostics.warnings)
        comparison = (
            f"Correct: {diagnostics.correct_word_count} words | "
            f"Distractor median: {diagnostics.distractor_median_word_count:.1f} words"
        )
        self._warning_label.setText(f"Warning: {warning_text} {comparison}")
        self._warning_label.setVisible(True)

    def _clear_answers(self):
        self._answer_widgets.clear()
        while self._answers_layout.count():
            item = self._answers_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _refresh_answers(self):
        self._clear_answers()
        if not self._current_question:
            return

        for i, ans in enumerate(self._current_question.answers):
            widget = AnswerWidget(
                index=i,
                text=self._clean_html(ans.text),
                fraction=ans.fraction,
                is_correct=ans.is_correct,
                correct_reviewed=ans.correct_reviewed,
                feedback=self._clean_html(ans.feedback),
                show_feedback=self._show_feedback,
                theme_mode=self._theme_mode,
            )
            # Apply current font to the new widget
            widget.setFont(self.font())

            widget.delete_requested.connect(self._on_delete_answer)
            widget.text_changed.connect(self._on_answer_text_changed)
            widget.feedback_changed.connect(self._on_answer_feedback_changed)
            widget.reviewed_changed.connect(self._on_answer_reviewed_changed)
            self._answer_widgets.append(widget)
            self._answers_layout.addWidget(widget)

        self._answers_layout.addStretch()

        # Adjust heights after widgets are added to layout (deferred)
        QTimer.singleShot(10, self._adjust_answer_heights)

    def _adjust_answer_heights(self):
        """Adjust heights of all answer widgets."""
        for widget in self._answer_widgets:
            widget._adjust_text_height(widget._text_edit)
            widget._adjust_text_height(widget._feedback_edit)

    def _toggle_feedback_visibility(self):
        """Toggle feedback visibility for all answer widgets."""
        self._show_feedback = self._toggle_feedback_btn.isChecked()
        self._toggle_feedback_btn.setText(
            tr("btn.hide_feedback") if self._show_feedback else tr("btn.show_feedback")
        )
        for widget in self._answer_widgets:
            widget.set_feedback_visible(self._show_feedback)

    def _push_command(self, cmd):
        self._block_refresh_on_undo = True
        try:
            self._undo_stack.push(cmd)
        finally:
            self._block_refresh_on_undo = False

    def _toggle_easy(self):
        """Toggle the is_easy flag on the current question."""
        if not self._current_question:
            return
        cmd = ToggleEasyCommand(self._model, self._current_question)
        self._push_command(cmd)
        self._refresh_display()
        self.question_changed.emit()

    def _validate_format(self, question: Question) -> list[str]:
        """Translate the ready-shape problems (rule shared with the exporter in qb.schema) for the UI."""
        message_keys = {
            "correct_count": "validate.need_one_correct",
            "distractor_count": "validate.need_three_distractors",
        }
        problems = answer_shape_problems([answer.fraction for answer in question.answers], READY_DISTRACTORS)
        return [tr(message_keys[problem], count=actual) for problem, actual, _ in problems]

    def _show_format_hint(self, text: str):
        """Show a transient inline hint (non-blocking) that auto-hides after a few seconds."""
        self._format_hint_label.setText(text)
        self._format_hint_label.setVisible(True)
        self._format_hint_timer.start(5000)

    def _set_status(self, new_status: QuestionStatus):
        """Set the question to a specific status (segmented single-select; no toggle revert)."""
        if not self._current_question:
            return

        # Clicking the already-active state is a no-op; just re-sync the buttons.
        if self._current_question.status == new_status:
            self._refresh_display()
            return

        if new_status == QuestionStatus.READY:
            errors = self._validate_format(self._current_question)
            if errors:
                # Inline transient hint instead of a blocking dialog (todos §15).
                self._show_format_hint(tr("hint.not_ready", errors=" ".join(errors)))
                self._refresh_display()  # revert the button to the real status
                return

        # Emit status_about_to_change before modifying status
        self.status_about_to_change.emit(self._current_question, new_status)

        from models.undo_commands import SetStatusCommand
        cmd = SetStatusCommand(self._model, self._current_question, new_status)
        self._push_command(cmd)
        self._refresh_display()
        self.question_changed.emit()

    def _on_question_text_changed(self):
        if self._is_updating or not self._current_question:
            return
        new_text = sanitize(self._question_edit.toHtml())
        if new_text != self._current_question.question_text:
            cmd = EditQuestionFieldCommand(
                self._model, self._current_question,
                "question_text", self._current_question.question_text, new_text
            )
            self._push_command(cmd)

    def _on_feedback_changed(self):
        if self._is_updating or not self._current_question:
            return
        new_text = sanitize(self._feedback_edit.toHtml())
        if new_text != self._current_question.general_feedback:
            cmd = EditQuestionFieldCommand(
                self._model, self._current_question,
                "general_feedback", self._current_question.general_feedback, new_text
            )
            self._push_command(cmd)

    def _on_review_notes_changed(self):
        if self._is_updating or not self._current_question:
            return
        new_text = self._review_notes_edit.toPlainText()
        if new_text != self._current_question.review_notes:
            cmd = EditQuestionFieldCommand(
                self._model, self._current_question,
                "review_notes", self._current_question.review_notes, new_text
            )
            self._push_command(cmd)

    def _on_delete_answer(self, answer_index: int):
        if not self._current_question:
            return
        if not 0 <= answer_index < len(self._current_question.answers):
            return

        self._block_refresh_on_undo = True
        self._undo_stack.beginMacro("Eliminar respuesta")
        try:
            cmd = DeleteAnswerCommand(self._model, self._current_question, answer_index)
            self._undo_stack.push(cmd)

            if self._current_question.status == QuestionStatus.READY:
                errors = self._validate_format(self._current_question)
                if errors:
                    from models.undo_commands import SetStatusCommand
                    demote_cmd = SetStatusCommand(self._model, self._current_question, QuestionStatus.PENDING)
                    self._undo_stack.push(demote_cmd)
        finally:
            self._undo_stack.endMacro()
            self._block_refresh_on_undo = False

        self._refresh_answers()
        self._refresh_warning_label()
        self._refresh_display()
        self.question_changed.emit()

    def _on_purge_answers(self):
        if not self._current_question:
            return

        self._block_refresh_on_undo = True
        self._undo_stack.beginMacro("Eliminar respuestas no marcadas")
        try:
            from models.undo_commands import PurgeAnswersCommand, SetStatusCommand
            cmd = PurgeAnswersCommand(self._model, self._current_question)
            self._undo_stack.push(cmd)

            errors = self._validate_format(self._current_question)
            if errors:
                if self._current_question.status == QuestionStatus.READY:
                    demote_cmd = SetStatusCommand(self._model, self._current_question, QuestionStatus.PENDING)
                    self._undo_stack.push(demote_cmd)
            elif self._current_question.status == QuestionStatus.PENDING:
                # Purge left a valid question (1 correct + 3 distractors): mark a pending question Lista
                # automatically to speed up review (todos line 15). A question marked Revisar keeps that
                # status, because pruning distractors doesn't resolve the reviewer's note.
                self.status_about_to_change.emit(self._current_question, QuestionStatus.READY)
                promote_cmd = SetStatusCommand(self._model, self._current_question, QuestionStatus.READY)
                self._undo_stack.push(promote_cmd)
        finally:
            self._undo_stack.endMacro()
            self._block_refresh_on_undo = False

        self._refresh_answers()
        self._refresh_warning_label()
        self._refresh_display()
        self.question_changed.emit()

    def _on_answer_text_changed(self, answer_index: int, new_text: str):
        if self._is_updating or not self._current_question:
            return
        if answer_index < len(self._current_question.answers):
            old_text = self._current_question.answers[answer_index].text
            if new_text != old_text:
                cmd = EditAnswerCommand(
                    self._model, self._current_question, answer_index,
                    "text", old_text, new_text
                )
                self._push_command(cmd)
                self._refresh_warning_label()

    def _on_answer_feedback_changed(self, answer_index: int, new_feedback: str):
        if self._is_updating or not self._current_question:
            return
        if answer_index < len(self._current_question.answers):
            old_feedback = self._current_question.answers[answer_index].feedback
            if new_feedback != old_feedback:
                cmd = EditAnswerCommand(
                    self._model, self._current_question, answer_index,
                    "feedback", old_feedback, new_feedback
                )
                self._push_command(cmd)

    def _on_answer_reviewed_changed(self, answer_index: int, checked: bool):
        if self._is_updating or not self._current_question:
            return
        if answer_index < len(self._current_question.answers):
            old_reviewed = self._current_question.answers[answer_index].correct_reviewed
            if checked != old_reviewed:
                cmd = EditAnswerCommand(
                    self._model, self._current_question, answer_index,
                    "correct_reviewed", old_reviewed, checked
                )
                self._push_command(cmd)
                self._refresh_warning_label()

    def _on_category_changed(self):
        """Handle category path edit."""
        if self._is_updating or not self._current_question:
            return
        new_category = self._category_edit.text().strip()
        if new_category != self._current_question.category_path:
            cmd = EditQuestionFieldCommand(
                self._model, self._current_question,
                "category_path", self._current_question.category_path, new_category
            )
            self._push_command(cmd)
            self.question_changed.emit()

    def _on_source_ref_changed(self):
        """Handle source reference edit."""
        if self._is_updating or not self._current_question:
            return
        new_ref = self._source_ref_edit.text().strip()
        if new_ref != self._current_question.source_ref:
            cmd = EditQuestionFieldCommand(
                self._model, self._current_question,
                "source_ref", self._current_question.source_ref, new_ref
            )
            self._push_command(cmd)
            # Update source label immediately
            self._source_label.setText(self._format_source_label(self._current_question))
            self.question_changed.emit()

    def _on_undo_stack_changed(self):
        """Handle indexChanged from undo stack to refresh details UI if not local push."""
        if getattr(self, "_block_refresh_on_undo", False) or self._is_updating:
            return
        self._refresh_display()
