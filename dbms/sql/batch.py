"""Column batches: the unit of vectorized execution.

A batch holds the same rows as one column per attribute, which is what lets
filtering, projection and arithmetic run once per column instead of once per
row. Batches are produced by the scan and join operators and consumed by the
projection, aggregation and sort operators.
"""


class Batch:
    def __init__(self, columns=None, rows=0):
        self.columns = columns if columns is not None else {}
        self.rows = rows

    @classmethod
    def from_rows(cls, rows, names):
        cols = {name: [] for name in names}
        for row in rows:
            for name in names:
                cols[name].append(row[name])
        return cls(cols, len(rows))

    def take(self, mask):
        """Keep the rows whose mask entry is true."""
        kept = {name: [v for v, keep in zip(values, mask) if keep]
                for name, values in self.columns.items()}
        return Batch(kept, sum(1 for keep in mask if keep))

    def slice(self, start, stop):
        return Batch({name: values[start:stop] for name, values in self.columns.items()},
                     max(0, min(stop, self.rows) - start))

    def extend(self, other):
        for name, values in other.columns.items():
            self.columns.setdefault(name, []).extend(values)
        self.rows += other.rows
        return self

    def with_columns(self, extra):
        cols = dict(self.columns)
        cols.update(extra)
        return Batch(cols, self.rows)

    def to_rows(self, names=None):
        names = names or list(self.columns)
        return [{name: self.columns[name][i] for name in names} for i in range(self.rows)]


def concat(batches):
    """Merge an iterator of batches into one batch."""
    out = Batch()
    for batch in batches:
        out.extend(batch)
    return out
