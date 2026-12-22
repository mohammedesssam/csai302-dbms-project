"""Generate docs/architecture.svg: the system layers and their interfaces."""
import os

W, H = 1120, 966
PAD = 24
BAND_X = 40
BAND_W = 760
SIDE_X = 830
SIDE_W = 250

BANDS = [
    ("Application layer", "#e8f0fb", "#2f5d9e", [
        ("SQL front end", "dbms/query.py", 0),
        ("ORM", "dbms/orm.py", 1),
    ]),
    ("M3  query processing", "#e6f4ea", "#2e7d46", [
        ("Parser", "dbms/sql/parser.py", 0),
        ("Planner: stats + cost model", "dbms/sql/planner.py", 1),
        ("Executor over column batches", "dbms/sql/executor.py", 2),
    ]),
    ("M2  indexing", "#fff4e0", "#9a6200", [
        ("B+ Tree", "dbms/index/btree.py", 0),
        ("LSM Tree", "dbms/index/lsm.py", 1),
        ("Workload selection rule", "dbms/index/selector.py", 2),
    ]),
    ("M1  storage engine", "#eae6f8", "#5b3fa0", [
        ("Paged files, 4 KB pages", "dbms/storage/page.py", 0),
        ("Buffer pool, LRU / FIFO", "dbms/storage/buffer_pool.py", 1),
        ("Row + columnar layouts", "dbms/storage/engine.py", 2),
    ]),
    ("M4  transactions", "#fdeaea", "#a33a3a", [
        ("MVCC version store", "dbms/tx/engine.py", 0),
        ("Locks + deadlock detection", "dbms/tx/lock.py", 1),
        ("WAL + recovery + checkpoint", "dbms/tx/wal.py", 2),
    ]),
    ("M5  distributed layer", "#e6f6f8", "#1f6f7a", [
        ("Shards + replicas", "dbms/dist/shard.py", 0),
        ("Raft", "dbms/dist/raft.py", 1),
        ("Two-phase commit", "dbms/dist/twopc.py", 2),
        ("Exact top-k vectors", "dbms/dist/vector.py", 3),
    ]),
]

TITLE_H = 30
BOX_H = 58
BAND_GAP = 26


def esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def band_height(boxes):
    return TITLE_H + BOX_H + 22


def build():
    parts = []
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
                 f'viewBox="0 0 {W} {H}" font-family="DejaVu Sans, Arial, sans-serif">')
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>')
    parts.append('<text x="40" y="42" font-size="22" font-weight="bold" fill="#1b1b1b">'
                 'CSAI302 project architecture: one system, six milestones</text>')
    parts.append('<text x="40" y="66" font-size="13" fill="#555">'
                 'Each box names the module that implements it; arrows are the calls between layers.</text>')

    y = 90
    centers = []
    for title, fill, stroke, boxes in BANDS:
        height = band_height(boxes)
        parts.append(f'<rect x="{BAND_X}" y="{y}" width="{BAND_W}" height="{height}" rx="10" '
                     f'fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        parts.append(f'<text x="{BAND_X + 16}" y="{y + 21}" font-size="15" font-weight="bold" '
                     f'fill="{stroke}">{esc(title)}</text>')
        count = len(boxes)
        gap = 14
        box_w = (BAND_W - 2 * PAD - gap * (count - 1)) / count
        for label, path, index in boxes:
            bx = BAND_X + PAD + index * (box_w + gap)
            by = y + TITLE_H
            parts.append(f'<rect x="{bx:.1f}" y="{by}" width="{box_w:.1f}" height="{BOX_H}" rx="7" '
                         f'fill="#ffffff" stroke="{stroke}" stroke-width="1.1"/>')
            parts.append(f'<text x="{bx + box_w / 2:.1f}" y="{by + 24}" font-size="13" '
                         f'text-anchor="middle" fill="#1b1b1b">{esc(label)}</text>')
            parts.append(f'<text x="{bx + box_w / 2:.1f}" y="{by + 44}" font-size="11" '
                         f'text-anchor="middle" fill="#666">{esc(path)}</text>')
        centers.append((y, height))
        y += height + BAND_GAP

    for index in range(len(centers) - 1):
        start = centers[index][0] + centers[index][1]
        end = centers[index + 1][0]
        mid_x = BAND_X + BAND_W / 2
        parts.append(f'<line x1="{mid_x}" y1="{start}" x2="{mid_x}" y2="{end - 6}" '
                     f'stroke="#8a8a8a" stroke-width="1.6" marker-end="url(#arrow)"/>')

    parts.append('<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
                 'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                 '<path d="M 0 0 L 10 5 L 0 10 z" fill="#8a8a8a"/></marker></defs>')

    side = [
        ("One command", "demo/run_demo.py"),
        ("Tests", "tests/  (102)"),
        ("Benchmarks", "benchmarks/"),
        ("Results", "benchmarks/results/*.json"),
        ("Docs", "docs/milestone*.md"),
    ]
    side_h = 64
    side_top = 120
    parts.append(f'<rect x="{SIDE_X}" y="{side_top - 34}" width="{SIDE_W}" height="'
                 f'{34 + len(side) * (side_h + 14)}" rx="10" fill="#f5f5f5" stroke="#9a9a9a" '
                 f'stroke-width="1.2"/>')
    parts.append(f'<text x="{SIDE_X + 16}" y="{side_top - 10}" font-size="14" font-weight="bold" '
                 f'fill="#3a3a3a">Evidence and entry points</text>')
    for i, (label, path) in enumerate(side):
        by = side_top + i * (side_h + 14)
        parts.append(f'<rect x="{SIDE_X + 14}" y="{by}" width="{SIDE_W - 28}" height="{side_h}" '
                     f'rx="6" fill="#ffffff" stroke="#bdbdbd"/>')
        parts.append(f'<text x="{SIDE_X + 26}" y="{by + 25}" font-size="12" fill="#1b1b1b">'
                     f'{esc(label)}</text>')
        parts.append(f'<text x="{SIDE_X + 26}" y="{by + 44}" font-size="11" fill="#666">'
                     f'{esc(path)}</text>')

    parts.append('<text x="40" y="910" font-size="11" fill="#666">'
                 'Queries read tables through the storage engine and the index objects. '
                 'The transaction layer keeps its own MVCC version store, with the WAL as its durable record.</text>')
    parts.append('<text x="40" y="928" font-size="11" fill="#666">'
                 'The distributed layer wraps shard stores and a Raft state machine and does not reach into '
                 'the query engine.</text>')
    parts.append("</svg>")
    return "\n".join(parts)


if __name__ == "__main__":
    target = os.path.join(os.path.dirname(__file__), "..", "docs", "architecture.svg")
    with open(target, "w") as f:
        f.write(build())
    print("written", os.path.abspath(target))
