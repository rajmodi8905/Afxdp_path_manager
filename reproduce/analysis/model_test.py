#!/usr/bin/env python3
"""Model test E3-T1 for the paper: registered predictions against the spin campaigns.

    model_test.py ROOT OUT_DIR [--plot]

ROOT holds e3-spin-{0,100,200,300,400}/ and e3-demand/ (campaign-status.json,
acquisition-manifest.json and the PDR confirmation point.json files). The
predictions come from analysis/predictions/e3-t1-prediction.json, committed
before any W > 0 campaign was read; the demand inputs from the model.py JSON
files beside it. Every measured value goes through make_paper_data.load(), so
it is checked against the campaign's evidence hashes and validity.

Writes OUT_DIR/model.tex (\\res macros), model-test.csv and model-provenance.json.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_paper_data as m  # noqa: E402

SPINS = (0, 100, 200, 300, 400)
TESTED = (100, 200, 300, 400)


def plot_predictions(output, curves, measured, ranges):
    import matplotlib.pyplot as plt

    with plt.rc_context({'font.size': 9, 'pdf.fonttype': 42}):
        fig, ax = plt.subplots(figsize=(5.5, 2.65), layout='constrained')
        for key, label, color, line in (
            ('h1', 'H1: low-load model', '#7564a0', ':'),
            ('h2', 'H2: calibrated, low-load NF', '#b45229', '--'),
            ('h3', 'H3: calibrated, high-load NF', '#24688f', '-'),
        ):
            ax.plot(SPINS, [curves[key][w] for w in SPINS], color=color,
                    linestyle=line, linewidth=1.4, label=label)
        ax.errorbar(SPINS, [measured[w] for w in SPINS],
                    yerr=[[measured[w] - ranges[w][0] for w in SPINS],
                          [ranges[w][1] - measured[w] for w in SPINS]],
                    fmt='o', color='0.12', ms=4, capsize=3, label='Measured')
        ax.set(xticks=SPINS, xlabel='Added work per packet (ns)',
               ylabel='Delivered PDR (Mpps)')
        ax.grid(axis='y', alpha=.25)
        ax.legend(loc='lower left', frameon=False)
        fig.savefig(output, metadata={'CreationDate': None, 'ModDate': None})
        plt.close(fig)


def main():
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    pred = json.loads((HERE / 'predictions/e3-t1-prediction.json').read_text())
    H = pred['hypotheses']
    macros, rows = {}, []

    def put(key, value, digits=2):
        macros[key] = f'{value:.{digits}f}' if isinstance(value, float) else str(value)

    measured, ranges, offered_target = {}, {}, {}
    for w in SPINS:
        stage = root / f'e3-spin-{w}'
        protocol = json.loads((stage / 'acquisition-manifest.json').read_text())['protocol']
        perturbation = protocol.get('model_perturbation') or {}
        spin = int(perturbation.get('BENCH_NF_SPIN_NS', 0))
        if spin != w or (w and perturbation.get('BENCH_NF_SPIN_INDEX') != '1'):
            raise SystemExit(f'{stage}: campaign perturbation {perturbation}, expected {w} ns in NF 1')
        state = json.loads((stage / 'campaign-status.json').read_text())
        cases = list(state['cases'].values())
        if len(cases) != 1 or cases[0]['variant'] != 'combined_manager_native_only' or cases[0]['frame_size'] != 64:
            raise SystemExit(f'{stage}: expected one native 64 B case')
        case = cases[0]
        rate = case['pdr']['rate_pps']
        records, hashes = m.load(stage, case['pdr']['records'], rate, m.PDR_LOSS_PCT, f'spin {w} PDR')
        rates = [r['rx_mpps'] for r in records]
        rx = statistics.median(rates)
        ranges[w] = (min(rates), max(rates))
        offered_target[w] = rate / 1e6
        measured[w] = rx
        m.provenance(stage, f'spin {w} PDR', hashes, rate_pps=rate)
        put(f't1-pdr-{w}', rate / 1e6)
        put(f't1-rx-{w}', rx)
        put(f't1-lossmax-{w}', max(r['loss_pct'] for r in records), 3)

    # Preserve the offered-rate calibration used in the registered hypotheses.
    # Score all predictions against actual median delivered rates.
    pdr0 = offered_target[0]
    if abs(pdr0 - H['H2_calibrated_low_load_demand']['x_others_mpps']) > 1e-6:
        raise SystemExit('registered calibration does not match the W = 0 campaign')
    curves = {
        'h1': {w: H['H1_model_as_designed']['pdr_mpps_relative_to_pdr0'][str(w)] * pdr0 for w in SPINS},
        'h2': {w: H['H2_calibrated_low_load_demand']['pdr_mpps'][str(w)] for w in SPINS},
        'h3': {w: H['H3_calibrated_saturated_demand']['pdr_mpps'][str(w)] for w in SPINS},
    }
    if '--plot' in sys.argv[3:]:
        plot_predictions(out / 'xpm-model-predictions.pdf', curves, measured, ranges)
    for h, curve in curves.items():
        errors = {w: 100.0 * (measured[w] / curve[w] - 1) for w in TESTED}
        for w in TESTED:
            put(f't1-{h}-{w}', curve[w])
            put(f't1-{h}-err-{w}', errors[w], 0)
        put(f't1-{h}-errmax', max(abs(e) for e in errors.values()), 1)
        rows += [dict(hypothesis=h, spin_ns=w, predicted_mpps=curve[w], measured_pdr_mpps=measured[w],
                      error_pct=errors[w]) for w in TESTED]
    put('t1-h1-xstar', H['H1_model_as_designed']['x_others_mpps'])
    put('t1-h1-ratio', pdr0 / H['H1_model_as_designed']['x_others_mpps'], 1)
    put('t1-h1-knee', H['H1_model_as_designed']['knee_ns'], 0)
    put('t1-h2-knee', H['H2_calibrated_low_load_demand']['knee_ns'], 0)
    put('t1-h3-knee', H['H3_calibrated_saturated_demand']['knee_ns'], 0)
    put('t1-dnf-low', H['H2_calibrated_low_load_demand']['d_nf_ns'], 0)
    put('t1-dnf-sat', H['H3_calibrated_saturated_demand']['d_nf_ns'], 0)
    # NF-core utilization once the spin has made it the bottleneck: (D_sat + W) * PDR
    for w in (300, 400):
        put(f't1-nfutil-{w}', 100.0 * (H['H3_calibrated_saturated_demand']['d_nf_ns'] + w) * measured[w] / 1e3, 0)

    # Demand against load (native chain, profiling build): the inputs registered with the predictions
    util_max = {}
    for pct, name in ((10, '10'), (50, '05'), (90, '09')):
        model = json.loads((HERE / f'predictions/e3d-model-{name}pct-combined_manager_native_only.json').read_text())
        rx = statistics.mean(p['rx_mpps'] for p in model['points'])
        cores = {c['cpu']: c for c in model['cores'] if c.get('d_ns')}
        tx = next(c for c in cores.values() if 'port0-tx' in c['stages'])
        put(f'dem-tx-{pct}', tx['d_ns'], 0)
        put(f'util-tx-{pct}', 100.0 * tx['d_ns'] * rx / 1e3, 0)
        polling = [c for c in cores.values() if not any(s.startswith('kernel') for s in c['stages'])]
        util_max[pct] = max(100.0 * c['d_ns'] * rx / 1e3 for c in polling)
        put(f'util-max-{pct}', util_max[pct], 0)
        put(f'xstar-{pct}', model['bottleneck']['x_star_mpps'])

    # The model as designed against the PDR its own (profiling) build measured: e3-demand
    demand = root / 'e3-demand'
    state = json.loads((demand / 'campaign-status.json').read_text())
    short = {'combined_manager_native_only': 'native', 'combined_manager_onvm_only': 'onvm', 'zero_copy_ipc_o2a': 'o2a'}
    ratios = []
    for case in state['cases'].values():
        name = short[case['variant']]
        rate = case['pdr']['rate_pps']
        _, hashes = m.load(demand, case['pdr']['records'], rate, m.PDR_LOSS_PCT, f'demand {name} PDR')
        m.provenance(demand, f'demand {name} PDR', hashes, rate_pps=rate)
        model = json.loads((HERE / f'predictions/e3d-model-10pct-{case["variant"]}.json').read_text())
        xstar = model['bottleneck']['x_star_mpps']
        put(f'dem-pdr-{name}', rate / 1e6)
        put(f'dem-xstar-{name}', xstar)
        put(f'dem-ratio-{name}', rate / 1e6 / xstar, 1)
        ratios.append(rate / 1e6 / xstar)
    put('dem-ratio-min', min(ratios), 1)
    put('dem-ratio-max', max(ratios), 1)
    native_profiling = next(c for c in state['cases'].values() if c['variant'] == 'combined_manager_native_only')
    put('prof-vs-release-pct', 100.0 * abs(measured[0] / (native_profiling['pdr']['rate_pps'] / 1e6) - 1), 1)

    with (out / 'model-test.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ['% Generated by paper/analysis/model_test.py; do not edit.']
    lines += [f'\\expandafter\\def\\csname res@{k}\\endcsname{{{v}}}' for k, v in sorted(macros.items())]
    (out / 'model.tex').write_text('\n'.join(lines) + '\n')
    (out / 'model-provenance.json').write_text(json.dumps(dict(
        predictions='analysis/predictions/e3-t1-prediction.json (registered in commit 93d1cea)',
        records=m.PROVENANCE), indent=1) + '\n')
    print(f'macros {len(macros)}')


if __name__ == '__main__':
    main()
