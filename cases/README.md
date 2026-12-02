# Synthetic battery cases

These are local contract fixtures, not official hidden challenge cases. Regenerate deterministically from the repository root with the required interpreter and `-B cases/generate_cases.py`. The generator uses only Python's standard library, imports no analyzer, and computes `expected.json` directly from design parameters. It never runs acceptance checks.

| Case | Vendor / language / encoding | Capacity and units | Coverage |
|---|---|---|---|
| 01_neware_mass | Neware / English / UTF-8 | mAh, 10 mg | cycles 1/2/50/100, observed zeros, specific conversion |
| 02_land_ah | LAND / English / UTF-8 | Ah, A, hours; no mass | `x` is time, absolute capacity preserved |
| 03_biologic_preamble | BioLogic / English / UTF-8 BOM | mAh, mV, A | MPT, four text preamble lines, header line 5 |
| 04_chinese_specific | Neware / Chinese / GB18030 | mAh/g, minutes, 8 mg supplied | already specific: do not convert twice |
| 05_noisy | LAND / English / UTF-8 | mAh; no mass | deterministic interior capacity noise, fixed endpoints |
| 06_truncated | Neware / English / UTF-8 | mAh; no mass | final discharge records 40% of full Q and voltage span |
| 07_discharge_only | BioLogic / English / UTF-8 | mAh; no mass | absent charge and CE must stay null |
| 08_inferred_cycles | LAND / English / UTF-8 | mAh; no mass | no cycle/state columns, signed current and rests |
| 09_resets_substeps | Neware / English / UTF-8 | mAh; no mass | 60% + 40% branch substeps, observed zero at each reset |
| 10_separate_capacities | BioLogic / English / UTF-8 | separate charge/discharge mAh | TSV, inactive channel holds cumulative endpoint |
| 11_current_integration | Neware / English / UTF-8 | no Q column, 20 mg | linear 1–3 mA ramps, branch-local time integration, rests |
| 12_rate_return | LAND / English / UTF-8 | mAh, explicit C rate | 1 → 5 → 1 mA, two cycles each; retain return stage |
| 13_nonzero_observed_origin | Neware / English / UTF-8 | mAh; no mass | observed first Q=0.35, expected last−first |

All files have instrument-style text preambles; explicit semantic column roles and units in each case enable raw rereading without guessing generic `x`/`y`. CSV is comma-separated; TSV/MPT are tab-separated. All primary capacity fixtures include observed branch zeros. Integration has no Q column, and case 13 deliberately starts above zero. Each case explicitly requires all four PNG/SVG plots plus `result.json` through its own output contract.

For zero-based cycle position i, charge Q is `2*(1-0.02*i)` mAh (180 instead of 2 for the already-specific case), and full discharge Q is `0.96*charge`. The final truncated discharge multiplies that by 0.4. Specific conversion is `1000/mass_mg`, except already-specific data. Expected CE and retention are calculated from these formula capacities. Reset segment endpoints are 0.6Q and 0.4Q; their sum is Q. Separate columns retain the inactive branch endpoint so their per-cycle range remains exactly Q. Nonzero-origin samples add 0.35 to every observed Q; that offset is excluded from expected delivered capacity.

Voltage is linear in delivered Q over a 1.2 V span (0.48 V for the truncated branch), so interior analytic dQ/dV is `+Q/span` on charge and `-Q/span` on discharge, including the mass conversion. Noise adds `Q*0.0001*sin(4*pi*u)` and vanishes at both endpoints. Expected derivative targets exclude five grid samples at each edge to avoid the specified smoothing edge effect; relative tolerance is 5%. Exact scalar targets use rtol=1e-6 and atol=1e-8. Reset dQ/dV is deliberately unasserted because raw Q restarts between substeps.

Integration uses `I(u)=1+2u` mA, `T=1800Q` seconds, hence the trapezoidal integral is exactly Q and progress is `(u+u²)/2`. Rest rows are zero current; long rest gaps must not enter the branch integral. No capacity or time is inferred outside observed rows. Completeness labels are not numerically asserted: the files do not provide an unambiguous completion marker. The truncated data must be retained without extrapolation. Missing selected cycles remain missing; only case 01 contains 50/100.

`expected.analysis` is an independent numeric subset, not a checker or a complete output prediction. `analytic_targets`, `observations`, and warning concepts document the intended comparisons; they do not redefine controller acceptance. No W3 script, plugin, server, rendering, or platform submission is needed to regenerate these fixtures.
