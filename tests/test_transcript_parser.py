from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from lambdas.parse import parse_transcript


FIXTURES = Path(__file__).parent / "fixtures"


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


class TranscriptParserTest(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = load_json(FIXTURES / "textract" / "transcript.json")

    def test_parses_complete_transcript_fixture(self) -> None:
        expected = load_json(FIXTURES / "expected" / "transcript.json")

        self.assertEqual(parse_transcript(self.raw), expected)

    def test_discarded_subject_warning_uses_collection_path(self) -> None:
        blocks = {block.get("Id"): block for block in self.raw["Blocks"]}
        for block_id in ("word-21", "word-221", "word-222"):
            blocks[block_id]["Text"] = ""
        blocks["word-24"]["Text"] = "unreadable"

        result = parse_transcript(self.raw)

        self.assertEqual([subject["code"] for subject in result["extracted"]["subjects"]], ["CS102"])
        warning_details = [
            (warning["code"], warning["field"], warning.get("source_row"))
            for warning in result["warnings"]
        ]
        self.assertEqual(warning_details, [("INVALID_SUBJECT_VALUE", "subjects", 2)])

    def test_missing_student_and_incomplete_subject_do_not_crash(self) -> None:
        raw = copy.deepcopy(self.raw)
        blocks = {block.get("Id"): block for block in raw["Blocks"]}
        for block_id in ("word-value-name-1", "word-value-name-2", "word-value-name-3"):
            blocks[block_id]["Text"] = ""
        blocks["word-34"]["Text"] = ""

        result = parse_transcript(raw)
        warning_pairs = {(warning["code"], warning["field"]) for warning in result["warnings"]}

        self.assertIsNone(result["extracted"]["student_name"])
        self.assertEqual(len(result["extracted"]["subjects"]), 2)
        self.assertIsNone(result["extracted"]["subjects"][1]["score"])
        self.assertIn(("MISSING_REQUIRED_FIELD", "student_name"), warning_pairs)
        self.assertIn(("MISSING_REQUIRED_FIELD", "subjects[1].score"), warning_pairs)

    def test_low_confidence_subject_cell_creates_warning(self) -> None:
        raw = copy.deepcopy(self.raw)
        score_word = next(block for block in raw["Blocks"] if block.get("Id") == "word-24")
        score_word["Confidence"] = 45.0

        result = parse_transcript(raw)
        warning_pairs = {(warning["code"], warning["field"]) for warning in result["warnings"]}

        self.assertIn(("LOW_CONFIDENCE", "subjects[0].score"), warning_pairs)

    def test_table_prefers_final_scores_and_ignores_summary_rows(self) -> None:
        rows = (
            ("Course code", "Course title", "Điểm tổng kết", "Score", "Điểm giữa kỳ"),
            ("CS101", "Fundamentals", "8,5 / 10", "7", "6"),
            ("CS102", "Algorithms", "8 or 9", "7", "6"),
            ("", "Total credits", "6", "", ""),
        )
        cells = [
            {"BlockType": "CELL", "Id": f"{row}-{col}", "RowIndex": row, "ColumnIndex": col,
             "Text": text, "Confidence": 95}
            for row, values in enumerate(rows, 1)
            for col, text in enumerate(values, 1)
        ]
        table = {"BlockType": "TABLE", "Relationships": [{"Type": "CHILD", "Ids": [c["Id"] for c in cells]}]}
        lines = [
            {"BlockType": "LINE", "Text": text, "Confidence": 95}
            for text in ("Student-ID: 000123", "Student name: Demo Student", "GPA: 3.67 / 4.00")
        ]

        result = parse_transcript({"Blocks": [table, *cells, *lines]})
        fields = result["extracted"]
        self.assertEqual(fields["student_id"], "000123")
        self.assertEqual(fields["gpa"], 3.67)
        self.assertEqual([(s["code"], s["score"]) for s in fields["subjects"]], [("CS101", 8.5), ("CS102", None)])
        self.assertIn(("INVALID_SUBJECT_VALUE", "subjects[1].score"),
                      [(w["code"], w["field"]) for w in result["warnings"]])

    def test_score_header_with_numeric_range(self) -> None:
        word = next(block for block in self.raw["Blocks"] if block.get("Id") == "word-h4")
        word["Text"] = "Score (0–100)"
        result = parse_transcript(self.raw)
        self.assertEqual([subject["score"] for subject in result["extracted"]["subjects"]], [8.5, 9])


if __name__ == "__main__":
    unittest.main()
