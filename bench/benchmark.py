#!/usr/bin/env python3
"""Gravity Wells benchmark: static vs greedy vs gravity.

Scenarios (per CONTRACT.md):
  stable      -- no shifts; steady-state well formation.
  shifting    -- heavy dataset relocates to the farthest node at mid-run.
  oscillating -- heavy dataset ping-pongs home <-> farthest every 40 ticks.

Each scenario/policy pair runs over several seeded worlds and the
metrics are averaged. Results (with methodology) are written to
bench/results.json (or --output PATH).

If the gravitywells core package is absent this exits 2 with a clear
message and writes nothing. Results are NEVER fabricated: a missing
results.json means "not yet generated from the real core".

Exit codes: 0 success, 2 core absent, 1 other error.
Python stdlib only. This is a simulation.
"""

import argparse
import json
import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_TICKS = 200
DEFAULT_SEEDS = [42, 7, 13, 99, 123]
OSCILLATION_PERIOD = 40
METRICS = (
    "total_cost",
    "locality_cost",
    "migration_cost",
    "migrations",
    "thrash",
    "mean_tick_cost",
    "final_concentration",
)


def load_core():
    """Return the gravitywells module, or None if it is absent."""
    try:
        import gravitywells
    except ImportError:
        return None
    return gravitywells


def _as_list(collection):
    """World collections may be dicts (id -> obj) or lists; normalise."""
    if isinstance(collection, dict):
        return list(collection.values())
    return list(collection)


def _field(obj, name):
    if isinstance(obj, dict):
        return obj[name]
    return getattr(obj, name)


def heavy_dataset(world):
    """The dataset with the greatest mass (ties broken by id)."""
    datasets = _as_list(_field(world, "datasets"))
    return max(datasets, key=lambda d: (_field(d, "mass"), str(_field(d, "id"))))


def farthest_node_id(core, world, from_node_id):
    """Node id farthest from from_node_id (ties broken by id)."""
    nodes = _as_list(_field(world, "nodes"))
    by_id = {str(_field(n, "id")): n for n in nodes}
    origin = by_id[str(from_node_id)]

    def dist(node):
        if hasattr(core, "distance"):
            return core.distance(origin, node)
        return math.hypot(_field(origin, "x") - _field(node, "x"),
                          _field(origin, "y") - _field(node, "y"))

    farthest = max(nodes, key=lambda n: (dist(n), str(_field(n, "id"))))
    return _field(farthest, "id")


def scenario_shifts(core, world, scenario, ticks):
    """Shift list [(tick, dataset_id, new_node), ...] for a scenario."""
    if scenario == "stable":
        return []
    heavy = heavy_dataset(world)
    heavy_id = _field(heavy, "id")
    home = _field(heavy, "node")
    away = farthest_node_id(core, world, home)
    if scenario == "shifting":
        return [(ticks // 2, heavy_id, away)]
    if scenario == "oscillating":
        shifts = []
        target = away
        tick = OSCILLATION_PERIOD
        while tick < ticks:
            shifts.append((tick, heavy_id, target))
            target = home if target == away else away
            tick += OSCILLATION_PERIOD
        return shifts
    raise ValueError(f"unknown scenario: {scenario!r}")


def make_policies(core):
    """Fresh policy instances (gravity carries cooldown state)."""
    return {
        "static": core.StaticPolicy(),
        "greedy": core.GreedyPolicy(),
        "gravity": core.GravityPolicy(),
    }


def run_benchmark(core, ticks=DEFAULT_TICKS, seeds=DEFAULT_SEEDS):
    scenarios = {}
    for scenario in ("stable", "shifting", "oscillating"):
        per_policy = {}
        for policy_name in ("static", "greedy", "gravity"):
            per_seed = []
            for seed in seeds:
                world = core.make_world(seed=seed)
                shifts = scenario_shifts(core, world, scenario, ticks)
                policy = make_policies(core)[policy_name]
                result = core.simulate(world, policy, ticks, shifts=shifts)
                per_seed.append(
                    {m: float(_field(result, m)) for m in METRICS}
                    | {"seed": seed}
                )
            averaged = {
                m: sum(r[m] for r in per_seed) / len(per_seed) for m in METRICS
            }
            per_policy[policy_name] = {"averaged": averaged, "per_seed": per_seed}
        scenarios[scenario] = per_policy
    return {
        "methodology": {
            "kind": "simulation (Gravity Wells core, Python stdlib only)",
            "ticks_per_run": ticks,
            "seeds": list(seeds),
            "aggregation": "arithmetic mean over seeds; per-seed values kept",
            "scenarios": {
                "stable": "no shifts",
                "shifting": "heavy dataset relocates to the farthest node "
                            "at tick ticks//2",
                "oscillating": "heavy dataset ping-pongs home <-> farthest "
                               f"node every {OSCILLATION_PERIOD} ticks",
            },
            "policies": {
                "static": "StaticPolicy (never migrates)",
                "greedy": "GreedyPolicy (cheapest locality this tick)",
                "gravity": "GravityPolicy (contract defaults: horizon=50, "
                           "hysteresis=1.5, cooldown=20)",
            },
            "metrics": list(METRICS),
            "note": "Generated by bench/benchmark.py from the real "
                    "gravitywells core. Never hand-edited or fabricated.",
        },
        "scenarios": scenarios,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ticks", type=int, default=DEFAULT_TICKS)
    parser.add_argument("--seeds", type=int, nargs="+", default=DEFAULT_SEEDS)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "bench" / "results.json",
        help="where to write results JSON (default bench/results.json)",
    )
    args = parser.parse_args(argv)
    if args.ticks <= 0 or not args.seeds:
        print("error: --ticks must be positive and --seeds non-empty",
              file=sys.stderr)
        return 1

    core = load_core()
    if core is None:
        print(
            "error: gravitywells core package not found; benchmark cannot "
            "run and no results will be fabricated. Merge the core slice "
            "first, then re-run: python3 bench/benchmark.py",
            file=sys.stderr,
        )
        return 2

    try:
        results = run_benchmark(core, ticks=args.ticks, seeds=args.seeds)
    except Exception as exc:  # core present but misbehaving: say so, exit 1
        print(f"error: benchmark failed against gravitywells core: {exc!r}",
              file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    print(f"Gravity Wells benchmark (simulation): {args.ticks} ticks, "
          f"seeds {args.seeds}")
    for scenario, per_policy in results["scenarios"].items():
        print(f"\n{scenario}:")
        for name, data in per_policy.items():
            a = data["averaged"]
            print(f"  {name:<8} total={a['total_cost']:.1f} "
                  f"locality={a['locality_cost']:.1f} "
                  f"migration={a['migration_cost']:.1f} "
                  f"migrations={a['migrations']:.1f} "
                  f"thrash={a['thrash']:.1f} "
                  f"concentration={a['final_concentration']:.3f}")
    print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
