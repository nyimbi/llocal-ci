#!/usr/bin/env python3
"""Measure a command honestly: repeated runs, a distribution, and a test.

A single timed run is noise. This script runs a command several times after a
warm-up (or, in cold mode, after a `--prepare` command before each run), reports
median and median absolute deviation as well as min/max, and - when comparing
two commands - uses a permutation test on the difference of medians, which
assumes no distribution at all. A speedup claim should quote the mode, the
sample size and the p-value, or it is an anecdote.

Usage:
  bench.py [--repeat N] [--warmup N] [--json] -- CMD
  bench.py --compare [--repeat N] [--json] -- "CMD A" "CMD B"
  bench.py --prepare "git checkout -- ." -- CMD    # cold: prepare before each run
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import subprocess
import time

#: Above this many label permutations, sample them instead of enumerating.
#: Below it the p-value is exact (every split of the labels is tried), which is
#: what a small benchmark deserves.
EXACT_LIMIT = 20000


def median(values: list[float]) -> float:
    return statistics.median(values)


def mad(values: list[float]) -> float:
    """Median absolute deviation: robust spread, in the same units as values."""
    centre = median(values)
    return median([abs(v - centre) for v in values])


def summary(values: list[float]) -> dict:
    return {
        "n": len(values),
        "median": round(median(values), 4),
        "mad": round(mad(values), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(statistics.fmean(values), 4),
    }


def _statistic(a: list[float], b: list[float]) -> float:
    return median(a) - median(b)


def permutation_p(a: list[float], b: list[float], seed: int = 0) -> float:
    """Two-sided permutation p-value for the difference of medians.

    The null hypothesis is that the labels are exchangeable (the command does
    not matter). Enumerated exactly when the number of splits is small, sampled
    with a fixed seed otherwise, so the same inputs give the same p-value.
    """
    import itertools
    import math

    pooled = a + b
    size = len(a)
    observed = abs(_statistic(a, b))
    total = math.comb(len(pooled), size)
    hits = 0
    count = 0
    if total <= EXACT_LIMIT:
        for combo in itertools.combinations(range(len(pooled)), size):
            chosen = [pooled[i] for i in combo]
            rest = [pooled[i] for i in range(len(pooled)) if i not in combo]
            count += 1
            hits += abs(_statistic(chosen, rest)) >= observed - 1e-12
    else:
        rng = random.Random(seed)
        for _ in range(EXACT_LIMIT):
            order = pooled[:]
            rng.shuffle(order)
            count += 1
            hits += abs(_statistic(order[:size], order[size:])) >= observed - 1e-12
    return hits / count


def time_command(
    command: str, repeat: int, warmup: int = 1, prepare: str | None = None
) -> list[float]:
    """Wall-clock seconds per run, after `warmup` discarded runs."""
    times: list[float] = []
    for index in range(warmup + repeat):
        if prepare:
            subprocess.run(prepare, shell=True, check=True)
        started = time.perf_counter()
        done = subprocess.run(command, shell=True, check=False)
        elapsed = time.perf_counter() - started
        if index >= warmup:
            times.append(elapsed)
        if done.returncode not in (0, 1):
            # A command that could not run is not a fast command.
            raise SystemExit(f"{command!r} exited {done.returncode}; not a measurement")
    return times


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.py", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--prepare", default=None, help="run before each timed run (cold mode)")
    parser.add_argument("--compare", action="store_true", help="the two arguments are two commands")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("commands", nargs="+")
    args = parser.parse_args(argv)
    if args.repeat < 2:
        parser.error("--repeat must be at least 2: a distribution needs more than one point")
    mode = "cold" if args.prepare else "warm"

    if args.compare:
        if len(args.commands) != 2:
            parser.error("--compare takes exactly two commands")
        a = time_command(args.commands[0], args.repeat, args.warmup, args.prepare)
        b = time_command(args.commands[1], args.repeat, args.warmup, args.prepare)
        p = permutation_p(a, b)
        doc = {
            "mode": mode,
            "repeat": args.repeat,
            "a": {"command": args.commands[0], **summary(a)},
            "b": {"command": args.commands[1], **summary(b)},
            "delta_median": round(median(a) - median(b), 4),
            "p_value": round(p, 4),
        }
        if args.json:
            print(json.dumps(doc, indent=2))
        else:
            print(f"mode {mode}, {args.repeat} runs each")
            a_row = f"{doc['a']['median']:8.3f}s median (mad {doc['a']['mad']:.3f})"
            b_row = f"{doc['b']['median']:8.3f}s median (mad {doc['b']['mad']:.3f})"
            print(f"  A {a_row}  {args.commands[0]}")
            print(f"  B {b_row}  {args.commands[1]}")
            print(
                f"  median(A) - median(B) = {doc['delta_median']:+.3f}s, "
                f"permutation p = {doc['p_value']}"
            )
            if p > 0.05:
                print("  p > 0.05: this sample does not show a difference; run more repeats")
        return 0

    command = args.commands[0]
    times = time_command(command, args.repeat, args.warmup, args.prepare)
    doc = {"mode": mode, "repeat": args.repeat, "command": command, **summary(times)}
    if args.json:
        print(json.dumps(doc, indent=2))
    else:
        print(f"mode {mode}, {args.repeat} runs: {command}")
        print(
            f"  median {doc['median']:.3f}s  mad {doc['mad']:.3f}  "
            f"min {doc['min']:.3f}  max {doc['max']:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
