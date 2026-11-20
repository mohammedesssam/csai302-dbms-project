#!/bin/sh
# Run all Milestone 1 and 2 benchmarks; raw JSON lands in benchmarks/results/.
set -e
python3 benchmarks/bench_buffer_pool.py
python3 benchmarks/bench_layouts.py
python3 benchmarks/bench_indexes.py
python3 benchmarks/make_report.py
python3 benchmarks/make_charts.py
