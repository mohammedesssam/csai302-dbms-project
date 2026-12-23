# Integrated and IVF experiments

All values are mean ± sample standard deviation across five measured runs after one warm-up. Raw run values and p95/median are in full_integration.json.

Machine: AMD64 Family 25 Model 80 Stepping 0, AuthenticAMD, Windows-11-10.0.26300-SP0, Python 3.12.3; single-thread, seed 2026.

Embedding mode: sentence-transformers/all-MiniLM-L6-v2 (384 dimensions). Separate encoding time: 9.781 ± 0.393 ms/record.

## Transactional pages and WAL

| Rows | Commit including page/index rebuild (ms) | Rows/s | SQL lookup (ms) | Restart/rebuild (ms) |
|---:|---:|---:|---:|---:|
| 30 | 21.69 ± 0.226 | 1383 ± 14.4 | 6.763 ± 1.47 | 9.789 ± 0.685 |
| 120 | 70.21 ± 5.06 | 1716 ± 117 | 6.187 ± 0.659 | 22.18 ± 0.634 |
| 300 | 174.1 ± 5.73 | 1725 ± 56.8 | 15.81 ± 2.97 | 50.74 ± 7.23 |

![Integrated scaling](charts/integrated_scaling.svg)

## Consensus-backed distributed commit

| Logical shards | 20 transactions (ms) | Transactions/s | Simulated failover (ms) |
|---:|---:|---:|---:|
| 1 | 31.33 ± 0.339 | 638.5 ± 6.86 | 0.1046 ± 0.01 |
| 2 | 32.94 ± 2.33 | 609.3 ± 39.5 | 0.1154 ± 0.0049 |
| 3 | 33.85 ± 2.35 | 593 ± 38.5 | 0.123 ± 0.0188 |

![Distributed scaling](charts/distributed_scaling.svg)

## IVF vs exact scan (synthetic vectors)

| Case | Recall@k | Exact / IVF ms per query | Exact / IVF qps | Build ms | Serialized bytes | Peak build bytes |
|---|---:|---:|---:|---:|---:|---:|
| n=100,d=16,k=5,probe=2,filter=1 | 0.76 ± 0 | 0.382 ± 0.0369 / 0.1292 ± 0.0047 | 2635 ± 225 / 7746 ± 269 | 55.17 ± 0.198 | 3.792e+04 ± 0 | 9.25e+04 ± 442 |
| n=400,d=16,k=5,probe=2,filter=1 | 0.7 ± 0 | 1.471 ± 0.0208 / 0.4195 ± 0.0045 | 679.9 ± 9.48 / 2384 ± 25.6 | 214.5 ± 0.728 | 1.442e+05 ± 0 | 2.54e+05 ± 16.6 |
| n=400,d=32,k=10,probe=2,filter=0.25 | 0.52 ± 0 | 0.5808 ± 0.007 / 0.2052 ± 0.0019 | 1722 ± 20.4 / 4873 ± 44.5 | 310.8 ± 2.06 | 2.849e+05 ± 0 | 4.64e+05 ± 658 |
| n=400,d=32,k=10,probe=8,filter=0.25 | 1 ± 0 | 0.5764 ± 0.0025 / 0.6563 ± 0.0065 | 1735 ± 7.51 / 1524 ± 15 | 310.6 ± 2.94 | 2.849e+05 ± 0 | 4.637e+05 ± 0 |

Four-product hybrid end-to-end check (including query encoding, SQL filtering, IVF rebuild): exact 46.6 ± 1.49 ms, IVF 29.91 ± 5.94 ms. Full probing produced the same top-2 ID set. Sample source IDs and vectors are saved in sample_product_embeddings.json.

![ANN latency](charts/ivf_latency.svg)

![ANN recall](charts/ivf_recall.svg)

The ANN experiment times retrieval with precomputed vectors, not transformer inference. The exact baseline scans only SQL-eligible IDs; IVF searches inverted lists and filters their candidates. Full probing recovers exact ranking (apart from ties), while fewer lists may lose recall. Index size is the JSON representation, not a disk-persisted IVF index; peak is Python allocation during build. Build timing includes tracemalloc overhead. No real network or concurrent cluster scaling is claimed.

Commands: `python benchmarks/bench_full_integration.py` and `python benchmarks/make_integration_report.py`. For actual MiniLM encoding, install requirements-bonus.txt and pass --pretrained; default runs use the explicitly non-pretrained fixture.
