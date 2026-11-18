"""Workload-based index selection (Milestone 2).

Documented rule:

* Range predicates need an ordered structure, so any meaningful share of
  range reads forces the B+ Tree.
* Otherwise, when reads dominate (point reads >= writes) the B+ Tree wins
  because point lookups are O(log n) page probes with cached nodes.
* When writes dominate, the LSM Tree wins because inserts are absorbed by
  the memtable and written sequentially on flush.

choose_index() returns 'btree' or 'lsm'.
"""
from dataclasses import dataclass


@dataclass
class Workload:
    point_reads: int = 0
    range_reads: int = 0
    writes: int = 0


RANGE_SHARE_THRESHOLD = 0.05


def choose_index(w: Workload) -> str:
    reads = w.point_reads + w.range_reads
    if reads > 0 and w.range_reads / reads > RANGE_SHARE_THRESHOLD:
        return "btree"
    if w.point_reads >= w.writes:
        return "btree"
    return "lsm"
