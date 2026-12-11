---
name: battery-cycle-plot
description: "Required for every battery charge/discharge and cycle-performance plotting case (电池充放电与循环性能作图, /input/case.json with a cycling CSV and JSON config): read this SKILL.md first (if the skill tool fails: cat /skills/weekly-skill/SKILL.md). One stdlib script identifies charge/discharge steps and cycles, converts specific capacity strictly by the JSON config, renders editable figure.svg and writes result.json."
---

# Battery charge/discharge and cycle-performance plot

The model in this harness cannot view images (`read_image` is refused). Do not try to inspect figures visually. Work from the input files, the script output, and `result.json`. Target finishing the first complete deliverable within 3 tool calls.

## Start here (3 steps)

1. **Read inputs in one command**: inspect `/input` (or the task's input directory), reading `/input/task.md`, `/input/case.json`, and any plotting requirement JSON file (`ls -la /input && cat /input/case.json /input/task.md` — whatever exists). Note:
   - `case_id`, `output_contract` (required filenames and `result.json` keys), and output directory (default `/app/output`);
   - the cycling CSV path (`<data.csv>`) and plotting config JSON path (`<config.json>`; if plotting parameters live directly inside `/input/case.json`, pass `/input/case.json`).

2. **Run the bundled stdlib script once**:
   ```bash
   python3 /skills/weekly-skill/scripts/plot_cycles.py <data.csv> <config.json> /app/output
   ```
   - Identical standalone copy is also at `/skills/weekly-skill/plot_cycles.py` (or `<directory of this SKILL.md>/plot_cycles.py` outside Harbor).
   - Pure Python standard library (Python 3.8+); do not `pip install` anything.
   - Writes `/app/output/figure.svg` and `/app/output/result.json`, and prints a JSON summary to stdout. Exit code 0 means both outputs were written (`status` may be `success` or `partial`).

3. **Verify against `output_contract` and finish**:
   - Read `/app/output/result.json` and check `status`, `warnings`, `target_cycles.missing`, `config_unrecognized_keys`, and every key listed in `/input/case.json`'s `output_contract`.
   - `partial` with nulls/warnings is deliberate when data are missing or a config value is unsupported — never fabricate missing curves or override configured calculation definitions.
   - If the case asks for extra `result.json` field names, specific summary numbers, or different output paths not already mapped, update `/app/output/result.json` from the measured numbers in `per_cycle` / `retention` / `config_resolved`, or copy `/skills/weekly-skill/plot_cycles.py` to `/app/work/plot_cycles.py` for a minimal adaptation and re-run into `/app/output`.
   - If the case explicitly requests `figure.png`, convert `/app/output/figure.svg` using `rsvg-convert`, `cairosvg`, or `inkscape` if installed; if none is available, record that limitation honestly.
   - Finish with `ls -la /app/output` and confirm `figure.svg` and `result.json` exist and are non-empty.

## What `plot_cycles.py` guarantees

- **Steps & cycles**: explicit step/state text (`Chg`/`DChg`/`Rest`, `CC`/`CV`, `充`/`放`/`静置`) wins over current sign; BioLogic numeric `mode` is not treated as charge/discharge direction; recorded cycle numbers are preserved (decorated labels like `Cycle 3` or `第3圈` parse as `3`); cycles are inferred at discharge-to-charge transitions only when no cycle column exists (logged in `warnings`).
- **Units & mass**: voltage → V, current → mA, capacity → mAh; specific capacity (`mAh g⁻¹`) divides absolute mAh by configured active mass in grams (`mg`/`g`/`kg`/`µg`); already-specific columns are never divided again.
- **Strict config compliance**: honors target cycles, retention reference cycle (integer, `first`, or `max`), capacity type (charge/discharge branch and specific/absolute basis, driving both the cycle curve and retention), coulombic-efficiency definition (`discharge/charge` or `charge/discharge`, same-cycle or `n+1` next-cycle pairing), and target figure width (`mm`/`cm`/`in`). An explicit but unrecognized definition is never silently replaced with a default: affected metrics become `null`, a warning is recorded, and `status` becomes `partial`.
- **Missing data**: never fabricated; missing branches or cycles are `null`, panel (b) polylines break across gaps while showing markers at every observed point, and missing target cycles are labelled `(no data)` in the panel (a) legend.
- **Outputs**: `figure.svg` has panel (a) voltage vs capacity for target cycles and panel (b) selected capacity vs integer cycle number with CE on a real right axis and retention annotation, all as editable `<text>`. `result.json` records `case_id`, `status`, `output_contract` fields, input SHA-256s, column mapping, resolved config, per-cycle metrics, output SHA-256s, warnings, and limitations.

## Limits

- Single cell per CSV; supports UTF-8/GB18030, vendor preambles (Neware/LAND/Arbin/BioLogic/Chinese headers), ragged rows, counter resets, and current integration; does not read binary instrument files (`.ndax`).
- Decreases in a generic capacity counter are treated as resets with a warning; noise cannot be distinguished from a reset. Areal/volumetric capacity is unsupported and reported as such.
