#!/bin/sh
# Rebuild every mandatory benchmark and integrated/bonus fixture experiment.
set -e
cd "$(dirname "$0")"
python3 benchmarks/bench_buffer_pool.py
python3 benchmarks/bench_layouts.py
python3 benchmarks/bench_indexes.py
python3 benchmarks/bench_queries.py
python3 benchmarks/bench_transactions.py
python3 benchmarks/bench_distributed.py
python3 benchmarks/bench_full_integration.py
python3 benchmarks/make_report.py
python3 benchmarks/make_charts.py
python3 benchmarks/make_integration_report.py
