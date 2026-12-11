---
name: battery-cycle-plot
description: Turn one battery cycling test record (CSV) plus a JSON plotting config into an accurate charge/discharge and cycle-performance figure (figure.svg) and result.json, computing specific capacity, retention and coulombic efficiency strictly by the config. Use for "电池充放电与循环性能作图" tasks.
---

# Battery charge/discharge and cycle-performance plot

All the work is done by one deterministic script that ships next to this file. Do not rewrite or re-implement it; run it, check its output, and report.

## Run

```bash
python3 "<directory of this SKILL.md>/plot_cycles.py" <data.csv> <config.json> <output_dir>
```

- `<data.csv>`: the battery test record given by the task. `<config.json>`: the plotting/requirement JSON given by the task.
- `<output_dir>`: the result directory the task names (for example `/app/output`). If the task names none, use `./output`.
- Requirements: Python 3.8 or newer, standard library only. Nothing to install; do not pip install anything.
- If `python3` is not found, use `python`. Run the command once per CSV/JSON pair.

## Check (one quick read, then stop)

1. The script writes `figure.svg` and `result.json` into `<output_dir>`. Exit code 0 means both were written.
2. Open `result.json` and read `status`, `warnings`, `target_cycles.missing` and `config_unrecognized_keys`.
   - `success`: deliver as is.
   - `partial`: still deliver as is. The nulls and warnings are deliberate (missing data or an unrecognized config value); do not fill them in.
   - `failed` or exit code 1: report the `error` text. Do not hand-make a figure or result.json.
3. If the task requires the files somewhere else or under other names, copy them there; do not edit their content.

## What the script guarantees

- Step identification: explicit step/state text (Chg/DChg/Rest, CC/CV, 充/放/静置) wins over the current sign; cycle numbers are taken from the record (labels such as "Cycle 3" or "第3圈" are read as 3, never renumbered); cycles are inferred at discharge-to-charge transitions only when no cycle column exists (recorded as a warning).
- Units: voltage → V, current → mA, capacity → mAh; specific capacity (mAh g⁻¹) = capacity ÷ active mass converted from the config unit (mg/g). Columns that are already specific are not divided again.
- Config is obeyed literally: target cycles, retention reference cycle, capacity type (charge or discharge branch, and specific mAh g⁻¹ or absolute mAh basis; used for both the cycle curve and retention), coulombic-efficiency definition (discharge/charge or charge/discharge, same-cycle or next-cycle pairing) and figure width (mm/cm/in).
- A config value that is present but not understood is never replaced by a default: the affected metric becomes null, a warning is written and status becomes `partial`. Defaults are used only for absent keys and are recorded in `config_resolved`.
- Missing data is never invented: a missing branch or cycle gives null with a reason, curves break at gaps, and a missing target cycle is listed and labelled "(no data)" in the legend.
- `figure.svg`: panel (a) voltage vs capacity for the target cycles; panel (b) selected capacity vs cycle number with coulombic efficiency on a real right axis and a retention annotation. All text stays editable `<text>`.
- `result.json`: `case_id`, `status`, every field named in the config's `output_contract`, input hashes, column mapping, resolved config, per-cycle capacities/CE/retention, output file hashes, warnings and limitations.

## Limits

- One cell per CSV; vendor exports with extra header lines, Chinese headers, GB18030 encoding and common column-name variants are supported, private binary formats (for example .ndax) are not.
- Capacity-counter decreases are treated as resets and flagged; the script cannot tell a reset from noise.
- Areal or volumetric capacity is not supported and is reported as unsupported.
