import csv
import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import plot_cycles


ROOT = Path(__file__).resolve().parents[1]
SVG_NS = "{http://www.w3.org/2000/svg}"


def cycle_rows(cycles=(1, 2, 3)):
    rows = []
    capacities = {1: (2.0, 1.8), 2: (1.8, 1.62), 3: (1.6, 1.44)}
    for cycle in cycles:
        charge, discharge = capacities[cycle]
        for index, (state, voltage, q_charge, q_discharge) in enumerate((
                ("CCCV Chg", 3.0, 0, 0),
                ("CC Chg", 3.6, charge / 2, 0),
                ("CC Chg", 4.2, charge, 0),
                ("CC DChg", 4.2, charge, 0),
                ("Discharge CC", 3.6, charge, discharge / 2),
                ("Discharge CC", 3.0, charge, discharge))):
            current = -1 if any(token in state.casefold() for token in ("dchg", "discharge")) else 1
            rows.append([cycle, index + 1, state, index * 60, voltage, current,
                         q_charge, q_discharge])
    return rows


class PlotCyclesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.csv_path = self.root / "cycles.csv"
        self.config_path = self.root / "config.json"
        self.outdir = self.root / "out"

    def tearDown(self):
        self.temp.cleanup()

    def write_csv(self, header, rows, encoding="utf-8", preamble="", delimiter=","):
        with open(str(self.csv_path), "w", encoding=encoding, newline="") as handle:
            handle.write(preamble)
            writer = csv.writer(handle, delimiter=delimiter)
            writer.writerow(header)
            writer.writerows(rows)
        return self.csv_path

    def run_case(self, config, csv_path=None, outdir=None):
        self.config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        output = outdir or self.outdir
        code = plot_cycles.run(str(csv_path or self.csv_path), str(self.config_path), str(output))
        result_path = Path(output) / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        return code, result, Path(output)

    @staticmethod
    def base_config(**values):
        config = {
            "case_id": "fixture",
            "active_mass": {"value": 10, "unit": "mg"},
            "target_cycles": [1, 2, 3],
            "retention_reference": 1,
            "capacity_type": "discharge",
            "coulombic_efficiency": "discharge/charge",
            "figure_width": {"value": 89, "unit": "mm"},
        }
        config.update(values)
        return config

    def write_standard(self, cycles=(1, 2, 3)):
        header = ["Cycle Index", "Step Index", "Step Type", "Time (s)", "Voltage (V)",
                  "Current (mA)", "Charge Capacity (mAh)", "Discharge Capacity (mAh)"]
        return self.write_csv(header, cycle_rows(cycles))

    def test_mass_variants_capacity_selection_ce_retention_and_contract(self):
        self.write_standard()
        config = self.base_config(
            target_cycles=[1, 3, 99],
            retention_reference="max",
            capacity_type="charge",
            figure_width_mm=89,
            output_contract=["case_id", "custom_metric"],
        )
        config.pop("active_mass")
        config.pop("coulombic_efficiency")
        config["active_material_mass"] = {"value": 0.01, "unit": "g"}
        config["ce_definition"] = "discharge(n)/charge(n+1)"
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "partial")
        self.assertAlmostEqual(result["config_resolved"]["active_mass_g"]["value"], 0.01)
        self.assertEqual(result["config_resolved"]["active_mass_g"]["source"], "config")
        self.assertEqual(result["config_resolved"]["target_cycles"]["value"], [1, 3, 99])
        self.assertEqual(result["config_resolved"]["retention_reference"]["value"], "max")
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "charge", "basis": "specific"})
        self.assertEqual(result["config_resolved"]["capacity_type"]["basis_source"], "default")
        self.assertEqual(result["config_resolved"]["ce_definition"]["value"], "discharge/charge")
        self.assertEqual(result["config_resolved"]["ce_pairing"]["value"]["partner"], "next")
        self.assertEqual(result["config_resolved"]["figure_width_mm"]["value"], 89)
        self.assertEqual(result["target_cycles"], {"requested": [1, 3, 99], "plotted": [1, 3], "missing": [99]})
        self.assertEqual(result["retention"]["reference_cycle"], 1)
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 200.0)
        self.assertAlmostEqual(result["per_cycle"][2]["capacity_retention_percent"], 80.0)
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 100.0)
        self.assertIsNone(result["per_cycle"][-1]["coulombic_efficiency_percent"])
        self.assertIsNone(result["custom_metric"])
        self.assertIn("custom_metric", result["config_unrecognized_keys"])
        self.assertTrue(Path(output, "figure.svg").is_file())
        self.assertTrue(Path(output, "result.json").is_file())
        self.assertFalse(any(path.suffix.lower() == ".png" for path in Path(output).iterdir()))
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"], 2.0)
        source_rows = cycle_rows(cycles=(1,))
        source_charge = [row[6] for row in source_rows
                         if "dchg" not in row[2].casefold() and "discharge" not in row[2].casefold()]
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"],
                               max(source_charge) - min(source_charge))

        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        self.assertAlmostEqual(float(svg.attrib["width"][:-2]), 89.0)
        self.assertEqual(svg.find(".//*[@id='panel-a']").tag, SVG_NS + "g")
        self.assertIsNotNone(svg.find(".//*[@id='panel-b']"))
        self.assertIsNotNone(svg.find(".//*[@id='series-ce']"))
        labels = [node.text or "" for node in svg.iter(SVG_NS + "text")]
        self.assertTrue(any("charge" in label.casefold() or "discharge" in label.casefold() for label in labels))
        self.assertTrue(any("Cycle 99 (no data)" == label for label in labels))
        self.assertTrue(any("mAh g⁻¹" in label for label in labels))
        self.assertTrue(any("Coulombic efficiency (%)" in label for label in labels))
        self.assertTrue(any(label.startswith("Retention at cycle 3: 80.0%") for label in labels))
        self.assertTrue(all(node.tag == SVG_NS + "text" for node in svg.iter() if node.tag.endswith("text")))
        for node in svg.iter(SVG_NS + "text"):
            self.assertGreaterEqual(float(node.attrib["font-size"]), 6 * 25.4 / 72.0 - 0.001)
        self.assertEqual(svg.find(SVG_NS + "title").text, result["case_id"])
        self.assertFalse(any(node.text == result["case_id"] for node in svg.iter(SVG_NS + "text")))
        self.assertLess(float(svg.attrib["height"][:-2]), 89.0 * 1.35)
        panel_a = svg.find(".//*[@id='panel-a']")
        plot_top = float(panel_a.attrib["data-plot-top"])
        legend = svg.find(".//*[@id='legend-panel-a']")
        for node in legend:
            coordinates = ([float(node.attrib["y1"]), float(node.attrib["y2"])]
                           if node.tag == SVG_NS + "line" else [float(node.attrib["y"])])
            self.assertTrue(all(value < plot_top for value in coordinates))
        ticks = [int(node.text) for node in svg.find(".//*[@id='axis-cycle-ticks']").iter(SVG_NS + "text")]
        self.assertTrue(ticks)
        self.assertEqual(ticks, [1, 2, 3])
        capacity_group = svg.find(".//*[@id='series-capacity']")
        capacity_markers = capacity_group.findall(SVG_NS + "circle")
        self.assertEqual(len(capacity_markers), 3)
        for marker, item in zip(capacity_markers, result["per_cycle"]):
            self.assertEqual(marker.attrib["data-cycle"], str(item["cycle"]))
            self.assertAlmostEqual(float(marker.attrib["data-value"]), item["selected_capacity"])
        ce_group = svg.find(".//*[@id='series-ce']")
        ce_markers = ce_group.findall(SVG_NS + "polygon")
        self.assertEqual(len(ce_markers), 2)
        for marker in ce_markers:
            self.assertIn("data-cycle", marker.attrib)
            self.assertIn("data-value", marker.attrib)
            self.assertEqual(marker.attrib["fill"], "#ffffff")
            item = next(item for item in result["per_cycle"]
                        if str(item["cycle"]) == marker.attrib["data-cycle"])
            self.assertAlmostEqual(float(marker.attrib["data-value"]),
                                   item["coulombic_efficiency_percent"])
        self.assertEqual(ce_group.attrib["data-axis-min"], "0")
        self.assertGreater(float(ce_group.attrib["data-axis-max"]),
                           max(item["coulombic_efficiency_percent"] for item in result["per_cycle"]
                               if item["coulombic_efficiency_percent"] is not None))
        negative_ce_bounds = plot_cycles._ce_axis_bounds([-20.0, -10.0])
        self.assertLess(negative_ce_bounds[0], 0)
        self.assertGreater(negative_ce_bounds[1], -10.0)

    def test_specific_columns_need_no_mass_and_width_inches_are_converted(self):
        self.write_csv(
            ["Cycle", "State", "Voltage(V)", "Charge Specific Capacity(mAh/g)",
             "Discharge Specific Capacity(mAh/g)"],
            [[1, "charge", 3.0, 0, 0], [1, "charge", 4.0, 50, 0],
             [1, "discharge", 4.0, 50, 0], [1, "discharge", 3.0, 50, 45]],
        )
        config = {
            "target_cycles": [1],
            "retention_reference": "first",
            "capacity_type": "discharge",
            "ce": "Q_dis/Q_chg",
            "width": 3.5,
        }
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertAlmostEqual(result["per_cycle"][0]["discharge_specific_capacity_mAh_g"], 45)
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 45)
        self.assertIsNone(result["per_cycle"][0]["discharge_capacity_mAh"])
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 90)
        self.assertAlmostEqual(result["config_resolved"]["figure_width_mm"]["value"], 88.9)
        self.assertTrue(any("bare width <= 20 interpreted as inches" in warning for warning in result["warnings"]))
        self.assertAlmostEqual(float(ET.parse(str(Path(output, "figure.svg"))).getroot().attrib["width"][:-2]), 88.9)

    def test_chinese_unit_object_members_for_mass_and_width(self):
        self.write_standard(cycles=(1,))
        config = self.base_config(
            target_cycles=[1],
            active_mass={"数值": 5, "单位": "mg"},
            figure_width={"大小": 3.5, "单位": "in"},
        )
        code, result, output = self.run_case(config, outdir=self.root / "chinese-members")
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["active_mass_g"]["value"], 0.005)
        self.assertEqual(result["config_resolved"]["figure_width_mm"]["value"], 88.9)
        self.assertEqual(result["per_cycle"][0]["selected_capacity"], 360.0)
        self.assertEqual(result["config_unrecognized_keys"], [])
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        self.assertEqual(svg.attrib["width"], "88.900mm")

        fallback = self.base_config(
            target_cycles=[1],
            active_mass={"重量": 5, "单位": "mg"},
            figure_width={"尺寸": 3.5, "单位": "in"},
        )
        code, result, unused_output = self.run_case(fallback, outdir=self.root / "numeric-member-fallback")
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["active_mass_g"]["value"], 0.005)
        self.assertEqual(result["config_resolved"]["figure_width_mm"]["value"], 88.9)
        self.assertEqual(result["config_unrecognized_keys"], [])

    def test_json_metrics_and_svg_data_values_round_to_ten_significant_digits(self):
        self.write_csv(
            ["Cycle", "State", "Voltage(V)", "Charge Capacity(mAh)", "Discharge Capacity(mAh)"],
            [[1, "charge", 3.0, 0.38, 0.38],
             [1, "charge", 4.0, 1.1, 0.38],
             [1, "discharge", 4.0, 1.1, 0.38],
             [1, "discharge", 3.0, 1.1, 1.1]],
        )
        config = self.base_config(target_cycles=[1], capacity_type="absolute")
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        item = result["per_cycle"][0]
        self.assertEqual(item["charge_capacity_mAh"], 0.72)
        self.assertEqual(item["discharge_capacity_mAh"], 0.72)
        self.assertEqual(item["selected_capacity"], 0.72)
        result_text = Path(output, "result.json").read_text(encoding="utf-8")
        self.assertNotIn("0.7200000000000001", result_text)
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        capacity_marker = svg.find(".//*[@id='series-capacity']").find(SVG_NS + "circle")
        self.assertEqual(capacity_marker.attrib["data-value"], "0.72")
        self.assertNotIn("0.7200000000000001", Path(output, "figure.svg").read_text(encoding="utf-8"))

    def test_missing_options_use_documented_defaults(self):
        self.write_standard()
        code, result, unused_output = self.run_case({"active_mass_mg": 10})
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["target_cycles"]["requested"], [1, 2, 3])
        self.assertEqual(result["retention"]["reference_cycle"], 1)
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": "specific"})
        self.assertEqual(result["config_resolved"]["ce_definition"]["value"], "discharge/charge")
        self.assertEqual(result["config_resolved"]["figure_width_mm"]["value"], 89)

    def test_reverse_ce_definition(self):
        self.write_standard(cycles=(1,))
        config = self.base_config(target_cycles=[1], coulombic_efficiency="charge/discharge")
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 100.0 * 2.0 / 1.8)

    def test_capacity_type_and_integer_reference_drive_retention(self):
        self.write_standard()
        config = self.base_config(capacity_type="discharge", retention_reference=2,
                                 target_cycles="1,2,3", figure_width={"value": 89, "unit": "mm"})
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["retention"]["reference_cycle"], 2)
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 180.0)
        self.assertAlmostEqual(result["per_cycle"][0]["capacity_retention_percent"], 100.0 * 1.8 / 1.62)
        self.assertAlmostEqual(result["per_cycle"][2]["capacity_retention_percent"], 100.0 * 1.44 / 1.62)

    def test_unrecognized_ce_and_capacity_type_are_not_defaulted(self):
        self.write_standard()
        config = self.base_config(capacity_type="areal discharge")
        config.pop("coulombic_efficiency")
        config["ce_definition"] = "energy ratio"
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["config_resolved"]["ce_definition"]["value"])
        self.assertEqual(result["config_resolved"]["ce_definition"]["source"], "unrecognized")
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": None})
        self.assertEqual(result["config_resolved"]["capacity_type"]["source"], "unrecognized")
        self.assertTrue(all(item["coulombic_efficiency_percent"] is None for item in result["per_cycle"]))
        self.assertTrue(all(item["selected_capacity"] is None for item in result["per_cycle"]))
        self.assertIsNone(result["retention"]["last_retention_percent"])

    def test_fuzzy_english_keys_and_nested_case_id(self):
        self.write_standard()
        config = {
            "metadata": {"case id": "nested-fuzzy-case"},
            "loading_mass_g": 0.01,
            "selected_cycle": "Cycle 1",
            "battery_retention_ref_cycle": "Cycle-2",
            "selected_capacity_mode": "charge absolute",
            "ce_ratio": "Qd/Qc",
            "plot_width_mm": 89,
        }
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["case_id"], "nested-fuzzy-case")
        self.assertEqual(result["target_cycles"]["requested"], [1])
        self.assertEqual(result["retention"]["reference_cycle"], 2)
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "charge", "basis": "absolute"})
        self.assertEqual(result["config_resolved"]["capacity_type"]["branch_source"], "config")
        self.assertEqual(result["config_resolved"]["capacity_type"]["basis_source"], "config")
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 2.0)
        self.assertEqual(result["per_cycle"][0]["selected_capacity_unit"], "mAh")
        self.assertAlmostEqual(result["retention"]["reference_capacity"], 1.8)
        labels = [node.text or "" for node in ET.parse(str(Path(output, "figure.svg"))).getroot().iter(SVG_NS + "text")]
        self.assertIn("Charge capacity (mAh)", labels)

    def test_chinese_config_keys_and_basis_only_default_branch(self):
        self.write_standard()
        config = {
            "metadata": {"caseId": "中文-case"},
            "活性质量": {"value": 10, "unit": "mg"},
            "目标循环": "cycle 1",
            "保持率基准": "第1圈",
            "容量类型": "比容量",
            "效率定义": "放/充",
            "图宽度": {"value": 89, "unit": "mm"},
        }
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["case_id"], "中文-case")
        self.assertEqual(result["target_cycles"]["requested"], [1])
        self.assertEqual(result["retention"]["reference_cycle"], 1)
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": "specific"})
        self.assertEqual(result["config_resolved"]["capacity_type"]["branch_source"], "default")
        self.assertEqual(result["config_resolved"]["capacity_type"]["basis_source"], "config")
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 180.0)
        labels = [node.text or "" for node in ET.parse(str(Path(output, "figure.svg"))).getroot().iter(SVG_NS + "text")]
        self.assertIn("Discharge specific capacity (mAh g⁻¹)", labels)

    def test_cycle_labels_and_config_values_normalize_to_integers(self):
        rows = cycle_rows()
        cycle_labels = {1: "cycle 1", 2: "Cycle-2", 3: "cycle_3"}
        for row in rows:
            row[0] = cycle_labels[row[0]]
        self.write_csv(
            ["Cycle Index", "Step Index", "Step Type", "Time (s)", "Voltage (V)",
             "Current (mA)", "Charge Capacity (mAh)", "Discharge Capacity (mAh)"],
            rows,
        )
        config = self.base_config(target_cycles=["1st", "cycle 1", "2nd", "第3圈"],
                                  retention_reference="第 2 循环")
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual([item["cycle"] for item in result["per_cycle"]], [1, 2, 3])
        self.assertEqual(result["target_cycles"]["requested"], [1, 2, 3])
        self.assertEqual(result["retention"]["reference_cycle"], 2)

        self.write_standard(cycles=(2, 3))
        config = self.base_config(target_cycles=[2, 3], retention_reference="1st")
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["retention_reference"]["value"], 1)
        self.assertIsNone(result["retention"]["reference_cycle"])
        self.assertTrue(any("no substitution" in warning for warning in result["warnings"]))

    def test_capacity_basis_absolute_and_specific_missing_mass(self):
        self.write_standard()
        absolute = self.base_config(target_cycles=[1], capacity_type="absolute")
        code, result, output = self.run_case(absolute)
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": "absolute"})
        self.assertEqual(result["config_resolved"]["capacity_type"]["branch_source"], "default")
        self.assertAlmostEqual(result["per_cycle"][0]["selected_capacity"], 1.8)
        self.assertEqual(result["per_cycle"][0]["selected_capacity_unit"], "mAh")
        self.assertAlmostEqual(result["retention"]["reference_capacity"], 1.8)
        labels = [node.text or "" for node in ET.parse(str(Path(output, "figure.svg"))).getroot().iter(SVG_NS + "text")]
        self.assertIn("Discharge capacity (mAh)", labels)

        short_branch = self.base_config(target_cycles=[1], capacity_type="dis specific")
        code, result, unused_output = self.run_case(short_branch, outdir=self.root / "short-branch")
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["capacity_type"]["branch_source"], "config")
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": "specific"})

        specific = self.base_config(target_cycles=[1], capacity_type="specific")
        specific.pop("active_mass")
        code, result, unused_output = self.run_case(specific, outdir=self.root / "no-mass")
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["config_resolved"]["capacity_type"]["value"],
                         {"branch": "discharge", "basis": "specific"})
        self.assertTrue(all(item["selected_capacity"] is None for item in result["per_cycle"]))
        self.assertTrue(any("specific_capacity_requires_mass" in warning for warning in result["warnings"]))

        unknown = self.base_config(target_cycles=[1], capacity_type="mystery")
        code, result, unused_output = self.run_case(unknown, outdir=self.root / "unknown-capacity")
        self.assertEqual(code, 0)
        self.assertEqual(result["config_resolved"]["capacity_type"]["source"], "unrecognized")
        self.assertTrue(all(item["selected_capacity"] is None for item in result["per_cycle"]))

    def test_ce_short_forms_reverse_forms_and_structured_values(self):
        self.write_standard(cycles=(1,))
        definitions = (
            ("Qd/Qc", "discharge/charge"),
            ("Q_d/Q_c", "discharge/charge"),
            ("Qdis/Qch", "discharge/charge"),
            ("D/C", "discharge/charge"),
            ("dis/ch", "discharge/charge"),
            ("放/充", "discharge/charge"),
            ("Qc/Qd", "charge/discharge"),
            ("C/D", "charge/discharge"),
            ("充/放", "charge/discharge"),
        )
        for definition, expected in definitions:
            with self.subTest(definition=definition):
                config = self.base_config(target_cycles=[1], coulombic_efficiency=definition)
                code, result, unused_output = self.run_case(config)
                self.assertEqual(code, 0)
                self.assertEqual(result["config_resolved"]["ce_definition"]["value"], expected)
        for definition in (
                {"numerator": "charge", "denominator": "discharge"},
                {"num": "charge", "den": "discharge"}):
            with self.subTest(structured=definition):
                structured = self.base_config(target_cycles=[1])
                structured.pop("coulombic_efficiency")
                structured["ce_definition"] = definition
                code, result, unused_output = self.run_case(structured)
                self.assertEqual(code, 0)
                self.assertEqual(result["config_resolved"]["ce_definition"]["value"], "charge/discharge")
                self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"],
                                       100.0 * 2.0 / 1.8)

    def test_output_contract_aliases_copy_existing_values(self):
        self.write_standard()
        aliases = {
            "outputs": ["figure", "Figure SVG", "figuresvg", "svg", "figurepath",
                        "editablesource", "artifacts", "files", "exports", "outputfiles"],
            "per_cycle": ["metrics", "cyclemetrics", "cycles", "percycle", "data", "results", "cycledata"],
            "limitations": ["notes", "limitations", "uncertainty", "caveats"],
            "source": ["source", "provenance", "evidence", "source/provenance"],
            "config_resolved": ["parameters", "config", "configuration", "resolvedconfig"],
            "changes": ["changes", "modifications", "history", "revisions"],
        }
        contract_fields = [field for names in aliases.values() for field in names] + ["unknown_metric"]
        config = self.base_config(target_cycles=[1],
                                  output_contract={field: True for field in contract_fields})
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        for canonical, fields in aliases.items():
            for field in fields:
                with self.subTest(field=field):
                    self.assertEqual(result[field], result[canonical])
        self.assertIsNone(result["unknown_metric"])
        self.assertEqual(result["status"], "partial")
        self.assertIn("unknown_metric", result["config_unrecognized_keys"])
        self.assertTrue(any("unrecognized output_contract field: unknown_metric" in warning
                            for warning in result["warnings"]))

    def test_mapping_subdictionary_keys_are_not_config_fields_or_case_ids(self):
        self.write_standard(cycles=(1,))
        config = {
            "massunit": 10,
            "columns": {"target_cycle": "Cycle Index", "case_id": "not-a-case-id"},
            "column_map": {"capacity_type": "Capacity"},
            "column_roles": {"retention_reference": "Cycle"},
            "units": {"mass": "mg", "figure_width": "mm", "ce_definition": "Qd/Qc"},
            "column_units": {"target_cycles": "mAh"},
            "output_contract": {"target_cycles": True},
        }
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["case_id"], "cycles")
        self.assertEqual(result["config_resolved"]["active_mass_g"]["source"], "default")
        self.assertEqual(result["config_resolved"]["target_cycles"]["source"], "default")
        self.assertEqual(result["config_resolved"]["capacity_type"]["source"], "default")
        self.assertEqual(result["config_resolved"]["retention_reference"]["source"], "default")
        self.assertEqual(result["config_resolved"]["ce_definition"]["source"], "default")
        self.assertEqual(result["config_resolved"]["figure_width_mm"]["source"], "default")
        self.assertEqual(result["config_unrecognized_keys"], [])

    def test_neware_header_preamble_and_ragged_extra_cells(self):
        header = ["Cycle Index", "Step Index", "Step Type", "Time", "Voltage", "Current",
                  "Capacity", "Charge Capacity", "Discharge Capacity",
                  "Charge Specific Capacity", "Discharge Specific Capacity"]
        rows = [
            [1, 1, "charge", 0, 3, 1, 0, 0, 0, 0, 0, "vendor-extra"],
            [1, 2, "charge", 1, 4, 1, 1, 2, 0, 100, 0],
            [1, 3, "discharge", 2, 4, -1, 0, 2, 0, 100, 0],
            [1, 4, "discharge", 3, 3, -1, 1, 2, 1.8, 100],
        ]
        self.write_csv(header, rows, preamble="Neware export\nDevice, bench\n")
        config = self.base_config(units={"time": "s", "voltage": "V", "current": "mA",
                                         "capacity": "mAh", "charge_capacity": "mAh",
                                         "discharge_capacity": "mAh"})
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["inputs"]["csv"]["header_row"], 3)
        self.assertEqual(result["inputs"]["csv"]["delimiter"], ",")
        self.assertIn("ragged_row_extras_ignored", result["warnings"])
        self.assertIn("short_rows_padded_as_missing", result["warnings"])
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"], 2)
        self.assertAlmostEqual(result["per_cycle"][0]["discharge_capacity_mAh"], 1.8)

    def test_land_suffix_units_and_text_step_names(self):
        self.write_csv(
            ["Cycle_Number", "Step_No", "step_name", "ElapsedTime_s", "Ewe_mV", "I_A", "Q_Ah"],
            [[1, 1, "CCCV Chg", 0, 3000, 0.1, 0],
             [1, 2, "CC Chg", 3600, 4000, 0.1, 1],
             [1, 3, "CC DChg", 3600, 4000, -0.1, 0],
             [1, 4, "Discharge CC", 7200, 3000, -0.1, 1]],
            preamble="LAND export\nChannel\tlocal\n",
        )
        code, result, unused_output = self.run_case(self.base_config(active_mass={"value": 1, "unit": "g"}))
        self.assertEqual(code, 0)
        self.assertEqual(result["column_mapping"]["state"], "step_name")
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"], 1000)
        self.assertAlmostEqual(result["per_cycle"][0]["discharge_capacity_mAh"], 1000)
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 100)
        self.assertEqual(result["units"]["voltage"]["converted"], "V")
        self.assertEqual(result["units"]["current"]["converted"], "mA")
        self.assertEqual(result["units"]["time"]["converted"], "s")

    def test_chinese_gb18030_header(self):
        self.write_csv(
            ["循环序号", "工步名称", "电压(V)", "电流(mA)", "容量(mAh)"],
            [[1, "充电", 3, 1, 0], [1, "充电", 4, 1, 2],
             [1, "放电", 4, -1, 0], [1, "放电", 3, -1, 1.8]],
            encoding="gb18030",
            preamble="测试导出\n设备;本地\n",
            delimiter=";",
        )
        code, result, unused_output = self.run_case(self.base_config())
        self.assertEqual(code, 0)
        self.assertEqual(result["inputs"]["csv"]["encoding"], "gb18030")
        self.assertEqual(result["inputs"]["csv"]["delimiter"], ";")
        self.assertEqual(result["column_mapping"]["cycle"], "循环序号")
        self.assertAlmostEqual(result["per_cycle"][0]["discharge_capacity_mAh"], 1.8)

    def test_ambiguous_columns_choose_first_and_report_alternatives(self):
        self.write_csv(
            ["Cycle", "State", "Voltage(V)", "Voltage(mV)", "Capacity(mAh)"],
            [[1, "charge", 3.0, 3000, 0], [1, "charge", 4.0, 4000, 2],
             [1, "discharge", 4.0, 4000, 0], [1, "discharge", 3.0, 3000, 1.8]],
        )
        code, result, unused_output = self.run_case(self.base_config(target_cycles=[1]))
        self.assertEqual(code, 0)
        self.assertEqual(result["column_mapping"]["voltage"], "Voltage(V)")
        self.assertTrue(any("ambiguous_column: voltage" in warning and "Voltage(mV)" in warning
                            for warning in result["warnings"]))

    def test_explicit_column_mapping_and_column_units(self):
        self.write_csv(
            ["No.", "Op", "U_custom", "I_custom", "q_total"],
            [[1, "charge", 3, 1, 0], [1, "charge", 4, 1, 2],
             [1, "discharge", 4, -1, 0], [1, "discharge", 3, -1, 1.8]],
        )
        config = self.base_config(
            columns={"cycle": "No.", "state": "Op", "voltage": "U_custom",
                     "current": "I_custom", "capacity": "q_total"},
            column_units={"U_custom": "V", "I_custom": "mA", "q_total": "mAh"},
            target_cycles=[1],
        )
        code, result, unused_output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["column_mapping"]["voltage"], "U_custom")
        self.assertEqual(result["units"]["capacity"]["original"], "mAh")
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 90)

    def test_numeric_biologic_mode_is_not_state(self):
        self.write_csv(
            ["Cycle", "mode", "Ewe/V", "I/mA", "Capacity/mAh"],
            [[1, 1, 3, 1, 0], [1, 1, 4, 1, 2], [1, 1, 4, -1, 0], [1, 1, 3, -1, 1.8]],
            preamble="EC-Lab ASCII FILE\nNb header lines : 3\ninstrument metadata\n",
        )
        code, result, unused_output = self.run_case(self.base_config())
        self.assertEqual(code, 0)
        self.assertNotIn("state", result["column_mapping"])
        self.assertNotIn("mode", result["column_mapping"].values())
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 90)

    def test_counter_resets_and_origin_are_accumulated(self):
        self.write_csv(
            ["Cycle", "State", "Voltage(V)", "Capacity(mAh)"],
            [[1, "charge", 3.0, 5], [1, "charge", 3.2, 6], [1, "charge", 3.4, 0],
             [1, "charge", 3.6, 1], [1, "charge", 3.8, 2]],
        )
        code, result, unused_output = self.run_case(self.base_config(target_cycles=[1]))
        self.assertEqual(code, 0)
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"], 3)
        self.assertIn("capacity_reset_or_ambiguity", " ".join(result["warnings"]))

    def test_current_integration_is_contiguous_and_uses_trapezoids(self):
        self.write_csv(
            ["State", "Step", "Time(s)", "Voltage(V)", "Current(mA)"],
            [["charge", 1, 0, 3.0, 1], ["charge", 1, 1800, 3.5, 1],
             ["charge", 1, 3600, 4.0, 1], ["discharge", 2, 3600, 4.0, -1],
             ["discharge", 2, 5400, 3.5, -1], ["discharge", 2, 7200, 3.0, -1],
             ["charge", 1, 0, 3.0, 1], ["charge", 1, 1800, 3.5, 1],
             ["charge", 1, 3600, 4.0, 1], ["discharge", 2, 3600, 4.0, -1],
             ["discharge", 2, 5400, 3.5, -1], ["discharge", 2, 7200, 3.0, -1]],
        )
        code, result, unused_output = self.run_case(self.base_config(target_cycles=[1, 2]))
        self.assertEqual(code, 0)
        self.assertEqual([item["cycle"] for item in result["per_cycle"]], [1, 2])
        self.assertAlmostEqual(result["per_cycle"][0]["charge_capacity_mAh"], 1.0)
        self.assertAlmostEqual(result["per_cycle"][0]["discharge_capacity_mAh"], 1.0)
        self.assertAlmostEqual(result["per_cycle"][0]["coulombic_efficiency_percent"], 100)
        self.assertTrue(any("integrated_capacity" in warning for warning in result["warnings"]))
        self.assertTrue(any("inferred_cycles" in warning for warning in result["warnings"]))

    def test_missing_cycle_data_is_null_and_breaks_svg_lines(self):
        self.write_standard(cycles=(1, 3))
        config = self.base_config(target_cycles=[1, 2, 3], retention_reference="first")
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertEqual(result["target_cycles"]["missing"], [2])
        self.assertEqual([item["cycle"] for item in result["per_cycle"]], [1, 3])
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        capacity_group = svg.find(".//*[@id='series-capacity']")
        self.assertEqual(len(capacity_group.findall(SVG_NS + "polyline")), 2)
        capacity_markers = capacity_group.findall(SVG_NS + "circle")
        self.assertEqual([marker.attrib["data-cycle"] for marker in capacity_markers], ["1", "3"])
        self.assertTrue(all(float(marker.attrib["r"]) > 0 for marker in capacity_markers))
        self.assertTrue(all("data-value" in marker.attrib for marker in capacity_markers))
        self.assertEqual(len(svg.find(".//*[@id='series-ce']").findall(SVG_NS + "polygon")), 2)
        labels = [node.text or "" for node in svg.iter(SVG_NS + "text")]
        self.assertIn("Cycle 2 (no data)", labels)
        tick_labels = [int(node.text) for node in svg.find(".//*[@id='axis-cycle-ticks']").iter(SVG_NS + "text")]
        self.assertTrue(tick_labels)
        self.assertTrue(all(isinstance(tick, int) for tick in tick_labels))

    def test_many_cycle_ticks_use_integer_steps(self):
        header = ["Cycle Index", "Step Index", "Step Type", "Time (s)", "Voltage (V)",
                  "Current (mA)", "Charge Capacity (mAh)", "Discharge Capacity (mAh)"]
        rows = []
        for cycle in range(1, 31):
            rows.extend([
                [cycle, 1, "charge", 0, 3.0, 1, 0, 0],
                [cycle, 1, "charge", 60, 4.0, 1, 2.0, 0],
                [cycle, 2, "discharge", 0, 4.0, -1, 2.0, 0],
                [cycle, 2, "discharge", 60, 3.0, -1, 2.0, 1.8],
            ])
        self.write_csv(header, rows)
        code, result, output = self.run_case(self.base_config(target_cycles=[1]))
        self.assertEqual(code, 0)
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        ticks = [int(node.text) for node in svg.find(".//*[@id='axis-cycle-ticks']").iter(SVG_NS + "text")]
        self.assertGreater(len(ticks), 1)
        self.assertGreater(ticks[1] - ticks[0], 1)
        self.assertTrue(all(right - left == ticks[1] - ticks[0]
                            for left, right in zip(ticks, ticks[1:])))

    def test_svg_downsamples_long_segments_with_endpoints(self):
        rows = [[1, "charge", 3.0 + (index % 40) / 100.0, index] for index in range(1000)]
        self.write_csv(["Cycle", "State", "Voltage(V)", "Capacity(mAh)"], rows)
        code, result, output = self.run_case(self.base_config(target_cycles=[1]))
        self.assertEqual(code, 0)
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        group = svg.find(".//*[@id='series-cycle-1-charge']")
        line = group.find(SVG_NS + "polyline")
        points = line.attrib["points"].split()
        self.assertLessEqual(len(points), 400)
        self.assertGreaterEqual(len(points), 2)

    def test_missing_discharge_is_null_and_unreadable_csv_writes_failed_result(self):
        self.write_csv(["Cycle", "State", "Voltage(V)", "Capacity(mAh)"],
                       [[1, "charge", 3, 0], [1, "charge", 4, 2]])
        config = self.base_config(target_cycles=[1, 2], capacity_type="discharge")
        code, result, output = self.run_case(config)
        self.assertEqual(code, 0)
        self.assertIsNone(result["per_cycle"][0]["discharge_capacity_mAh"])
        self.assertEqual(result["target_cycles"]["missing"], [2])
        svg = ET.parse(str(Path(output, "figure.svg"))).getroot()
        discharge_group = svg.find(".//*[@id='series-cycle-1-discharge']")
        self.assertEqual(discharge_group.findall(SVG_NS + "polyline"), [])

        invalid_csv = self.root / "invalid.csv"
        invalid_csv.write_bytes(b"\x81")
        failed_output = self.root / "failed"
        code, failed, unused_output = self.run_case(config, csv_path=invalid_csv, outdir=failed_output)
        self.assertEqual(code, 1)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("error", failed)
        self.assertEqual(failed["outputs"], [])
        self.assertFalse(Path(failed_output, "figure.svg").exists())

    def test_cwd_independence(self):
        self.write_standard(cycles=(1,))
        self.config_path.write_text(json.dumps(self.base_config()), encoding="utf-8")
        other = self.root / "other"
        other.mkdir()
        output = self.root / "cwd-output"
        completed = subprocess.run(
            [sys.executable, "-B", str(ROOT / "plot_cycles.py"), str(self.csv_path),
             str(self.config_path), str(output)],
            cwd=str(other), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(Path(output, "figure.svg").is_file())
        self.assertEqual(json.loads(Path(output, "result.json").read_text(encoding="utf-8"))["status"], "partial")

    def test_package_builder_into_fresh_directory(self):
        output = self.root / "package"
        completed = subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools" / "build_package.py"), str(output)],
            cwd=str(self.root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        report = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(report["ok"])
        self.assertLessEqual(report["file_count"], 50)
        self.assertLessEqual(report["total_bytes"], 2 * 1024 * 1024)
        self.assertTrue((output / "plot_cycles.py").is_file())
        self.assertTrue((output / "scripts" / "plot_cycles.py").is_file())
        self.assertEqual((output / "plot_cycles.py").read_bytes(), (output / "scripts" / "plot_cycles.py").read_bytes())
        self.assertTrue((output / "examples" / "example.csv").is_file())
        standalone_out = self.root / "scripts-run-out"
        ran = subprocess.run(
            [sys.executable, "-B", str(output / "scripts" / "plot_cycles.py"),
             str(output / "examples" / "example.csv"), str(output / "examples" / "example_config.json"),
             str(standalone_out)],
            cwd=str(self.root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout)["status"], "success")
        self.assertTrue((standalone_out / "figure.svg").is_file())
        repeated = subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools" / "build_package.py"), str(output)],
            cwd=str(self.root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(repeated.returncode, 1)
        self.assertFalse(json.loads(repeated.stdout)["ok"])

    def test_unparseable_config_writes_failed_result_without_figure(self):
        self.write_standard(cycles=(1,))
        self.config_path.write_text("{", encoding="utf-8")
        code = plot_cycles.run(str(self.csv_path), str(self.config_path), str(self.outdir))
        result = json.loads(Path(self.outdir, "result.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "failed")
        self.assertIn("error", result)
        self.assertFalse(Path(self.outdir, "figure.svg").exists())


if __name__ == "__main__":
    unittest.main()
