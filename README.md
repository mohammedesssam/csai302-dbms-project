# CSAI302 - Advanced Database Systems Course Project

Custom Database Management System (DBMS) built incrementally across six
milestones, with an additional advanced vector search extension.

Zewail City of Science and Technology, Fall 2026.

**Application Domain:** Retail Orders and Product Search

**Final Report:** [docs/final-report.md](docs/final-report.md)  
**Architecture:** [docs/architecture.svg](docs/architecture.svg)  
**Integration Results:** [docs/integration-results.md](docs/integration-results.md)  
**Release:** v1.0-final

## Team

- Mohammed Essam Megahed (202301712)
- Ibrahim Atef (202301058)
- Hany Mohammed (202302380)

## Project Overview

This project implements a custom database management system from scratch,
covering persistent storage, indexing, query processing, transaction
management, crash recovery, distributed database concepts, and advanced
vector search.

The system demonstrates how database components interact within an
integrated retail application without relying on an existing DBMS.

## Application Domain: Retail Orders and Product Search

The core data model includes:

- Customers
- Products
- Orders
- Order items
- Inventory

The system supports transactional order processing, inventory updates,
indexed product lookup, analytical SQL queries, and semantic product search.

The integrated demonstration connects transactional records with the
paged storage engine and SQL query processor.

The distributed layer demonstrates cross-shard transactions, Raft consensus,
replication, leader failover, and two-phase commit through a single-process
simulation.

The TPC-H benchmark uses customer, orders, and lineitem tables as a larger
analytical workload in the retail domain.

See the [retail scenario](docs/final-report.md#retail-scenario) for the schema,
sample records, SQL queries, and object storage example.

## Repository Structure

```text
CSAI302_Retail_DBMS/
├── dbms/
│   ├── storage/          # Paged storage and buffer pool
│   ├── index/            # B+ Tree and LSM Tree
│   ├── sql/              # Parser, optimizer and execution operators
│   ├── tx/               # MVCC, locking, WAL and recovery
│   ├── dist/             # Sharding, replication, Raft, 2PC and IVF
│   ├── query.py          # SQL query interface
│   ├── orm.py            # ORM interface
│   ├── integrated.py     # Transactional storage and query integration
│   ├── semantic.py       # Embeddings and hybrid product search
│   ├── object_storage.py # Content-addressed object storage
│   └── encryption.py     # Page-level encryption hooks
├── demo/
│   ├── run_demo.py       # Original six-milestone demonstration
│   └── full_system.py    # Integrated system and bonus demonstration
├── tests/                # Automated correctness and integration tests
├── benchmarks/           # Reproducible performance experiments
│   └── results/          # Raw benchmark results and embeddings
├── docs/                 # Reports, architecture and performance charts
├── tools/                # Architecture generation tools
├── requirements-bonus.txt
├── run_benchmarks.sh
└── README.md
```

## Project Milestones

| Milestone | Component | Status |
|---|---|---|
| M1 | Persistent storage, buffer pool, LRU/FIFO, row and columnar layouts | Implemented |
| M2 | B+ Tree, LSM Tree, object storage, encryption hooks and index selection | Implemented |
| M3 | SQL parser, ORM, vectorized execution, join algorithms and cost-based optimizer | Implemented |
| M4 | MVCC, isolation levels, locking, deadlock detection, WAL and recovery | Implemented |
| M5 | Distributed sharding, replication, Raft, 2PC and exact vector search | Implemented (Simulation) |
| M6 | System integration, correctness tests, demonstrations and benchmarks | Implemented |
| M7 (Bonus) | Pretrained embeddings, IVF indexing and hybrid search | Implemented and tested |

## Milestone Documentation

- [M1 - Storage Engine](docs/milestone1-storage.md)
- [M2 - Advanced Indexing](docs/milestone2-indexing.md)
- [M3 - Query Processing](docs/milestone3-query.md)
- [M4 - Transactions and Recovery](docs/milestone4-transactions.md)
- [M5 - Distributed Layer](docs/milestone5-distributed.md)
- [M6 - System Integration](docs/milestone6-integration.md)
- [Integrated System and Bonus Design](docs/integrated-extension.md)

## Requirements

- Python 3.10 or newer.
- The core database engine uses the Python standard library.
- The pretrained embedding extension requires additional dependencies.
- Internet access is required for the initial pretrained model download.

### Windows Setup

Create a virtual environment:

```powershell
python -m venv .venv
```

Install the bonus dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-bonus.txt
```

### Linux and macOS Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-bonus.txt
```

The following commands use `python`. If the virtual environment is not
activated, use its Python executable directly.

## Running the System

### Original Milestone Demo

```bash
python demo/run_demo.py
```

### Integrated System Demo

```bash
python demo/full_system.py
```

This demonstration validates:

- Transactional storage and SQL JOIN integration.
- Order creation and inventory updates.
- Write-ahead logging and crash recovery.
- Cross-shard transaction coordination.
- Raft leader failover.
- Transaction rejection without partial updates.
- Hybrid product search.

## Bonus: Advanced Vector Search

The optional extension combines semantic similarity with structured
database queries.

### Pretrained Embedding Model

- Model: `sentence-transformers/all-MiniLM-L6-v2`
- Embedding dimension: 384
- Similarity metric: Cosine similarity
- Approximate nearest-neighbor method: IVF

Product descriptions are converted into embeddings using the pretrained
model. Embeddings and their model metadata are stored in transactional
product records.

The custom IVF index organizes vectors into clusters and searches
candidate inverted lists before ranking by cosine similarity.

Hybrid search combines SQL predicates, such as category and price,
with semantic similarity ranking.

### Run with Pretrained Embeddings

```bash
python demo/full_system.py --pretrained
```

The pretrained model is downloaded automatically on the first run. For offline
use, the ONNX weights and tokenizer are attached to the
[v2.1.0 release](https://github.com/mohammedesssam/csai302-dbms-project/releases/tag/v2.1.0)
as `model.onnx.part-00` to `model.onnx.part-03` plus `tokenizer.json` (split to
stay under the asset upload limit):

```bash
mkdir -p models/all-MiniLM-L6-v2 && cd models/all-MiniLM-L6-v2
for p in 00 01 02 03; do curl -LO https://github.com/mohammedesssam/csai302-dbms-project/releases/download/v2.1.0/model.onnx.part-$p; done
curl -LO https://github.com/mohammedesssam/csai302-dbms-project/releases/download/v2.1.0/tokenizer.json
cat model.onnx.part-* > model.onnx   # sha256 6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452
```

The default demonstration also provides a deterministic hashed-word
embedding fixture for offline correctness testing. This fixture is not
a pretrained model.

## Running Automated Tests

```bash
python -m unittest discover -s tests -v
```

### Final Validation Results

The integrated system was successfully tested on Windows.

| Metric | Result |
|---|---|
| Total automated tests | 107 |
| Passed tests | 107 |
| Failed tests | 0 |
| Test pass rate | 100% |
| Total execution time | 23.595 seconds |
| Integrated system demonstration | Passed |
| Pretrained MiniLM demonstration | Passed |
| Crash recovery demonstration | Passed |
| Cross-shard 2PC and Raft failover | Passed (Simulation) |
| Hybrid product search | Passed |

## Hybrid Search Example

The pretrained model returned the following cosine similarity scores
for the demonstration query:

| Product ID | Cosine Similarity |
|---|---:|
| 101 | 0.7385 |
| 102 | 0.7106 |

These scores demonstrate semantic similarity ranking for the sample
product catalog. They are not classification accuracy metrics.

## Performance Benchmarks

Run individual component benchmarks:

```bash
python benchmarks/bench_buffer_pool.py
python benchmarks/bench_layouts.py
python benchmarks/bench_indexes.py
python benchmarks/bench_queries.py
python benchmarks/bench_transactions.py
python benchmarks/bench_distributed.py
```

The query benchmark covers TPC-H Q1, Q3, and Q6 at scale factor 0.01.

### Integrated Benchmark with Pretrained Embeddings

```bash
python benchmarks/bench_full_integration.py --pretrained
```

The integrated benchmark evaluates:

- Transaction execution performance.
- SQL query latency.
- WAL recovery duration.
- Distributed transaction throughput.
- Simulated Raft failover latency.
- IVF index build time.
- Exact versus approximate vector search latency.
- Recall@k.
- Vector index size and memory usage.
- Embedding generation time.
- End-to-end hybrid search latency.

The ANN retrieval experiments use controlled synthetic vectors.
Pretrained embedding generation and hybrid search are evaluated
separately using the MiniLM model.

## Generate Reports and Charts

```bash
python benchmarks/make_report.py
python benchmarks/make_charts.py
python benchmarks/make_integration_report.py
```

Alternatively, on Linux or macOS, run:

```bash
sh run_benchmarks.sh
```

This script uses the default offline embedding fixture for its integrated
benchmark. To generate pretrained results afterward, run:

```bash
python benchmarks/bench_full_integration.py --pretrained
python benchmarks/make_integration_report.py
```

## Benchmark Results

The pretrained MiniLM demonstration and integrated benchmark were
successfully executed on Windows.

Generated results are available in:

- [Component Benchmark Results](docs/benchmark-results.md)
- [Integrated Benchmark Results](docs/integration-results.md)
- [Raw Integration Results](benchmarks/results/full_integration.json)
- [Sample Product Embeddings](benchmarks/results/sample_product_embeddings.json)

### Performance Charts

![Integrated System Scaling](docs/charts/integrated_scaling.svg)

![Distributed Transaction Scaling](docs/charts/distributed_scaling.svg)

![IVF Search Latency](docs/charts/ivf_latency.svg)

![IVF Recall](docs/charts/ivf_recall.svg)

## Database Usage Example

```python
from dbms.query import Database

db = Database("mydata")

db.execute("CREATE TABLE users (id INT, age INT, city TEXT)")
db.execute("INSERT INTO users VALUES (1, 21, 'Cairo')")
db.execute("CREATE INDEX ON users (id) USING btree")

result = db.execute("SELECT * FROM users WHERE id = 1")

print(result)

db.close()
```

## System Integration

### Storage, Transactions and Query Processing

The integrated database materializes transaction-visible MVCC records
into the custom paged storage engine.

SQL queries use the original query parser, optimizer, indexes and
vectorized execution engine.

Uncommitted and historical transaction snapshots use private pages.
Committed pages and their indexes are reconstructed from the WAL
during recovery.

### Distributed Integration

Consistent-hash routing determines the logical shard responsible for
each key.

Every logical shard is represented by a simulated Raft consensus group.
Two-phase commit coordinates cross-shard transactions and records
durable decisions for recovery.

### Vector Search Integration

Product descriptions, embeddings and metadata are stored together
in transaction-managed records.

The IVF index is rebuilt from transaction-visible embeddings, ensuring
that updates, deletions and recovered transactions are reflected in
search results.

## Known Limitations

- The distributed layer simulates nodes within a single process rather
  than using physically separate networked servers.
- The distributed key-value interface is separate from the local SQL
  interface; transparent distributed SQL is not implemented.
- Raft logs, terms and votes are not independently persisted across
  process restarts.
- Committed page projections and IVF indexes are rebuilt, which adds
  overhead for larger workloads.
- The transaction engine does not implement predicate or range locks
  required for full phantom protection.
- The system is an educational DBMS prototype rather than a
  production-ready database engine.

## Conclusion

The project integrates core database management concepts across six
milestones and extends them with pretrained semantic embeddings, custom
IVF indexing and hybrid search.

All 107 automated tests passed on the Windows validation environment.
The integrated demonstration, pretrained model execution, and performance
benchmarks were also successfully completed.

The project provides reproducible correctness tests, performance
measurements, technical documentation, and demonstrations of
transactional recovery and simulated distributed fault tolerance.
