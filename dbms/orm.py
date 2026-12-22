"""ORM layer over the query engine (CSAI302 Milestone 3).

    db = Database("data")
    orders = db.table("orders")
    orders.insert(orderkey=1, custkey=5, total=99.5)
    top = orders.where(custkey=5).order_by("total", desc=True).limit(10).all()
    joined = (orders.join("customer", on="orders.custkey = customer.custkey")
                    .select("orders.orderkey", "customer.name").all())

Every value travels as a bound parameter of the SQL layer, so a value typed by
a user can never become part of the statement text.
"""
from .sql.batch import Batch
from .sql.expr import evaluate

_OPERATORS = {
    "": "=",
    "eq": "=",
    "ne": "<>",
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
}


class Row:
    def __init__(self, values):
        self._values = dict(values)

    def __getattr__(self, name):
        try:
            return self._values[name]
        except KeyError:
            raise AttributeError(name) from None

    def __getitem__(self, name):
        return self._values[name]

    def as_dict(self):
        return dict(self._values)

    def __repr__(self):
        return f"Row({self._values!r})"


class Query:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.filters = []
        self.joins = []
        self.columns = None
        self.order = []
        self.max_rows = None

    def where(self, **filters):
        for key, value in filters.items():
            name, _, op = key.partition("__")
            self.filters.append((name, op, value))
        return self

    def join(self, table, on):
        self.joins.append((table, on))
        return self

    def select(self, *columns):
        self.columns = list(columns)
        return self

    def order_by(self, column, desc=False):
        self.order.append((column, desc))
        return self

    def limit(self, count):
        self.max_rows = count
        return self

    def sql(self):
        """The statement text plus the values bound to it."""
        params = []
        columns = ", ".join(self.columns) if self.columns else "*"
        text = f"SELECT {columns} FROM {self.table}"
        for table, on in self.joins:
            text += f" JOIN {table} ON {on}"
        clauses = []
        for name, op, value in self.filters:
            if op == "between":
                low, high = value
                clauses.append(f"{name} BETWEEN ? AND ?")
                params.extend([low, high])
            elif op == "in":
                values = list(value)
                clauses.append(f"{name} IN ({', '.join('?' for _ in values)})")
                params.extend(values)
            else:
                if op not in _OPERATORS:
                    raise ValueError(f"unknown filter operator: {op}")
                clauses.append(f"{name} {_OPERATORS[op]} ?")
                params.append(value)
        if clauses:
            text += " WHERE " + " AND ".join(clauses)
        if self.order:
            text += " ORDER BY " + ", ".join(
                f"{column}{' DESC' if desc else ''}" for column, desc in self.order)
        if self.max_rows is not None:
            text += f" LIMIT {int(self.max_rows)}"
        return text, params

    def all(self):
        text, params = self.sql()
        return [Row(values) for values in self.db.execute(text, params)["rows"]]

    def first(self):
        rows = self.limit(1).all()
        return rows[0] if rows else None

    def count(self):
        text, params = self.sql()
        statement = text.replace("SELECT *", "SELECT count(*)", 1)
        rows = self.db.execute(statement, params)["rows"]
        return rows[0]["count(*)"] if rows else 0


class Table:
    def __init__(self, db, name):
        self.db = db
        self.name = name

    @property
    def schema(self):
        return list(self.db.engine._load_meta(self.name)["schema"])

    def columns(self):
        return [name for name, _ in self.schema]

    def insert(self, **values):
        names = list(values)
        text = (f"INSERT INTO {self.name} ({', '.join(names)}) "
                f"VALUES ({', '.join('?' for _ in names)})")
        return self.db.execute(text, [values[name] for name in names])["rid"]

    def insert_many(self, rows):
        for row in rows:
            self.insert(**row)

    def where(self, **filters):
        return Query(self.db, self.name).where(**filters)

    def join(self, table, on):
        return Query(self.db, self.name).join(table, on)

    def select(self, *columns):
        return Query(self.db, self.name).select(*columns)

    def order_by(self, column, desc=False):
        return Query(self.db, self.name).order_by(column, desc)

    def limit(self, count):
        return Query(self.db, self.name).limit(count)

    def all(self):
        return Query(self.db, self.name).all()

    def first(self):
        return Query(self.db, self.name).first()

    def count(self):
        return Query(self.db, self.name).count()

    def query(self, sql, params=None):
        return self.db.execute(sql, params)

    def __repr__(self):
        return f"Table({self.name})"
