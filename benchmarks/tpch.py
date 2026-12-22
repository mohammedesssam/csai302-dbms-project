"""TPC-H schema, deterministic data generator and the declared query subset.

The course brief asks every team to declare the TPC-H queries, scale factor
and dataset source it supports. This module declares all three:

* queries: Q1, Q3 and Q6 (the subset the query engine supports end to end);
* scale: 0.01, i.e. the row counts TPC-H dbgen produces at that scale;
* source: a deterministic generator in this file (seed 2026). dbgen is not
  shipped with the course, so the data follows the TPC-H schema, column
  domains and date ranges instead of the official text files. Every row is
  reproducible from the seed, and docs/milestone3-query.md says so.

Only the columns the declared queries touch are generated.
"""
import datetime
import random

SCHEMA = {
    "customer": [("c_custkey", "int"), ("c_name", "str"), ("c_nationkey", "int"),
                 ("c_acctbal", "float"), ("c_mktsegment", "str")],
    "orders": [("o_orderkey", "int"), ("o_custkey", "int"), ("o_orderstatus", "str"),
               ("o_totalprice", "float"), ("o_orderdate", "str"),
               ("o_orderpriority", "str"), ("o_clerk", "str"), ("o_shippriority", "int")],
    "lineitem": [("l_orderkey", "int"), ("l_partkey", "int"), ("l_suppkey", "int"),
                 ("l_linenumber", "int"), ("l_quantity", "float"),
                 ("l_extendedprice", "float"), ("l_discount", "float"), ("l_tax", "float"),
                 ("l_returnflag", "str"), ("l_linestatus", "str"), ("l_shipdate", "str"),
                 ("l_commitdate", "str"), ("l_receiptdate", "str"),
                 ("l_shipinstruct", "str"), ("l_shipmode", "str")],
}

SCALE = 0.01
ROWS = {
    "customer": 1500,
    "orders": 15000,
    "lineitem": 60000,
}

SEGMENTS = ["AUTOMOBILE", "BUILDING", "FURNITURE", "HOUSEHOLD", "MACHINERY"]
PRIORITIES = ["1-URGENT", "2-HIGH", "3-MEDIUM", "4-NOT SPECIFIED", "5-LOW"]
INSTRUCTIONS = ["DELIVER IN PERSON", "COLLECT COD", "NONE", "TAKE BACK RETURN"]
MODES = ["AIR", "AIR REG", "FED SHIP", "MAIL", "RAIL", "REG AIR", "SHIP", "TRUCK"]
RETURN_FLAGS = ["A", "N", "R"]
LINE_STATUS = ["O", "F"]
FIRST_DAY = datetime.date(1992, 1, 1)
LAST_DAY = datetime.date(1998, 12, 31)

QUERIES = {
    "Q1": """SELECT l_returnflag, l_linestatus,
       sum(l_quantity) AS sum_qty,
       sum(l_extendedprice) AS sum_base_price,
       sum(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
       sum(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
       avg(l_quantity) AS avg_qty,
       avg(l_extendedprice) AS avg_price,
       avg(l_discount) AS avg_disc,
       count(*) AS count_order
FROM lineitem
WHERE l_shipdate <= '1998-09-02'
GROUP BY l_returnflag, l_linestatus
ORDER BY l_returnflag, l_linestatus""",
    "Q3": """SELECT l_orderkey, o_orderdate, o_shippriority,
       sum(l_extendedprice * (1 - l_discount)) AS revenue
FROM customer
JOIN orders ON c_custkey = o_custkey
JOIN lineitem ON o_orderkey = l_orderkey
WHERE c_mktsegment = 'BUILDING'
  AND o_orderdate < '1995-03-15'
  AND l_shipdate > '1995-03-15'
GROUP BY l_orderkey, o_orderdate, o_shippriority
ORDER BY revenue DESC, o_orderdate
LIMIT 10""",
    "Q6": """SELECT sum(l_extendedprice * l_discount) AS revenue
FROM lineitem
WHERE l_shipdate >= '1994-01-01'
  AND l_shipdate < '1995-01-01'
  AND l_discount BETWEEN 0.05 AND 0.07
  AND l_quantity < 24""",
}


def _day(rnd):
    span = (LAST_DAY - FIRST_DAY).days
    return (FIRST_DAY + datetime.timedelta(days=rnd.randint(0, span))).isoformat()


def generate(scale=SCALE, seed=2026):
    """Every table as a list of tuples in SCHEMA order."""
    rnd = random.Random(seed)
    rows = {name: int(count * scale / SCALE) for name, count in ROWS.items()}

    customer = []
    for key in range(1, rows["customer"] + 1):
        customer.append((key, f"Customer#{key:09d}", rnd.randint(0, 24),
                         round(rnd.uniform(-999.99, 9999.99), 2), rnd.choice(SEGMENTS)))

    orders = []
    for key in range(1, rows["orders"] + 1):
        orders.append((key, rnd.randint(1, rows["customer"]),
                       rnd.choice(["O", "F", "P"]),
                       round(rnd.uniform(900, 500000), 2), _day(rnd),
                       rnd.choice(PRIORITIES), f"Clerk#{rnd.randint(1, 1000):09d}", 0))

    lineitem = []
    for order in range(1, rows["orders"] + 1):
        lines = rnd.randint(1, 7)
        for number in range(1, lines + 1):
            quantity = float(rnd.randint(1, 50))
            price = round(quantity * rnd.uniform(900, 110000) / 100.0, 2)
            ship = _day(rnd)
            lineitem.append((order, rnd.randint(1, 2000), rnd.randint(1, 100), number,
                             quantity, price, rnd.choice([0.0, 0.01, 0.02, 0.03, 0.04,
                                                          0.05, 0.06, 0.07, 0.08, 0.09, 0.10]),
                             rnd.choice([0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08]),
                             rnd.choice(RETURN_FLAGS), rnd.choice(LINE_STATUS),
                             ship, ship, ship, rnd.choice(INSTRUCTIONS), rnd.choice(MODES)))
            if len(lineitem) >= rows["lineitem"]:
                break
        if len(lineitem) >= rows["lineitem"]:
            break

    return {"customer": customer, "orders": orders, "lineitem": lineitem}


def load(db, data):
    """Create the tables and insert the generated rows."""
    kinds = {"int": "INT", "float": "FLOAT", "str": "TEXT"}
    for table, schema in SCHEMA.items():
        db.execute("CREATE TABLE %s (%s)" % (
            table, ", ".join(f"{name} {kinds[kind]}" for name, kind in schema)))
    for table, schema in SCHEMA.items():
        names = [name for name, _ in schema]
        text = "INSERT INTO %s (%s) VALUES (%s)" % (
            table, ", ".join(names), ", ".join("?" for _ in names))
        for row in data[table]:
            db.execute(text, list(row))


def reference_q1(data):
    """Q1 computed with plain Python over the generated rows."""
    index = {name: i for i, (name, _) in enumerate(SCHEMA["lineitem"])}
    groups = {}
    for row in data["lineitem"]:
        if row[index["l_shipdate"]] > "1998-09-02":
            continue
        key = (row[index["l_returnflag"]], row[index["l_linestatus"]])
        state = groups.setdefault(key, [0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0])
        price = row[index["l_extendedprice"]]
        discount = row[index["l_discount"]]
        tax = row[index["l_tax"]]
        quantity = row[index["l_quantity"]]
        state[0] += quantity
        state[1] += price
        state[2] += price * (1 - discount)
        state[3] += price * (1 - discount) * (1 + tax)
        state[4] += quantity
        state[5] += price
        state[6] += discount
        state[7] += 1
    out = []
    for key in sorted(groups):
        state = groups[key]
        out.append((key[0], key[1], state[0], round(state[1], 2), round(state[2], 2),
                    round(state[3], 2), round(state[4] / state[7], 6),
                    round(state[5] / state[7], 6), round(state[6] / state[7], 6), state[7]))
    return out


def reference_q3(data):
    """Q3 computed with plain Python over the generated rows."""
    ci = {name: i for i, (name, _) in enumerate(SCHEMA["customer"])}
    oi = {name: i for i, (name, _) in enumerate(SCHEMA["orders"])}
    li = {name: i for i, (name, _) in enumerate(SCHEMA["lineitem"])}
    building = {row[ci["c_custkey"]] for row in data["customer"]
                if row[ci["c_mktsegment"]] == "BUILDING"}
    orders = {row[oi["o_orderkey"]]: row for row in data["orders"]
              if row[oi["o_custkey"]] in building and row[oi["o_orderdate"]] < "1995-03-15"}
    revenue = {}
    for row in data["lineitem"]:
        order = orders.get(row[li["l_orderkey"]])
        if order is None or row[li["l_shipdate"]] <= "1995-03-15":
            continue
        key = (row[li["l_orderkey"]], order[oi["o_orderdate"]], order[oi["o_shippriority"]])
        revenue[key] = revenue.get(key, 0.0) + row[li["l_extendedprice"]] * (1 - row[li["l_discount"]])
    out = [(key[0], key[1], key[2], round(value, 2)) for key, value in revenue.items()]
    out.sort(key=lambda item: (-item[3], item[1]))
    return out[:10]


def reference_q6(data):
    """Q6 computed with plain Python over the generated rows."""
    li = {name: i for i, (name, _) in enumerate(SCHEMA["lineitem"])}
    total = 0.0
    for row in data["lineitem"]:
        if not ("1994-01-01" <= row[li["l_shipdate"]] < "1995-01-01"):
            continue
        if not (0.05 <= row[li["l_discount"]] <= 0.07):
            continue
        if row[li["l_quantity"]] >= 24:
            continue
        total += row[li["l_extendedprice"]] * row[li["l_discount"]]
    return round(total, 2)


def main():
    import argparse
    import os
    import sys

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from dbms.query import Database

    parser = argparse.ArgumentParser(description="Load the declared TPC-H subset")
    parser.add_argument("--out", required=True, help="database directory to create")
    parser.add_argument("--scale", type=float, default=SCALE)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()

    data = generate(args.scale, args.seed)
    db = Database(args.out)
    load(db, data)
    db.close()
    for table in SCHEMA:
        print(f"{table}: {len(data[table])} rows")


if __name__ == "__main__":
    main()
