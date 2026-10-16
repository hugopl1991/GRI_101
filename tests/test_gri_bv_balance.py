import unittest

import pandas as pd

from shared.utils_gri import calcular_balanco_bv


class BioticValueBalanceTests(unittest.TestCase):
    def test_matches_natural_balance_layout_and_sums_transitions(self):
        fuca = pd.DataFrame(
            {
                "OpUnit": ["UA", "UA", "UA", "UA"],
                "ReIBGE": ["Floresta", "Floresta", "Savana", "Savana"],
                "Soma_BV_base_2020": [20, 40, 0, 10],
                "Soma_BV_end_2024": [30, 0, 50, 15],
            }
        )
        anthropic_base = pd.Series([False, False, True, True])
        anthropic_end = pd.Series([False, True, False, True])

        result = calcular_balanco_bv(
            fuca, anthropic_base, anthropic_end, 2020, 2024
        ).set_index("Classe")

        self.assertEqual(
            list(result.columns),
            [
                "OpUnit",
                "BV_2020",
                "Ganho",
                "Ganho_pct",
                "Perda",
                "Perda_pct",
                "BV_2024",
            ],
        )
        self.assertEqual(result.loc["Floresta", "BV_2020"], 60)
        self.assertEqual(result.loc["Floresta", "BV_2024"], 30)
        self.assertEqual(result.loc["Floresta", "Ganho"], 10)
        self.assertEqual(result.loc["Floresta", "Perda"], 40)
        self.assertEqual(result.loc["Savana", "Ganho"], 50)
        self.assertEqual(result.loc["Antrópico", "BV_2020"], 10)
        self.assertEqual(result.loc["Antrópico", "BV_2024"], 15)
        self.assertEqual(result.loc["Total", "BV_2020"], 70)
        self.assertEqual(result.loc["Total", "BV_2024"], 95)
        self.assertTrue(
            (
                result.loc[["Floresta", "Savana"], "BV_2024"]
                == result.loc[["Floresta", "Savana"], "BV_2020"]
                + result.loc[["Floresta", "Savana"], "Ganho"]
                - result.loc[["Floresta", "Savana"], "Perda"]
            ).all()
        )
        self.assertEqual(result.loc["Antrópico", "Ganho"], 0)
        self.assertEqual(result.loc["Antrópico", "Perda"], 0)

    def test_requires_bv_columns(self):
        fuca = pd.DataFrame({"OpUnit": ["UA"], "ReIBGE": ["Floresta"]})

        with self.assertRaisesRegex(ValueError, "Soma_BV_base_2020"):
            calcular_balanco_bv(
                fuca,
                pd.Series([False]),
                pd.Series([False]),
                2020,
                2024,
            )


if __name__ == "__main__":
    unittest.main()
