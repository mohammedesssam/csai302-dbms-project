# Retail DBMS Live Dashboard

## Install without replacing your current project

Extract the contents of the add-on ZIP directly into your existing
`CSAI302_Retail_DBMS` directory (the directory containing `dbms/`, `demo/`,
`benchmarks/`, and `README.md`). Do not replace these original directories.

From the VS Code terminal while inside `CSAI302_Retail_DBMS`:

```powershell
..\.venv\Scripts\python.exe -m pip install -r requirements-dashboard.txt
..\.venv\Scripts\python.exe -m streamlit run dashboard.py
```

If the environment is already activated, use:

```powershell
python -m pip install -r requirements-dashboard.txt
python -m streamlit run dashboard.py
```

The browser should open a local address (normally http://localhost:8501).
Keep the terminal running. Press Ctrl+C in the terminal to stop the server.

The MiniLM mode uses the project's existing bonus environment and cached
weights. If the model is not installed, also run:
`python -m pip install -r requirements-bonus.txt`.
An explicitly labeled hashed-word fixture is an offline fallback.

## Suggested demonstration sequence

1. Overview: explain the architecture and scope.
2. M1: compare row/columnar storage and buffer pool counters.
3. M2: compare scan, B+ Tree and LSM paths and equal results.
4. M3: execute a JOIN and show the real physical plan.
5. M4: commit a new order, then simulate crash-before-commit in a fresh scenario.
6. M5: isolate the old leader and show quorum failover, then reject a prepare.
7. M7: search "wireless headphones" with MiniLM and Audio / max price filters;
   compare exact against IVF.
8. Benchmarks: show your saved pretrained JSON results and measurements.

Each interactive experiment uses a fresh temporary database. This makes
individual demonstrations repeatable and avoids overwriting the user's
project files. Results are retained in the current browser session only.
The benchmark page reads, but never modifies, the existing JSON measurement
file. The dashboard does not rerun or replace the 107 core tests.

## Scope

The Raft/2PC demonstration is a single-process simulation. IVF is rebuilt
from the visible product snapshot; the exact and IVF end-to-end timings
include encoding and SQL access. The fixture mode is not a pretrained model.
The small catalog is synthetic and search similarity is not classification
accuracy. No changes to the custom DBMS implementation are required.
