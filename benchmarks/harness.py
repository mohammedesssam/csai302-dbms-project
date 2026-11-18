"""Shared measurement protocol for all benchmarks (see docs/benchmark-results.md).

* every experiment runs WARMUP unmeasured run(s), then RUNS measured runs
* results report mean, standard deviation, median and 95th percentile
* machine, OS, Python version and the random seed are recorded with the results
"""
import os
import platform
import statistics
import sys

WARMUP = 1
RUNS = 5
SEED = 2026


def machine_info():
    cpu = platform.processor() or "unknown"
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    return {
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "seed": SEED,
        "warmup_runs": WARMUP,
        "measured_runs": RUNS,
        "concurrency": "single thread",
    }


def percentile(values, p):
    """Nearest-rank percentile."""
    v = sorted(values)
    k = max(0, min(len(v) - 1, int(round(p / 100.0 * len(v) + 0.4999999)) - 1))
    return v[k]


def summarize(values, digits=2):
    return {
        "mean": round(statistics.mean(values), digits),
        "stdev": round(statistics.stdev(values), digits) if len(values) > 1 else 0.0,
        "median": round(statistics.median(values), digits),
        "p95": round(percentile(values, 95), digits),
        "min": round(min(values), digits),
        "max": round(max(values), digits),
        "n": len(values),
    }


def repeat(fn, warmup=WARMUP, runs=RUNS):
    """Call fn() warmup+runs times; fn returns a dict of numeric metrics.
    Returns {metric: summary} over the measured runs only."""
    for _ in range(warmup):
        fn()
    samples = [fn() for _ in range(runs)]
    return {k: summarize([s[k] for s in samples]) for k in samples[0]}


def fmt(summary, unit=""):
    return f"{summary['mean']} ± {summary['stdev']}{unit}"
