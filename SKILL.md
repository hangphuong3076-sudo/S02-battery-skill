---
name: battery-plot
description: Analyze battery cycling tables and export voltage-capacity, differential capacity, retention/efficiency and rate-performance figures with source-grounded units and machine-readable results.
---

Inspect the actual supplied case, raw table and output_contract before choosing mappings or outputs. Identify instrument headers, encoding, units, state vocabulary, cycle boundaries, active mass and any explicit C-rate. Read metadata/preamble and representative beginning/end rows of charge and discharge; do not assume generic x/y are voltage/capacity (LAND x may be time). Resolve ambiguous columns explicitly.

The challenge's verified public manifest contains only environment (`/app`) and `resources: []`. It supplies no example cases, hidden schema, paper or original figures. The interface in [README.md](README.md) is a **local convention**, not evidence of official acceptance. Never hardcode case IDs, infer hidden requirements, fabricate required outputs, or claim paper/image agreement. Local smoke tests do not establish official success.

Use [scripts/battery_plot.py](scripts/battery_plot.py) for compatible local cases:

```text
python -B scripts/battery_plot.py --case path/to/case.json --output path/to/output
```

Only numpy, pandas, matplotlib and the standard library are needed; no plugin, MCP, server or network dependency. Use the runtime interpreter/dependency paths assigned by the task. The script exports four real figures in PNG and SVG with editable SVG text, plus result.json containing the shared battery-analysis/v1 analysis. See README for supported contract keys and explicit column/unit mapping.

For a different actual-case interface, compare each requested file, field, dimension, DPI and label with the supported local interface. Adapt the parser/mapping/export in the permitted workspace to that actual contract, preserving its semantics; do not silently discard unfamiliar keys or fill unknown fields with placeholders. If the interface cannot be determined, report the precise missing information instead of inventing an API. Required empty/partial figures should state missing data and retain warnings; do not invent curves to fill them.

Operational SOP: input -> mapping -> calculation -> plotting -> independent acceptance -> delivery.

1. Inventory the actual sample, plot, cycle/reference cycle, efficiency protocol, units, filenames, dimensions, DPI and JSON requirements; distinguish native support, a permitted small adaptation and missing information.
2. Preserve the source and record encoding/header/delimiter and role mapping. Identify samples first: automatic sample/样品/Cell columns or explicit `sample` roles accept one nonempty sample only; multiple samples stop with a split-table error. Process each sample separately with its own evidenced mass.
3. Confirm counter/reset semantics, absolute versus specific units and local branch coverage before computing. Partial data cannot establish full cycle life.
4. Render only observed data and requested cycles. Keep rest, missing voltage/capacity and step boundaries in curves and derivative interpolation; capacity counters retain measured semantics independently of drawable segments. Default plot styling uses inward x/y ticks (`direction="in"`) and no background gridlines.
5. Independently recalculate capacity, CE and retention from raw rows; inspect segment boundaries, units, real CE right-axis binding, filenames, dimensions, finite JSON and warnings. Focus checks on changed behavior.
6. Deliver input hashes, mapping, parameters, command/exit code, dependency versions, artifacts and unverified limits. A successful calculation is not delivery until the actual contract is satisfied. After runner/mapping changes, repeat affected representative cases in three fresh processes and compare numeric/plot semantics, excluding SVG timestamps/IDs. Do not claim this repeat check unless run.

Analysis rules:

- Convert voltage to V and current to mA; normalize Ah to mAh. Convert absolute capacity to mAh g⁻¹ only with supplied positive active mass; preserve already specific data. Integration always starts in absolute mAh and requires its own mass conversion even when the other branch is already specific. Without mass, preserve a measured specific branch but set an unconvertible absolute branch and CE to null, omit that branch's curves and warn; otherwise retain absolute mAh. Never invent mass, electrode reference or C-rate.
- Explicit charge/discharge/rest state wins over current sign. BioLogic numeric `mode` is control mode, not charging direction, and is not an automatic state alias; use signed current unless genuine state is supplied. Use independent charge/discharge columns when provided. Preserve acquisition order; infer cycles only at discharge-to-charge transitions when cycle IDs are absent, with a warning.
- Accumulate observed capacity increments across resets; subtract a nonzero initial observed origin rather than assuming unseen charge. Every decrease in a generic counter is treated as a reset and emits a reset/ambiguity warning: noise can also cause decreases, so confirm cumulative-counter/reset semantics before using this result. Negative capacity counters are rejected with adaptation guidance; inspect a signed counter's actual meaning rather than applying an unverified sign flip. Separate cumulative columns use observed per-cycle max-minus-min. When capacity is absent, integrate absolute current trapezoidally within contiguous branches only. Missing branches are null, retained cycles may be partial, and observed endpoints alone do not prove completeness.
- CE is 100 × discharge/charge without clipping. Retention defaults to the first positive discharge capacity; optional `reference_cycle` selects a positive observed discharge reference. Missing/nonpositive references yield null retention and an explicit warning. `efficiency_ratio` accepts only `discharge/charge`; other explicit protocols fail with adaptation guidance. Use an actual right axis for CE.
- Select cycles 1, 2, 50, 100 by default, skip missing ones with warnings and never substitute. Assign ordered gradient colors, shared across the two branches of each cycle.
- For dQ/dV, separate cycles, branches and contiguous acquisition segments, sort voltage, average Q at duplicate voltage, interpolate Q on the voltage grid **before** smoothing Q with an odd centered moving average and edge padding, then differentiate. Record actual grid/window/method parameters; keep discharge sign and warn on insufficient data. Defaults: 200 grid points, window 7.
- Form contiguous rate stages from representative nonzero absolute current with 5% relative tolerance, preserving return stages. Label real mA values; show C only if explicitly supplied.

Capacity analysis does not require voltage. Missing voltage produces `missing_voltage`, preserved capacity/retention/CE/rate summaries and empty required voltage/dQ plots. A table without any battery signal is rejected. Vendor preamble discovery uses supplied column names or unambiguous semantic headers, retaining encoding/delimiter and BioLogic header-count support; index-only mappings need recognizable headers or an explicit BioLogic header count.

Before interpreting derivative peaks, read the bounded [scientific applicability notes and W5 sources](README.md#scientific-applicability). Fixed point count does not set a universal voltage resolution; smoothing alters edges, duplicate-voltage averaging compresses information, and sorting cannot repair a non-single-valued Q(V). Default cycles, gradient colors and CE right axis are project conventions, not universal journal mandates.

Review result.json warnings, nulls, units, reference cycle and rate boundaries against the raw data. Confirm PNG/SVG files exist and axis labels match numerical units; check CE binds to the right axis, not merely a right-hand label. Validate only the focused tests authorized by the task. Do not upload, push or submit unless separately authorized.
