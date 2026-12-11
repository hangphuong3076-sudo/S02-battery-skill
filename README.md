# Battery cycle plotting

`plot_cycles.py` reads a battery cycling CSV and a JSON configuration, then writes a
two-panel, vector-only `figure.svg` and a machine-readable `result.json`. It uses only
the Python standard library (Python 3.8 or newer); no package installation is needed.

```sh
python3 plot_cycles.py data.csv config.json outdir
```

The command works from any current directory. It creates `outdir` when needed and
returns 0 when both outputs are written, including a partial result. Unreadable or
unparseable CSV/JSON produces a failed `result.json`, no figure, and exit code 1.
No PNG is created.

## Configuration

Keys are matched case-insensitively by normalized token containment, including
supported Chinese tokens. Nested objects and numeric strings with units are accepted.
`case_id` may be nested. Unit-bearing values may use
`{"value": 10, "unit": "mg"}`; the unit can also be supplied by a sibling `*_unit`
key or a key suffix such as `_mg`, `_g`, `_mm`, `_in`, or `_cm`.

```json
{
  "case_id": "cell-A",
  "active_mass": {"value": 10, "unit": "mg"},
  "target_cycles": [1, 2, 50],
  "retention_reference": "first",
  "capacity_type": "discharge",
  "coulombic_efficiency": "discharge/charge",
  "figure_width": {"value": 89, "unit": "mm"},
  "units": {"voltage": "V", "current": "mA", "capacity": "mAh"},
  "columns": {"cycle": "Cycle Index", "state": "Step Type"}
}
```

Supported configuration fields:

- **Active mass:** a key containing `mass` (for example `active_mass`,
  `active_material_mass`, `mass_g`, or `loading_mass`). Units: mg, g, kg, µg/ug.
  Absolute capacities are divided by the mass in grams for specific capacity. If mass
  is absent or invalid, absolute capacity remains in mAh and the result is partial.
  Already-specific input columns are kept as measured.
- **Target cycles:** `target_cycles`, `cycles`, `selected_cycles`, `plot_cycles`,
  `cycles_to_plot`, `highlight_cycles`, or `profile_cycles`. Accepts a list, integer,
  or a comma-separated string. Cycle values such as `cycle 1`, `Cycle-2`, `cycle_3`,
  `第1圈`, and `1st` are normalized to cycle numbers. When omitted, selects the first
  observed cycle, cycle 2 if present, and the last complete cycle.
- **Retention reference:** `retention_reference`, `retention_base`,
  `retention_baseline`, `reference_cycle`, `retention_reference_cycle`, or
  `baseline_cycle`. Accepts a cycle number (including decorated cycle strings such
  as `1st`), `first`/`firstvalid`, or `max`/`maximum`/`peak`.
  The default is the first cycle with a valid selected capacity. An invalid explicit
  reference is not replaced with another cycle.
- **Capacity type:** `capacity_type`, `capacity_kind`, `capacity_basis`,
  `use_capacity`, or `selected_capacity`. Branch (`charge`/`discharge`) and basis
  (`specific`/`absolute`) are parsed independently. A basis-only value defaults the
  branch to discharge; a branch-only value defaults the basis based on the available
  measurement and mass. Explicit specific basis is null rather than falling back to
  mAh when absolute input cannot be converted. Areal and volumetric capacities are
  unsupported.
- **Coulombic efficiency:** `coulombic_efficiency`, `ce_definition`, `ce`,
  `coulombic_efficiency_definition`, `efficiency_definition`, or `efficiency`.
  `discharge/charge`, `Q_dis/Q_chg`, `Qd/Qc`, `Qdis/Qch`, `D/C`, `dis/ch`, and
  `放/充` mean 100 × discharge ÷ charge. The reverse ratio and structured
  `{ "numerator": "...", "denominator": "..." }` values are also supported. `n+1`, `next`, or
  `following` pairs the numerator from cycle n with the denominator from cycle n+1
  (or the next observed cycle when cycle labels are non-numeric). Otherwise, pairing
  is within the same cycle. The default is
  discharge/charge within the same cycle.
- **Figure width:** `figure_width`, `width`, `target_width`, `fig_width`, or
  `target_figure_width`; also accepts `_mm`, `_cm`, `_in`/`_inch`, and `_pt` suffixes.
  Bare values up to 20 are interpreted as inches; larger values as millimetres.
  The default is 89 mm.
- **Column units and mappings:** `units` or `column_units` may map a role or exact
  column name to a unit. `columns`, `column_map`, or `column_roles` may map roles to
  column names or zero-based indexes. Unknown configuration fields are reported.
- **Output contract:** an `output_contract` list or dictionary names top-level result
  fields to include. Common aliases such as `figure`, `metrics`, `files`, `notes`,
  `provenance`, and `parameters` map to existing result data while retaining the
  contract's field name. Unknown fields are included as null and disclosed in warnings.

When a recognized protocol key is present but unsupported, its metric is null rather
than silently defaulted. Defaults are recorded in `config_resolved` and warnings.

## CSV input

The reader tries UTF-8 with BOM, UTF-8, then GB18030. It detects comma, tab, or
semicolon delimiters and skips vendor preambles until it finds a row with at least
three non-empty cells and two recognized roles. Extra trailing cells are ignored;
short rows are treated as missing data.

Recognized roles include cycle, step, state, time, voltage, current, generic or
specific capacity, and separate charge/discharge capacities. Header units in
parentheses, square brackets, `/unit`, or suffixes such as `_mA`, `_V`, `_Ah`, and
`_s` are used unless overridden by configuration. Voltage alone has a magnitude
fallback (median absolute voltage above 20 is interpreted as mV); unknown capacity
units are assumed to be mAh and disclosed. Energy, power, temperature, pressure, and
date fields are ignored.

Text state labels take precedence over current sign. Discharge tokens are checked
before charge tokens, so labels such as `CC DChg` are classified correctly. If no
usable text state exists, positive current means charge, negative current means
discharge, and zero current means rest. A numeric BioLogic `mode` column is not
treated as state. If cycle numbers are absent, cycles are inferred at
discharge-to-charge transitions and reported as inferred.

Capacity source priority is separate absolute charge/discharge columns, separate
specific columns, a generic absolute counter, a generic specific counter, then
trapezoidal current-time integration. Specific columns are used as supplied. Counter
resets are accumulated for generic counters; separate cumulative columns use
per-cycle max-minus-min. Integration does not bridge missing rows, branch changes, or
step changes. These interpretations are disclosed in the result.

Missing branches, invalid references, absent target cycles, missing values, and
unsupported protocols are represented as null or gaps, never invented. The script
does not infer measurement endpoints or claim electrochemical completion from a
curve alone.

## Outputs

- **`figure.svg`**: stacked voltage-capacity and cycle-capacity/CE panels. Labels are
  SVG text, axes use inward ticks without gridlines, and CE has its own right axis.
  Curves are segmented across missing rows and downsampled to at most 400 points per
  segment while retaining endpoints and local extrema.
- **`result.json`**: input hashes and detected encoding/delimiter/header, column
  mapping and unit conversions, resolved configuration, per-cycle measured and
  selected capacities, CE, retention, target-cycle availability, warnings,
  limitations, provenance, and the SVG hash.

Status is `success` only when requested measurements are available and recognized;
otherwise it is `partial`. `failed` indicates unreadable or unparseable input. A
partial result still exits 0 when both output files were written.

## Local checks

```sh
python -B -m unittest discover -s tests -p test_plot_cycles.py -v
python -B -I -S plot_cycles.py examples/example.csv examples/example_config.json out
python -B tools/build_package.py path/to/fresh-output-directory
```

The package builder refuses an existing destination and checks the copied text files
for size limits, symlinks, UTF-8 validity, and secret-like assignments.
