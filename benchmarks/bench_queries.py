"""Query engine benchmark (CSAI302 Milestone 3).

Three measurements, all written to benchmarks/results/queries.json:

1. the declared TPC-H subset (Q1, Q3, Q6) at scale 0.01, five measured runs
   after one warm-up run, with the plan and the estimated cost next to the
   measured time and row count;
2. the same join query with each join algorithm forced, on a smaller pair of
   tables, to compare the algorithms directly;
3. a correctness check of every query against the plain-Python reference in
   benchmarks/tpch.py.
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import harness
import tpch
from dbms.query import Database

DATA_DIR = os.path.join(HERE, "results", "tpch_sf001")
JOIN_SCALE = 0.002
JOIN_SQL = ("SELECT o_orderkey, c_mktsegment FROM customer "
            "JOIN orders ON c_custkey = o_custkey WHERE c_mktsegment = 'BUILDING'")


def build_dataset():
    if os.path.exists(DATA_DIR):
        shutil.rmtree(DATA_DIR)
    data = tpch.generate()
    db = Database(DATA_DIR)
    tpch.load(db, data)
    db.close()
    return data


def query_measurement(db, sql):
    result = db.execute(sql)
    rows = result["rows"]
    return {
        "sql": sql.strip(),
        "rows": len(rows),
        "est_rows": result["plan"]["est_rows"],
        "est_cost": result["plan"]["est_cost"],
        "pages_read": result["plan"]["pages_read"],
        "access_path": result["plan"]["access_path"],
        "plan": result["plan"]["plan_text"],
    }


def join_comparison():
    """Run one join with each algorithm forced, on a controlled pair."""
    directory = tempfile.mkdtemp()
    data = tpch.generate(scale=JOIN_SCALE)
    db = Database(directory)
    tpch.load(db, {"customer": data["customer"], "orders": data["orders"],
                   "lineitem": []})
    sql = JOIN_SQL
    results = {}
    reference = None
    for algorithm in ("hash_join", "nested_loop_join", "sort_merge_join"):
        first = db._select(sql, join_algorithm=algorithm)
        key = sorted((row["o_orderkey"], row["c_mktsegment"]) for row in first["rows"])
        if reference is None:
            reference = key
        results[algorithm] = {
            "matches_reference": key == reference,
            "plan": first["plan"]["plan_text"],
            "metrics": harness.repeat(
                lambda: {"ms": db._select(sql, join_algorithm=algorithm)["plan"]["elapsed_ms"]}),
        }
    db.close()
    shutil.rmtree(directory, ignore_errors=True)
    return {"sql": sql.strip(), "scale": JOIN_SCALE,
            "rows": {"customer": len(data["customer"]), "orders": len(data["orders"])},
            "algorithms": results}


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["queries", "joins"], default=None)
    parser.add_argument("--reuse", action="store_true",
                        help="keep the scale 0.01 dataset already on disk")
    args = parser.parse_args()
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    path = os.path.join(HERE, "results", "queries.json")
    if args.only == "joins":
        joins = join_comparison()
        output = {}
        if os.path.exists(path):
            with open(path) as f:
                output = json.load(f)
        output["joins"] = joins
        with open(path, "w") as f:
            json.dump(output, f, indent=2)
        for algorithm, result in joins["algorithms"].items():
            print(f"join {algorithm}: {harness.fmt(result['metrics']['ms'], ' ms')} "
                  f"matches={result['matches_reference']}")
        return
    if args.reuse and os.path.exists(DATA_DIR):
        print("reusing the scale 0.01 dataset", flush=True)
        data = tpch.generate()
    else:
        print("building the scale 0.01 dataset ...", flush=True)
        data = build_dataset()
    print("dataset ready", flush=True)
    db = Database(DATA_DIR)

    correctness = {
        "Q1": [list(row) for row in tpch.reference_q1(data)],
        "Q3": [list(row) for row in tpch.reference_q3(data)],
        "Q6": [tpch.reference_q6(data)],
    }
    measured = {}
    for name, sql in tpch.QUERIES.items():
        result = db.execute(sql)
        if name == "Q1":
            ok = len(result["rows"]) == len(correctness["Q1"])
            for row, want in zip(result["rows"], correctness["Q1"]):
                if (row["l_returnflag"], row["l_linestatus"]) != (want[0], want[1]):
                    ok = False
                    break
                for column, expected in zip(("sum_qty", "sum_base_price", "sum_disc_price",
                                             "sum_charge", "avg_qty", "avg_price", "avg_disc"),
                                            want[2:9]):
                    if abs(row[column] - expected) > 0.01:
                        ok = False
                if row["count_order"] != want[9]:
                    ok = False
        elif name == "Q3":
            got = [(r["l_orderkey"], r["o_orderdate"], r["o_shippriority"], round(r["revenue"], 2))
                   for r in result["rows"]]
            ok = got == [tuple(row) for row in correctness["Q3"]]
        else:
            ok = round(result["rows"][0]["revenue"], 2) == correctness["Q6"][0]
        measured[name] = query_measurement(db, sql)
        measured[name]["correct"] = ok
        measured[name]["metrics"] = harness.repeat(
            lambda sql=sql: {"ms": db.execute(sql)["plan"]["elapsed_ms"]})

    db.close()
    joins = {"algorithms": {}}

    output = {
        "machine": harness.machine_info(),
        "dataset": {
            "source": "deterministic generator in benchmarks/tpch.py, seed 2026",
            "scale": tpch.SCALE,
            "rows": {table: len(rows) for table, rows in data.items()},
            "path": os.path.relpath(DATA_DIR, os.path.join(HERE, "..")),
        },
        "queries": measured,
        "joins": joins,
    }
    if os.path.exists(path):
        with open(path) as f:
            old = json.load(f)
        joins = old.get("joins", joins)
    output["joins"] = joins
    with open(path, "w") as f:
        json.dump(output, f, indent=2)

    for name, result in measured.items():
        print(f"{name}: {harness.fmt(result['metrics']['ms'], ' ms')} "
              f"rows={result['rows']} correct={result['correct']} path={result['access_path']}")
    for algorithm, result in joins["algorithms"].items():
        print(f"join {algorithm}: {harness.fmt(result['metrics']['ms'], ' ms')} "
              f"matches={result['matches_reference']}")
    print("written:", os.path.relpath(path, os.path.join(HERE, "..")))


if __name__ == "__main__":
    main()
