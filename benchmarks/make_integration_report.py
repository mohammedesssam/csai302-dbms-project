"""Generate tables and charts from measured integrated runs."""
import json
from pathlib import Path
from make_charts import bar_chart
ROOT=Path(__file__).resolve().parents[1]
data=json.loads((ROOT/"benchmarks/results/full_integration.json").read_text())
def f(group,key):
    v=group[key]
    return f"{v['mean']:.4g} ± {v['stdev']:.3g}"
lines=["# Integrated and IVF experiments","", "All values are mean ± sample standard deviation across five measured runs after one warm-up. Raw run values and p95/median are in full_integration.json.",
       "",f"Machine: {data['machine']['cpu']}, {data['machine']['os']}, Python {data['machine']['python']}; single-thread, seed {data['machine']['seed']}.",
       "",f"Embedding mode: {data['embedding_model']} ({data['embedding_dimension']} dimensions). Separate encoding time: {f(data['embedding'],'embedding_ms_per_record')} ms/record.",
       "", "## Transactional pages and WAL", "", "| Rows | Commit including page/index rebuild (ms) | Rows/s | SQL lookup (ms) | Restart/rebuild (ms) |","|---:|---:|---:|---:|---:|"]
for n,g in data["integrated"].items():
    lines.append(f"| {n} | {f(g,'write_ms')} | {f(g,'write_rows_per_s')} | {f(g,'query_ms')} | {f(g,'recovery_ms')} |")
lines+=["","![Integrated scaling](charts/integrated_scaling.svg)","","## Consensus-backed distributed commit","","| Logical shards | 20 transactions (ms) | Transactions/s | Simulated failover (ms) |","|---:|---:|---:|---:|"]
for n,g in data["distributed"].items():
    lines.append(f"| {n} | {f(g,'batch_ms')} | {f(g,'transactions_per_s')} | {f(g,'failover_ms')} |")
lines+=["","![Distributed scaling](charts/distributed_scaling.svg)","","## IVF vs exact scan (synthetic vectors)","","| Case | Recall@k | Exact / IVF ms per query | Exact / IVF qps | Build ms | Serialized bytes | Peak build bytes |","|---|---:|---:|---:|---:|---:|---:|"]
for n,g in data["ann"].items():
    lines.append(f"| {n} | {f(g,'recall_at_k')} | {f(g,'exact_ms')} / {f(g,'ann_ms')} | {f(g,'exact_qps')} / {f(g,'ann_qps')} | {f(g,'build_ms')} | {f(g,'index_json_bytes')} | {f(g,'peak_build_bytes')} |")
lines+=["",f"Four-product hybrid end-to-end check (including query encoding, SQL filtering, IVF rebuild): exact {f(data['hybrid'],'exact_e2e_ms')} ms, IVF {f(data['hybrid'],'ivf_e2e_ms')} ms. Full probing produced the same top-2 ID set. Sample source IDs and vectors are saved in sample_product_embeddings.json.","","![ANN latency](charts/ivf_latency.svg)","","![ANN recall](charts/ivf_recall.svg)","",
        "The ANN experiment times retrieval with precomputed vectors, not transformer inference. The exact baseline scans only SQL-eligible IDs; IVF searches inverted lists and filters their candidates. Full probing recovers exact ranking (apart from ties), while fewer lists may lose recall. Index size is the JSON representation, not a disk-persisted IVF index; peak is Python allocation during build. Build timing includes tracemalloc overhead. No real network or concurrent cluster scaling is claimed.",
        "", "Commands: `python benchmarks/bench_full_integration.py` and `python benchmarks/make_integration_report.py`. For actual MiniLM encoding, install requirements-bonus.txt and pass --pretrained; default runs use the explicitly non-pretrained fixture."]
(ROOT/"docs/integration-results.md").write_text("\n".join(lines)+"\n")
def chart(filename,title,unit,section,metrics,labels=None):
    cases=data[section]
    bar_chart(filename,title,unit,labels or list(cases),[(name,[g[key]["mean"] for g in cases.values()]) for name,key in metrics])
chart("integrated_scaling.svg","Committed pages and WAL recovery","Latency (ms)","integrated",[("Commit","write_ms"),("Restart","recovery_ms")])
chart("distributed_scaling.svg","Raft-backed 2PC by logical shards","Transactions / s","distributed",[("Throughput","transactions_per_s")])
labels=["100/d16","400/d16","400/p2/f25%","400/p8/f25%"]
chart("ivf_latency.svg","IVF versus exact search","ms / query","ann",[("Exact","exact_ms"),("IVF","ann_ms")],labels)
chart("ivf_recall.svg","IVF Recall@k","Recall (0–1)","ann",[("Recall@k","recall_at_k")],labels)
