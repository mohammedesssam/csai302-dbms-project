"""Generate the labeled charts in docs/charts/ from benchmarks/results/*.json.

Standard library only: charts are written as SVG so the whole pipeline
(including this step) still needs nothing beyond Python itself. Run after
the benchmarks:

    python3 benchmarks/make_charts.py

Every value plotted is read from the JSON files the benchmark scripts
wrote (mean over the measured runs); nothing is typed by hand.
"""
import json
import os

HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "..", "docs", "charts")

COLORS = ["#4c78a8", "#f58518", "#54a24b"]
NAMES = {"btree": "B+ Tree", "lsm": "LSM Tree", "row": "Row", "columnar": "Columnar",
         "full_scan": "Full scan", "read_heavy_95_5": "Read-heavy 95/5",
         "write_heavy_5_95": "Write-heavy 5/95", "hot_set_80_20": "Hot set 80/20",
         "uniform": "Uniform", "cyclic_scan_40_pages": "Cyclic scan 40 pages"}


def load(name):
    with open(os.path.join(HERE, "results", name)) as f:
        return json.load(f)


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt(v):
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"


def bar_chart(filename, title, y_label, groups, series):
    """groups: [group label, ...]; series: [(series label, [value per group]), ...]."""
    bw, gap, igap = 34, 6, 46
    left, right, top, bottom = 78, 16, 64, 64
    gw = len(series) * (bw + gap) - gap
    label_w = max((len(g) for g in groups), default=0) * 7 + 8
    slot = max(gw, label_w)
    width = left + right + len(groups) * (slot + igap) - igap
    width = max(width, len(title) * 8 + 60)
    height = 340
    plot_h = height - top - bottom
    vmax = (max(max(vals) for _, vals in series) or 1.0) * 1.08
    el = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
          'font-family="sans-serif" font-size="12">',
          f'<text x="{width / 2:.0f}" y="22" text-anchor="middle" font-size="15" font-weight="bold">{esc(title)}</text>']
    for t in (0.0, 0.5, 1.0):
        y = top + plot_h * (1 - t)
        el.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#ccc" stroke-width="1"/>')
        el.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end" fill="#555">{esc(fmt(vmax * t))}</text>')
    el.append(f'<text x="16" y="{top + plot_h / 2:.0f}" text-anchor="middle" fill="#333" '
              f'transform="rotate(-90 16 {top + plot_h / 2:.0f})">{esc(y_label)}</text>')
    for si, (sname, vals) in enumerate(series):
        lx = left + 8 + si * 150
        el.append(f'<rect x="{lx}" y="34" width="12" height="12" fill="{COLORS[si % len(COLORS)]}"/>')
        el.append(f'<text x="{lx + 16}" y="44" fill="#333">{esc(sname)}</text>')
    for gi, gname in enumerate(groups):
        gx = left + gi * (slot + igap) + (slot - gw) // 2
        for si, (_, vals) in enumerate(series):
            v = vals[gi]
            bh = plot_h * v / vmax
            x = gx + si * (bw + gap)
            y = top + plot_h - bh
            el.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw}" height="{bh:.1f}" fill="{COLORS[si % len(COLORS)]}"/>')
            el.append(f'<text x="{x + bw / 2:.1f}" y="{y - 4:.1f}" text-anchor="middle" fill="#333">{esc(fmt(v))}</text>')
        el.append(f'<text x="{left + gi * (slot + igap) + slot / 2:.1f}" y="{top + plot_h + 18:.0f}" text-anchor="middle" fill="#333">{esc(gname)}</text>')
    el.append(f'<line x1="{left}" y1="{top + plot_h}" x2="{width - right}" y2="{top + plot_h}" stroke="#333"/>')
    el.append(f'<text x="{width / 2:.0f}" y="{height - 6}" text-anchor="middle" fill="#777" font-size="11">'
              'Mean of 5 measured runs after 1 warm-up run</text>')
    el.append("</svg>")
    path = os.path.join(OUT, filename)
    with open(path, "w") as f:
        f.write("\n".join(el))
    print("wrote", os.path.relpath(path, os.path.join(HERE, "..")))


def main():
    os.makedirs(OUT, exist_ok=True)
    bp, ly, ix = load("buffer_pool.json"), load("layouts.json"), load("indexes.json")

    traces = list(bp["traces"].keys())
    bar_chart("buffer_pool_hit_rate.svg",
              "Buffer pool hit rate by trace and policy (Milestone 1)",
              "Hit rate (%)",
              [NAMES.get(t, t) for t in traces],
              [(pol, [bp["traces"][t][pol]["hit_rate_pct"]["mean"] for t in traces])
               for pol in ("LRU", "FIFO")])

    bar_chart("layout_scan_time.svg",
              "Row vs columnar scan time, 20,000 records (Milestone 1)",
              "Time (ms)",
              ["Scan all 8 columns", "Scan 2 columns"],
              [(NAMES[k], [ly["layouts"][k]["scan_8_cols_ms"]["mean"],
                           ly["layouts"][k]["scan_2_cols_ms"]["mean"]])
               for k in ("row", "columnar")])

    bar_chart("index_point_lookup.svg",
              "Point lookup latency, 20,000 keys (Milestone 2)",
              "Median lookup (us)",
              ["Point lookup median"],
              [(NAMES[k], [ix["structures"][k]["point_median_us"]["mean"]])
               for k in ("btree", "lsm")])

    mixes = list(ix["structure_mixes"].keys())
    bar_chart("structure_mix_throughput.svg",
              "Read-heavy vs write-heavy throughput, 10,000 ops (Milestone 2)",
              "Throughput (ops/s)",
              [NAMES.get(mk, mk) for mk in mixes],
              [(NAMES[k], [ix["structure_mixes"][mk][k]["ops_per_s"]["mean"] for mk in mixes])
               for k in ("btree", "lsm")])

    paths = list(ix["query_layer_point"].keys())
    bar_chart("query_layer_pages.svg",
              "Pages read per point query, 3,000-row table (Milestone 2)",
              "Pages read per query",
              ["Pages read per query"],
              [(NAMES.get(pk, pk), [ix["query_layer_point"][pk]["avg_pages_read"]["mean"]])
               for pk in paths])


if __name__ == "__main__":
    main()
