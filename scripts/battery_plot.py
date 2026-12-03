"""Standalone battery analysis and contract-driven PNG/SVG export."""
import argparse
import csv
import io
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

PLOTS = ("voltage_capacity", "dq_dv", "retention_ce", "rate_performance")
ALIASES = {
    "sample": ("sample", "\u6837\u54c1", "cell"),
    "cycle": ("cycle", "cycleindex", "cyclenumber", "循环序号", "循环号", "循环"),
    "state": ("state", "steptype", "status", "工步类型", "状态"),
    "step": ("step", "stepindex", "工步序号"),
    "time": ("time", "testtime", "totaltime", "时间", "测试时间"),
    "voltage": ("voltage", "ewe", "电压"),
    "current": ("current", "i", "电流"),
    "capacity": ("capacity", "q", "容量", "比容量"),
    "charge_capacity": ("chargecapacity", "充电容量"),
    "discharge_capacity": ("dischargecapacity", "放电容量"),
    "c_rate": ("crate", "rate", "倍率"),
}


def key(value):
    return re.sub(r"[\s_\-/]+", "", re.split(r"[(/\[]", str(value))[0]).lower()


def number(value):
    try:
        result = float(value)
        return result if np.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def normalize_table(table, *, column_roles=None, units=None):
    columns = [dict(c) if isinstance(c, dict) else {"name": str(c)} for c in table["columns"]]
    roles = column_roles or {}
    units = units or {}
    unknown = set(roles) - set(ALIASES)
    if unknown:
        raise ValueError(f"Unknown column roles: {sorted(unknown)}")
    assigned = {}
    for role, selector in roles.items():
        matches = [i for i, c in enumerate(columns) if c["name"] == selector] if isinstance(selector, str) else [selector]
        if len(matches) != 1 or not isinstance(matches[0], int) or not 0 <= matches[0] < len(columns):
            raise ValueError(f"Column mapping for {role} is missing or ambiguous: {selector}")
        if matches[0] in assigned:
            raise ValueError("One column cannot serve multiple roles")
        assigned[matches[0]] = role
    for role, aliases in ALIASES.items():
        if role in assigned.values():
            continue
        matches = [i for i, c in enumerate(columns) if i not in assigned and
                   (c.get("role") == role or key(c.get("quantity", c["name"])) in aliases)]
        if len(matches) > 1:
            raise ValueError(f"Ambiguous {role}; supply column_roles")
        if matches:
            assigned[matches[0]] = role
    out = []
    for i, c in enumerate(columns):
        role = assigned.get(i)
        inferred = re.search(r"\(([^)]+)\)|\[([^]]+)\]|/\s*(mAh/g|mAh|Ah|mV|V|mA|A|s|min|h)$", c["name"])
        unit = units.get(role, units.get(c["name"], c.get("unit")))
        if not unit and inferred:
            unit = next(v for v in inferred.groups() if v)
        out.append({"name": c["name"], "role": role, "unit": unit})
    return {"columns": out, "rows": table["rows"], "warnings": []}


def analyze(table, *, column_roles=None, units=None, active_mass_mg=None,
            selected_cycles=None, dq_dv=None, reference_cycle=None, efficiency_ratio=None):
    if efficiency_ratio not in (None, "discharge/charge"):
        raise ValueError("Unsupported efficiency_ratio; adapt the requested efficiency protocol explicitly")
    normalized = normalize_table(table, column_roles=column_roles, units=units)
    warnings = normalized["warnings"]
    cols = {c["role"]: (i, c["unit"]) for i, c in enumerate(normalized["columns"]) if c["role"]}
    if not set(cols) & {"voltage", "current", "capacity", "charge_capacity", "discharge_capacity"}:
        raise ValueError("No battery signals; inspect data and supply column_roles")
    if "voltage" not in cols:
        warnings.append("missing_voltage: capacity analysis retained; voltage/dQ plots unavailable")
    if active_mass_mg is not None and (number(active_mass_mg) is None or active_mass_mg <= 0):
        raise ValueError("active_mass_mg must be positive")
    capacity_roles = [r for r in ("capacity", "charge_capacity", "discharge_capacity") if r in cols]
    specific = {r: str(cols[r][1]).replace(" ", "") in ("mAh/g", "mAhg⁻¹", "mAhg^-1") for r in capacity_roles}
    is_specific = bool(any(specific.values()) or active_mass_mg is not None)
    capacity_unit = "mAh g⁻¹" if is_specific else "mAh"
    if not is_specific:
        warnings.append("missing_active_mass: absolute capacity retained in mAh")

    def get(row, role):
        if role not in cols:
            return None
        i, unit = cols[role]
        raw = row[i]
        if role in ("state", "sample", "step"):
            if raw is None or (not isinstance(raw, str) and number(raw) is None):
                return None
            text = str(raw).strip()
            return text.lower() if role == "state" else text or None
        if role == "time" and isinstance(raw, str) and ":" in raw:
            parts = raw.split(":")
            if len(parts) != 3:
                raise ValueError(f"Unsupported time: {raw}")
            return sum(float(p) * f for p, f in zip(parts, (3600, 60, 1)))
        value = number(raw)
        if value is None:
            return None
        accepted = {"voltage": {"V": 1, "mV": .001}, "current": {"mA": 1, "A": 1000},
                    "time": {"s": 1, "min": 60, "h": 3600},
                    **{r: {"mAh": 1, "Ah": 1000, "mAh/g": 1, "mAh g⁻¹": 1, "mAh g^-1": 1} for r in capacity_roles}}
        if role in accepted:
            if unit not in accepted[role]:
                raise ValueError(f"Missing/unsupported {role} unit {unit!r}; supply units")
            value *= accepted[role][unit]
        return value

    records = []
    inferred_cycle, previous = 1, None
    if "cycle" not in cols:
        warnings.append("inferred_cycles: incremented at discharge-to-charge transitions")
    parsed = []
    for row_index, row in enumerate(normalized["rows"]):
        if len(row) != len(normalized["columns"]):
            raise ValueError(f"Row {row_index + 1} has wrong column count")
        parsed.append({role: get(row, role) for role in cols})
    samples = {r["sample"] for r in parsed if r.get("sample") is not None}
    if len(samples) > 1:
        raise ValueError("Multiple samples detected; split the table by sample before analysis")
    if any(r.get(role) is not None and r[role] < 0 for r in parsed for role in capacity_roles):
        raise ValueError("Negative capacity counter unsupported; verify signed-counter semantics and adapt to a nonnegative cumulative branch counter")
    for row_index, r in enumerate(parsed):
        state = r.get("state")
        if state:
            if "dchg" in state or "discharge" in state or "放电" in state:
                branch = "discharge"
            elif "chg" in state or "charge" in state or "充电" in state:
                branch = "charge"
            elif "rest" in state or "静置" in state:
                branch = None
            else:
                branch = None
                warnings.append(f"unrecognized_state: row {row_index + 1}: {state}")
        else:
            current = r.get("current")
            branch = "charge" if current and current > 0 else "discharge" if current and current < 0 else None
            if current is None:
                # Independent cumulative columns can remain nonzero on the other branch.
                for neighbor_index in (row_index - 1, row_index + 1):
                    if not 0 <= neighbor_index < len(parsed):
                        continue
                    neighbor = parsed[neighbor_index]
                    if "cycle" in cols and neighbor["cycle"] != r["cycle"]:
                        continue
                    changed = [b for b in ("charge", "discharge")
                               if r.get(b + "_capacity") is not None and neighbor.get(b + "_capacity") is not None
                               and r[b + "_capacity"] != neighbor[b + "_capacity"]]
                    if len(changed) == 1:
                        branch = changed[0]
                        break
                if branch is None:
                    present = [b for b in ("charge", "discharge") if r.get(b + "_capacity") is not None and r[b + "_capacity"] > 0]
                    branch = present[0] if len(present) == 1 else None
        if "cycle" not in cols:
            if previous == "discharge" and branch == "charge":
                inferred_cycle += 1
            cycle = inferred_cycle
        else:
            cycle = r["cycle"]
            if cycle is None:
                raise ValueError(f"Missing cycle at row {row_index + 1}")
        if branch:
            previous = branch
        records.append(dict(r, cycle=cycle, branch=branch, row_index=row_index))

    params = {"grid_points": 200, "window": 7}
    if dq_dv:
        if set(dq_dv) - set(params):
            raise ValueError("Unknown dq_dv parameters")
        params.update(dq_dv)
    n, window = params["grid_points"], params["window"]
    if not isinstance(n, int) or n < 3 or not isinstance(window, int) or window < 1 or window % 2 != 1 or window > n:
        raise ValueError("dq_dv requires grid_points >= 3 and positive odd window <= grid_points")
    params["method"] = "linear interpolation; centered moving average Q; gradient"
    cycle_ids = list(dict.fromkeys(r["cycle"] for r in records))
    selected = [1, 2, 50, 100] if selected_cycles is None else selected_cycles
    for cycle in selected:
        if cycle not in cycle_ids:
            warnings.append(f"selected_cycle_absent: {cycle}")
    cycles, curves, derivatives, rates = [], [], [], []
    for cycle in cycle_ids:
        cr = [r for r in records if r["cycle"] == cycle]
        capacities = {}
        for branch in ("charge", "discharge"):
            br = [r for r in cr if r["branch"] == branch]
            if not br:
                capacities[branch] = None
                warnings.append(f"missing_branch: cycle {cycle} {branch}")
                continue
            separate = branch + "_capacity"
            role = separate if separate in cols else "capacity" if "capacity" in cols else None
            # Integration starts in absolute mAh regardless of the other branch's unit.
            mass_factor = 1
            if is_specific and not specific.get(role, False):
                if active_mass_mg is None:
                    capacities[branch] = None
                    warnings.append(f"missing_active_mass: cycle {cycle} {branch}: absolute {'measured' if role else 'integrated'} capacity cannot convert to {capacity_unit}; branch and curves omitted")
                    continue
                mass_factor = 1000 / active_mass_mg
            q, volts, point_rows, total, last, last_row = [], [], [], 0., None, None
            if role == separate:
                observed = [r[role] for r in cr if r.get(role) is not None]
                origin = min(observed) if observed else None
                capacities[branch] = (max(observed) - origin) * mass_factor if observed else None
                for r in br:
                    if r.get(role) is not None and r.get("voltage") is not None:
                        q.append((r[role] - origin) * mass_factor)
                        volts.append(r["voltage"])
                        point_rows.append(r)
            else:
                valid_count = 0
                for r in br:
                    value = r.get(role) if role else None
                    if role:
                        if value is None:
                            last = None
                            continue
                        if last is not None:
                            if value < last:
                                warnings.append(f"capacity_reset_or_ambiguity: cycle {cycle} {branch}: decreasing counter treated as reset; confirm cumulative-counter/reset semantics (noise can also decrease readings)")
                            total += value - last if value >= last else value
                        last = value
                    else:
                        if r.get("time") is None or r.get("current") is None:
                            last_row = None
                            continue
                        if last_row is not None and r["row_index"] == last_row["row_index"] + 1 and r.get("step") == last_row.get("step"):
                            dt = r["time"] - last_row["time"]
                            if dt < 0:
                                warnings.append(f"time_reset: cycle {cycle} {branch}")
                            else:
                                total += (abs(r["current"]) + abs(last_row["current"])) * .5 * dt / 3600
                        last_row = r
                    valid_count += 1
                    if r.get("voltage") is not None:
                        q.append(total * mass_factor)
                        volts.append(r["voltage"])
                        point_rows.append(r)
                capacities[branch] = total * mass_factor if valid_count >= 2 else None
            if capacities[branch] is None:
                warnings.append(f"insufficient_capacity_data: cycle {cycle} {branch}")
            if not role:
                warnings.append(f"integrated_capacity: cycle {cycle} {branch}")
            if cycle not in selected or not volts:
                continue
            segments = []
            for value, voltage, row in zip(q, volts, point_rows):
                if (not segments or row["row_index"] != segments[-1][-1][2]["row_index"] + 1
                        or row.get("step") != segments[-1][-1][2].get("step")):
                    segments.append([])
                segments[-1].append((value, voltage, row))
            for segment in segments:
                q = [point[0] for point in segment]
                volts = [point[1] for point in segment]
                curves.append({"cycle": cycle, "branch": branch, "capacity": q, "voltage_v": volts})
                unique = sorted(set(volts))
                if len(unique) < 3:
                    warnings.append(f"dq_dv_skipped: cycle {cycle} {branch}: fewer than three distinct voltages")
                    continue
                means = [np.mean([v for v, x in zip(q, volts) if x == voltage]) for voltage in unique]
                grid = np.linspace(unique[0], unique[-1], n)
                interp = np.interp(grid, unique, means)
                smooth = np.convolve(np.pad(interp, window // 2, mode="edge"), np.ones(window) / window, mode="valid")
                derivatives.append({"cycle": cycle, "branch": branch, "voltage_v": grid.tolist(),
                                    "dq_dv": np.gradient(smooth, grid).tolist(), "capacity_unit": capacity_unit})
        charge, discharge = capacities["charge"], capacities["discharge"]
        completeness = "unknown" if charge is not None and discharge is not None else "discharge_only" if discharge is not None else "partial"
        cycles.append({"cycle": cycle, "charge_capacity": charge, "discharge_capacity": discharge,
                       "coulombic_efficiency_pct": 100 * discharge / charge if charge and charge > 0 and discharge is not None else None,
                       "retention_pct": None, "completeness": completeness})
        currents = [abs(r["current"]) for r in cr if r["branch"] and r.get("current")]
        supplied_rates = [abs(r["c_rate"]) for r in cr if r.get("c_rate")]
        rates.append((cycle, float(np.median(currents)) if currents else None,
                      float(np.median(supplied_rates)) if supplied_rates else None))
    reference = next((c for c in cycles if c["discharge_capacity"] is not None and c["discharge_capacity"] > 0
                      and (reference_cycle is None or c["cycle"] == reference_cycle)), None)
    if reference is None:
        warnings.append(f"invalid_reference_cycle: {reference_cycle!r}: missing or nonpositive discharge capacity; retention unavailable")
    for c in cycles:
        if reference and c["discharge_capacity"] is not None:
            c["retention_pct"] = 100 * c["discharge_capacity"] / reference["discharge_capacity"]
    stages, group = [], []
    for cycle, current, c_rate in rates:
        if current is None:
            group = []
            continue
        if group and abs(current - float(np.median(group))) <= .05 * float(np.median(group)) and c_rate == stages[-1]["c_rate"]:
            group.append(current)
            stages[-1].update(end_cycle=cycle, current_ma=float(np.median(group)))
        else:
            group = [current]
            stages.append({"start_cycle": cycle, "end_cycle": cycle, "current_ma": current, "c_rate": c_rate})
    warnings.append("completeness_unknown: no endpoint metadata; observed branches do not prove full cycles")
    return {"schema_version": "battery-analysis/v1", "capacity_unit": capacity_unit,
            "warnings": list(dict.fromkeys(warnings)), "reference_cycle": reference["cycle"] if reference else None,
            "cycles": cycles, "voltage_capacity": curves, "dq_dv": derivatives,
            "dq_dv_parameters": params, "rate_stages": stages}


def read_table(path, *, column_roles=None):
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Data must be UTF-8/BOM or GB18030")
    lines = text.splitlines()
    header = None
    for line in lines:
        match = re.search(r"Nb header lines\s*:\s*(\d+)", line)
        if match:
            header = int(match.group(1)) - 1
            break
    names = [v for v in (column_roles or {}).values() if isinstance(v, str)]
    candidates = [header] if header is not None else range(len(lines))
    for index in candidates:
        if not 0 <= index < len(lines):
            raise ValueError("BioLogic header index outside file")
        for delimiter in ("\t", ",", ";"):
            columns = [c.strip() for c in next(csv.reader([lines[index]], delimiter=delimiter))]
            if len(columns) < 2 or (names and not all(columns.count(name) == 1 for name in names)):
                continue
            if not names and header is None:
                try:
                    identified = normalize_table({"columns": columns, "rows": []})
                except ValueError:
                    continue
                roles = {c["role"] for c in identified["columns"] if c["role"]}
                if len(roles) < 2 or not roles & {"voltage", "current", "capacity", "charge_capacity", "discharge_capacity"}:
                    continue
            frame = pd.read_csv(io.StringIO("\n".join(lines[index:])), sep=delimiter, engine="python",
                                dtype=str, keep_default_na=False)
            frame.columns = columns
            return {"columns": list(frame.columns), "rows": frame.where(pd.notna(frame), None).values.tolist()}
    raise ValueError("Cannot identify a battery table header; supply explicit mapped column names or adapt the verified instrument format")


def render(kind, analysis, options):
    size = options.get("figsize", [7, 4.5])
    dpi = options.get("dpi", 150)
    if "width" in options or "height" in options:
        size = [options.get("width", size[0] * dpi) / dpi, options.get("height", size[1] * dpi) / dpi]
    fig, ax = plt.subplots(figsize=size, dpi=dpi)
    unit = analysis["capacity_unit"]
    capacity_label = f"{'Specific capacity' if 'g' in unit else 'Capacity'} ({unit})"
    cycle_ids = list(dict.fromkeys(c["cycle"] for c in analysis["voltage_capacity"]))
    colors = dict(zip(cycle_ids, plt.get_cmap("viridis")(np.linspace(.12, .88, max(1, len(cycle_ids))))))
    axes = {}
    if kind in ("voltage_capacity", "dq_dv"):
        for curve in analysis[kind]:
            branch = curve["branch"]
            x = curve["capacity"] if kind == "voltage_capacity" else curve["voltage_v"]
            y = curve["voltage_v"] if kind == "voltage_capacity" else curve["dq_dv"]
            ax.plot(x, y, color=colors[curve["cycle"]], linestyle="-" if branch == "charge" else "--",
                    label=f"Cycle {curve['cycle']} {branch}")
        axes = {"x_label": capacity_label if kind == "voltage_capacity" else "Voltage (V)",
                "y_label": "Voltage (V)" if kind == "voltage_capacity" else f"dQ/dV ({unit} V⁻¹)"}
    else:
        cycles = analysis["cycles"]
        x = [c["cycle"] for c in cycles]
        def values(field):
            return [np.nan if c[field] is None else c[field] for c in cycles]
        if kind == "retention_ce":
            ax.plot(x, values("retention_pct"), "o-", label="Capacity retention")
            right = ax.twinx()
            right.plot(x, values("coulombic_efficiency_pct"), "s--", color="tab:orange", label="Coulombic efficiency")
            axes = {"x_label": "Cycle number", "y_label": "Capacity retention (%)",
                    "y_right_label": "Coulombic efficiency (%)", "ce_axis": "right"}
            right.set_ylabel(options.get("labels", {}).get("y_right_label", axes["y_right_label"]))
        else:
            ax.plot(x, values("discharge_capacity"), "o-", label="Discharge")
            ax.plot(x, values("charge_capacity"), "s--", label="Charge")
            for stage in analysis["rate_stages"]:
                label = f"{stage['current_ma']:g} mA"
                if stage["c_rate"] is not None:
                    label += f" ({stage['c_rate']:g} C)"
                ax.text((stage["start_cycle"] + stage["end_cycle"]) / 2, .96, label,
                        transform=ax.get_xaxis_transform(), ha="center", va="top", fontsize=8)
            axes = {"x_label": "Cycle number", "y_label": capacity_label}
    labels = options.get("labels", {})
    if set(labels) - {"x_label", "y_label", "y_right_label"}:
        raise ValueError("Unknown labels; adapt actual output_contract")
    axes.update(labels)
    ax.set_xlabel(axes["x_label"])
    ax.set_ylabel(axes["y_label"])
    if options.get("title"):
        ax.set_title(options["title"])
    for axis in fig.axes:
        axis.tick_params(axis="both", which="both", direction="in")
        axis.grid(False)
    if ax.lines:
        handles, labels = ax.get_legend_handles_labels()
        entries = dict(zip(labels, handles))
        ax.legend(entries.values(), entries.keys(), fontsize=7)
    else:
        ax.text(.5, .5, "No usable selected data", transform=ax.transAxes, ha="center")
    fig.tight_layout()
    return fig, axes


def run(case_path, output):
    case_path, output = Path(case_path), Path(output)
    case = json.loads(case_path.read_text(encoding="utf-8-sig"))
    for field in ("case_id", "data_file"):
        if field not in case:
            raise ValueError(f"Missing case field: {field}")
    contract = case.get("output_contract", {})
    allowed_contract = {"required_files", "required_fields", "filenames", "figsize", "width", "height", "dpi", "labels", "title", "plots"}
    if set(contract) - allowed_contract:
        raise ValueError(f"Unsupported output_contract keys: {sorted(set(contract) - allowed_contract)}; inspect and adapt actual contract")
    if set(contract.get("plots", {})) - set(PLOTS):
        raise ValueError("Unknown output_contract.plots keys; adapt actual contract")
    fields = contract.get("required_fields", ["case_id", "analysis", "artifacts", "warnings"])
    if set(fields) - {"case_id", "analysis", "artifacts", "warnings"}:
        raise ValueError("Unsupported required_fields; adapt actual contract rather than inventing values")
    kinds = case.get("plot_types", list(PLOTS))
    if not kinds or set(kinds) - set(PLOTS):
        raise ValueError("Unsupported plot_types")
    analysis = analyze(read_table(case_path.parent / case["data_file"], column_roles=case.get("column_roles")), **{k: case[k] for k in
                       ("column_roles", "units", "active_mass_mg", "selected_cycles", "dq_dv", "reference_cycle", "efficiency_ratio") if k in case})
    filenames = contract.get("filenames", {})
    names = {kind: filenames.get(kind, {ext: f"{kind}.{ext}" for ext in ("png", "svg")}) for kind in kinds}
    planned = [name for paths in names.values() for name in paths.values()] + ["result.json"]
    if set(contract.get("required_files", planned)) - set(planned):
        raise ValueError("Unmapped required_files; map each plot with filenames: {plot_type: {png: path, svg: path}}; result must be result.json")
    for kind, paths in names.items():
        if set(paths) != {"png", "svg"}:
            raise ValueError(f"{kind} requires both png and svg filenames")
        for ext, name in paths.items():
            path = Path(name)
            if path.is_absolute() or ".." in path.parts or path.suffix.lower() != "." + ext:
                raise ValueError("Artifact paths must be relative with the matching extension")
    if len(planned) != len(set(planned)):
        raise ValueError("Artifact filenames must be unique")
    output.mkdir(parents=True, exist_ok=True)
    artifacts = []
    matplotlib.rcParams["svg.fonttype"] = "none"
    for kind in kinds:
        options = {k: contract[k] for k in ("figsize", "width", "height", "dpi", "labels", "title") if k in contract}
        overrides = contract.get("plots", {}).get(kind, {})
        if set(overrides) - {"figsize", "width", "height", "dpi", "labels", "title"}:
            raise ValueError("Unsupported per-plot options; adapt actual output_contract")
        options.update(overrides)
        fig, axes = render(kind, analysis, options)
        try:
            for ext, name in names[kind].items():
                target = output / name
                target.parent.mkdir(parents=True, exist_ok=True)
                fig.savefig(target, format=ext, dpi=options.get("dpi", 150))
                artifacts.append({"kind": kind, "path": Path(name).as_posix(), "axes": axes.copy()})
        finally:
            plt.close(fig)
    result = {"case_id": case["case_id"], "analysis": analysis, "artifacts": artifacts, "warnings": analysis["warnings"]}
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="Local case JSON; data_file is relative to it")
    parser.add_argument("--output", required=True, help="Output directory for result.json and PNG/SVG figures")
    args = parser.parse_args()
    try:
        run(args.case, args.output)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(2, f"battery_plot: {exc}\n")


if __name__ == "__main__":
    main()
