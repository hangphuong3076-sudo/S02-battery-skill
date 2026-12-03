# Battery plotting skill

Standalone numpy/pandas/matplotlib analysis, with no plugin or server dependency. `SKILL.md` guides actual-case inspection and adaptation. The public challenge manifest exposes no examples or hidden output schema; the following interface is a local convention only.

```powershell
python -B scripts/battery_plot.py --case path/to/case.json --output path/to/output
```

Install `requirements.txt` in a permitted environment. In the assigned worker environment use `E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe` with `PYTHONPATH=E:/work/batt-wt/deps`; do not install into that checkout or environment.

## Local case interface

UTF-8 JSON with `case_id` and `data_file` (relative to case.json). Input supports comma/tab/semicolon-delimited CSV/TSV/text in UTF-8/BOM or GB18030. BioLogic `Nb header lines` identifies its header; other vendor preambles are skipped by matching all explicitly mapped column names or an unambiguous semantic header with at least two recognized roles including a battery signal. Index-only mappings need recognizable headers or a BioLogic header count; otherwise adapt the verified instrument format. Supply explicit named mappings for unfamiliar instrument columns; generic x/y are never guessed. Numeric BioLogic `mode` is not a state alias; positive/negative current still determines charge/discharge when genuine state is absent.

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

Roles accept names or zero-based indices: sample, cycle, step, state, time, voltage, current, capacity, charge_capacity, discharge_capacity, c_rate. Explicit roles precede unambiguous aliases/column metadata. Programmatic `normalize_table(table, *, column_roles=None, units=None)` and `analyze(table, *, column_roles=None, units=None, active_mass_mg=None, selected_cycles=None, dq_dv=None, reference_cycle=None, efficiency_ratio=None)` accept `{columns:[name or {name,role,quantity,unit}], rows:[[...]]}`. Units can be keyed by role or column name; unsupported or missing measurement units fail clearly. Time supports s/min/h and HH:MM:SS. Capacity supports Ah, mAh, mAh/g and mAh g⁻¹. No active mass means absolute mAh stays absolute; already specific capacity is preserved.

The runner is single-sample: `sample`, `样品`, `Cell` or an explicit `sample` mapping preserves sample identifiers (case-sensitive). Multiple nonempty identifiers raise ValueError requiring split tables; use each sample's own mass in separate runs. Blank identifiers do not create a second sample.

`reference_cycle` is optional in both case JSON and `analyze`; default is the first positive discharge. A specified absent or nonpositive discharge reference gives null retention and `invalid_reference_cycle`. `efficiency_ratio` accepts omitted/null or `"discharge/charge"` (100 x discharge/charge); other explicit protocols raise ValueError instead of silently using the default. `run` forwards both options.

`voltage_capacity` and `dq_dv` may contain multiple entries for the same cycle/branch, in acquisition segment order. Each entry has equal-length numeric arrays; no new schema or null separators are needed. Rest, missing voltage/capacity and step changes break plotted lines and dQ/dV interpolation. Measured capacity statistics remain independent of voltage availability and drawing segmentation; integration also never spans noncontiguous rows or step changes. Continuous inputs retain one entry per cycle/branch.

All four plots are default; explicit `plot_types` may select a subset, each still exported in both formats. Default dimensions are 7 × 4.5 inches at 150 DPI, with inward x/y ticks (`direction="in"`) and no background gridlines. The output contract supports:

- `figsize`: `[width_inches, height_inches]`; `width`, `height`: pixels; `dpi`: numeric resolution.
- `labels`: `{x_label, y_label, y_right_label}` and `title`.
- `plots`: per-plot overrides of dimensions/DPI/labels/title, keyed by plot type.
- `filenames`: `{plot_type: {png: "relative/name.png", svg: "relative/name.svg"}}`; result remains `result.json`.
- `required_files`, `required_fields`: verified against meaningful supported outputs; unknown requirements fail with adaptation guidance. Custom filenames require explicit mapping, never a guess from an unfamiliar name.

Unknown contract keys or unsupported fields require adaptation to the actual supplied interface. Required files must correspond to selected plots. Missing/insufficient source data produces warnings and partial/empty plots, never synthetic values. Curve arrays contain only selected cycles; summary cycles and rate stages cover all observed cycles. Completeness remains `unknown` when both branches are observed because endpoints do not prove completion; missing branches are `partial` or `discharge_only`.

Voltage is optional for capacity/retention/CE/rate analysis: without it, `missing_voltage` is emitted, voltage/dQ curves are empty and their required plots state that data are unavailable. Tables without voltage, current or capacity signals are rejected. An integrated branch always starts in mAh and is converted independently to a specific output using supplied mass. For measured specific charge plus integrated discharge, 1 mAh at 10 mg becomes 100 mAh g⁻¹. With no mass, measured specific capacity remains available, while the unconvertible branch and CE are null and its curves are omitted with a `missing_active_mass` warning.

## Scientific applicability

The generic capacity algorithm assumes nonnegative cumulative branch counters with confirmed reset semantics. It rejects negative counters such as `[0,-1,-2]` with guidance to inspect and adapt the signed instrument quantity. Each observed decrease is treated as a reset and emits `capacity_reset_or_ambiguity`: `[0,1,0.99,2]` therefore yields 3 under that assumption, and the warning requires checking whether the decrease was noise instead. No noise threshold or new reset heuristic is applied. Separate cumulative columns retain their defined per-cycle max-minus-min calculation. Instrument charge quantities are not interchangeable: see the [BioLogic manual, p.64](https://mmrc.caltech.edu/BioLogic%20Echem/ECLab%20Manuals/EC-Lab%20software%20user%27s%20manual.pdf#page=64), as audited in W5, for control `mode`, oxidation/reduction and charge-column distinctions.

The fixed derivative grid uses spacing `(Vmax−Vmin)/(grid_points−1)`; 200 points over 1.2 V means about 6.03 mV, and a 7-point window spans about 36.2 mV between its outer samples. These are arithmetic consequences, not guarantees of peak resolution. Edge padding changes endpoint derivatives. Averaging Q at duplicate voltages compresses distinct observations, including CV/quantized plateaus; it does not reconstruct all plateau charge. Sorting satisfies the increasing-voltage input needed by [NumPy interp](https://numpy.org/doc/stable/reference/generated/numpy.interp.html), but cannot restore acquisition history or make voltage reversals/pulses into a physically single-valued Q(V).

[Dubarry and Anseán (2022), §§2.1–2.2](https://www.frontiersin.org/journals/energy-research/articles/10.3389/fenrg.2022.1023555/full) discuss low-rate constant-current data and checking filtering effects on peak shape/position. Their discussion does not prescribe this project's 200-point grid or 7-point smoothing of Q. [DiffCapAnalyzer (2020), p.2](https://joss.theoj.org/papers/10.21105/joss.02624.pdf) uses different data-specific processing parameters; neither implementation establishes universal optimum settings. Inspect applicability before mechanism/peak claims; real-material peak fidelity is unverified here.

By default the first positive discharge is the local retention reference even if truncated (or use explicit `reference_cycle`), so retention above 100% need not establish capacity growth. Report its cycle and completeness warnings. Median observed current is a stage summary sensitive to sampling density, different branch currents and CV tails, not proof of a programmed constant-current C-rate. Fixed selected cycles, gradient colors and CE right-axis binding are project delivery conventions, not universal journal mandates. A single trajectory supplies no replicate standard deviation; missing mass, temperature, reference electrode and test conditions must not be fabricated.

## Results and validation

`result.json` contains `case_id`, `analysis`, `artifacts`, `warnings`. Each artifact has plot `kind`, relative `path` and actual axis labels; retention/CE artifacts report `ce_axis: "right"`. `analysis` uses `schema_version: "battery-analysis/v1"`, `capacity_unit`, `warnings`, `reference_cycle`, `cycles`, `voltage_capacity`, `dq_dv`, `dq_dv_parameters`, `rate_stages`. Cycle entries contain charge/discharge capacity, CE %, retention %, completeness; missing quantities are null. dQ/dV parameters specify interpolation → moving-average Q → gradient, with explicit grid/window. Rate entries contain start/end cycle, median current_ma and supplied c_rate or null. JSON rejects non-finite numbers.

The independent smoke generates a tiny temporary fixture, checks analytic capacities/CE/retention/derivatives and actual right-axis series, and validates real PNG and editable SVG exports. Focused regressions cover vendor preambles/encodings/delimiters, specific/integrated dimensional consistency with/without mass, numeric mode, no-voltage summaries and empty exports, signed-counter rejection and decrease warnings, plus reset capacity, integration, separate columns and invalid inputs. These are not an external acceptance checker.

```powershell
$env:PYTHONPATH='E:/work/batt-wt/deps'
& 'E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe' -B -m unittest discover -s tests -p test_battery_plot.py -v
& 'E:/绘图框架/plugins/deepseek-figure-bundle/.venv/Scripts/python.exe' -B scripts/battery_plot.py --help
```
