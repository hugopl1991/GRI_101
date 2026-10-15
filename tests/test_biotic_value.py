import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.bvalue.biotic_value import (
    apply_condition,
    apply_rad_value,
    load_biotic_coefficients,
    map_biotic_value,
)


class BioticValueTests(unittest.TestCase):
    def test_loads_missing_bv_as_unmapped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            table_path = Path(temp_dir) / "bv.csv"
            pd.DataFrame(
                {"id_class": [3, 49, 50, 75, 4], "bv": [0.0, None, "None", "", 1.0]}
            ).to_csv(table_path, index=False, sep=";")

            self.assertEqual(
                load_biotic_coefficients(str(table_path)),
                {3: 0.0, 4: 1.0},
            )

    def test_maps_missing_classes_and_zero_to_nodata(self):
        bv, valid = map_biotic_value(
            np.array([[3, 49, 0, 4]]),
            {3: 0.0, 4: 1.0},
            lulc_nodata=None,
            nodata_bv=0,
            max_value=100,
            min_value=1,
        )

        np.testing.assert_array_equal(valid, [[True, False, False, True]])
        np.testing.assert_array_equal(bv, [[1, 0, 0, 100]])
        self.assertEqual(bv.dtype, np.int8)

    def test_int8_product_preserves_valid_pixels_and_reclassifies_rad(self):
        bv = np.array([[50, 80, 30, 40, 60, 70]], dtype=np.int8)
        valid = np.array([[True, True, True, True, True, False]])
        condition = np.array([[50, 100, 0, 0, 0, 50]])

        final = apply_condition(
            bv,
            condition,
            valid=valid,
            condition_nodata=0,
            condition_scale=100,
            nodata_bv=0,
            min_value=1,
            max_value=100,
        )
        final = apply_rad_value(
            final,
            np.array([[True, False, False, False, True, True]]),
            rad_value=20.83,
            min_value=1,
            max_value=100,
        )

        np.testing.assert_array_equal(final, [[21, 80, 30, 40, 21, 21]])
        self.assertEqual(final.dtype, np.int8)
        self.assertTrue(np.all(final[valid] >= 1))

    def test_rounds_product_and_keeps_minimum_valid_value_above_nodata(self):
        result = apply_condition(
            np.array([[50, 1]], dtype=np.int8),
            np.array([[33, 1]], dtype=np.uint8),
            valid=np.array([[True, True]]),
            condition_nodata=0,
            condition_scale=100,
            nodata_bv=0,
            min_value=1,
            max_value=100,
        )

        np.testing.assert_array_equal(result, [[17, 1]])


if __name__ == "__main__":
    unittest.main()
