"""Unit tests for editor JSON artifact loading."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest


EDITOR_DIR = Path(__file__).resolve().parents[1]
if str(EDITOR_DIR) not in sys.path:
    sys.path.insert(0, str(EDITOR_DIR))


from file_io.state_io import load_review_session, load_stage3_batch, save_review_session  # noqa: E402
from models.question import QuestionStatus  # noqa: E402
from models.review_session import REVIEW_SESSION_ARTIFACT_TYPE, ReviewSession  # noqa: E402


class StateIoArtifactTests(unittest.TestCase):

    def test_legacy_spanish_status_values_map_to_english_enum(self) -> None:
        self.assertEqual(QuestionStatus.from_value("pendiente"), QuestionStatus.PENDING)
        self.assertEqual(QuestionStatus.from_value("revisar"), QuestionStatus.REVIEW)
        self.assertEqual(QuestionStatus.from_value("lista"), QuestionStatus.READY)
        self.assertEqual(QuestionStatus.from_value("ready"), QuestionStatus.READY)

    def test_load_review_session_maps_legacy_status_and_resaves_english(self) -> None:
        session_path = self._write_json({
            "artifact_type": REVIEW_SESSION_ARTIFACT_TYPE,
            "version": "1.0",
            "imported_sources": [
                {"origin_kind": "stage3_batch", "origin_path": "/x/batch-001.json", "label": "batch-001.json"}
            ],
            "questions": [self._make_question_data(status="lista")],
        }, "legacy-session.json")

        session = load_review_session(session_path)
        self.assertEqual(session.questions[0].status, QuestionStatus.READY)

        # Re-serialization writes the new English value.
        out_path = self._write_json({"questions": []}, "resaved.json")
        save_review_session(session, out_path)
        self.assertEqual(json.loads(out_path.read_text())["questions"][0]["status"], "ready")

    def test_load_stage3_batch_accepts_raw_stage3_json(self) -> None:
        stage3_path = self._write_json({
            "version": "1.0",
            "questions": [self._make_question_data()],
        }, "batch-001.json")

        questions = load_stage3_batch(stage3_path)

        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0].origin_path, str(stage3_path))

    def test_load_stage3_batch_preserves_generated_by_model(self) -> None:
        stage3_path = self._write_json({
            "version": "1.0",
            "questions": [self._make_question_data(generated_by_model="gpt-5.4")],
        }, "batch-001.json")

        questions = load_stage3_batch(stage3_path)

        self.assertEqual(questions[0].generated_by_model, "gpt-5.4")

    def test_load_review_session_rejects_raw_stage3_json(self) -> None:
        stage3_path = self._write_json({
            "version": "1.0",
            "questions": [self._make_question_data()],
        }, "batch-001.json")

        with self.assertRaisesRegex(ValueError, "Stage 3 batch JSON"):
            load_review_session(stage3_path)

    def test_load_stage3_batch_rejects_saved_review_session(self) -> None:
        review_session_path = self._write_json({
            "artifact_type": REVIEW_SESSION_ARTIFACT_TYPE,
            "version": "1.0",
            "imported_sources": [],
            "questions": [self._make_question_data()],
        }, "session.json")

        with self.assertRaisesRegex(ValueError, "saved review session JSON"):
            load_stage3_batch(review_session_path)

    def test_load_review_session_accepts_legacy_editor_state(self) -> None:
        legacy_state_path = self._write_json({
            "questions": [
                self._make_question_data(
                    source_file="legacy-export.xml",
                    correct_feedback="<p>Correcto.</p>",
                    partially_correct_feedback="<p>Parcialmente correcto.</p>",
                    incorrect_feedback="<p>Incorrecto.</p>",
                )
            ],
        }, "legacy-session.json")

        review_session = load_review_session(legacy_state_path)

        self.assertEqual(len(review_session.questions), 1)
        self.assertEqual(review_session.questions[0].origin_kind, "legacy_state")

    def test_save_review_session_round_trip_preserves_generated_by_model(self) -> None:
        questions = load_stage3_batch(
            self._write_json({
                "version": "1.0",
                "questions": [self._make_question_data(generated_by_model="gpt-5.4")],
            }, "batch-001.json")
        )
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        session_path = Path(temp_dir.name) / "session.json"

        save_review_session(ReviewSession.from_questions(questions), session_path)
        reloaded_session = load_review_session(session_path)

        self.assertEqual(len(reloaded_session.questions), 1)
        self.assertEqual(reloaded_session.questions[0].generated_by_model, "gpt-5.4")

    def test_round_trip_keeps_fields_the_editor_does_not_model(self) -> None:
        question_data = self._make_question_data(
            evidence=[{"locator": "knn.ipynb#Scaling", "quote": "The larger range dominates."}],
            checks={"verdict": "repair"},
        )
        question_data["answers"][1]["misconception"] = {"belief": "k-NN scales by itself.", "origin": "inferred"}
        questions = load_stage3_batch(self._write_json({"version": "2.0", "questions": [question_data]}, "b.json"))
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        session_path = Path(temp_dir.name) / "session.json"

        save_review_session(ReviewSession.from_questions(questions), session_path)
        saved_question = json.loads(session_path.read_text(encoding="utf-8"))["questions"][0]

        self.assertEqual(saved_question["evidence"], question_data["evidence"])
        self.assertEqual(saved_question["checks"], {"verdict": "repair"})
        self.assertEqual(saved_question["answers"][1]["misconception"]["belief"], "k-NN scales by itself.")

    def test_round_trip_keeps_the_sessions_wrong_fraction(self) -> None:
        session_path = self._write_json({
            "artifact_type": REVIEW_SESSION_ARTIFACT_TYPE,
            "version": "1.0",
            "wrong_fraction": "-33.33333",
            "questions": [self._make_question_data()],
        }, "session.json")

        review_session = load_review_session(session_path)
        save_review_session(review_session, session_path)

        self.assertEqual(review_session.wrong_fraction, "-33.33333")
        self.assertEqual(json.loads(session_path.read_text(encoding="utf-8"))["wrong_fraction"], "-33.33333")

    def test_a_session_without_wrong_fraction_is_saved_without_it(self) -> None:
        session_path = self._write_json({
            "artifact_type": REVIEW_SESSION_ARTIFACT_TYPE,
            "version": "1.0",
            "questions": [self._make_question_data()],
        }, "session.json")

        save_review_session(load_review_session(session_path), session_path)

        self.assertNotIn("wrong_fraction", json.loads(session_path.read_text(encoding="utf-8")))

    def _write_json(self, payload: dict, filename: str) -> Path:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        file_path = Path(temp_dir.name) / filename
        file_path.write_text(json.dumps(payload), encoding="utf-8")
        return file_path

    def _make_question_data(self, **overrides: str) -> dict:
        question_data = {
            "id": "TST_Q001",
            "name": "Q001: Test question",
            "question_text": "<p>Question stem</p>",
            "general_feedback": "<p>Feedback</p>",
            "category_path": "$course$/top/Test",
            "status": "pendiente",
            "answers": [
                {
                    "text": "<p>Correct answer</p>",
                    "fraction": "100",
                    "feedback": "<p>Correct.</p>",
                    "format": "html",
                },
                {
                    "text": "<p>Distractor</p>",
                    "fraction": "-50",
                    "feedback": "<p>Wrong.</p>",
                    "format": "html",
                },
            ],
        }
        question_data.update(overrides)
        return question_data


if __name__ == '__main__':
    unittest.main()