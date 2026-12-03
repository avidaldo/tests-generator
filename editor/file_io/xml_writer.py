"""Moodle XML export for the editor; the writer itself is qb.export, shared with `qb export`."""

from collections.abc import Sequence

from file_io.state_io import _serialize_question
from models.question import Question
from qb.export import moodle_xml


def generate_xml(questions: Sequence[Question], wrong_fraction: str | None = None) -> str:
    """Return Moodle XML for the questions; wrong_fraction, when given, replaces every distractor's fraction.

    Raises qb.export.ExportError for an invalid wrong_fraction or a question with the wrong shape.
    """
    return moodle_xml([_serialize_question(question) for question in questions], wrong_fraction=wrong_fraction)
