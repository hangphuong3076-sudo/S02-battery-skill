"""Deterministic synthetic measurements and formula-derived expectations; stdlib only."""
import csv
import io
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLOTS = ['voltage_capacity', 'dq_dv', 'retention_ce', 'rate_performance']
SPECS = [
    dict(id='01_neware_mass', vendor='Neware', mass=10, cycles=[1, 2, 50, 100]),
    dict(id='02_land_ah', vendor='LAND', capacity='Ah', current='A', time='h'),
    dict(id='03_biologic_preamble', vendor='BioLogic', ext='mpt', encoding='utf-8-sig', voltage='mV', current='A'),
    dict(id='04_chinese_specific', vendor='Neware', chinese=True, encoding='gb18030', capacity='mAh/g', mass=8, time='min'),
    dict(id='05_noisy', vendor='LAND', noise=True),
    dict(id='06_truncated', vendor='Neware', truncated=True),
    dict(id='07_discharge_only', vendor='BioLogic', ext='mpt', discharge_only=True),
    dict(id='08_inferred_cycles', vendor='LAND', inferred=True),
    dict(id='09_resets_substeps', vendor='Neware', reset=True),
    dict(id='10_separate_capacities', vendor='BioLogic', ext='tsv', separate=True),
    dict(id='11_current_integration', vendor='Neware', integration=True, mass=20),
    dict(id='12_rate_return', vendor='LAND', cycles=list(range(1, 7)), rate=True),
    dict(id='13_nonzero_observed_origin', vendor='Neware', offset=True),
]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def generate(s):
    folder = ROOT / s['id']
    folder.mkdir(exist_ok=True)
    cap_unit = s.get('capacity', 'mAh')
    current_unit, time_unit = s.get('current', 'mA'), s.get('time', 's')
    voltage_unit = s.get('voltage', 'V')
    mass = s.get('mass')
    specific = cap_unit == 'mAh/g'
    scale = 1000 / mass if mass and not specific else 1
    output_unit = 'mAh g⁻¹' if specific or mass else 'mAh'
    roles = dict(cycle='Cycle Index', step='Step Index', state='Step Type', time='Time', voltage='Voltage', current='Current')
    if s['vendor'] == 'LAND':
        roles.update(time='x', voltage='Ewe', current='I')
    if s.get('chinese'):
        roles = dict(cycle='循环序号', step='工步序号', state='状态', time='时间', voltage='电压', current='电流')
    if s.get('inferred'):
        del roles['cycle']
        del roles['state']
    if not s.get('integration'):
        if s.get('separate'):
            roles.update(charge_capacity='Q charge', discharge_capacity='Q discharge')
        else:
            roles['capacity'] = '比容量' if specific else 'Capacity'
    if s.get('rate'):
        roles['c_rate'] = 'C rate'
    units = dict(voltage=voltage_unit, current=current_unit, time=time_unit)
    for role in ('capacity', 'charge_capacity', 'discharge_capacity'):
        if role in roles:
            units[role] = cap_unit
    rows, targets, derivatives, stages = [], [], [], []
    cycles = s.get('cycles', [1, 2, 3])
    clock = 0.0
    first_discharge = None
    for index, cycle in enumerate(cycles):
        # These are design parameters, never read back from generated rows or Skill.
        q_charge = (180.0 if specific else 2.0) * (1 - 0.02 * index)
        q_discharge = q_charge * 0.96
        if s.get('truncated') and index == len(cycles) - 1:
            q_discharge *= 0.4
        current = (5.0 if index in (2, 3) else 1.0) if s.get('rate') else 2.0
        if s.get('integration'):
            current = 2.0  # median of the 1..3 mA linear current ramp
        if first_discharge is None:
            first_discharge = q_discharge
        targets.append(dict(cycle=cycle, charge_capacity=None if s.get('discharge_only') else q_charge * scale,
                            discharge_capacity=q_discharge * scale,
                            coulombic_efficiency_pct=None if s.get('discharge_only') else 100 * q_discharge / q_charge,
                            retention_pct=100 * q_discharge / first_discharge))
        c_rate = current / 2 if s.get('rate') else None
        if stages and stages[-1]['current_ma'] == current:
            stages[-1]['end_cycle'] = cycle
        else:
            stages.append(dict(start_cycle=cycle, end_cycle=cycle, current_ma=current, c_rate=c_rate))
        for branch, total in [('charge', q_charge), ('discharge', q_discharge)]:
            if branch == 'charge' and s.get('discharge_only'):
                continue
            sign = 1 if branch == 'charge' else -1
            span = 0.48 if s.get('truncated') and index == len(cycles) - 1 and branch == 'discharge' else 1.2
            segments = [0.6, 0.4] if s.get('reset') else [1.0]
            elapsed_fraction = 0.0
            for substep, part in enumerate(segments):
                for j in range(41):
                    u = j / 40
                    f = elapsed_fraction + part * u
                    # Integration case uses I=1+2u and T=1800Q: integral Q(u)=Q(u+u²)/2.
                    progress = (u + u * u) / 2 if s.get('integration') else f
                    voltage = 3 + span * progress if sign > 0 else 4.2 - span * progress
                    measured_q = total * part * u if s.get('reset') else total * progress
                    if s.get('offset'):
                        measured_q += 0.35
                    if s.get('noise'):
                        measured_q += total * 0.0001 * math.sin(4 * math.pi * u)
                    time_s = clock + (1800 * total * u if s.get('integration') else 3600 * total / current * f)
                    values = dict(cycle=cycle, step=(1 if sign > 0 else 3) + substep,
                                  state=('充电' if sign > 0 else '放电') if s.get('chinese') else ('CV Chg' if sign > 0 and substep else 'CC Chg' if sign > 0 else 'CC DChg'),
                                  time=time_s / {'s': 1, 'min': 60, 'h': 3600}[time_unit],
                                  voltage=voltage * (1000 if voltage_unit == 'mV' else 1),
                                  current=sign * ((1 + 2 * u) if s.get('integration') else current) / (1000 if current_unit == 'A' else 1),
                                  capacity=measured_q / (1000 if cap_unit == 'Ah' else 1),
                                  charge_capacity=(measured_q if sign > 0 else q_charge),
                                  discharge_capacity=(measured_q if sign < 0 else 0), c_rate=c_rate)
                    rows.append([values[role] for role in roles])
                elapsed_fraction += part
            clock += (1800 * total if s.get('integration') else 3600 * total / current) + 600
            if not s.get('reset') and cycle in [1, 2, 50, 100]:
                derivatives.append(dict(cycle=cycle, branch=branch, interior_dq_dv=sign * total * scale / span))
            # Explicit rest with zero current: no capacity/current contribution.
            rest = dict(values, state='静置' if s.get('chinese') else 'rest', current=0,
                        time=clock / {'s': 1, 'min': 60, 'h': 3600}[time_unit])
            rows.append([rest[role] for role in roles])
        clock += 600
    ext = s.get('ext', 'csv')
    delimiter = ',' if ext == 'csv' else '\t'
    buf = io.StringIO(newline='')
    if s['vendor'] == 'BioLogic':
        buf.write('EC-Lab ASCII FILE\nNb header lines : 5\nSynthetic BioLogic export\nAcquisition started: 2026-01-01 00:00:00\n')
    elif s['vendor'] == 'Neware':
        buf.write('Neware synthetic battery export\nChannel: 1\n')
    else:
        buf.write('LAND battery test export\nChannel: 2\n')
    writer = csv.writer(buf, delimiter=delimiter, lineterminator='\n')
    writer.writerow(roles.values())
    writer.writerows(rows)
    data_file = 'data.' + ext
    (folder / data_file).write_bytes(buf.getvalue().encode(s.get('encoding', 'utf-8')))
    case = dict(case_id=s['id'], data_file=data_file, column_roles=roles, units=units,
                active_mass_mg=mass, selected_cycles=[1, 2, 50, 100], dq_dv=dict(grid_points=200, window=7),
                plot_types=PLOTS, output_contract=dict(required_files=[f'{p}.{e}' for p in PLOTS for e in ('png', 'svg')] + ['result.json'],
                                                      required_fields=['case_id', 'analysis', 'artifacts', 'warnings']))
    dump(folder / 'case.json', case)
    dump(folder / 'expected.json', dict(
        case_id=s['id'], provenance='Analytic generation parameters; no analyzer import or output readback.',
        expected=dict(analysis=dict(schema_version='battery-analysis/v1', capacity_unit=output_unit,
                                    reference_cycle=cycles[0], cycles=targets, rate_stages=stages)),
        analytic_targets=dict(dq_dv=derivatives, tolerances=dict(rtol=1e-6, atol=1e-8, derivative_rtol=0.05,
                                                              exclude_grid_points_each_edge=5)),
        required_warning_concepts=(['inferred_cycles'] if s.get('inferred') else []) +
                                  (['missing_active_mass'] if not mass and not specific else []),
        observations=dict(zero_origin_observed=not s.get('offset') and not s.get('integration'),
                          capacity_source='current_time_integral' if s.get('integration') else 'observed_capacity',
                          truncated_last_cycle=bool(s.get('truncated')), missing_charge=bool(s.get('discharge_only')),
                          completeness='not asserted: endpoint truncation cannot generally be detected from numeric rows alone'),
    ))


if __name__ == '__main__':
    for spec in SPECS:
        generate(spec)
    print(f'Generated {len(SPECS)} cases in {ROOT}')
