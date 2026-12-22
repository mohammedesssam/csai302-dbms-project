"""SQL parser for the query engine (CSAI302 Milestone 3).

Accepted grammar (documented in docs/milestone3-query.md):

    SELECT <items> FROM <table> [alias]
        [JOIN <table> [alias] ON <column> = <column>]...
        [WHERE <predicate> {AND <predicate>}...]
        [GROUP BY <column> {, <column>}...]
        [ORDER BY <item> [ASC|DESC] {, ...}]
        [LIMIT <n>]

    items     := * | <item> {, <item>}
    item      := <expr> [[AS] <alias>]
    expr      := arithmetic over columns, literals and parentheses (+ - * /)
    predicate := <expr> (= | <> | < | <= | > | >=) <expr>
               | <expr> BETWEEN <expr> AND <expr>
               | <expr> IN (<expr> {, <expr>})
    aggregate := COUNT(*) | COUNT(expr) | SUM(expr) | AVG(expr) | MIN(expr) | MAX(expr)

Values are bound with ? (positional) or :name (named) placeholders. A
placeholder becomes a Literal at parse time from the caller's parameters, so
user input never reaches the statement text.
"""
import re

AGGREGATES = {"count", "sum", "avg", "min", "max"}

_TOKEN_RE = re.compile(r"""
    (?P<space>\s+)
  | (?P<qmark>\?)
  | (?P<named>:[A-Za-z_]\w*)
  | (?P<number>\d+\.\d+|\d+)
  | (?P<string>'(?:[^']|'')*')
  | (?P<word>[A-Za-z_]\w*)
  | (?P<op><=|>=|<>|!=|=|<|>|\+|-|\*|/)
  | (?P<punct>[(),.])
""", re.X)


class Token:
    def __init__(self, kind, value):
        self.kind = kind
        self.value = value

    def __repr__(self):
        return f"Token({self.kind}, {self.value!r})"


class Node:
    """Base class for every node the parser produces."""


class Literal(Node):
    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return f"Literal({self.value!r})"


class Column(Node):
    def __init__(self, name, table=None):
        self.name = name
        self.table = table

    def __repr__(self):
        return f"Column({self.table}.{self.name})"


class Star(Node):
    pass


class Binary(Node):
    def __init__(self, op, left, right):
        self.op = op
        self.left = left
        self.right = right

    def __repr__(self):
        return f"Binary({self.op})"


class Func(Node):
    def __init__(self, name, arg):
        self.name = name
        self.arg = arg

    def __repr__(self):
        return f"Func({self.name})"


class Compare(Node):
    def __init__(self, op, left, right):
        self.op = op
        self.left = left
        self.right = right


class Between(Node):
    def __init__(self, expr, low, high):
        self.expr = expr
        self.low = low
        self.high = high


class In(Node):
    def __init__(self, expr, values):
        self.expr = expr
        self.values = values


class Item(Node):
    def __init__(self, expr, alias=None):
        self.expr = expr
        self.alias = alias

    @property
    def name(self):
        if self.alias:
            return self.alias
        return expr_name(self.expr)


class Join(Node):
    def __init__(self, table, alias, left, right):
        self.table = table
        self.alias = alias or table
        self.left = left
        self.right = right


class OrderItem(Node):
    def __init__(self, expr, desc=False):
        self.expr = expr
        self.desc = desc


class Select(Node):
    def __init__(self, items, table, alias, joins, where, group_by, order_by, limit):
        self.items = items
        self.table = table
        self.alias = alias or table
        self.joins = joins
        self.where = where
        self.group_by = group_by
        self.order_by = order_by
        self.limit = limit

    def tables(self):
        return [self.alias] + [j.alias for j in self.joins]


def expr_name(expr):
    """The output name of an expression: column name, aggregate text or alias."""
    if isinstance(expr, Column):
        return expr.name
    if isinstance(expr, Star):
        return "*"
    if isinstance(expr, Func):
        return f"{expr.name}({expr_name(expr.arg)})"
    if isinstance(expr, Binary):
        return f"{expr_name(expr.left)}{expr.op}{expr_name(expr.right)}"
    if isinstance(expr, Literal):
        return str(expr.value)
    return "expr"


def _tokenize(sql):
    pos = 0
    tokens = []
    while pos < len(sql):
        m = _TOKEN_RE.match(sql, pos)
        if m is None:
            raise ValueError(f"unexpected character at {pos}: {sql[pos]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "space":
            continue
        tokens.append(Token(kind, m.group()))
    tokens.append(Token("eof", ""))
    return tokens


class Parser:
    def __init__(self, sql, params=None):
        self.tokens = _tokenize(sql)
        self.i = 0
        self.params = params
        self.positional = 0

    def peek(self, offset=0):
        return self.tokens[self.i + offset]

    def next(self):
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def at_word(self, *words):
        tok = self.peek()
        return tok.kind == "word" and tok.value.upper() in words

    def take_word(self, *words):
        if not self.at_word(*words):
            raise ValueError(f"expected {' or '.join(words)} near {self.peek().value!r}")
        return self.next().value.upper()

    def take_punct(self, ch):
        if self.peek().kind != "punct" or self.peek().value != ch:
            raise ValueError(f"expected {ch!r} near {self.peek().value!r}")
        self.next()

    def take_op(self, *ops):
        tok = self.peek()
        if tok.kind != "op" or tok.value not in ops:
            raise ValueError(f"expected {'/'.join(ops)} near {tok.value!r}")
        return self.next().value

    def parameter(self, tok):
        if self.params is None:
            raise ValueError("query has placeholders but no parameters were given")
        if tok.kind == "qmark":
            if isinstance(self.params, dict):
                raise ValueError("positional placeholder with named parameters")
            if self.positional >= len(self.params):
                raise ValueError("not enough parameters for the placeholders")
            value = self.params[self.positional]
            self.positional += 1
            return Literal(value)
        name = tok.value[1:]
        if not isinstance(self.params, dict):
            raise ValueError("named placeholder with positional parameters")
        if name not in self.params:
            raise ValueError(f"missing parameter: {name}")
        return Literal(self.params[name])

    # ---------------- statements ----------------

    def parse(self):
        self.take_word("SELECT")
        items = self.items()
        self.take_word("FROM")
        table, alias = self.table_ref()
        joins = []
        while self.at_word("JOIN", "INNER"):
            if self.at_word("INNER"):
                self.next()
            self.take_word("JOIN")
            jtable, jalias = self.table_ref()
            self.take_word("ON")
            left = self.column_ref()
            self.take_op("=")
            right = self.column_ref()
            joins.append(Join(jtable, jalias, left, right))
        where = []
        if self.at_word("WHERE"):
            self.next()
            where = self.predicates()
        group_by = []
        if self.at_word("GROUP"):
            self.next()
            self.take_word("BY")
            group_by = [self.column_ref()]
            while self.peek().value == ",":
                self.next()
                group_by.append(self.column_ref())
        order_by = []
        if self.at_word("ORDER"):
            self.next()
            self.take_word("BY")
            order_by.append(self.order_item())
            while self.peek().value == ",":
                self.next()
                order_by.append(self.order_item())
        limit = None
        if self.at_word("LIMIT"):
            self.next()
            tok = self.next()
            if tok.kind != "number" or "." in tok.value:
                raise ValueError("LIMIT needs a whole number")
            limit = int(tok.value)
        if self.peek().kind != "eof":
            raise ValueError(f"unexpected input near {self.peek().value!r}")
        return Select(items, table, alias, joins, where, group_by, order_by, limit)

    def items(self):
        out = []
        if self.peek().kind == "op" and self.peek().value == "*":
            self.next()
            return [Item(Star())]
        out.append(self.item())
        while self.peek().value == ",":
            self.next()
            out.append(self.item())
        return out

    def item(self):
        expr = self.expr()
        alias = None
        if self.at_word("AS"):
            self.next()
            alias = self.next().value
        elif self.peek().kind == "word" and not self.at_word(
                "FROM", "WHERE", "JOIN", "GROUP", "ORDER", "LIMIT", "AND", "INNER"):
            alias = self.next().value
        return Item(expr, alias)

    def table_ref(self):
        name = self.next().value
        alias = None
        if self.at_word("AS"):
            self.next()
            alias = self.next().value
        elif self.peek().kind == "word" and not self.at_word(
                "ON", "WHERE", "JOIN", "INNER", "GROUP", "ORDER", "LIMIT"):
            alias = self.next().value
        return name, alias

    def column_ref(self):
        name = self.next()
        if name.kind != "word":
            raise ValueError(f"expected a column near {name.value!r}")
        if self.peek().kind == "punct" and self.peek().value == ".":
            self.next()
            col = self.next().value
            return Column(col, name.value)
        return Column(name.value)

    def order_item(self):
        expr = self.expr()
        desc = False
        if self.at_word("ASC", "DESC"):
            desc = self.take_word("ASC", "DESC") == "DESC"
        return OrderItem(expr, desc)

    def predicates(self):
        out = [self.predicate()]
        while self.at_word("AND"):
            self.next()
            out.append(self.predicate())
        return out

    def predicate(self):
        left = self.expr()
        if self.at_word("BETWEEN"):
            self.next()
            low = self.expr()
            self.take_word("AND")
            high = self.expr()
            return Between(left, low, high)
        if self.at_word("IN"):
            self.next()
            self.take_punct("(")
            values = [self.expr()]
            while self.peek().value == ",":
                self.next()
                values.append(self.expr())
            self.take_punct(")")
            return In(left, values)
        op = self.take_op("=", "<>", "!=", "<", "<=", ">", ">=")
        right = self.expr()
        return Compare(op, left, right)

    def expr(self):
        node = self.term()
        while self.peek().kind == "op" and self.peek().value in ("+", "-"):
            op = self.next().value
            node = Binary(op, node, self.term())
        return node

    def term(self):
        node = self.factor()
        while self.peek().kind == "op" and self.peek().value in ("*", "/"):
            op = self.next().value
            node = Binary(op, node, self.factor())
        return node

    def factor(self):
        tok = self.peek()
        if tok.kind == "op" and tok.value == "-":
            self.next()
            return Binary("-", Literal(0), self.factor())
        if tok.kind == "number":
            self.next()
            return Literal(float(tok.value) if "." in tok.value else int(tok.value))
        if tok.kind == "string":
            self.next()
            return Literal(tok.value[1:-1].replace("''", "'"))
        if tok.kind == "qmark" or tok.kind == "named":
            self.next()
            return self.parameter(tok)
        if tok.kind == "punct" and tok.value == "(":
            self.next()
            node = self.expr()
            self.take_punct(")")
            return node
        if tok.kind == "word":
            if tok.value.lower() in AGGREGATES and self.peek(1).value == "(":
                name = self.next().value.lower()
                self.take_punct("(")
                if self.peek().kind == "op" and self.peek().value == "*":
                    self.next()
                    arg = Star()
                else:
                    arg = self.expr()
                self.take_punct(")")
                return Func(name, arg)
            return self.column_ref()
        raise ValueError(f"unexpected token {tok.value!r}")


def parse(sql, params=None):
    """Parse one SELECT statement into a Select node."""
    return Parser(sql, params).parse()


def aggregates_in(expr):
    """Every aggregate call inside an expression, in order."""
    out = []

    def walk(node):
        if isinstance(node, Func):
            out.append(node)
            return
        for attr in ("left", "right", "expr", "arg"):
            child = getattr(node, attr, None)
            if isinstance(child, Node):
                walk(child)

    walk(expr)
    return out


class Insert(Node):
    def __init__(self, table, columns, rows):
        self.table = table
        self.columns = columns
        self.rows = rows


def parse_insert(sql, params=None):
    """Parse INSERT INTO name [(col, ...)] VALUES (...)[, (...)]."""
    p = Parser(sql, params)
    p.take_word("INSERT")
    p.take_word("INTO")
    table = p.next().value
    columns = None
    if p.peek().kind == "punct" and p.peek().value == "(":
        p.next()
        columns = [p.next().value]
        while p.peek().value == ",":
            p.next()
            columns.append(p.next().value)
        p.take_punct(")")
    p.take_word("VALUES")
    rows = []
    while True:
        p.take_punct("(")
        values = [p.expr()]
        while p.peek().value == ",":
            p.next()
            values.append(p.expr())
        p.take_punct(")")
        rows.append(values)
        if p.peek().value != ",":
            break
        p.next()
    if p.peek().kind != "eof":
        raise ValueError("unexpected input after INSERT")
    return Insert(table, columns, rows)
