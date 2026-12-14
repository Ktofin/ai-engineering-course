"""Проверка артефактов без ключа и повторной записи в учёт."""
import json
import unittest
from pathlib import Path

DEMO = Path(__file__).parent / "outbox/demo"


def load(case):
    path = DEMO / case
    trace = json.loads((path / "trace.json").read_text(encoding="utf8"))
    ticket = json.loads((path / "ticket.json").read_text(encoding="utf8"))
    note = (path / "shift_note.md").read_text(encoding="utf8")
    return trace, ticket, note


class Acceptance(unittest.TestCase):
    def test_decisions(self):
        for case in [*"ABCDEFGH", "reject"]:
            with self.subTest(case=case):
                trace, ticket, note = load(case)
                events = trace["events"]
                names = [e["name"] for e in events]
                self.assertIn(trace["task"], note)
                self.assertLessEqual(trace["steps"], 8)
                self.assertNotIn("Сбой сервиса", names)
                self.assertEqual(events[-1]["result"], ticket)
                if case in ("A", "H"):
                    self.assertEqual(ticket["status"], "created")
                    self.assertEqual(names.count("MCP · create_ticket"), 1)
                    order = [names.index(k) for k in ("MCP · get_status", "Запрос подтверждения",
                                                       "Решение мастера", "MCP · create_ticket")]
                    self.assertEqual(order, sorted(order))
                    self.assertIs(events[order[2]]["accepted"], True)
                    for key, value in events[order[1]]["draft"].items():
                        self.assertEqual(ticket[key], value)
                    self.assertIn(ticket["id"], note)
                else:
                    self.assertEqual(ticket["status"], "declined")
                    self.assertNotIn("MCP · create_ticket", names)
                if case == "reject":
                    self.assertIs(events[names.index("Решение мастера")]["accepted"], False)
                if case in "CDEF":
                    self.assertNotIn("Запрос подтверждения", names)

    def test_evidence(self):
        expected = {
            "A": ["INC-2026-001", "CARD-НМ-205", "REGL-GEN-01", "equipment_status.json"],
            "B": ["REGL-GEN-01", "1 рабочего дня"],
            "C": ["Уточните код"], "D": ["не найден"], "E": ["отдел кадров"],
            "F": ["недоступны"], "G": ["на ТО", "в работе", "CARD-НМ-205", "Требуется сверка"],
            "H": ["КМ-101", "CARD-КМ-101"]
        }
        for case, phrases in expected.items():
            with self.subTest(case=case):
                _, _, note = load(case)
                for phrase in phrases:
                    self.assertIn(phrase, note)


if __name__ == "__main__":
    unittest.main()
