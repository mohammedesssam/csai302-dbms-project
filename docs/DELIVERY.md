# Delivery
Base: GitHub main, observed commit cca2945598ebc827e95815541553fe78d62c5eed (December 23, 2026).
This archive is an enhanced local copy; it does not change the remote repository.

New modules: dbms/integrated.py, dbms/dist/integrated.py, dbms/dist/ivf.py,
dbms/semantic.py. New demo: demo/full_system.py. New tests:
tests/test_full_integration.py. New benchmarks and report generator:
benchmarks/bench_full_integration.py, benchmarks/make_integration_report.py.
New docs/results and requirements-bonus.txt. Modified WAL recovery and 2PC
decision persistence; expanded benchmark runner.

Optional pretrained mode requires downloading and running model weights.
Use the provided fixture mode for immediate offline demonstrations.

Validation: 107 automated tests passed (including five added integration
tests). See test-results.txt and full-demo-output.txt. New benchmark results
were generated with five measured runs and one warm-up. Existing baseline
JSON files were not rerun.
