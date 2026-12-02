# Battery plotting skill

Standalone numpy/pandas/matplotlib analysis, with no plugin or server dependency. `SKILL.md` guides actual-case inspection and adaptation. The public challenge manifest exposes no examples or hidden output schema; the following interface is a local convention only.

```powershell
python -B scripts/battery_plot.py --case path/to/case.json --output path/to/output
```

Install `requirements.txt` in a permitted environment. In the assigned worker environment use `E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe` with `PYTHONPATH=E:/work/batt-wt/deps`; do not install into that checkout or environment.

## Local case interface

UTF-8 JSON with `case_id` and `data_file` (relative to case.json). Input supports delimited CSV/TSV/text in UTF-8/BOM or GB18030 and BioLogic `Nb header lines` preambles. Supply explicit mappings for unfamiliar instrument columns; generic x/y are never guessed.

```json
{
  "case_id": "my-measurement",
  "data_file": "measurement.csv",
  "column_roles": {"cycle":"Cycle", "state":"State", "voltage":"Voltage", "current":"Current", "capacity":"Capacity"},
  "units": {"voltage":"V", "current":"mA", "capacity":"mAh"},
  "active_mass_mg": null,
  "selected_cycles": [1, 2, 50, 100],
  "dq_dv": {"grid_points":200, "window":7},
  "plot_types": ["voltage_capacity", "dq_dv", "retention_ce", "rate_performance"],
  "output_contract": {
    "required_fields": ["case_id", "analysis", "artifacts", "warnings"],
    "required_files": ["voltage_capacity.png", "voltage_capacity.svg", "dq_dv.png", "dq_dv.svg", "retention_ce.png", "retention_ce.svg", "rate_performance.png", "rate_performance.svg", "result.json"]
  }
}
```

Roles accept names or zero-based indices: cycle, step, state, time, voltage, current, capacity, charge_capacity, discharge_capacity, c_rate. Explicit roles precede unambiguous aliases/column metadata. Programmatic `normalize_table(table, *, column_roles=None, units=None)` and `analyze(table, *, column_roles=None, units=None, active_mass_mg=None, selected_cycles=None, dq_dv=None)` accept `{columns:[name or {name,role,quantity,unit}], rows:[[...]]}`. Units can be keyed by role or column name; unsupported or missing measurement units fail clearly. Time supports s/min/h and HH:MM:SS. Capacity supports Ah, mAh, mAh/g and mAh g⁻¹. No active mass means absolute mAh stays absolute; already specific capacity is preserved.

All four plots are default; explicit `plot_types` may select a subset, each still exported in both formats. Default dimensions are 7 × 4.5 inches at 150 DPI. The output contract supports:

- `figsize`: `[width_inches, height_inches]`; `width`, `height`: pixels; `dpi`: numeric resolution.
- `labels`: `{x_label, y_label, y_right_label}` and `title`.
- `plots`: per-plot overrides of dimensions/DPI/labels/title, keyed by plot type.
- `filenames`: `{plot_type: {png: "relative/name.png", svg: "relative/name.svg"}}`; result remains `result.json`.
- `required_files`, `required_fields`: verified against meaningful supported outputs; unknown requirements fail with adaptation guidance. Custom filenames require explicit mapping, never a guess from an unfamiliar name.

Unknown contract keys or unsupported fields require adaptation to the actual supplied interface. Required files must correspond to selected plots. Missing/insufficient source data produces warnings and partial/empty plots, never synthetic values. Curve arrays contain only selected cycles; summary cycles and rate stages cover all observed cycles. Completeness remains `unknown` when both branches are observed because endpoints do not prove completion; missing branches are `partial` or `discharge_only`.

## Results and validation

`result.json` contains `case_id`, `analysis`, `artifacts`, `warnings`. Each artifact has plot `kind`, relative `path` and actual axis labels; retention/CE artifacts report `ce_axis: "right"`. `analysis` uses `schema_version: "battery-analysis/v1"`, `capacity_unit`, `warnings`, `reference_cycle`, `cycles`, `voltage_capacity`, `dq_dv`, `dq_dv_parameters`, `rate_stages`. Cycle entries contain charge/discharge capacity, CE %, retention %, completeness; missing quantities are null. dQ/dV parameters specify interpolation → moving-average Q → gradient, with explicit grid/window. Rate entries contain start/end cycle, median current_ma and supplied c_rate or null. JSON rejects non-finite numbers.

The independent smoke generates one tiny temporary fixture, checks analytic capacities/CE/retention/derivatives and actual right-axis series, and validates real PNG and editable SVG exports. Additional in-memory assertions cover reset capacity, integration, separate columns and invalid inputs. It is not an external acceptance checker.

```powershell
$env:PYTHONPATH='E:/work/batt-wt/deps'
& 'E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe' -B -m unittest discover -s tests -p test_battery_plot.py -v
& 'E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe' -B scripts/battery_plot.py --help
```
