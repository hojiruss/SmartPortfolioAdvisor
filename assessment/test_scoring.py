from django.test import SimpleTestCase

from assessment.scoring import (
    ORDER, base_score, compute_risk_score, level_from_behavioral_score, profile_for_score)


class RiskScoreFormulaTests(SimpleTestCase):
    def test_documented_examples(self):
        cases = [
            (13, 'LOW', 34),
            (14, 'MEDIUM', 36),
            (22, 'MEDIUM', 64),
            (23, 'HIGH', 66),
            (29, 'LOW', 34),      # توان مالی پایین
            (29, 'MEDIUM', 64),   # توان مالی متوسط
            (23, 'MEDIUM', 64),   # کنترل رفتاری
        ]
        for behavioral, final_level, expected in cases:
            with self.subTest(behavioral=behavioral, final_level=final_level):
                self.assertEqual(compute_risk_score(final_level, behavioral), expected)

    def test_edges_of_the_scale(self):
        self.assertEqual(compute_risk_score('LOW', 6), 0)
        self.assertEqual(compute_risk_score('HIGH', 29), 100)

    def test_base_score_never_decreases(self):
        values = [base_score(b) for b in range(6, 30)]
        self.assertEqual(values, sorted(values))

    def test_score_always_in_range_and_inside_the_final_level_group(self):
        for behavioral in range(6, 30):
            behavioral_level = level_from_behavioral_score(behavioral)
            for final_level in ORDER:
                if ORDER[final_level] > ORDER[behavioral_level]:
                    continue  # سطح نهایی هیچ‌وقت بالاتر از سطح رفتاری نیست
                score = compute_risk_score(final_level, behavioral)
                with self.subTest(behavioral=behavioral, final_level=final_level):
                    self.assertTrue(0 <= score <= 100)
                    self.assertEqual(profile_for_score(score), final_level)