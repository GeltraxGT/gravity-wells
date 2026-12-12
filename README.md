# Gravity Wells

Data gravity: compute autonomously migrates toward heavy datasets.
Wells form around mass; whether to fall in is decided by a
physics-flavoured cost model with hysteresis and cooldown — so
services settle into wells, and don't chase every move the data makes.

**Live demo:** https://geltraxgt.github.io/gravity-wells/
**Spec:** [SPEC.md](SPEC.md) · **Contract:** [CONTRACT.md](CONTRACT.md)

![Demo](docs/screenshots/demo.png)
![Wells reforming after the heavy dataset shifts](docs/screenshots/wells.gif)

> Simulation research example, Python stdlib only. Distances are
> abstract "ms-space", costs are a stated model, not measured cluster
> behaviour. See SPEC.md for honest limits.

## The model

- **Locality cost / tick** for a service:
  `Σ demand[d] × mass[d] × distance(node, dataset_node[d])` —
  heavy, hot data far away is expensive every tick.
- **Gravitational pull** (diagnostic): `G × mass × demand / (distance² + EPS)`.
- **Migration cost**: `size × 10`, one-off.
- **Policies**: `static` (never moves), `greedy` (cheapest node this
  tick, no memory), `gravity` (migrate only if
  `(current − best) × horizon 50 > migration × hysteresis 1.5` and
  outside a 20-tick cooldown).

## Benchmark (real run, `bench/results.json`)

200 ticks, 5 seeds averaged, 12 nodes / 6 datasets / 24 services.
Reproduce: `python3 bench/benchmark.py`.

| scenario | policy | total cost | migrations | concentration |
|---|---|---:|---:|---:|
| stable | static | 828,696 | 0 | 0.115 |
| stable | greedy | **304,193** | 22.6 | 0.725 |
| stable | gravity | 344,684 | 16.4 | 0.503 |
| shifting | static | 876,328 | 0 | 0.115 |
| shifting | greedy | **385,695** | 44.0 | 0.674 |
| shifting | gravity | 405,960 | 34.4 | 0.571 |
| oscillating | static | 866,802 | 0 | 0.115 |
| oscillating | greedy | 540,862 | 108.2 | 0.725 |
| oscillating | gravity | **522,340** | 87.2 | 0.642 |

Honest reading: **greedy wins when the data settles** — gravity's
restraint leaves locality savings unclaimed (344,684 vs 304,193
stable). Restraint only pays when the heavy dataset keeps moving:
under oscillation gravity is cheapest with ~19% fewer migrations.
Thrash reads 0 in this benchmark because the 40-tick oscillation
period puts returns outside the 30-tick thrash window; at faster
oscillation (5–10 ticks, in the core tests) greedy thrashes hundreds
of times and gravity far less. Wells do form: concentration rises
from 0.115 (static scatter) to 0.50–0.73 under migration.

## Run it

```bash
python3 -m unittest discover -s tests -v   # test suite
./bin/wells demo                            # shifting-scenario comparison
python3 bench/benchmark.py                  # regenerate bench/results.json
python3 -m http.server                      # then open /web/ for the demo
```

## Honest limits

Simulation only; Euclidean ms-space is a fiction; linear costs;
scalar mass (no capacity, no contention, no replication); constants
are illustrative; mass/demand can be lied about (see SPEC.md
security section); concentration is a risk as well as a benefit —
one well is one failure domain.

## Future work

Capacity-aware wells, replication vs migration trade-off, learned
horizon/hysteresis, migration-storm damping, second implementation
against SPEC.md.

MIT. Crazy slate 4.
