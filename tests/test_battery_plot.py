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
    def test_csv_text_ids_and_missing_measurements(self):
        for identifier in ("01", "NA"):
            raw = ("Sample,Cycle,State,Capacity(mAh),Voltage(V)\n"
                   f"{identifier},1,charge,0,3\n{identifier},1,charge,1,NA\n"
                   "1,1,charge,0,3\n1,1,charge,10,4\n").encode()
            with self.subTest(identifier=identifier), patch.object(Path, "read_bytes", return_value=raw):
                table = battery.read_table(Path("memory.csv"))
                self.assertEqual(table["rows"][0][0], identifier)
                with self.assertRaisesRegex(ValueError, "Multiple samples.*split"):
                    battery.analyze(table)
                table["rows"] = table["rows"][:2]
                a = battery.analyze(table, selected_cycles=[1])
                self.assertEqual(a["cycles"][0]["charge_capacity"], 1)
                self.assertEqual(a["voltage_capacity"][0]["voltage_v"], [3])

    def test_zero_current_boundary_and_state_priority(self):
        table = {"columns": ["Cycle", "Current(mA)", "Charge Capacity(mAh)", "Voltage(V)"],
                 "rows": [[1, i, q, v] for i, q, v in
                          [(1, 0, 3), (1, 1, 3.1), (0, 1, 3.2), (1, 2, 3.3), (1, 3, 3.4)]]}
        a = battery.analyze(table, selected_cycles=[1])
        self.assertEqual([c["voltage_v"] for c in a["voltage_capacity"]], [[3, 3.1], [3.3, 3.4]])
        table["columns"].append("State")
        for row in table["rows"]:
            row.append("charge")
        a = battery.analyze(table, selected_cycles=[1])
        self.assertEqual(a["voltage_capacity"][0]["voltage_v"], [3, 3.1, 3.2, 3.3, 3.4])
        table["columns"].pop()
        for row in table["rows"]:
            row.pop()
            row[1] = None
        a = battery.analyze(table, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["charge_capacity"], 3)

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
                for axis in fig.axes:
                    self.assertEqual(axis.xaxis.get_tick_params().get("direction"), "in")
                    self.assertEqual(axis.yaxis.get_tick_params().get("direction"), "in")
                    self.assertFalse(axis.xaxis.get_tick_params().get("gridOn", False))
                    self.assertFalse(axis.yaxis.get_tick_params().get("gridOn", False))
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

    def test_explicit_sample_reference_and_efficiency_boundaries(self):
        table = {"columns": ["ID", "Cycle", "State", "Capacity(mAh)"],
                 "rows": [["X", 1, "discharge", 0], ["X", 1, "discharge", 2],
                          ["X", 2, "discharge", 0], ["X", 2, "discharge", 1]]}
        a = battery.analyze(table, column_roles={"sample": "ID"}, reference_cycle=2)
        self.assertEqual([c["retention_pct"] for c in a["cycles"]], [200, 100])
        table["rows"][-1][3] = 0
        a = battery.analyze(table, column_roles={"sample": "ID"}, reference_cycle=2)
        self.assertTrue(all(c["retention_pct"] is None for c in a["cycles"]))
        self.assertTrue(any("reference" in w for w in a["warnings"]))
        with self.assertRaisesRegex(ValueError, "efficiency_ratio"):
            battery.analyze(table, efficiency_ratio="charge/discharge")
        table["rows"][-1][0] = "Y"
        with self.assertRaisesRegex(ValueError, "split"):
            battery.analyze(table, column_roles={"sample": "ID"})

    def test_segmented_counter_and_actual_plot_lines(self):
        table = {"columns": ["Cycle", "State", "Capacity(mAh)", "Voltage(V)", "Step"],
                 "rows": [[1, "charge", q, v, step] for q, v, step in
                          [(0, 3, "CC"), (.5, 3.1, "CC"), (1, 3.2, "CC"),
                           (1.5, 3.3, "CV"), (2, 3.4, "CV"), (2.5, 3.5, "CV")]]}
        a = battery.analyze(table, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["charge_capacity"], 2.5)
        self.assertEqual(len(a["voltage_capacity"]), 2)
        self.assertEqual(len(a["dq_dv"]), 2)
        fig, _ = battery.render("voltage_capacity", a, {})
        try:
            self.assertEqual([list(line.get_xdata()) for line in fig.axes[0].lines],
                             [[0, .5, 1], [1.5, 2, 2.5]])
        finally:
            battery.plt.close(fig)

    def test_ambiguous_roles_and_invalid_parameters_fail(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous voltage"):
            battery.normalize_table({"columns": ["Voltage(V)", "Voltage(mV)"], "rows": []})
        with self.assertRaisesRegex(ValueError, "positive odd"):
            battery.analyze({"columns": ["Voltage(V)"], "rows": []}, dq_dv={"window": 4})

    def test_vendor_preamble_header_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vendor.txt"
            for encoding, delimiter, preamble, columns, mapping in (
                ("utf-8-sig", ",", "Neware export\nDevice: local\n", ["Cycle", "State", "Capacity(mAh)"], None),
                ("utf-8", "\t", "LAND export\nChannel\tlocal\n", ["Loop", "Operation", "Qvalue"],
                 {"cycle": "Loop", "state": "Operation", "capacity": "Qvalue"}),
                ("gb18030", ";", "测试导出\n设备：本地\n", ["循环序号", "状态", "容量(mAh)"], None),
                ("utf-8-sig", "\t", "EC-Lab ASCII FILE\nNb header lines : 3\n", ["Loop", "Operation", "Qvalue"],
                 {"cycle": 0, "state": 1, "capacity": 2}),
            ):
                with self.subTest(encoding=encoding, delimiter=delimiter, preamble=preamble):
                    text = preamble + delimiter.join(columns) + "\n"
                    text += "\n".join(delimiter.join(map(str, r)) for r in
                                       ((1, "charge", 0), (1, "charge", 2), (1, "discharge", 0), (1, "discharge", 1.8)))
                    path.write_text(text, encoding=encoding)
                    table = battery.read_table(path, column_roles=mapping)
                    self.assertEqual(table["columns"], columns)
                    a = battery.analyze(table, column_roles=mapping, units={"capacity": "mAh"}, selected_cycles=[1])
                    self.assertAlmostEqual(a["cycles"][0]["coulombic_efficiency_pct"], 90)

    def test_specific_measured_and_integrated_branches(self):
        table = {"columns": ["Cycle", "State", "Voltage(V)", "Current(mA)", "Time(s)", "Charge Capacity(mAh/g)"],
                 "rows": [[1, "charge", 3, 1, 0, 0], [1, "charge", 3.5, 1, 1800, 50],
                          [1, "charge", 4, 1, 3600, 100], [1, "discharge", 4, -1, 3600, None],
                          [1, "discharge", 3.5, -1, 5400, None], [1, "discharge", 3, -1, 7200, None]]}
        a = battery.analyze(table, active_mass_mg=10, selected_cycles=[1])
        self.assertEqual(a["capacity_unit"], "mAh g⁻¹")
        self.assertEqual(a["cycles"][0]["charge_capacity"], 100)
        self.assertEqual(a["cycles"][0]["discharge_capacity"], 100)
        self.assertEqual(a["cycles"][0]["coulombic_efficiency_pct"], 100)
        discharge = next(c for c in a["voltage_capacity"] if c["branch"] == "discharge")
        self.assertEqual(discharge["capacity"][-1], 100)
        a = battery.analyze(table, selected_cycles=[1])
        self.assertEqual(a["cycles"][0]["charge_capacity"], 100)
        self.assertIsNone(a["cycles"][0]["discharge_capacity"])
        self.assertIsNone(a["cycles"][0]["coulombic_efficiency_pct"])
        self.assertFalse(any(c["branch"] == "discharge" for c in a["voltage_capacity"] + a["dq_dv"]))
        self.assertTrue(any("missing_active_mass" in w and "integrated" in w for w in a["warnings"]))

    def test_numeric_control_mode_and_genuine_state_precedence(self):
        table = {"columns": ["Cycle", "mode", "Voltage(V)", "Current(mA)", "Capacity(mAh)"],
                 "rows": [[1, 1, 3, 1, 0], [1, 1, 4, 1, 2], [1, 1, 4, -1, 0], [1, 1, 3, -1, 1.8]]}
        a = battery.analyze(table, selected_cycles=[1])
        self.assertAlmostEqual(a["cycles"][0]["coulombic_efficiency_pct"], 90)
        self.assertEqual(len(a["rate_stages"]), 1)
        self.assertFalse(any("unrecognized_state" in w for w in a["warnings"]))
        table["columns"].append("State")
        for row, state in zip(table["rows"], ("charge", "charge", "discharge", "discharge")):
            row[3] *= -1
            row.append(state)
        a = battery.analyze(table, selected_cycles=[1])
        self.assertAlmostEqual(a["cycles"][0]["coulombic_efficiency_pct"], 90)

    def test_capacity_only_preserves_analysis_and_exports_empty_voltage_plots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data.csv").write_text("Loop,Qc,Qd\n1,0,0\n1,2,0\n1,2,1.8\n", encoding="utf-8")
            case = {"case_id": "capacity-only-smoke", "data_file": "data.csv", "selected_cycles": [1],
                    "column_roles": {"cycle": "Loop", "charge_capacity": "Qc", "discharge_capacity": "Qd"},
                    "units": {"charge_capacity": "mAh", "discharge_capacity": "mAh"}}
            (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
            observed_empty = []
            savefig = Figure.savefig
            def capture(fig, target, **kwargs):
                if Path(target).stem in ("voltage_capacity", "dq_dv"):
                    self.assertFalse(fig.axes[0].lines)
                    self.assertTrue(any("No usable" in text.get_text() for text in fig.axes[0].texts))
                    observed_empty.append(True)
                return savefig(fig, target, **kwargs)
            with patch.object(Figure, "savefig", capture):
                result = battery.run(root / "case.json", root / "out")
            a = result["analysis"]
            self.assertAlmostEqual(a["cycles"][0]["coulombic_efficiency_pct"], 90)
            self.assertEqual(a["cycles"][0]["retention_pct"], 100)
            self.assertFalse(a["voltage_capacity"])
            self.assertFalse(a["dq_dv"])
            self.assertTrue(any("missing_voltage" in w for w in a["warnings"]))
            self.assertEqual(len(observed_empty), 4)
            self.assertEqual(len(result["artifacts"]), 8)
        generic = {"columns": ["Cycle", "State", "Capacity(mAh)"],
                   "rows": [[1, "charge", 0], [1, "charge", 2], [1, "discharge", 0], [1, "discharge", 1.8]]}
        self.assertAlmostEqual(battery.analyze(generic)["cycles"][0]["coulombic_efficiency_pct"], 90)
        with self.assertRaisesRegex(ValueError, "No battery signals"):
            battery.analyze({"columns": ["Cycle"], "rows": [[1]]})

    def test_signed_counter_rejected_and_decrease_disclosed(self):
        table = {"columns": ["Cycle", "State", "Capacity(mAh)"],
                 "rows": [[1, "discharge", q] for q in (0, -1, -2)]}
        with self.assertRaisesRegex(ValueError, "Negative capacity counter.*adapt"):
            battery.analyze(table)
        table["rows"] = [[1, "charge", q] for q in (0, 1, .99, 2)]
        a = battery.analyze(table)
        self.assertEqual(a["cycles"][0]["charge_capacity"], 3)
        self.assertTrue(any("capacity_reset_or_ambiguity" in w and "noise" in w for w in a["warnings"]))


if __name__ == "__main__":
    unittest.main()
