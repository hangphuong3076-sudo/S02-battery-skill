"""Independent, tiny local smoke; not official assessment cases."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.figure import Figure

spec = importlib.util.spec_from_file_location("battery_plot", Path(__file__).parents[1] / "scripts" / "battery_plot.py")
battery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(battery)


class BatterySmoke(unittest.TestCase):
    def test_independent_tiny_fixture_and_real_exports(self):
        # Charge 2 mAh, discharge 1.8 then 0.9 mAh; analytic slopes +2 and -1.8/-0.9.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = []
            for cycle, discharge, current in ((1, 1.8, 2), (2, .9, 4)):
                for state, endpoint, voltages, sign in (("charge", 2, (3, 3.5, 4), 1),
                                                          ("discharge", discharge, (4, 3.5, 3), -1)):
                    rows.extend([cycle, state, v, sign * current, endpoint * i / 2]
                                for i, v in enumerate(voltages))
            table = {"columns": ["Cycle", "State", "Voltage(V)", "Current(mA)", "Capacity(mAh)"], "rows": rows}
            (root / "data.csv").write_text(
                ",".join(table["columns"]) + "\n" + "\n".join(",".join(map(str, r)) for r in rows), encoding="utf-8")
            case = {"case_id": "local-smoke", "data_file": "data.csv", "selected_cycles": [1, 2, 50],
                    "dq_dv": {"grid_points": 101, "window": 5},
                    "output_contract": {"dpi": 80, "width": 560, "height": 360}}
            (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
            observed = []
            savefig = Figure.savefig
            def capture(fig, target, **kwargs):
                if Path(target).stem == "retention_ce":
                    self.assertEqual(len(fig.axes), 2)
                    self.assertEqual(fig.axes[1].get_ylabel(), "Coulombic efficiency (%)")
                    np.testing.assert_allclose(fig.axes[1].lines[0].get_ydata(), [90, 45])
                    observed.append(True)
                self.assertAlmostEqual(fig.get_figwidth(), 7)
                return savefig(fig, target, **kwargs)
            with patch.object(Figure, "savefig", capture):
                result = battery.run(root / "case.json", root / "out")
            a = result["analysis"]
            self.assertEqual(len(result["artifacts"]), 8)
            self.assertEqual(len(observed), 2)
            self.assertEqual(a["reference_cycle"], 1)
            self.assertEqual(a["capacity_unit"], "mAh")
            np.testing.assert_allclose([c["charge_capacity"] for c in a["cycles"]], [2, 2])
            np.testing.assert_allclose([c["discharge_capacity"] for c in a["cycles"]], [1.8, .9])
            np.testing.assert_allclose([c["retention_pct"] for c in a["cycles"]], [100, 50])
            self.assertTrue(any("selected_cycle_absent: 50" in w for w in a["warnings"]))
            self.assertEqual([s["current_ma"] for s in a["rate_stages"]], [2, 4])
            for curve in a["dq_dv"]:
                slope = 2 if curve["branch"] == "charge" else -1.8 if curve["cycle"] == 1 else -.9
                np.testing.assert_allclose(curve["dq_dv"][5:-5], slope, rtol=1e-10, atol=1e-10)
            for artifact in result["artifacts"]:
                path = root / "out" / artifact["path"]
                if path.suffix == ".png":
                    self.assertTrue(path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                else:
                    self.assertIn("<text", path.read_text(encoding="utf-8"))
            json.loads((root / "out" / "result.json").read_text(encoding="utf-8"))

    def test_capacity_reset_specific_units_integration_and_missing_branch(self):
        table = {"columns": ["Cycle", "State", "Voltage(V)", "Capacity(mAh)"],
                 "rows": [[1, "discharge", v, q] for v, q in zip((4, 3.9, 3.8, 3.7, 3.6), (5, 6, 0, 1, 2))]}
        a = battery.analyze(table, active_mass_mg=10, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["discharge_capacity"], 300)
        self.assertIsNone(a["cycles"][0]["charge_capacity"])
        self.assertIsNone(a["cycles"][0]["coulombic_efficiency_pct"])
        self.assertEqual(a["capacity_unit"], "mAh g⁻¹")
        integrated = {"columns": ["State", "Voltage(mV)", "Current(A)", "Time(s)"],
                      "rows": [["charge", 3000, .001, 0], ["charge", 3500, .001, 1800],
                               ["charge", 4000, .001, 3600], ["discharge", 4000, -.001, 3600],
                               ["discharge", 3500, -.001, 5400], ["discharge", 3000, -.001, 7200]]}
        a = battery.analyze(integrated, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["charge_capacity"], 1)
        self.assertEqual(a["cycles"][0]["discharge_capacity"], 1)
        self.assertEqual(a["cycles"][0]["coulombic_efficiency_pct"], 100)
        self.assertEqual(a["voltage_capacity"][0]["voltage_v"], [3, 3.5, 4])
        separate = {"columns": ["Cycle", "State", "Voltage(V)", "Charge Capacity(mAh)", "Discharge Capacity(mAh)"],
                    "rows": [[1, "charge", 3, 0, 0], [1, "charge", 4, 2, 0],
                             [1, "discharge", 4, 2, 0], [1, "discharge", 3, 2, 1.5]]}
        a = battery.analyze(separate, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["coulombic_efficiency_pct"], 75)
        separate["columns"].pop(1)
        for row in separate["rows"]:
            row.pop(1)
        a = battery.analyze(separate, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["coulombic_efficiency_pct"], 75)

    def test_ambiguous_roles_and_invalid_parameters_fail(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous voltage"):
            battery.normalize_table({"columns": ["Voltage(V)", "Voltage(mV)"], "rows": []})
        with self.assertRaisesRegex(ValueError, "positive odd"):
            battery.analyze({"columns": ["Voltage(V)"], "rows": []}, dq_dv={"window": 4})


if __name__ == "__main__":
    unittest.main()
