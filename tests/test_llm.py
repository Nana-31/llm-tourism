"""Тесты LLM-оболочки. LLM подменяется заглушкой, сеть и ключи не нужны.
Запуск из корня репозитория:  python -m unittest discover -s tests -t .
"""
import json
import unittest

from core.loader import load_data
from core.planner import plan
from llm.client import LLMError
from llm.narrator import check_text, narrate, template_text
from llm.parser import extract_json, parse_request, validate

DATA = load_data()
ALL_NULL = {k: None for k in ("days", "budget_rub", "start_hub_id", "people", "with_children",
                              "transport", "interests", "month", "has_permit",
                              "return_to_hub", "day_start_time", "day_end_time")}


def llm_json(**kw):
    return json.dumps({**ALL_NULL, **kw}, ensure_ascii=False)


class FakeLLM:
    """Отдаёт заготовленные ответы по очереди (последний повторяется)."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def complete(self, system, user, temperature=0.0):
        a = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        if isinstance(a, Exception):
            raise a
        return a


class ValidateTests(unittest.TestCase):
    def test_good(self):
        clean, errs = validate(json.loads(llm_json(days=2, budget_rub=5000, start_hub_id="p01",
                                                   interests=["горы"])), DATA)
        self.assertEqual(errs, [])
        self.assertEqual(clean, {"days": 2, "budget_rub": 5000, "start_hub_id": "p01",
                                 "interests": ["горы"]})

    def test_bool_is_not_int(self):
        _, errs = validate({"days": True}, DATA)
        self.assertTrue(errs)

    def test_not_a_hub(self):
        clean, errs = validate({"start_hub_id": "p04"}, DATA)   # p04 это место, не хаб
        self.assertNotIn("start_hub_id", clean)
        self.assertTrue(errs)

    def test_unknown_tag_dropped(self):
        clean, errs = validate({"interests": ["горы", "шопинг"]}, DATA)
        self.assertEqual(clean["interests"], ["горы"])
        self.assertTrue(errs)

    def test_days_out_of_range(self):
        clean, errs = validate({"days": 10}, DATA)
        self.assertNotIn("days", clean)

    def test_time_order(self):
        clean, errs = validate({"day_start_time": "18:00", "day_end_time": "09:00"}, DATA)
        self.assertNotIn("day_start_time", clean)

    def test_extract_json_from_fence(self):
        self.assertEqual(extract_json('```json\n{"a": 1}\n```'), {"a": 1})


class ParserTests(unittest.TestCase):
    def test_llm_ok(self):
        llm = FakeLLM(llm_json(days=2, budget_rub=10000, start_hub_id="p01"))
        r = parse_request("текст", DATA, llm)
        self.assertEqual((r.source, r.status, llm.calls), ("llm", "ok", 1))

    def test_missing_asks_one_question(self):
        r = parse_request("текст", DATA, FakeLLM(llm_json(days=2)))
        self.assertEqual(r.missing_fields, ["budget_rub", "start_hub_id"])
        self.assertIn("бюджет", r.question)
        self.assertIn("откуда", r.question)

    def test_retry_on_invalid(self):
        llm = FakeLLM(llm_json(days=2, budget_rub=100, start_hub_id="p99"),
                      llm_json(days=2, budget_rub=100, start_hub_id="p01"))
        r = parse_request("текст", DATA, llm)
        self.assertEqual((llm.calls, r.status, r.request["start_hub_id"]), (2, "ok", "p01"))

    def test_invalid_after_retry_becomes_question(self):
        llm = FakeLLM(llm_json(days=2, budget_rub=100, start_hub_id="p99"))
        r = parse_request("текст", DATA, llm)
        self.assertEqual((llm.calls, r.missing_fields), (2, ["start_hub_id"]))

    def test_default_values_without_evidence_dropped(self):
        llm = FakeLLM(llm_json(days=1, budget_rub=3000, start_hub_id="p01", people=1,
                               transport="car", return_to_hub=True))
        r = parse_request("Один день, Магас, 3000 рублей", DATA, llm)
        for f in ("people", "transport", "return_to_hub"):
            self.assertNotIn(f, r.request)

    def test_default_value_kept_when_said(self):
        llm = FakeLLM(llm_json(days=1, budget_rub=3000, start_hub_id="p01", transport="car"))
        r = parse_request("Один день, Магас, 3000 рублей, на машине", DATA, llm)
        self.assertEqual(r.request["transport"], "car")

    def test_guard_can_be_disabled(self):
        llm = FakeLLM(llm_json(days=1, budget_rub=3000, start_hub_id="p01", people=1))
        r = parse_request("Один день, Магас, 3000 рублей", DATA, llm, guard_defaults=False)
        self.assertEqual(r.request["people"], 1)

    def test_fallback_on_llm_error(self):
        r = parse_request("2 дня из Магаса, 5000 руб", DATA, FakeLLM(LLMError("нет сети")))
        self.assertEqual((r.source, r.status), ("rules", "ok"))

    def test_fallback_on_garbage(self):
        r = parse_request("2 дня из Магаса, 5000 руб", DATA, FakeLLM("извините, не могу"))
        self.assertEqual(r.source, "rules")

    def test_no_client_uses_rules(self):
        self.assertEqual(parse_request("3 дня из Назрани, 9000", DATA).request["start_hub_id"], "p02")


class NarratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resp = plan({"days": 2, "budget_rub": 10000, "people": 2, "month": 7,
                         "interests": ["горы", "башни"], "has_permit": True,
                         "start_hub_id": "p01"}, DATA)

    def test_template_passes_own_check(self):
        self.assertEqual(check_text(template_text(self.resp), self.resp, DATA), [])

    def test_invented_number_rejected(self):
        bad = template_text(self.resp) + " Всего 777 ₽."
        self.assertTrue(any("777" in p for p in check_text(bad, self.resp, DATA)))

    def test_invented_place_rejected(self):
        bad = template_text(self.resp) + " Ещё загляните в «Эльбрус»."
        self.assertTrue(any("Эльбрус" in p for p in check_text(bad, self.resp, DATA)))

    def test_real_place_from_other_route_rejected(self):
        resp = plan({"days": 1, "budget_rub": 3000, "month": 7, "interests": ["музей"],
                     "start_hub_id": "p02"}, DATA)
        bad = template_text(resp) + " Рядом ещё Ляжгинский водопад."
        self.assertTrue(any("Ляжгин" in p for p in check_text(bad, resp, DATA)))

    def test_missing_place_rejected(self):
        self.assertTrue(check_text("Съездите куда-нибудь.", self.resp, DATA))

    def test_llm_good_text_used(self):
        llm = FakeLLM(template_text(self.resp))
        out = narrate(self.resp, DATA, llm)
        self.assertEqual((out.source, llm.calls), ("llm", 1))

    def test_llm_bad_then_good(self):
        llm = FakeLLM(template_text(self.resp) + " Цена 777 ₽.", template_text(self.resp))
        out = narrate(self.resp, DATA, llm)
        self.assertEqual((out.source, llm.calls), ("llm", 2))

    def test_llm_always_bad_falls_back_to_template(self):
        out = narrate(self.resp, DATA, FakeLLM("Всё стоит 777 ₽."))
        self.assertEqual(out.source, "template")
        self.assertTrue(out.problems)

    def test_llm_down_falls_back(self):
        out = narrate(self.resp, DATA, FakeLLM(LLMError("лимит")))
        self.assertEqual(out.source, "template")

    def test_question_and_no_route(self):
        self.assertEqual(narrate(plan({"days": 2}, DATA), DATA).source, "question")
        nr = plan({"days": 1, "budget_rub": 1, "start_hub_id": "p01", "month": 7}, DATA)
        self.assertEqual(nr["status"], "no_route")
        self.assertIn("Попробуйте", narrate(nr, DATA).text)


if __name__ == "__main__":
    unittest.main()
