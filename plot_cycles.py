#!/usr/bin/env python3
"""Plot battery cycling data with only Python's standard library."""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


VERSION = "2.0"
DELIMITERS = (",", "\t", ";")
ROLE_ALIASES = {
    "cycle": ("cycle", "cycleindex", "cyclenumber", "cycleno", "cycleid", "循环", "循环号", "循环序号"),
    "step": ("step", "stepindex", "stepno", "工步号", "工步序号"),
    "state": ("state", "steptype", "stepname", "status", "mode", "工步类型", "工步名称", "状态"),
    "time": ("testtime", "totaltime", "elapsedtime", "steptime", "time", "时间", "测试时间"),
    "voltage": ("voltage", "ewe", "ecell", "potential", "u", "电压"),
    "current": ("current", "i", "电流"),
    "capacity": ("capacity", "q", "cap", "容量"),
    "specific_capacity": ("speccap", "specificcapacity", "比容量"),
    "charge_capacity": ("chargecapacity", "chgcap", "chgcapacity", "充电容量", "qcharge"),
    "charge_specific": ("chgspeccap", "chargespecificcapacity", "充电比容量"),
    "discharge_capacity": ("dischargecapacity", "dchgcap", "dischgcap", "dischargecap", "放电容量", "qdischarge"),
    "discharge_specific": ("dchgspeccap", "dischargespecificcapacity", "放电比容量"),
}
ROLE_NAMES = dict((alias, role) for role, aliases in ROLE_ALIASES.items() for alias in aliases)
MAP_KEYS = ("columns", "columnmap", "columnroles")
UNIT_KEYS = ("units", "columnunits")
CONFIG_MAP_KEYS = set(MAP_KEYS + UNIT_KEYS + ("outputcontract",))
KNOWN_TOP_LEVEL = (
    "case_id", "status", "inputs", "column_mapping", "units", "config_resolved", "per_cycle",
    "target_cycles", "retention", "outputs", "source", "changes", "warnings", "limitations",
    "config_unrecognized_keys", "generated_at", "error",
)
COLORS = ("#2878b5", "#d9534f", "#4b9b69", "#8a65a5", "#dc8b2b", "#268f91",
          "#bd5b91", "#6d7885", "#97a52a", "#5748a1")


def _norm(value):
    return "".join(character for character in str(value).casefold() if character.isalnum())


def _unit_norm(value):
    text = str(value or "").strip().lower()
    text = re.sub(r"\s*g\s*(?:\^?-1|⁻¹)$", "/g", text)
    text = text.replace("μ", "u").replace("µ", "u")
    text = text.replace(" ", "").replace("·", "")
    return text


def _header_parts(name):
    text = str(name).strip()
    unit = None
    match = re.search(r"\(([^()]*)\)\s*$|\[([^\[\]]*)\]\s*$", text)
    if match:
        unit = match.group(1) or match.group(2)
        text = text[:match.start()].strip()
    else:
        match = re.search(r"(?:/|_)\s*(mAh\s*/\s*g|Ah\s*/\s*kg|mAh\s*/\s*kg|"
                          r"mAh\s*g(?:\s*\^?-?1|\s*⁻¹)?|Ah|mAh|uAh|μAh|µAh|"
                          r"mV|V|mA|A|uA|μA|µA|s|sec|min|h|hr|Wh)\s*$", text, re.I)
        if match:
            unit = match.group(1)
            text = text[:match.start()].strip()
    return text, unit


def _role_from_header(name):
    base, unused_unit = _header_parts(name)
    return ROLE_NAMES.get(_norm(base))


def _canonical_role(name):
    normalized = _norm(name)
    canonical_names = {_norm(role): role for role in ROLE_ALIASES}
    return ROLE_NAMES.get(normalized, canonical_names.get(normalized))


def _is_number(value):
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _number(value):
    if not _is_number(value):
        return None
    return float(value)


def _numeric_cell(role, value):
    if role == "time" and isinstance(value, str) and ":" in value:
        parts = value.strip().split(":")
        if len(parts) == 3 and all(_number(part) is not None for part in parts):
            hours, minutes, seconds = [float(part) for part in parts]
            return hours * 3600.0 + minutes * 60.0 + seconds
    return _number(value)


def _cycle_value(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    number = _number(text)
    if number is None:
        match = re.fullmatch(
            r"(?:(?:cycle)\s*[-_\s]*|第\s*)?([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
            r"(?:\s*(?:st|nd|rd|th|圈|循环|cycle))?",
            text, re.I,
        )
        if not match:
            return text
        number = _number(match.group(1))
        if number is None:
            return text
    if number.is_integer():
        return int(number)
    return number


VALUE_MEMBER_KEYS = frozenset(("value", "val", "amount", "number", "数值", "值", "数量", "大小"))
UNIT_MEMBER_KEYS = frozenset(("unit", "units", "单位"))


def _value_member(mapping):
    numeric_members = []
    for key, value in mapping.items():
        normalized = _norm(key)
        if normalized in VALUE_MEMBER_KEYS:
            return key, value
        if normalized not in UNIT_MEMBER_KEYS and _number(value) is not None:
            numeric_members.append((key, value))
    return numeric_members[0] if len(numeric_members) == 1 else (None, None)


def _unit_member(mapping):
    for key, value in mapping.items():
        if _norm(key) in UNIT_MEMBER_KEYS:
            return key, value
    return None, None


def _is_value_unit_object(value, config_field=False):
    if not isinstance(value, dict):
        return False
    key, unused_member = _value_member(value)
    if key is None:
        return False
    if _norm(key) in VALUE_MEMBER_KEYS:
        return True
    unit_key, unused_unit = _unit_member(value)
    return unit_key is not None or config_field


def _entry_value(entry):
    value = entry["value"]
    unit = None
    if isinstance(value, dict):
        value_key, value_member = _value_member(value)
        unit_key, unit_member = _unit_member(value)
        unit = unit_member if unit_key is not None else None
        value = value_member if value_key is not None else None
    parent = entry.get("parent")
    if unit is None and isinstance(parent, dict):
        unit = parent.get("unit")
        if unit is None:
            unit = parent.get("单位")
    if unit is None:
        suffix = re.search(r"(?:mg|kg|ug|μg|µg|g|mm|cm|inch|in|pt)$", entry["norm"], re.I)
        if suffix:
            unit = suffix.group(0)
    if unit is None and isinstance(parent, dict):
        key_norm = entry["norm"]
        for sibling, sibling_value in parent.items():
            sibling_norm = _norm(sibling)
            if sibling_norm == key_norm + "unit" and not isinstance(sibling_value, dict):
                unit = sibling_value
                break
    parsed = _number(value)
    if parsed is not None:
        return parsed, unit
    if isinstance(value, str):
        match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-zμµ]+(?:\s*/\s*[A-Za-zμµ0-9^⁻-]+)?)?\s*$", value)
        if match:
            return float(match.group(1)), unit or match.group(2)
    return None, unit


def _walk_config(config):
    entries = []

    def visit(obj, prefix="", parent=None):
        if not isinstance(obj, dict):
            return
        for key, value in obj.items():
            path = prefix + "." + str(key) if prefix else str(key)
            norm = _norm(key)
            entry = {"key": str(key), "norm": norm, "path": path, "value": value, "parent": obj}
            entries.append(entry)
            if (isinstance(value, dict) and norm not in ("outputcontract",)
                    and not _is_value_unit_object(value, _config_field_key(norm))):
                visit(value, path, obj)

    visit(config)
    return entries


def _inside_config_mapping(entry):
    return any(_norm(part) in CONFIG_MAP_KEYS for part in entry["path"].split(".")[:-1])


def _retention_config_key(normalized):
    return (any(token in normalized for token in ("retention", "保持率", "baseline", "基准"))
            or (any(token in normalized for token in ("reference", "ref"))
                and any(token in normalized for token in ("cycle", "循环"))))


def _matches_config_key(normalized, category):
    if normalized.endswith("unit"):
        return False
    if category == "mass":
        return "mass" in normalized or "质量" in normalized
    if category == "retention_reference":
        return _retention_config_key(normalized)
    if category == "target_cycles":
        return (any(token in normalized for token in ("cycle", "循环", "圈"))
                and not _retention_config_key(normalized))
    if category == "capacity_type":
        return ((("capacity" in normalized or "容量" in normalized)
                 and any(token in normalized for token in ("type", "kind", "basis", "mode", "use", "selected", "类型")))
                or normalized == "容量类型")
    if category == "ce_definition":
        return (any(token in normalized for token in ("coulomb", "库仑", "efficiency", "效率"))
                or normalized == "ce" or (normalized.startswith("ce") and len(normalized) <= 14))
    if category == "figure_width":
        return "width" in normalized or "宽" in normalized
    return False


def _config_field_key(normalized):
    return (normalized == "caseid"
            or any(_matches_config_key(normalized, category)
                   for category in ("mass", "target_cycles", "retention_reference",
                                    "capacity_type", "ce_definition", "figure_width")))


def _find_config_entry(entries, category):
    for entry in entries:
        if not _inside_config_mapping(entry) and _matches_config_key(entry["norm"], category):
            return entry
    return None


def _config_raw(entry):
    if entry is None:
        return None
    return entry["value"]


def _config_value(entry):
    if entry is None:
        return None
    value = entry["value"]
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def _unit_suffix(normalized, allowed):
    for suffix in sorted(allowed, key=len, reverse=True):
        if normalized.endswith(suffix):
            return suffix
    return None


def _mass_g(config, entries, warnings):
    entry = _find_config_entry(entries, "mass")
    if entry is None:
        return {"value": None, "source": "default", "raw": None}
    value, unit = _entry_value(entry)
    normalized = _unit_norm(unit)
    if not normalized:
        suffix = _unit_suffix(entry["norm"], ("mg", "kg", "ug", "μg", "µg", "g"))
        normalized = _unit_norm(suffix)
    factors = {"mg": 0.001, "g": 1.0, "kg": 1000.0, "ug": 0.000001,
               "μg": 0.000001, "µg": 0.000001}
    if value is None or value <= 0 or normalized not in factors:
        return {"value": None, "source": "unrecognized", "raw": _config_raw(entry)}
    return {"value": value * factors[normalized], "source": "config", "raw": _config_raw(entry)}


def _parse_targets(entry):
    if entry is None:
        return None
    value = entry["value"]
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str):
        whole_cycle = _cycle_value(value)
        if isinstance(whole_cycle, (int, float)):
            items = [value]
        else:
            items = re.split(r"[,;]+", value.strip())
            if len(items) == 1:
                items = re.split(r"\s+", value.strip())
    else:
        return []
    parsed = []
    for item in items:
        cycle = _cycle_value(item)
        if cycle is None:
            continue
        if cycle not in parsed:
            parsed.append(cycle)
    return parsed


def _parse_capacity_type(entry, default_basis):
    if entry is None:
        return {
            "value": {"branch": "discharge", "basis": default_basis},
            "source": "default",
            "raw": None,
            "branch_source": "default",
            "basis_source": "default",
        }
    raw = _config_raw(entry)
    normalized = _norm(_config_value(entry) or "")
    unsupported = any(token in normalized for token in ("areal", "volumetric", "面积", "体积"))
    if any(token in normalized for token in ("discharge", "dchg", "dischg", "dis", "放")):
        branch, branch_source = "discharge", "config"
    elif any(token in normalized for token in ("charge", "chg", "充")):
        branch, branch_source = "charge", "config"
    else:
        branch, branch_source = None, "unrecognized"
    if unsupported:
        basis, basis_source = None, "unrecognized"
    elif any(token in normalized for token in ("specific", "比容量", "mahg", "gravimetric")):
        basis, basis_source = "specific", "config"
    elif any(token in normalized for token in ("absolute", "total", "mah")):
        basis, basis_source = "absolute", "config"
    else:
        basis, basis_source = None, "unrecognized"
    if branch is None and basis is not None and not unsupported:
        branch, branch_source = "discharge", "default"
    if basis is None and branch is not None and not unsupported:
        basis, basis_source = default_basis, "default"
    source = ("unrecognized" if unsupported or branch is None or basis is None
              else "config")
    return {
        "value": {"branch": branch, "basis": basis},
        "source": source,
        "raw": raw,
        "branch_source": branch_source,
        "basis_source": basis_source,
    }


def _parse_retention_reference(entry):
    if entry is None:
        return {"value": "first", "source": "default", "raw": None}
    raw = _config_raw(entry)
    value = _config_value(entry)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        cycle = _cycle_value(value)
        return {"value": cycle, "source": "config", "raw": raw}
    text = str(value or "").strip().casefold()
    normalized = _norm(text)
    if normalized in ("first", "firstvalid"):
        return {"value": "first", "source": "config", "raw": raw}
    if normalized in ("max", "maximum", "peak"):
        return {"value": "max", "source": "config", "raw": raw}
    cycle = _cycle_value(text)
    if cycle is not None and isinstance(cycle, (int, float)):
        return {"value": cycle, "source": "config", "raw": raw}
    return {"value": None, "source": "unrecognized", "raw": raw}


def _ce_branch(value):
    text = str(value or "").casefold()
    normalized = _norm(text)
    if (any(token in normalized for token in ("discharge", "dischg", "dchg", "dis"))
            or normalized == "d" or normalized.startswith("qd") or "放" in text):
        return "discharge"
    if (any(token in normalized for token in ("charge", "chg"))
            or normalized in ("c", "ch", "qc") or normalized.startswith("qch") or "充" in text):
        return "charge"
    return None


def _ce_definition(value):
    if isinstance(value, dict):
        numerator = value.get("numerator", value.get("num"))
        denominator = value.get("denominator", value.get("den"))
        if numerator is not None and denominator is not None:
            numerator = _ce_branch(numerator)
            denominator = _ce_branch(denominator)
            if numerator and denominator and numerator != denominator:
                return numerator + "/" + denominator, " ".join(str(item) for item in value.values())
        return None, " ".join(str(item) for item in value.values())
    text = str(value or "")
    parts = re.split(r"\s*(?:/|／|\bover\b)\s*", text, maxsplit=1, flags=re.I)
    if len(parts) == 2:
        numerator = _ce_branch(parts[0])
        denominator = _ce_branch(parts[1])
        if numerator and denominator and numerator != denominator:
            return numerator + "/" + denominator, text
    return None, text


def _parse_ce(entry):
    if entry is None:
        definition, source, raw, text = "discharge/charge", "default", None, ""
    else:
        raw = _config_raw(entry)
        value = _config_value(entry)
        definition, text = _ce_definition(value)
        if isinstance(value, dict):
            text += " " + " ".join(str(key) for key in value.keys())
        source = "config" if definition else "unrecognized"
    if source == "unrecognized":
        return {"resolved": {"value": None, "source": source, "raw": raw},
                "pairing": {"value": None, "source": source, "raw": raw}}
    next_cycle = bool(re.search(r"n\s*\+\s*1|\bnext\b|\bfollowing\b|下一个|下一周期", text, re.I))
    pairing = {"numerator": definition.split("/")[0], "denominator": definition.split("/")[1],
               "partner": "next" if next_cycle else "same"}
    resolved = {"value": definition, "source": source, "raw": raw}
    return {"resolved": resolved, "pairing": {"value": pairing, "source": source, "raw": raw}}


def _width_mm(entry, warnings):
    if entry is None:
        warnings.append("default_figure_width: using 89 mm")
        return {"value": 89.0, "source": "default", "raw": None}
    raw = _config_raw(entry)
    value, unit = _entry_value(entry)
    normalized = _unit_norm(unit)
    if not normalized:
        normalized = _unit_suffix(entry["norm"], ("inch", "mm", "cm", "in", "pt")) or ""
    if value is None or value <= 0:
        return {"value": None, "source": "unrecognized", "raw": raw}
    if not normalized:
        if value <= 20:
            normalized = "in"
            warnings.append("figure_width_unit_assumed: bare width <= 20 interpreted as inches")
        else:
            normalized = "mm"
            warnings.append("figure_width_unit_assumed: bare width > 20 interpreted as millimetres")
    factor = {"mm": 1.0, "cm": 10.0, "in": 25.4, "inch": 25.4, "pt": 25.4 / 72.0}.get(normalized)
    if factor is None:
        return {"value": None, "source": "unrecognized", "raw": raw}
    return {"value": value * factor, "source": "config", "raw": raw}


def _config_unrecognized(entries):
    config_fields = [
        entry for entry in entries
        if not _inside_config_mapping(entry)
        and (entry["norm"] == "caseid"
             or any(_matches_config_key(entry["norm"], category)
                    for category in ("mass", "target_cycles", "retention_reference",
                                     "capacity_type", "ce_definition", "figure_width")))
    ]
    value_objects = [
        entry["path"] for entry in entries
        if isinstance(entry["value"], dict)
        and _is_value_unit_object(entry["value"], _config_field_key(entry["norm"]))
    ]
    unknown = []
    for entry in entries:
        normalized = entry["norm"]
        if _inside_config_mapping(entry) or normalized in CONFIG_MAP_KEYS:
            continue
        if normalized in ("caseid", "value", "unit"):
            continue
        if (any(_matches_config_key(normalized, category)
                for category in ("mass", "target_cycles", "retention_reference",
                                 "capacity_type", "ce_definition", "figure_width"))
                or (normalized.endswith("unit")
                    and any(_matches_config_key(normalized[:-4], category)
                            for category in ("mass", "target_cycles", "retention_reference",
                                             "capacity_type", "ce_definition", "figure_width")))):
            continue
        if any(entry["path"].startswith(field["path"] + ".") for field in config_fields):
            continue
        if any(entry["path"].startswith(path + ".") for path in value_objects):
            continue
        if isinstance(entry["value"], dict) and "value" not in entry["value"]:
            continue
        if entry["key"] not in unknown:
            unknown.append(entry["key"])
    return unknown


def _config_maps(config):
    mappings = {}
    units = {}
    for entry in _walk_config(config):
        value = entry["value"]
        normalized = entry["norm"]
        if normalized in MAP_KEYS and isinstance(value, dict):
            for role, selector in value.items():
                canonical = _canonical_role(role)
                if canonical:
                    mappings[canonical] = selector
        if normalized in UNIT_KEYS and isinstance(value, dict):
            for role, unit in value.items():
                units[_norm(role)] = unit
    return mappings, units


def _case_id(entries, csv_path):
    for entry in entries:
        if not _inside_config_mapping(entry) and entry["norm"] == "caseid":
            return _config_value(entry)
    return Path(csv_path).stem


def _unit_for_role(role, column_name, units_map, header_unit):
    role_unit = units_map.get(_norm(role))
    column_unit = units_map.get(_norm(column_name))
    selected = role_unit or column_unit or header_unit
    if isinstance(selected, dict):
        return selected.get("unit") or selected.get("value")
    return selected


def _specific_unit(unit):
    normalized = _unit_norm(unit)
    return normalized in ("mah/g", "mahg-1", "mahg^-1", "ah/kg", "ahkg-1", "ahkg^-1",
                          "mah/kg", "mahkg-1", "mahkg^-1", "ah/g", "ahg-1", "ahg^-1")


def _convert_role_for_unit(role, unit):
    normalized = _unit_norm(unit)
    if role == "capacity" and _specific_unit(unit):
        return "specific_capacity"
    if role == "charge_capacity" and _specific_unit(unit):
        return "charge_specific"
    if role == "discharge_capacity" and _specific_unit(unit):
        return "discharge_specific"
    return role


def _state_like(value):
    text = str(value or "").casefold()
    return any(token in text for token in ("dchg", "dischg", "discharge", "放", "chg", "charge",
                                           "充", "rest", "静置", "pause", "ocv"))


def _explicit_roles(columns, sample_rows, mappings, warnings):
    roles = {}
    for role, selector in mappings.items():
        indexes = []
        if isinstance(selector, int) and not isinstance(selector, bool):
            indexes = [selector] if 0 <= selector < len(columns) else []
        elif isinstance(selector, str):
            indexes = [index for index, name in enumerate(columns) if name == selector]
            if not indexes:
                indexes = [index for index, name in enumerate(columns) if _norm(name) == _norm(selector)]
        if not indexes:
            warnings.append("invalid_column_mapping: {}={!r}".format(role, selector))
            continue
        if len(indexes) > 1:
            warnings.append("ambiguous_column_mapping: {}={!r}; chose first match".format(role, selector))
        roles[role] = indexes[0]
    for role, aliases in ROLE_ALIASES.items():
        if role in roles:
            continue
        candidates = []
        for index, name in enumerate(columns):
            detected = _role_from_header(name)
            base, unused_unit = _header_parts(name)
            normalized = _norm(base)
            if detected != role and normalized not in aliases:
                continue
            if role == "state" and normalized == "mode":
                values = [row[index] for row in sample_rows if index < len(row) and str(row[index]).strip()]
                if not any(_state_like(value) and not _is_number(value) for value in values):
                    continue
            candidates.append(index)
        if not candidates:
            continue
        alias_rank = dict((alias, rank) for rank, alias in enumerate(aliases))
        candidates.sort(key=lambda index: (alias_rank.get(_norm(_header_parts(columns[index])[0]), len(aliases)), index))
        roles[role] = candidates[0]
        if len(candidates) > 1:
            alternatives = [columns[index] for index in candidates]
            warnings.append("ambiguous_column: {} alternatives={!r}; chose {!r}".format(
                role, alternatives, columns[candidates[0]]))
    return roles


def _read_csv(path, config, warnings):
    raw = Path(path).read_bytes()
    decoded = None
    encoding = None
    for candidate in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            decoded = raw.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ValueError("CSV is not valid UTF-8, UTF-8-SIG, or GB18030")
    lines = decoded.splitlines()
    mappings, unit_map = _config_maps(config)
    candidates = []
    for line_index, line in enumerate(lines):
        for delimiter in DELIMITERS:
            try:
                columns = [cell.strip() for cell in next(csv.reader([line], delimiter=delimiter))]
            except (csv.Error, StopIteration):
                continue
            nonempty = sum(bool(cell) for cell in columns)
            if nonempty < 3:
                continue
            preview = []
            for sample_line in lines[line_index + 1:line_index + 7]:
                try:
                    preview.append(next(csv.reader([sample_line], delimiter=delimiter)))
                except (csv.Error, StopIteration):
                    pass
            role_warnings = []
            roles = _explicit_roles(columns, preview, mappings, role_warnings)
            count = len(set(roles))
            if count >= 2:
                candidates.append((line_index, -count, -nonempty, DELIMITERS.index(delimiter),
                                   delimiter, columns, role_warnings))
    if not candidates:
        raise ValueError("Cannot identify a header with at least three cells and two recognized roles")
    candidates.sort(key=lambda item: item[:4])
    header_index, unused_count, unused_nonempty, unused_order, delimiter, columns, role_warnings = candidates[0]
    warnings.extend(role_warnings)
    try:
        rows = list(csv.reader(io.StringIO("\n".join(lines[header_index + 1:])), delimiter=delimiter))
    except csv.Error as exc:
        raise ValueError("CSV rows are malformed: {}".format(exc))
    normalized_rows = []
    for row in rows:
        if not any(str(cell).strip() for cell in row):
            continue
        if len(row) > len(columns):
            warnings.append("ragged_row_extras_ignored")
            row = row[:len(columns)]
        elif len(row) < len(columns):
            warnings.append("short_rows_padded_as_missing")
            row = row + [""] * (len(columns) - len(row))
        normalized_rows.append([cell.strip() for cell in row])
    return {
        "raw": raw,
        "encoding": encoding,
        "delimiter": delimiter,
        "delimiter_char": delimiter,
        "header_row": header_index + 1,
        "columns": columns,
        "rows": normalized_rows,
        "mappings": mappings,
        "unit_map": unit_map,
    }


def _resolve_roles(table, warnings):
    sample_rows = table["rows"][:6]
    roles = _explicit_roles(table["columns"], sample_rows, table["mappings"], warnings)
    raw_units = {}
    for role, index in list(roles.items()):
        column = table["columns"][index]
        unused_base, header_unit = _header_parts(column)
        unit = _unit_for_role(role, column, table["unit_map"], header_unit)
        converted_role = _convert_role_for_unit(role, unit)
        if converted_role != role:
            del roles[role]
            if converted_role in roles:
                warnings.append("ambiguous_column: {} alternatives include {!r}".format(
                    converted_role, column))
            else:
                roles[converted_role] = index
                raw_units[converted_role] = _unit_for_role(
                    converted_role, column, table["unit_map"], header_unit) or unit
        else:
            raw_units[converted_role] = _unit_for_role(
                converted_role, column, table["unit_map"], header_unit) or unit
    role_indexes = {}
    for role, index in roles.items():
        if role in role_indexes:
            warnings.append("ambiguous_column: {} alternatives={!r}; chose first".format(
                role, [table["columns"][role_indexes[role]], table["columns"][index]]))
            continue
        role_indexes[role] = index
        column = table["columns"][index]
        if role not in raw_units:
            unused_base, header_unit = _header_parts(column)
            raw_units[role] = _unit_for_role(role, column, table["unit_map"], header_unit)
    numeric_roles = {"voltage", "current", "time", "capacity", "specific_capacity",
                     "charge_capacity", "charge_specific", "discharge_capacity", "discharge_specific"}
    return role_indexes, {role: unit for role, unit in raw_units.items() if role in numeric_roles}


def _unit_conversion(role, unit, values, warnings):
    original = unit
    normalized = _unit_norm(unit)
    if role == "voltage":
        if normalized in ("mv", "millivolt", "millivolts"):
            return 0.001, "V", original or "mV"
        if normalized in ("v", "volt", "volts"):
            return 1.0, "V", original or "V"
        magnitudes = [abs(value) for value in values if value is not None]
        median = 0
        if magnitudes:
            magnitudes.sort()
            middle = len(magnitudes) // 2
            median = (magnitudes[middle] if len(magnitudes) % 2
                      else (magnitudes[middle - 1] + magnitudes[middle]) / 2.0)
        if median > 20:
            warnings.append("voltage_unit_inferred: median magnitude > 20; assumed mV")
            return 0.001, "V", original or "mV (inferred)"
        warnings.append("voltage_unit_assumed: unknown or missing unit; assumed V")
        return 1.0, "V", original or "V (assumed)"
    if role == "current":
        if normalized in ("a", "amp", "amps"):
            return 1000.0, "mA", original or "A"
        if normalized in ("ua", "microamp", "microamps"):
            return 0.001, "mA", original or "uA"
        if normalized in ("ma", "milliamp", "milliamps", ""):
            if not normalized:
                warnings.append("current_unit_assumed: unknown or missing unit; assumed mA")
            return 1.0, "mA", original or "mA (assumed)"
        warnings.append("current_unit_assumed: unsupported unit {!r}; assumed mA".format(unit))
        return 1.0, "mA", original
    if role == "time":
        if normalized in ("h", "hr", "hour", "hours"):
            return 3600.0, "s", original or "h"
        if normalized in ("min", "minute", "minutes"):
            return 60.0, "s", original or "min"
        if normalized in ("s", "sec", "second", "seconds", ""):
            if not normalized:
                warnings.append("time_unit_assumed: unknown or missing unit; assumed seconds")
            return 1.0, "s", original or "s (assumed)"
        warnings.append("time_unit_assumed: unsupported unit {!r}; assumed seconds".format(unit))
        return 1.0, "s", original
    if role in ("capacity", "charge_capacity", "discharge_capacity"):
        if normalized in ("ah",):
            return 1000.0, "mAh", original or "Ah"
        if normalized in ("mah", ""):
            if not normalized:
                warnings.append("capacity_unit_assumed: unknown or missing unit; assumed mAh")
            return 1.0, "mAh", original or "mAh (assumed)"
        if normalized in ("uah",):
            return 0.001, "mAh", original or "uAh"
        warnings.append("capacity_unit_assumed: unsupported unit {!r}; assumed mAh".format(unit))
        return 1.0, "mAh", original
    if role in ("specific_capacity", "charge_specific", "discharge_specific"):
        factors = {
            "mah/g": 1.0, "mahg-1": 1.0, "mahg^-1": 1.0,
            "ah/kg": 1.0, "ahkg-1": 1.0, "ahkg^-1": 1.0,
            "mah/kg": 0.001, "mahkg-1": 0.001, "mahkg^-1": 0.001,
            "ah/g": 1000.0, "ahg-1": 1000.0, "ahg^-1": 1000.0,
        }
        if normalized in factors:
            return factors[normalized], "mAh g⁻¹", original or "mAh/g"
        warnings.append("specific_capacity_unit_assumed: unsupported unit {!r}; assumed mAh/g".format(unit))
        return 1.0, "mAh g⁻¹", original or "mAh/g (assumed)"
    return 1.0, "", original


def _record_rows(table, roles, raw_units, warnings):
    numeric_roles = ("voltage", "current", "time", "capacity", "specific_capacity",
                     "charge_capacity", "charge_specific", "discharge_capacity", "discharge_specific")
    raw_by_role = {}
    for role, index in roles.items():
        raw_by_role[role] = [row[index] if index < len(row) else "" for row in table["rows"]]
    conversions = {}
    for role in numeric_roles:
        if role not in roles:
            continue
        values = [_numeric_cell(role, value) for value in raw_by_role[role]]
        factor, target, original = _unit_conversion(role, raw_units.get(role), values, warnings)
        conversions[role] = (factor, target)
        raw_units[role] = {"original": original, "converted": target}
    records = []
    for row_index, row in enumerate(table["rows"]):
        record = {"row_index": row_index, "cycle": None, "step": None, "state": None,
                  "branch": None, "voltage": None, "current": None, "time": None}
        for role, index in roles.items():
            raw = row[index] if index < len(row) else ""
            if role == "cycle":
                record["cycle"] = _cycle_value(raw)
            elif role == "step":
                record["step"] = str(raw).strip() or None
            elif role == "state":
                record["state"] = str(raw).strip() or None
            elif role in conversions:
                factor, unused_target = conversions[role]
                value = _numeric_cell(role, raw)
                if role == "time" and isinstance(raw, str) and ":" in raw:
                    record[role] = value if value is not None else None
                else:
                    record[role] = value * factor if value is not None else None
        records.append(record)
    return records, raw_units


def _classify_state(record, roles, records, index, warnings):
    state = record.get("state")
    if state:
        text = str(state).casefold()
        if any(token in text for token in ("dchg", "dischg", "discharge", "放")):
            return "discharge"
        if any(token in text for token in ("chg", "charge", "充")):
            return "charge"
        if any(token in text for token in ("rest", "静置", "pause", "ocv")):
            return None
        if not _is_number(state):
            warnings.append("unrecognized_state: row {}: {}".format(index + 1, state))
    current = record.get("current")
    if current is not None:
        if current > 0:
            return "charge"
        if current < 0:
            return "discharge"
        return None
    for neighbor_index in (index - 1, index + 1):
        if not 0 <= neighbor_index < len(records):
            continue
        neighbor = records[neighbor_index]
        if roles.get("cycle") is not None and neighbor.get("cycle") != record.get("cycle"):
            continue
        changed = []
        for branch, role in (("charge", "charge_capacity"), ("discharge", "discharge_capacity"),
                             ("charge", "charge_specific"), ("discharge", "discharge_specific")):
            if (record.get(role) is not None and neighbor.get(role) is not None
                    and record[role] != neighbor[role]):
                changed.append(branch)
        if len(set(changed)) == 1:
            return changed[0]
    present = []
    for branch, role in (("charge", "charge_capacity"), ("discharge", "discharge_capacity"),
                         ("charge", "charge_specific"), ("discharge", "discharge_specific")):
        if record.get(role) is not None and record[role] > 0:
            present.append(branch)
    if len(set(present)) == 1:
        return present[0]
    return None


def _assign_cycles(records, roles, warnings):
    state_fallback = any(
        not record.get("state") or not _state_like(record.get("state"))
        for record in records
    )
    if state_fallback and "current" in roles:
        warnings.append("state_inferred_from_current_sign: positive=charge, negative=discharge, zero=rest")
    elif state_fallback and any(role in roles for role in (
            "charge_capacity", "discharge_capacity", "charge_specific", "discharge_specific")):
        warnings.append("state_inferred_from_separate_capacity_columns")
    if "cycle" in roles:
        for record in records:
            if record["cycle"] is None:
                warnings.append("missing_cycle_value: row {}".format(record["row_index"] + 1))
            record["branch"] = None
        previous_branch = None
        for index, record in enumerate(records):
            record["branch"] = _classify_state(record, roles, records, index, warnings)
        return
    warnings.append("inferred_cycles: started at 1 and incremented on discharge-to-charge transitions")
    cycle = 1
    previous_branch = None
    for index, record in enumerate(records):
        branch = _classify_state(record, roles, records, index, warnings)
        if previous_branch == "discharge" and branch == "charge":
            cycle += 1
        record["cycle"] = cycle
        record["branch"] = branch
        if branch is not None:
            previous_branch = branch


def _capacity_role(roles):
    if "charge_capacity" in roles or "discharge_capacity" in roles:
        return "separate_absolute"
    if "charge_specific" in roles or "discharge_specific" in roles:
        return "separate_specific"
    if "capacity" in roles:
        return "generic_absolute"
    if "specific_capacity" in roles:
        return "generic_specific"
    return "integrated"


def _step_key(record):
    return record.get("step")


def _branch_measurement(cycle_rows, branch, mode, records, warnings, cycle):
    if mode == "separate_absolute":
        role = branch + "_capacity"
    elif mode == "separate_specific":
        role = branch + "_specific"
    elif mode == "generic_absolute":
        role = "capacity"
    elif mode == "generic_specific":
        role = "specific_capacity"
    else:
        role = None
    branch_rows = [row for row in cycle_rows if row.get("branch") == branch]
    if not branch_rows:
        return None, [], role
    if role is not None and role not in records:
        return None, [], role
    points = []
    if mode in ("separate_absolute", "separate_specific"):
        observed = [row[role] for row in cycle_rows if row.get(role) is not None]
        if not observed:
            return None, [], role
        origin = min(observed)
        capacity = max(observed) - origin
        for row in branch_rows:
            value = row.get(role)
            if value is not None:
                points.append((row["row_index"], value - origin, row.get("voltage"), _step_key(row)))
        return capacity, points, role
    if mode in ("generic_absolute", "generic_specific"):
        previous = None
        total = 0.0
        count = 0
        for row in branch_rows:
            value = row.get(role)
            if value is None:
                continue
            if previous is None:
                total = 0.0
            elif value >= previous:
                total += value - previous
            else:
                total += value
                warnings.append("capacity_reset_or_ambiguity: cycle {} {} counter decreased; reset accumulation assumed".format(
                    cycle, branch))
            previous = value
            count += 1
            points.append((row["row_index"], total, row.get("voltage"), _step_key(row)))
        return (total if count >= 2 else None), points, role
    total = 0.0
    valid_intervals = 0
    previous = None
    for row in branch_rows:
        current = row.get("current")
        time_value = row.get("time")
        if current is None or time_value is None:
            points.append((row["row_index"], None, row.get("voltage"), _step_key(row)))
            continue
        if (previous is not None and row["row_index"] == previous["row_index"] + 1
                and _step_key(row) == _step_key(previous)):
            delta = time_value - previous["time"]
            if delta < 0:
                warnings.append("time_reset: cycle {} {}".format(cycle, branch))
            else:
                total += (abs(current) + abs(previous["current"])) * 0.5 * delta / 3600.0
                valid_intervals += 1
        points.append((row["row_index"], total, row.get("voltage"), _step_key(row)))
        previous = row
    return (total if valid_intervals else None), points, None


def _safe_divide(numerator, denominator):
    if numerator is None or denominator is None or denominator == 0:
        return None
    value = 100.0 * numerator / denominator
    return value if math.isfinite(value) else None


def _serializable_cycle(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _resolve_cycle_config(config, entries, records, cycle_rows, per_cycle, warnings, default_basis):
    target_entry = _find_config_entry(entries, "target_cycles")
    parsed_targets = _parse_targets(target_entry)
    if target_entry is None:
        warnings.append("default_target_cycles: first, cycle 2 when present, and last complete cycle")
        complete = [item["cycle"] for item in per_cycle
                    if item["charge_complete"] and item["discharge_complete"]]
        observed = [item["cycle"] for item in per_cycle]
        default_targets = []
        if observed:
            default_targets.append(observed[0])
        if any(item["cycle"] == 2 for item in per_cycle):
            default_targets.append(2)
        if complete:
            default_targets.append(complete[-1])
        parsed_targets = list(dict.fromkeys(default_targets))
        target_resolved = {"value": parsed_targets, "source": "default", "raw": None}
    elif parsed_targets:
        target_resolved = {"value": parsed_targets, "source": "config", "raw": _config_raw(target_entry)}
    else:
        warnings.append("target_cycles_unrecognized: no plot cycles could be parsed")
        target_resolved = {"value": None, "source": "unrecognized", "raw": _config_raw(target_entry)}
        parsed_targets = []
    ref_entry = _find_config_entry(entries, "retention_reference")
    reference = _parse_retention_reference(ref_entry)
    if reference["source"] == "default":
        warnings.append("default_retention_reference: first valid selected capacity")
    elif reference["source"] == "unrecognized":
        warnings.append("retention_reference_unrecognized: retention is unavailable")
    capacity_entry = _find_config_entry(entries, "capacity_type")
    capacity_type = _parse_capacity_type(capacity_entry, default_basis)
    if capacity_type["branch_source"] == "default":
        warnings.append("default_capacity_branch: discharge")
    if capacity_type["basis_source"] == "default":
        warnings.append("default_capacity_basis: {}".format(default_basis))
    if capacity_type["source"] == "unrecognized":
        warnings.append("capacity_type_unrecognized_or_unsupported: selected capacity and retention are unavailable")
    ce_entry = _find_config_entry(entries, "ce_definition")
    ce = _parse_ce(ce_entry)
    if ce["resolved"]["source"] == "default":
        warnings.append("default_ce_definition: discharge/charge, same-cycle pairing")
    elif ce["resolved"]["source"] == "unrecognized":
        warnings.append("ce_definition_unrecognized: coulombic efficiency is unavailable")
    width_entry = _find_config_entry(entries, "figure_width")
    width = _width_mm(width_entry, warnings)
    if width["source"] == "unrecognized":
        warnings.append("figure_width_unrecognized: using 89 mm")
        width = {"value": 89.0, "source": "unrecognized", "raw": _config_raw(width_entry)}
    return target_resolved, parsed_targets, reference, capacity_type, ce, width


def _compute_analysis(table, config, csv_path, config_path):
    warnings = []
    changes = []
    limitations = []
    entries = _walk_config(config)
    unrecognized = _config_unrecognized(entries)
    if unrecognized:
        warnings.append("config_unrecognized_keys: {}".format(", ".join(unrecognized)))
    mass = _mass_g(config, entries, warnings)
    if mass["source"] == "config":
        changes.append("active mass resolved as {:.6g} g".format(mass["value"]))
    roles, raw_units = _resolve_roles(table, warnings)
    if "voltage" not in roles:
        warnings.append("missing_voltage: voltage-capacity curves cannot be drawn")
        limitations.append("Voltage data is unavailable; panel (a) has no measured curves.")
    records, converted_units = _record_rows(table, roles, raw_units, warnings)
    _assign_cycles(records, roles, warnings)
    if not records:
        warnings.append("no_data_rows")
    mode = _capacity_role(roles)
    absolute_source = mode in ("separate_absolute", "generic_absolute", "integrated")
    specific_source = mode in ("separate_specific", "generic_specific")
    if absolute_source and mass["value"] is None:
        reason = "invalid" if mass["source"] == "unrecognized" else "missing"
        warnings.append("active_mass_{}: specific capacity unavailable; absolute mAh retained".format(reason))
    if mode == "integrated":
        limitations.append("Capacity is integrated from current and time within contiguous branch and step segments.")
        warnings.append("integrated_capacity: using trapezoidal current-time integration")
    default_basis = ("specific" if specific_source or (absolute_source and mass["value"] is not None)
                     else "absolute")
    if "cycle" not in roles:
        limitations.append("Cycle numbering is inferred from discharge-to-charge transitions.")
    cycle_ids = list(dict.fromkeys(record["cycle"] for record in records if record.get("cycle") is not None))
    if not cycle_ids:
        warnings.append("no_identifiable_cycles")
    grouped = {}
    for cycle in cycle_ids:
        grouped[cycle] = [record for record in records if record.get("cycle") == cycle]
    per_cycle = []
    branch_series = {}
    for cycle in cycle_ids:
        cycle_rows = grouped[cycle]
        branch_values = {}
        for branch in ("charge", "discharge"):
            capacity, points, role = _branch_measurement(cycle_rows, branch, mode, roles, warnings, cycle)
            if capacity is None:
                branch_rows_present = any(row.get("branch") == branch for row in cycle_rows)
                if not branch_rows_present:
                    reason = "branch not observed"
                elif role is not None and role not in roles:
                    reason = "configured capacity source column is absent"
                else:
                    reason = "insufficient valid capacity samples"
                warnings.append("missing_capacity: cycle {} {}: {}".format(cycle, branch, reason))
            is_specific = mode in ("separate_specific", "generic_specific")
            capacity_mAh = None
            specific_capacity = None
            if capacity is not None:
                if is_specific:
                    specific_capacity = capacity
                    if mass["value"] is not None:
                        capacity_mAh = capacity * mass["value"]
                else:
                    capacity_mAh = capacity
                    if mass["value"] is not None:
                        specific_capacity = capacity / mass["value"]
            branch_values[branch] = {
                "capacity_mAh": capacity_mAh,
                "specific": specific_capacity,
                "complete": capacity is not None,
                "capacity": capacity,
                "role": role,
                "is_specific": is_specific,
            }
            curve_points = []
            for row_index, value, voltage, step in points:
                if value is None or voltage is None:
                    curve_points.append({"row_index": row_index, "capacity": None, "voltage": None, "step": step})
                else:
                    factor = 1.0
                    if not is_specific and mass["value"] is not None:
                        factor = 1.0 / mass["value"]
                    curve_points.append({"row_index": row_index, "capacity": value * factor,
                                         "voltage": voltage, "step": step})
            branch_series[(cycle, branch)] = curve_points
        per_cycle.append({
            "cycle": _serializable_cycle(cycle),
            "charge_capacity_mAh": branch_values["charge"]["capacity_mAh"],
            "discharge_capacity_mAh": branch_values["discharge"]["capacity_mAh"],
            "charge_specific_capacity_mAh_g": branch_values["charge"]["specific"],
            "discharge_specific_capacity_mAh_g": branch_values["discharge"]["specific"],
            "selected_capacity": None,
            "selected_capacity_unit": None,
            "coulombic_efficiency_percent": None,
            "capacity_retention_percent": None,
            "charge_complete": branch_values["charge"]["complete"],
            "discharge_complete": branch_values["discharge"]["complete"],
            "_branch_values": branch_values,
        })
    target_resolved, targets, reference, capacity_type, ce, width = _resolve_cycle_config(
        config, entries, records, grouped, per_cycle, warnings, default_basis)
    selected_kind = (capacity_type["value"]["branch"]
                     if capacity_type["source"] != "unrecognized" else None)
    selected_basis = (capacity_type["value"]["basis"]
                      if capacity_type["source"] != "unrecognized" else None)
    selected_unit = "mAh g⁻¹" if selected_basis == "specific" else "mAh" if selected_basis == "absolute" else None
    if selected_basis == "specific" and absolute_source and mass["value"] is None:
        warnings.append("specific_capacity_requires_mass: selected specific capacity is unavailable; no mAh fallback")
    if selected_basis == "absolute" and specific_source and mass["value"] is None:
        warnings.append("absolute_capacity_requires_mass: selected absolute capacity is unavailable")
    if selected_kind and selected_basis and capacity_type["source"] != "unrecognized":
        for item in per_cycle:
            selected = item["_branch_values"][selected_kind]
            item["selected_capacity"] = (selected["specific"] if selected_basis == "specific"
                                         else selected["capacity_mAh"])
            item["selected_capacity_unit"] = selected_unit
    if ce["resolved"]["value"]:
        numerator_name, denominator_name = ce["resolved"]["value"].split("/")
        for index, item in enumerate(per_cycle):
            numerator = item["_branch_values"][numerator_name]["capacity"]
            if ce["pairing"]["value"]["partner"] == "next":
                cycle_number = item["cycle"]
                if isinstance(cycle_number, (int, float)):
                    partner = next((candidate for candidate in per_cycle
                                    if candidate["cycle"] == cycle_number + 1), None)
                else:
                    partner = per_cycle[index + 1] if index + 1 < len(per_cycle) else None
            else:
                partner = item
            denominator = (partner["_branch_values"][denominator_name]["capacity"]
                           if partner is not None else None)
            item["coulombic_efficiency_percent"] = _safe_divide(numerator, denominator)
            if item["coulombic_efficiency_percent"] is None:
                if ce["pairing"]["value"]["partner"] == "next" and partner is None:
                    reason = "next-cycle partner is unavailable"
                elif numerator is None or denominator is None:
                    reason = "numerator or denominator capacity is unavailable"
                else:
                    reason = "denominator capacity is zero"
                warnings.append("coulombic_efficiency_missing: cycle {}: {}".format(item["cycle"], reason))
    valid_capacity = [item for item in per_cycle if item.get("selected_capacity") is not None]
    ref_value = reference["value"]
    reference_item = None
    if reference["source"] == "default" or ref_value == "first":
        reference_item = valid_capacity[0] if valid_capacity else None
    elif ref_value == "max":
        reference_item = max(valid_capacity, key=lambda item: item["selected_capacity"]) if valid_capacity else None
    elif reference["source"] == "config" and ref_value is not None:
        reference_item = next((item for item in valid_capacity if item["cycle"] == ref_value), None)
        if reference_item is None:
            warnings.append("retention_reference_missing_capacity: cycle {!r} has no selected capacity; no substitution".format(
                ref_value))
    elif reference["source"] == "unrecognized":
        reference_item = None
    reference_cycle = reference_item["cycle"] if reference_item else None
    reference_capacity = reference_item["selected_capacity"] if reference_item else None
    if not reference_item and reference["source"] != "unrecognized":
        warnings.append("retention_unavailable: no valid reference capacity")
    if reference_capacity == 0:
        warnings.append("retention_unavailable: reference capacity is zero")
    for item in per_cycle:
        if reference_capacity not in (None, 0) and item["selected_capacity"] is not None:
            item["capacity_retention_percent"] = 100.0 * item["selected_capacity"] / reference_capacity
    retained = [item for item in per_cycle if item["capacity_retention_percent"] is not None]
    last_retained = retained[-1] if retained else None
    plotted_targets = []
    missing_targets = []
    for target in targets:
        exists = any(item["cycle"] == target for item in per_cycle)
        has_curve = any(
            any(point.get("capacity") is not None and point.get("voltage") is not None
                for point in branch_series.get((cycle, branch), []))
            for cycle in cycle_ids if cycle == target for branch in ("charge", "discharge"))
        if exists and has_curve:
            plotted_targets.append(target)
        else:
            missing_targets.append(target)
    if missing_targets:
        warnings.append("target_cycles_missing_data: {}".format(", ".join(str(value) for value in missing_targets)))
    if any(item["selected_capacity"] is None for item in per_cycle):
        warnings.append("selected_capacity_missing: one or more cycles lack the configured capacity")
    if any(item["coulombic_efficiency_percent"] is None for item in per_cycle):
        warnings.append("coulombic_efficiency_missing: one or more cycles lack a valid configured pair")
    if any(not item["charge_complete"] or not item["discharge_complete"] for item in per_cycle):
        warnings.append("missing_branch: one or more cycles lack measurable charge or discharge capacity")
    if not roles:
        warnings.append("no_columns_mapped")
    if any(warning.startswith("capacity_reset_or_ambiguity") for warning in warnings):
        limitations.append("A decreasing generic counter is treated as a reset; reset origin versus noisy reversal is ambiguous.")
    for item in per_cycle:
        item.pop("_branch_values", None)
    column_mapping = {role: table["columns"][index] for role, index in roles.items()}
    resolved = {
        "active_mass_g": mass,
        "target_cycles": target_resolved,
        "retention_reference": reference,
        "capacity_type": capacity_type,
        "ce_definition": ce["resolved"],
        "ce_pairing": ce["pairing"],
        "figure_width_mm": width,
    }
    if table["encoding"] not in ("utf-8", "utf-8-sig"):
        changes.append("decoded CSV using {}".format(table["encoding"]))
    for role, unit in converted_units.items():
        if isinstance(unit, dict) and unit.get("original") and unit["original"] != unit.get("converted"):
            changes.append("{} converted from {} to {}".format(role, unit["original"], unit["converted"]))
    if "cycle" not in roles:
        changes.append("cycle numbers inferred from discharge-to-charge transitions")
    for warning in warnings:
        if warning.startswith("ambiguous_column"):
            changes.append(warning)
    return {
        "warnings": list(dict.fromkeys(warnings)),
        "changes": list(dict.fromkeys(changes)),
        "limitations": list(dict.fromkeys(limitations)),
        "column_mapping": column_mapping,
        "units": converted_units,
        "config_resolved": resolved,
        "per_cycle": per_cycle,
        "target_cycles": {"requested": targets, "plotted": plotted_targets, "missing": missing_targets},
        "retention": {
            "reference_cycle": reference_cycle,
            "reference_capacity": reference_capacity,
            "capacity_type": selected_kind,
            "last_cycle": last_retained["cycle"] if last_retained else None,
            "last_retention_percent": last_retained["capacity_retention_percent"] if last_retained else None,
        },
        "cycle_ids": cycle_ids,
        "branch_series": branch_series,
        "width_mm": width["value"] or 89.0,
        "capacity_unit": "mAh g⁻¹" if specific_source or (absolute_source and mass["value"] is not None) else "mAh",
        "selected_unit": selected_unit or ("mAh g⁻¹" if specific_source else "mAh"),
        "capacity_type": selected_kind,
        "capacity_basis": selected_basis,
        "ce_pairing": ce["pairing"]["value"],
        "config_unrecognized_keys": unrecognized,
        "has_partial": bool(unrecognized or missing_targets or not per_cycle
                            or any(item["selected_capacity"] is None for item in per_cycle)
                            or any(item["coulombic_efficiency_percent"] is None for item in per_cycle)
                            or any(not item["charge_complete"] or not item["discharge_complete"]
                                   for item in per_cycle)
                            or reference_item is None or not retained
                            or (absolute_source and mass["value"] is None)
                            or target_resolved["source"] == "unrecognized"
                            or capacity_type["source"] == "unrecognized"
                            or reference["source"] == "unrecognized"
                            or ce["resolved"]["source"] == "unrecognized"
                            or mass["source"] == "unrecognized"
                            or width["source"] == "unrecognized"
                            or any(warning.startswith((
                                "voltage_unit_assumed", "voltage_unit_inferred", "current_unit_assumed",
                                "time_unit_assumed", "capacity_unit_assumed",
                                "specific_capacity_unit_assumed"))
                                   for warning in warnings)),
    }


def _nice_step(span, target=5):
    if span <= 0 or not math.isfinite(span):
        return 1.0
    rough = span / max(1, target)
    power = 10 ** math.floor(math.log10(rough))
    fraction = rough / power
    choice = 1 if fraction <= 1 else 2 if fraction <= 2 else 5 if fraction <= 5 else 10
    return choice * power


def _ticks(low, high, target=5):
    if not math.isfinite(low) or not math.isfinite(high):
        return [0.0, 1.0]
    if high <= low:
        pad = max(abs(low) * 0.05, 0.5)
        low -= pad
        high += pad
    step = _nice_step(high - low, target)
    first = math.ceil(low / step) * step
    result = []
    value = first
    while value <= high + step * 1e-9 and len(result) < 20:
        result.append(0.0 if abs(value) < step * 1e-10 else value)
        value += step
    return result or [low, high]


def _fmt(value):
    if abs(value) < 1e-9:
        return "0"
    if abs(value) >= 10000 or abs(value) < 0.01:
        return "{:.1e}".format(value)
    return "{:g}".format(float("{:.4g}".format(value)))


def _bounds(values, default=(0.0, 1.0), include_zero=False):
    usable = [value for value in values if value is not None and math.isfinite(value)]
    if not usable:
        return default
    low = min(usable)
    high = max(usable)
    if include_zero:
        low = min(0.0, low)
    if high <= low:
        pad = max(abs(low) * 0.05, 0.5)
        return low - pad, high + pad
    pad = (high - low) * 0.05
    return low - pad, high + pad


def _ce_axis_bounds(values):
    usable = [value for value in values if value is not None and math.isfinite(value)]
    if not usable:
        return 0.0, 100.0
    data_low = min(usable)
    data_high = max(usable)
    span = max(data_high - data_low, abs(data_low), abs(data_high), 1.0)
    step = _nice_step(span, 5)
    margin = max(span * 0.05, step * 0.5)
    low = math.floor((data_low - margin) / step) * step if data_low < 0 else 0.0
    high = math.ceil((data_high + margin) / step) * step
    if high <= data_high:
        high += step
    return low, high


def _integer_cycle_ticks(low, high, target=6):
    step = max(1, int(math.ceil(_nice_step(high - low, target) - 1e-12)))
    first = int(math.ceil(low / step) * step)
    last = int(math.floor(high / step) * step)
    return list(range(first, last + 1, step))


def _map_x(value, low, high, left, right):
    if high == low:
        return (left + right) * 0.5
    return left + (value - low) * (right - left) / (high - low)


def _map_y(value, low, high, top, bottom):
    if high == low:
        return (top + bottom) * 0.5
    return bottom - (value - low) * (bottom - top) / (high - low)


def _downsample(points, limit=400):
    count = len(points)
    if count <= limit:
        return points
    keep = {0, count - 1}
    dimensions = min(len(points[0]), 2)
    for dimension in range(dimensions):
        for index in range(1, count - 1):
            previous = points[index - 1][dimension]
            current = points[index][dimension]
            following = points[index + 1][dimension]
            if ((current <= previous and current <= following)
                    or (current >= previous and current >= following)):
                keep.add(index)
    if len(keep) > limit:
        mandatory = sorted(keep)
        keep = {mandatory[round(i * (len(mandatory) - 1) / (limit - 1))] for i in range(limit)}
    remaining = limit - len(keep)
    if remaining > 0:
        candidates = [index for index in range(count) if index not in keep]
        if candidates:
            for i in range(remaining):
                keep.add(candidates[min(len(candidates) - 1, int((i + 0.5) * len(candidates) / remaining))])
    if len(keep) < limit:
        for index in range(count):
            keep.add(index)
            if len(keep) >= limit:
                break
    return [points[index] for index in sorted(keep)[:limit]]


def _segments_for_branch(points):
    segments = []
    for point in points:
        if point.get("capacity") is None or point.get("voltage") is None:
            if segments and segments[-1]:
                segments.append([])
            continue
        if (not segments or not segments[-1]
                or point["row_index"] != segments[-1][-1]["row_index"] + 1
                or point.get("step") != segments[-1][-1].get("step")):
            segments.append([])
        segments[-1].append(point)
    return [segment for segment in segments if segment]


def _cycle_legend_rows(targets, branch_series, available_width):
    rows = []
    row = []
    offset = 0.0
    for index, cycle in enumerate(targets):
        has_data = any(_segments_for_branch(branch_series.get((cycle, branch), []))
                       for branch in ("charge", "discharge"))
        label = "Cycle {}".format(cycle) if has_data else "Cycle {} (no data)".format(cycle)
        item_width = 7.0 + len(label) * 1.15
        if row and offset + item_width > available_width:
            rows.append(row)
            row = []
            offset = 0.0
        row.append({"index": index, "cycle": cycle, "label": label, "x": offset})
        offset += item_width + 2.0
    if row:
        rows.append(row)
    return rows


def _segment_metric(points, key, cycle_key=None):
    segments = []
    current = []
    previous_cycle = None
    previous_x = None
    for item in points:
        value = item.get(key)
        x_value = item.get("x")
        cycle = item.get("cycle")
        if value is None:
            if current:
                segments.append(current)
                current = []
            previous_cycle = cycle
            previous_x = None
            continue
        gap = bool(current and cycle_key and previous_cycle is not None
                   and isinstance(cycle, (int, float)) and isinstance(previous_cycle, (int, float))
                   and cycle - previous_cycle > 1)
        if current and x_value is not None and previous_x is not None and x_value <= previous_x:
            gap = True
        if gap:
            segments.append(current)
            current = []
        current.append((x_value, value))
        previous_cycle = cycle
        previous_x = x_value
    if current:
        segments.append(current)
    return segments


def _text(x, y, value, size=7, anchor="middle", extra=""):
    font_size_mm = size * 25.4 / 72.0
    return '<text x="{:.3f}" y="{:.3f}" text-anchor="{}" font-size="{:.3f}"{}>{}</text>'.format(
        x, y, anchor, font_size_mm, extra, html.escape(str(value), quote=True))


def _line(x1, y1, x2, y2, extra=""):
    return '<line x1="{:.3f}" y1="{:.3f}" x2="{:.3f}" y2="{:.3f}" {} />'.format(x1, y1, x2, y2, extra)


def _polyline(points, color, width=0.32):
    reduced = _downsample(points)
    if not reduced:
        return ""
    coords = " ".join("{:.3f},{:.3f}".format(x, y) for x, y in reduced)
    return '<polyline points="{}" fill="none" stroke="{}" stroke-width="{:.3f}" stroke-linejoin="round" stroke-linecap="round" />'.format(
        coords, color, width)


def _cycle_x(cycle, index):
    number = _number(cycle)
    return number if number is not None else float(index + 1)


def _render_svg(analysis, case_id):
    width = analysis["width_mm"]
    per_cycle = analysis["per_cycle"]
    targets = analysis["target_cycles"]["requested"] or []
    left, right = 15.0, width - 13.0
    plot_width = max(right - left, 15.0)
    legend_rows = _cycle_legend_rows(targets, analysis["branch_series"], plot_width - 3.0)
    top1 = 15.0 + len(legend_rows) * 4.2
    bottom1 = top1 + max(24.0, width * 0.36)
    top2 = bottom1 + 21.0
    bottom2 = top2 + max(22.0, width * 0.30)
    height = bottom2 + 12.0
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="{:.3f}mm" height="{:.3f}mm" viewBox="0 0 {:.3f} {:.3f}">'.format(
            width, height, width, height),
        '<title>{}</title>'.format(html.escape(str(case_id))),
    ]
    # Panel (a): measured voltage-capacity branches.
    panel_a_values = []
    panel_a_voltage = []
    for cycle in targets:
        for branch in ("charge", "discharge"):
            for segment in _segments_for_branch(analysis["branch_series"].get((cycle, branch), [])):
                panel_a_values.extend(point["capacity"] for point in segment)
                panel_a_voltage.extend(point["voltage"] for point in segment)
    x_low, x_high = _bounds(panel_a_values, (0.0, 1.0), include_zero=True)
    y_low, y_high = _bounds(panel_a_voltage, (0.0, 1.0))
    parts.append('<g id="panel-a" data-plot-top="{:.3f}" data-plot-bottom="{:.3f}" font-family="Arial, Helvetica, DejaVu Sans, sans-serif" fill="#20252b">'.format(
        top1, bottom1))
    parts.append(_text(left, 7.5, "(a) Voltage versus capacity", 8, "start"))
    parts.append('<g id="legend-panel-a">')
    for row_index, row in enumerate(legend_rows):
        legend_y = 11.5 + row_index * 4.2
        for item in row:
            color = COLORS[item["index"] % len(COLORS)]
            legend_x = left + 1.5 + item["x"]
            parts.append(_line(legend_x, legend_y, legend_x + 4.0, legend_y,
                               'stroke="{}" stroke-width="0.5"'.format(color)))
            parts.append(_text(legend_x + 5.0, legend_y + 1.2, item["label"], 6, "start"))
    parts.append("</g>")
    parts.append(_line(left, top1, left, bottom1, 'stroke="#222" stroke-width="0.25"'))
    parts.append(_line(left, bottom1, right, bottom1, 'stroke="#222" stroke-width="0.25"'))
    for tick in _ticks(x_low, x_high):
        x = _map_x(tick, x_low, x_high, left, right)
        parts.append(_line(x, bottom1, x, bottom1 - 1.3, 'stroke="#222" stroke-width="0.22"'))
        parts.append(_text(x, bottom1 + 3.8, _fmt(tick), 6))
    for tick in _ticks(y_low, y_high):
        y = _map_y(tick, y_low, y_high, top1, bottom1)
        parts.append(_line(left, y, left + 1.3, y, 'stroke="#222" stroke-width="0.22"'))
        parts.append(_text(left - 1.5, y + 1.0, _fmt(tick), 6, "end"))
    panel_a_label = "Specific capacity (mAh g⁻¹)" if analysis["capacity_unit"] == "mAh g⁻¹" else "Capacity (mAh)"
    parts.append(_text((left + right) / 2, bottom1 + 9.0, panel_a_label, 7))
    parts.append(_text(4.2, (top1 + bottom1) / 2, "Voltage (V)", 7, extra=' transform="rotate(-90 4.2 {:.3f})"'.format((top1 + bottom1) / 2)))
    for index, cycle in enumerate(targets):
        color = COLORS[index % len(COLORS)]
        for branch in ("charge", "discharge"):
            group_id = "series-cycle-{}-{}".format(re.sub(r"[^A-Za-z0-9_-]+", "-", str(cycle)), branch)
            parts.append('<g id="{}" data-cycle="{}" data-branch="{}" data-quantity="{}" data-unit="{}">'.format(
                html.escape(group_id, quote=True), html.escape(str(cycle), quote=True), branch,
                "specific_capacity" if analysis["capacity_unit"] == "mAh g⁻¹" else "capacity",
                html.escape(analysis["capacity_unit"], quote=True)))
            for segment in _segments_for_branch(analysis["branch_series"].get((cycle, branch), [])):
                mapped = [(_map_x(point["capacity"], x_low, x_high, left, right),
                           _map_y(point["voltage"], y_low, y_high, top1, bottom1))
                          for point in segment]
                parts.append(_polyline(mapped, color))
            parts.append("</g>")
    parts.append("</g>")

    # Panel (b): selected cycle capacity and CE on independent axes.
    parts.append('<g id="panel-b" data-plot-top="{:.3f}" data-plot-bottom="{:.3f}" font-family="Arial, Helvetica, DejaVu Sans, sans-serif" fill="#20252b">'.format(
        top2, bottom2))
    parts.append(_text(left, top2 - 5, "(b) Capacity retention and coulombic efficiency", 8, "start"))
    parts.append(_line(left, top2, left, bottom2, 'stroke="#222" stroke-width="0.25"'))
    parts.append(_line(left, bottom2, right, bottom2, 'stroke="#222" stroke-width="0.25"'))
    parts.append(_line(right, top2, right, bottom2, 'stroke="#222" stroke-width="0.25"'))
    cycle_points = []
    for index, item in enumerate(per_cycle):
        cycle_points.append({"cycle": item["cycle"], "x": _cycle_x(item["cycle"], index),
                             "capacity": item["selected_capacity"],
                             "ce": item["coulombic_efficiency_percent"]})
    numeric_x = [point["x"] for point in cycle_points]
    if numeric_x:
        data_x_low, data_x_high = min(numeric_x), max(numeric_x)
        if data_x_low == data_x_high and abs(data_x_low - round(data_x_low)) < 1e-9:
            x2_low, x2_high = data_x_low - 0.5, data_x_high + 0.5
        else:
            x2_low, x2_high = math.floor(data_x_low) - 0.5, math.ceil(data_x_high) + 0.5
            if x2_low == x2_high:
                x2_low -= 0.5
                x2_high += 0.5
    else:
        x2_low, x2_high = 0.5, 1.5
    capacity_values = [point["capacity"] for point in cycle_points]
    cap_low, cap_high = _bounds(capacity_values, (0.0, 1.0), include_zero=True)
    ce_values = [point["ce"] for point in cycle_points]
    ce_low, ce_high = _ce_axis_bounds(ce_values)
    parts.append('<g id="axis-cycle-ticks">')
    for tick in _integer_cycle_ticks(x2_low, x2_high):
        x = _map_x(tick, x2_low, x2_high, left, right)
        parts.append(_line(x, bottom2, x, bottom2 - 1.3, 'stroke="#222" stroke-width="0.22"'))
        parts.append(_text(x, bottom2 + 3.8, str(tick), 6))
    parts.append("</g>")
    for tick in _ticks(cap_low, cap_high):
        y = _map_y(tick, cap_low, cap_high, top2, bottom2)
        parts.append(_line(left, y, left + 1.3, y, 'stroke="#222" stroke-width="0.22"'))
        parts.append(_text(left - 1.5, y + 1.0, _fmt(tick), 6, "end"))
    for tick in _ticks(ce_low, ce_high):
        y = _map_y(tick, ce_low, ce_high, top2, bottom2)
        parts.append(_line(right, y, right - 1.3, y, 'stroke="#222" stroke-width="0.22"'))
        parts.append(_text(right + 1.5, y + 1.0, _fmt(tick), 6, "start"))
    if analysis["capacity_type"]:
        noun = "specific capacity" if analysis["capacity_basis"] == "specific" else "capacity"
        cap_label = "{} {} ({})".format(
            analysis["capacity_type"].capitalize(), noun, analysis["selected_unit"])
    else:
        cap_label = "Selected capacity (unrecognized)"
    parts.append(_text((left + right) / 2, bottom2 + 9.0, "Cycle number", 7))
    parts.append(_text(3.6, (top2 + bottom2) / 2, cap_label, 7,
                       extra=' transform="rotate(-90 3.6 {:.3f})"'.format((top2 + bottom2) / 2)))
    parts.append(_text(width - 3.2, (top2 + bottom2) / 2, "Coulombic efficiency (%)", 7,
                       extra=' transform="rotate(90 {:.3f} {:.3f})"'.format(width - 3.2, (top2 + bottom2) / 2)))
    pairing = analysis["ce_pairing"]
    if pairing:
        definition = "{} / {}".format(pairing["numerator"], pairing["denominator"])
        if pairing["partner"] == "next":
            definition += " (next cycle)"
    else:
        definition = "unrecognized"
    parts.append(_text(right - 1.0, top2 - 1.0, "CE = {}".format(definition), 6, "end"))
    cap_segments = _segment_metric(cycle_points, "capacity", "cycle")
    parts.append('<g id="series-capacity" data-cycle="all" data-branch="selected" data-quantity="selected_capacity" data-unit="{}">'.format(
        html.escape(analysis["selected_unit"], quote=True)))
    for segment in cap_segments:
        mapped = [(_map_x(x, x2_low, x2_high, left, right), _map_y(y, cap_low, cap_high, top2, bottom2))
                  for x, y in segment]
        parts.append(_polyline(mapped, "#2878b5", 0.45))
    for point in cycle_points:
        if point["capacity"] is None:
            continue
        marker_x = _map_x(point["x"], x2_low, x2_high, left, right)
        marker_y = _map_y(point["capacity"], cap_low, cap_high, top2, bottom2)
        parts.append('<circle cx="{:.3f}" cy="{:.3f}" r="1.0" fill="#2878b5" stroke="#2878b5" stroke-width="0.25" data-cycle="{}" data-value="{:.10g}" />'.format(
            marker_x, marker_y, html.escape(str(point["cycle"]), quote=True), point["capacity"]))
    parts.append("</g>")
    ce_segments = _segment_metric(cycle_points, "ce", "cycle")
    parts.append('<g id="series-ce" data-cycle="all" data-branch="{}" data-quantity="coulombic_efficiency" data-unit="%" data-axis-min="{:.12g}" data-axis-max="{:.12g}">'.format(
        html.escape(definition, quote=True), ce_low, ce_high))
    for segment in ce_segments:
        mapped = [(_map_x(x, x2_low, x2_high, left, right), _map_y(y, ce_low, ce_high, top2, bottom2))
                  for x, y in segment]
        parts.append(_polyline(mapped, "#d9534f", 0.45))
    for point in cycle_points:
        if point["ce"] is None:
            continue
        marker_x = _map_x(point["x"], x2_low, x2_high, left, right)
        marker_y = _map_y(point["ce"], ce_low, ce_high, top2, bottom2)
        marker_size = 1.15
        triangle_points = "{:.3f},{:.3f} {:.3f},{:.3f} {:.3f},{:.3f}".format(
            marker_x, marker_y - marker_size,
            marker_x - marker_size, marker_y + marker_size * 0.8,
            marker_x + marker_size, marker_y + marker_size * 0.8)
        parts.append('<polygon points="{}" fill="#ffffff" stroke="#d9534f" stroke-width="0.4" data-cycle="{}" data-value="{:.10g}" />'.format(
            triangle_points, html.escape(str(point["cycle"]), quote=True), point["ce"]))
    parts.append("</g>")
    last_retention = analysis["retention"]["last_retention_percent"]
    if last_retention:
        retention_cycle = analysis["retention"]["last_cycle"]
        parts.append(_text(left + 2.0, bottom2 - 2.0,
                           "Retention at cycle {}: {:.1f}% (ref. cycle {})".format(
                               retention_cycle, last_retention, analysis["retention"]["reference_cycle"]),
                           6, "start"))
    elif analysis["retention"]["last_retention_percent"] == 0:
        parts.append(_text(left + 2.0, bottom2 - 2.0,
                           "Retention at cycle {}: 0.0% (ref. cycle {})".format(
                               analysis["retention"]["last_cycle"], analysis["retention"]["reference_cycle"]),
                           6, "start"))
    parts.append("</g>")
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _base_result(csv_path, config_path, config=None):
    entries = _walk_config(config) if isinstance(config, dict) else []
    mass_entry = _find_config_entry(entries, "mass")
    cap_entry = _find_config_entry(entries, "capacity_type")
    ce_entry = _find_config_entry(entries, "ce_definition")
    ref_entry = _find_config_entry(entries, "retention_reference")
    target_entry = _find_config_entry(entries, "target_cycles")
    width_entry = _find_config_entry(entries, "figure_width")
    return {
        "case_id": _case_id(entries, csv_path),
        "status": "failed",
        "inputs": {
            "csv": {"path": str(csv_path), "sha256": None, "encoding": None, "delimiter": None, "header_row": None},
            "config": {"path": str(config_path), "sha256": None},
        },
        "column_mapping": {},
        "units": {},
        "config_resolved": {
            "active_mass_g": {"value": None, "source": "default" if mass_entry is None else "unrecognized",
                              "raw": _config_raw(mass_entry)},
            "target_cycles": {"value": None if target_entry else [], "source": "default" if target_entry is None else "unrecognized",
                              "raw": _config_raw(target_entry)},
            "retention_reference": {"value": None if ref_entry else "first", "source": "default" if ref_entry is None else "unrecognized",
                                    "raw": _config_raw(ref_entry)},
            "capacity_type": {
                "value": None if cap_entry else {"branch": "discharge", "basis": None},
                "source": "default" if cap_entry is None else "unrecognized",
                "raw": _config_raw(cap_entry),
                "branch_source": "default" if cap_entry is None else "unrecognized",
                "basis_source": "default" if cap_entry is None else "unrecognized",
            },
            "ce_definition": {"value": None if ce_entry else "discharge/charge", "source": "default" if ce_entry is None else "unrecognized",
                              "raw": _config_raw(ce_entry)},
            "ce_pairing": {"value": None, "source": "default" if ce_entry is None else "unrecognized",
                           "raw": _config_raw(ce_entry)},
            "figure_width_mm": {"value": 89, "source": "default" if width_entry is None else "unrecognized",
                                "raw": _config_raw(width_entry)},
        },
        "per_cycle": [],
        "target_cycles": {"requested": [], "plotted": [], "missing": []},
        "retention": {"reference_cycle": None, "reference_capacity": None, "capacity_type": None,
                      "last_cycle": None, "last_retention_percent": None},
        "outputs": [],
        "source": {"script": "plot_cycles.py", "version": VERSION, "python": sys.version.split()[0]},
        "changes": [],
        "warnings": [],
        "limitations": [],
        "config_unrecognized_keys": _config_unrecognized(entries),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }


def _apply_output_contract(result, config):
    contract = config.get("output_contract") if isinstance(config, dict) else None
    if contract is None:
        return
    if isinstance(contract, dict) and isinstance(contract.get("required_fields"), list):
        fields = list(contract["required_fields"])
    elif isinstance(contract, dict):
        fields = [k for k in contract.keys() if _norm(k) != "requiredfiles"]
    elif isinstance(contract, list):
        fields = list(contract)
    else:
        fields = []
    aliases = {
        "figure": "outputs", "figuresvg": "outputs", "svg": "outputs", "figurepath": "outputs",
        "editablesource": "outputs", "artifacts": "outputs", "files": "outputs", "exports": "outputs",
        "outputfiles": "outputs", "metrics": "per_cycle", "cyclemetrics": "per_cycle",
        "cycles": "per_cycle", "percycle": "per_cycle", "data": "per_cycle", "results": "per_cycle",
        "cycledata": "per_cycle", "notes": "limitations", "limitations": "limitations",
        "uncertainty": "limitations", "caveats": "limitations", "source": "source",
        "provenance": "source", "evidence": "source", "sourceprovenance": "source",
        "parameters": "config_resolved",
        "config": "config_resolved", "configuration": "config_resolved",
        "resolvedconfig": "config_resolved", "changes": "changes", "modifications": "changes",
        "history": "changes", "revisions": "changes",
    }
    known = {_norm(key): key for key in result.keys()}
    for field in fields:
        name = str(field)
        normalized = _norm(name)
        canonical = known.get(normalized) or aliases.get(normalized)
        if canonical:
            if name != canonical:
                result[name] = result.get(canonical)
            continue
        result[name] = None
        result["warnings"].append("unrecognized output_contract field: {}".format(name))
        if name not in result["config_unrecognized_keys"]:
            result["config_unrecognized_keys"].append(name)
        if result.get("status") != "failed":
            result["status"] = "partial"


def _write_json(path, value):
    Path(path).write_text(json.dumps(_json_safe(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                          encoding="utf-8")


def _json_safe(value):
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float(format(value, ".10g"))
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _reject_json_constant(value):
    raise ValueError("Non-finite JSON number is not supported: {}".format(value))


def run(csv_path, config_path, outdir):
    output_dir = Path(outdir)
    output_dir.mkdir(parents=True, exist_ok=True)
    result = _base_result(csv_path, config_path)
    figure_path = output_dir / "figure.svg"
    result_path = output_dir / "result.json"
    config = {}
    try:
        config_raw = Path(config_path).read_bytes()
        result["inputs"]["config"]["sha256"] = hashlib.sha256(config_raw).hexdigest()
        config = json.loads(config_raw.decode("utf-8-sig"), parse_constant=_reject_json_constant)
        if not isinstance(config, dict):
            raise ValueError("Config JSON must contain an object")
        result = _base_result(csv_path, config_path, config)
        result["inputs"]["config"]["sha256"] = hashlib.sha256(config_raw).hexdigest()
        csv_raw = Path(csv_path).read_bytes()
        result["inputs"]["csv"]["sha256"] = hashlib.sha256(csv_raw).hexdigest()
        table = _read_csv(csv_path, config, result["warnings"])
        result["inputs"]["csv"].update({
            "encoding": table["encoding"],
            "delimiter": table["delimiter"],
            "header_row": table["header_row"],
        })
        analysis = _compute_analysis(table, config, csv_path, config_path)
        result["case_id"] = _case_id(_walk_config(config), csv_path)
        result["column_mapping"] = analysis["column_mapping"]
        result["units"] = analysis["units"]
        result["config_resolved"] = analysis["config_resolved"]
        result["per_cycle"] = analysis["per_cycle"]
        result["target_cycles"] = analysis["target_cycles"]
        result["retention"] = analysis["retention"]
        result["changes"] = analysis["changes"]
        result["warnings"] = list(dict.fromkeys(result["warnings"] + analysis["warnings"]))
        result["limitations"] = analysis["limitations"]
        result["config_unrecognized_keys"] = analysis["config_unrecognized_keys"]
        if not math.isfinite(analysis["width_mm"]) or analysis["width_mm"] <= 0:
            result["warnings"].append("figure_width_invalid: using 89 mm")
            analysis["width_mm"] = 89.0
            result["config_resolved"]["figure_width_mm"]["value"] = 89.0
        svg_text = _render_svg(analysis, result["case_id"])
        with open(str(figure_path), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(svg_text)
        result["outputs"] = [{"path": "figure.svg", "sha256": _sha256(figure_path)}]
        result["status"] = "partial" if analysis["has_partial"] else "success"
        _apply_output_contract(result, config)
        result["warnings"] = list(dict.fromkeys(result["warnings"]))
        result["generated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        _write_json(result_path, result)
        summary = {
            "status": result["status"],
            "case_id": result["case_id"],
            "cycles": len(result["per_cycle"]),
            "target_cycles": result["target_cycles"],
            "retention": result["retention"],
            "outputs": [item["path"] for item in result["outputs"]],
            "warnings": result["warnings"],
        }
        sys.stdout.write(json.dumps(_json_safe(summary), ensure_ascii=False) + "\n")
        return 0
    except Exception as exc:
        try:
            if figure_path.exists():
                figure_path.unlink()
        except OSError:
            pass
        result["status"] = "failed"
        result["outputs"] = []
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
        result["warnings"] = list(dict.fromkeys(result.get("warnings", [])))
        result["generated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        _apply_output_contract(result, config)
        try:
            _write_json(result_path, result)
            return 1
        except Exception:
            return 1


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else list(argv)
    if len(arguments) != 3:
        sys.stderr.write("Usage: python3 plot_cycles.py <data.csv> <config.json> <outdir>\n")
        return 2
    try:
        return run(arguments[0], arguments[1], arguments[2])
    except Exception as exc:
        # run() already guards normal failures; this covers unexpected path and setup errors.
        try:
            output_dir = Path(arguments[2])
            output_dir.mkdir(parents=True, exist_ok=True)
            result = _base_result(arguments[0], arguments[1])
            result["error"] = "{}: {}".format(type(exc).__name__, exc)
            _write_json(output_dir / "result.json", result)
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
