"""WS1 metric functions (design 2.4, 2.8 first bullet): synthetic positive and negative cases, offline, no I/O."""
from decimal import Decimal
from fractions import Fraction
import unittest

from graph_builder.corpus import eval_metrics as em

CFG = dict(em.DEFAULT_CONFIG)
VI = dict(em.DEFAULT_CONFIG, number_locale="vi")


class NumberParsingTests(unittest.TestCase):
    def value(self, text, cfg=CFG):
        number = em.parse_number(text, cfg)
        return None if number is None else number.value

    def test_grouping_and_decimals_en(self):
        self.assertEqual(self.value("1,714,090"), Decimal("1714090"))
        self.assertEqual(self.value("8.0"), Decimal("8.0"))
        self.assertEqual(em.parse_number("8.000", CFG).decimals, 3)
        self.assertEqual(em.parse_number("8.0", CFG).decimals, 1)
        self.assertEqual(self.value(".5"), Decimal("0.5"))

    def test_grouping_and_decimals_vi(self):
        self.assertEqual(self.value("1.714.090", VI), Decimal("1714090"))
        self.assertEqual(self.value("8,5", VI), Decimal("8.5"))
        self.assertEqual(self.value("1.500", VI), Decimal("1500"))
        self.assertEqual(self.value("1.500", CFG), Decimal("1.500"))

    def test_currency_magnitude_and_qualifiers(self):
        for text, expected in [("$1,250", "1250"), ("US$ 5", "5"), (">$100K", "100000"), ("$2M", "2000000"),
                               ("~$20K", "20000")]:
            self.assertEqual(self.value(text), Decimal(expected), text)
        self.assertEqual(em.parse_number(">$100K", CFG).qualifier, ">")
        self.assertEqual(em.parse_number(">$100K", CFG).decimals, 0)
        self.assertIsNone(em.parse_number("100K", CFG))  # K/M only after a currency amount
        self.assertEqual(em.parse_number("<5", CFG).qualifier, "<")

    def test_units_signs_and_parentheses(self):
        self.assertEqual(em.parse_number("41.90 %", CFG).unit, "%")
        self.assertEqual(em.parse_number("41.90%", CFG).unit, "%")
        self.assertEqual(em.parse_number("8.6 ppg", CFG).unit, "ppg")
        self.assertEqual(em.parse_number("16\"", CFG).unit, "in")
        self.assertEqual(em.parse_number("12 ins", CFG).unit, "in")
        self.assertIsNone(em.parse_number("8.6 p pg", CFG))  # a unit must be one configured alias
        self.assertEqual(self.value("(1,234)"), Decimal("-1234"))
        self.assertEqual(self.value("\u22125.5"), Decimal("-5.5"))  # U+2212 minus
        self.assertEqual(self.value("+3"), Decimal("3"))

    def test_non_numbers_are_text(self):
        for text in ["(ins): 8.800", "7 / 10", "01/06/21", "---", "12:30", "", "K-55", "0/0", "abc"]:
            self.assertIsNone(em.parse_number(text, CFG), text)

    def test_unknown_locale_is_an_error(self):
        with self.assertRaises(ValueError):
            em.parse_number("1", dict(CFG, number_locale="fr"))


class CompareNumberTests(unittest.TestCase):
    def outcome(self, gold, pred):
        return em.compare_number(em.parse_number(gold, CFG), em.parse_number(pred, CFG))

    def test_zero_to_eight_is_value_mismatch(self):
        self.assertEqual(self.outcome("0.0", "8.0"), "value_mismatch")

    def test_outcomes(self):
        self.assertEqual(self.outcome("8.0", "8.000"), "precision_mismatch")
        self.assertEqual(self.outcome("1,714,090", "1714090"), "exact")
        self.assertEqual(self.outcome("1,714,090", "1,714,000"), "value_mismatch")
        self.assertEqual(self.outcome(">$100K", "$100K"), "qualifier_mismatch")
        self.assertEqual(self.outcome("16\"", "16 in"), "exact")  # alias equality
        self.assertEqual(self.outcome("16 ft", "16 m"), "unit_mismatch")
        self.assertEqual(self.outcome("16", "16 ft"), "unit_mismatch")  # pred has a unit gold lacks
        self.assertEqual(em.compare_number(em.parse_number("5", CFG), None), "pred_not_numeric")

    def test_first_outcome_wins(self):
        self.assertEqual(self.outcome("8.0 ft", "9.00 m"), "value_mismatch")


class TableTests(unittest.TestCase):
    GOLD = {"header_rows": 2, "num_rows": 4, "num_cols": 3,
            "grid": [["Depth", "Coordinates", ""], ["MD (ft)", "N-S", "E-W"], ["100", "1.5", "0.0"],
                     ["200", "2.5", "1.0"]]}

    def test_exact_table(self):
        result = em.table_scores(self.GOLD, {"grid": self.GOLD["grid"], "header_rows": 2}, CFG)
        self.assertTrue(result["dimension"]["exact"])
        self.assertEqual(result["header_alignment"]["value"], 1)
        self.assertEqual(result["numeric"]["exact"]["value"], 1)
        self.assertEqual(result["cell_token_f1"]["value"], 1)
        self.assertEqual(result["record_drop"]["numerator"], 0)

    def test_stacked_header_and_missing_column(self):
        pred = {"grid": [["Depth MD (ft)", "Coordinates N-S"], ["100", "1.5"], ["200", "2.5"]], "header_rows": 1}
        result = em.table_scores(self.GOLD, pred, CFG)
        self.assertFalse(result["dimension"]["exact"])
        self.assertEqual(result["header_alignment"]["numerator"], 2)  # E-W column missing
        self.assertEqual(result["header_alignment"]["denominator"], 3)
        self.assertEqual(result["numeric"]["outcomes"]["missing"], 2)

    def test_zero_to_eight_in_a_table(self):
        grid = [row[:] for row in self.GOLD["grid"]]
        grid[2][2] = "8.0"
        result = em.table_scores(self.GOLD, {"grid": grid, "header_rows": 2}, CFG)
        self.assertEqual(result["numeric"]["outcomes"]["value_mismatch"], 1)
        self.assertEqual(result["numeric"]["non_exact"][0]["outcome"], "value_mismatch")
        self.assertEqual((result["numeric"]["non_exact"][0]["row"], result["numeric"]["non_exact"][0]["col"]), (2, 2))

    def test_not_found_and_empty_token_sides(self):
        result = em.table_scores(self.GOLD, None, CFG)
        self.assertFalse(result["found"])
        self.assertEqual(result["record_drop"]["numerator"], 2)
        empty = {"header_rows": 1, "num_rows": 2, "num_cols": 1, "grid": [["A"], [""]]}
        tokens = em.table_scores(empty, {"grid": [["A"], [""]], "header_rows": 1}, CFG)["cell_token_f1"]
        self.assertIsNone(tokens["value"])
        self.assertEqual(tokens["reason"], "no_tokens")
        self.assertEqual(em.token_f1(0, 4, 0)["value"], 0)

    def test_no_gold_header(self):
        gold = {"header_rows": 0, "num_rows": 1, "num_cols": 1, "grid": [["x"]]}
        result = em.table_scores(gold, {"grid": [["x"]], "header_rows": 0}, CFG)
        self.assertIsNone(result["header_alignment"]["value"])
        self.assertEqual(result["header_alignment"]["reason"], "no_gold_header")

    def test_record_drop_multiset(self):
        result = em.record_drop_rate([["A", "1"], ["A", "2"], ["B", "3"], ["", ""]], [["a", "1"], ["B", "9"]])
        self.assertEqual((result["numerator"], result["denominator"]), (1, 3))


class RestrictionTests(unittest.TestCase):
    TABLE = {"header_rows": 1, "grid": [["H1", "H2"], ["a", "1"], ["b", "2"], ["c", "3"]],
             "parts": [{"page": 1, "row_start": 0, "row_end": 3}, {"page": 2, "row_start": 3, "row_end": 4}]}

    def test_gold_on_page_one_only(self):
        rows, used = em.restrict_rows(self.TABLE, [1])
        self.assertEqual(rows, [["H1", "H2"], ["a", "1"], ["b", "2"]])  # header counted once
        self.assertEqual(used, [1])

    def test_gold_on_page_two_only(self):
        rows, used = em.restrict_rows(self.TABLE, [2])
        self.assertEqual(rows, [["H1", "H2"], ["c", "3"]])
        self.assertEqual(used, [2])


class FormTests(unittest.TestCase):
    def test_exact_vs_normalised_and_precision(self):
        gold = [{"key": "Well ID:", "value": "AK-3"}, {"key": "Rig:", "value": "Major LF90"}]
        pred = [{"key": "Well ID", "value": "ak-3"}, {"key": "Rig:", "value": "Major LF90"}, {"key": "Extra:", "value": "x"}]
        partial = em.kv_scores(gold, pred, complete=False)
        self.assertEqual(partial["exact"]["matched"], 1)
        self.assertEqual(partial["normalised"]["matched"], 2)
        self.assertEqual(partial["exact"]["precision"]["denominator"], 2)  # only keys that occur in gold
        complete = em.kv_scores(gold, pred, complete=True)
        self.assertEqual(complete["exact"]["precision"]["denominator"], 3)

    def test_repeated_keys_by_occurrence(self):
        gold = [{"key": "AFE No.", "value": "01"}, {"key": "AFE No.", "value": "02"}]
        swapped = [{"key": "AFE No.", "value": "02"}, {"key": "AFE No.", "value": "01"}]
        self.assertEqual(em.kv_scores(gold, swapped, complete=False)["exact"]["matched"], 0)

    def test_blank_filled_dropped_and_masks(self):
        gold = [{"key": "A:", "value": ""}, {"key": "B:", "value": "5"}, {"key": "C:", "value": "---", "masked": True},
                {"key": "D:", "value": "---", "masked": True}, {"key": "E:", "value": "1,250"}]
        pred = [{"key": "A:", "value": "7"}, {"key": "B:", "value": ""}, {"key": "C:", "value": "---"},
                {"key": "D:", "value": "1,250"}, {"key": "E:", "value": "1250"}]
        result = em.kv_scores(gold, pred, complete=False)
        outcomes = [p["outcome"] for p in result["pairs"]]
        self.assertEqual(outcomes, ["blank_filled", "value_dropped", "masked_ok", "mask_lost", "normalised"])
        self.assertEqual(result["blank_filled"], 1)

    def test_no_matches(self):
        result = em.kv_scores([{"key": "A", "value": "1"}], [], complete=False)
        self.assertIsNone(result["exact"]["f1"]["value"])


class KeyedCellTests(unittest.TestCase):
    TABLE = {"header_rows": 1, "grid": [["AFE No", "AFE Amount", "% Spent"], ["01", "1,714,090", "39.40 %"],
                                         ["Totals", "---", "---"]]}

    def test_outcomes(self):
        cells = [{"row_key": "01", "column": "AFE Amount", "value": "1,714,090"},
                 {"row_key": "01", "column": "% Spent", "value": "41.90 %"},
                 {"row_key": "02", "column": "AFE Amount", "value": "1"},
                 {"row_key": "01", "column": "Well Mud", "value": "0"},
                 {"row_key": "Totals", "column": "AFE Amount", "value": "---", "masked": True},
                 {"row_key": "01", "column": "AFE Amount", "value": "---", "masked": True},
                 {"row_key": "01", "column": "AFE No", "value": "01", "column_index": 0}]
        result = em.keyed_cell_scores(cells, [self.TABLE], CFG)
        self.assertEqual([c["outcome"] for c in result["cells"]],
                         ["exact", "value_mismatch", "row_not_found", "column_not_found", "masked_ok", "mask_lost",
                          "exact"])

    def test_column_index_by_position(self):
        cells = [{"row_key": "01", "column": "printed elsewhere", "value": "39.40 %", "column_index": 2}]
        self.assertEqual(em.keyed_cell_scores(cells, [self.TABLE], CFG)["cells"][0]["outcome"], "exact")

    def test_text_mismatch(self):
        cells = [{"row_key": "Totals", "column": "AFE Amount", "value": "n.a."}]
        self.assertEqual(em.keyed_cell_scores(cells, [self.TABLE], CFG)["cells"][0]["outcome"], "text_mismatch")


class PhraseCompletenessTriageTests(unittest.TestCase):
    def test_phrase_recall(self):
        result = em.phrase_recall(["Well ID: AK-3", "Report No: 9"], "daily report\nwell id : ak-3")
        self.assertEqual((result["numerator"], result["denominator"]), (1, 2))
        self.assertEqual(result["missing"], ["Report No: 9"])
        self.assertIsNone(em.phrase_recall([], "x")["value"])

    def test_completeness(self):
        files = [{"file_id": "f1", "page_count": 3}]
        pages = [{"file_id": "f1", "page": 1}, {"file_id": "f1", "page": 2}]
        chunks = [{"file_id": "f1", "pages": [1]}]
        unknown = em.completeness(files, pages, chunks, None)
        self.assertEqual(unknown["page_count_gap"], 1)
        self.assertIsNone(unknown["silent_empty_pages"])
        self.assertEqual(unknown["silent_page_drop_rate"]["reason"], "explanation_not_evaluated")
        explained = em.completeness(files, pages, chunks, {("f1", 2): "raw_text_layer_words:0<5"})
        self.assertEqual(explained["silent_empty_pages"], 0)
        silent = em.completeness(files, pages, chunks, {("f1", 2): None})
        self.assertEqual(silent["silent_page_drop_rate"]["value"], Fraction(1, 2))

    def test_triage_zero_denominators(self):
        result = em.triage([(False, False), (False, False)])
        self.assertIsNone(result["precision"]["value"])
        self.assertEqual(result["precision"]["reason"], "no_flagged_cases")
        self.assertEqual(result["recall"]["reason"], "no_defective_cases")
        mixed = em.triage([(True, True), (True, False), (False, True), (False, False)])
        self.assertEqual((mixed["TP"], mixed["FN"], mixed["FP"], mixed["TN"]), (1, 1, 1, 1))
        self.assertEqual(mixed["precision"]["value"], Fraction(1, 2))


class KappaTests(unittest.TestCase):
    def test_no_items(self):
        self.assertEqual(em.cohen_kappa([])["reason"], "no_items")
        all_abstained = em.cohen_kappa([(True, None), (False, None)])
        self.assertEqual((all_abstained["reason"], all_abstained["abstained"]), ("no_items", 2))

    def test_degenerate_single_category(self):
        result = em.cohen_kappa([(True, True), (True, True)])
        self.assertIsNone(result["kappa"])
        self.assertEqual(result["reason"], "degenerate_single_category")
        self.assertEqual(result["p_o"], 1)

    def test_one_constant_rater(self):
        result = em.cohen_kappa([(True, True), (False, True), (True, True), (False, True)])
        self.assertEqual(result["kappa"], 0)

    def test_perfect_and_systematic_disagreement(self):
        self.assertEqual(em.cohen_kappa([(True, True), (False, False)])["kappa"], 1)
        self.assertEqual(em.cohen_kappa([(True, False), (False, True)])["kappa"], -1)  # never clipped

    def test_abstentions_removed_first(self):
        result = em.cohen_kappa([(True, True), (False, False), (True, None)])
        self.assertEqual((result["n"], result["abstained"], result["kappa"]), (2, 1, 1))

    def test_hand_computed_example(self):
        # a=20 both defective, b=5 gold yes judge no, c=10 gold no judge yes, d=15 both ok; n=50
        pairs = [(True, True)] * 20 + [(True, False)] * 5 + [(False, True)] * 10 + [(False, False)] * 15
        result = em.cohen_kappa(pairs)
        self.assertEqual(result["p_o"], Fraction(35, 50))
        self.assertEqual(result["p_e"], Fraction(25, 50) * Fraction(30, 50) + Fraction(25, 50) * Fraction(20, 50))
        self.assertEqual(result["kappa"], Fraction(2, 5))
        calibration = em.binary_calibration(pairs)
        self.assertEqual(calibration["precision"]["value"], Fraction(20, 30))
        self.assertEqual(calibration["recall"]["value"], Fraction(20, 25))


class IntervalTests(unittest.TestCase):
    def test_wilson(self):
        zero = em.wilson(0, 10)
        self.assertEqual(zero["low"], 0.0)
        self.assertAlmostEqual(zero["high"], 0.2775, places=4)
        full = em.wilson(10, 10)
        self.assertEqual(full["high"], 1.0)
        self.assertAlmostEqual(full["low"], 0.7225, places=4)
        self.assertEqual(em.wilson(0, 0)["reason"], "no_items")

    def test_rogan_gladen_guard(self):
        self.assertEqual(em.rogan_gladen(0.2, 0.5, 0.5, 0.1)["reason"], "judge_not_calibrated")
        self.assertEqual(em.rogan_gladen(0.2, 0.9, 0.9, None)["reason"], "judge_not_calibrated")
        self.assertAlmostEqual(float(em.rogan_gladen(0.2, 0.9, 0.9, 0.5)["value"]), 0.125)
        self.assertEqual(em.rogan_gladen(0.01, 0.9, 0.9, 0.5)["value"], 0)  # clipped


class NormalisationTests(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(em.norm_text(" a\u00a0\u2013 b \n"), "a - b")
        self.assertEqual(em.norm_loose("Well ID :"), "well id")
        self.assertEqual(em.norm_loose("1 , 2"), "1, 2")
        self.assertEqual(em.tokens("Daily Cost / Mud ($): 675,276 / 0"), ["daily", "cost", "mud", "675,276", "0"])


if __name__ == "__main__":
    unittest.main()
