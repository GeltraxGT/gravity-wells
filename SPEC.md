# Gravity Wells

```
Title:    Gravity Wells — Data-Gravity-Driven Compute Migration
Status:   Experimental (simulation research example)
Date:     2026-12-12
```

> **This is not an IETF RFC.** It borrows the RFC document style
> (abstract, terminology, normative-sounding sections) for readability
> only. It has no RFC number, no IETF stream, no working group, and no
> standards standing of any kind. Nothing here is a protocol anyone
> else implements. The binding implementation contract for this
> repository is `CONTRACT.md`; where this document and the contract
> disagree, the contract wins and this document is wrong.

## Abstract

Data gravity is the observation that heavy, hot datasets attract the
compute that reads them: moving a small service next to a large
dataset is usually cheaper than hauling the dataset — or its access
traffic — across the network every tick. Gravity Wells is a
simulation of that idea. Sites ("nodes") host datasets with *mass*
(size × access intensity) and services with *demand* for those
datasets. Each tick, a placement policy may migrate a service toward
the datasets it uses most, paying a one-off migration cost to reduce
a recurring locality cost. Three policies are specified — static
(never move), greedy (move whenever this tick looks cheaper), and
gravity (move only when the projected saving over a horizon beats
the migration cost by a hysteresis factor, subject to a cooldown) —
so the interesting behaviour (well formation, thrashing, recovery
after a hotspot relocates) can be compared honestly rather than
asserted.

This is a simulation, labelled as such everywhere. No real data,
network, or scheduler is involved.

## 1. Terminology

The key words "must", "should", and "may" below describe the
simulation's internal rules, not obligations on any real system.

- **Node** — a site compute can live on, at coordinates `(x, y)` in
  abstract "ms-space" units. Distance between nodes approximates
  network latency.
- **Dataset** — data hosted on one node, with **mass**
  `mass = size × access intensity`. Mass is a single scalar; the
  model does not distinguish "big but cold" from "small but hot".
- **Service** — a unit of compute living on one node, with a
  **size** (its migration payload) and **demand**, a map from
  dataset id to accesses per tick.
- **Well** — a node hosting heavy datasets. **Well strength** is the
  sum of dataset mass hosted there. Wells are not declared; they
  emerge from where mass happens to sit.
- **Tick** — one discrete simulation step. Costs are charged per
  tick; migrations are paid in the tick they occur.
- **Shift** — an exogenous event `(tick, dataset_id, new_node)`: a
  dataset (typically the heavy one) relocates, e.g. a hotspot moves
  region. Shifts are inputs to the simulation, not decisions by it.
- **Thrash** — a service migrating back to a node it left within
  30 ticks. Thrash is the signature of a policy chasing noise.
- **Concentration** — the Herfindahl index over services-per-node
  shares: `sum(share_i^2)`. 1.0 means every service sits in one
  well; near `1/n` means services are spread evenly over `n` nodes.

## 2. The gravity model

Space is a 2-D plane. Distance is Euclidean:

```
distance(a, b) = sqrt((a.x - b.x)^2 + (a.y - b.y)^2)
```

### 2.1 Locality cost (what is actually optimised)

The per-tick locality cost of a service `s` placed on node `n` is

```
locality(s, n) = sum over datasets d of
                     demand_s[d] * mass[d] * distance(n, node[d])
```

Heavy, hot data far away is expensive *every* tick; that recurring
cost is the entire reason to move. Note what this equation assumes:
cost is linear in demand, mass, and distance, with no congestion,
no caching, no replication, and no economies of scale. Section 8
lists why that is a fiction; it is a deliberate, legible fiction.

### 2.2 Gravitational pull (diagnostic only)

For explanation and visualisation, the pull of a dataset `d` on a
service `s` is

```
pull(s, d) = G * mass[d] * demand_s[d] / (distance(node[s], node[d])^2 + EPS)
```

with `G = 1.0` and `EPS = 1.0` (EPS softens the singularity at
distance zero, exactly as gravitational softening does in N-body
simulations). Pull is **explanatory/diagnostic only**. Decisions use
the cost model in §2.1 and §3, never the pull. This separation is
intentional: the physics metaphor is good for intuition ("services
fall into wells") and bad as an optimiser, because inverse-square
pull over-weights the nearest dataset and ignores migration cost
entirely.

### 2.3 Migration cost

Moving a service costs, once, in the tick it moves:

```
migration_cost(s) = size[s] * MIGRATION_RATE,   MIGRATION_RATE = 10.0
```

Migration cost does not depend on distance travelled, current load,
or bandwidth contention. Total cost of a run is
`sum over ticks of (locality cost + migration costs paid that tick)`.

### 2.4 Well strength and concentration

```
well_strength(n)  = sum of mass[d] for datasets d hosted on n
concentration     = sum over nodes n of (services_on(n) / total_services)^2
```

Concentration is reported, not optimised. A policy that minimises
cost will usually raise concentration — that is well formation
(§5) — and §7 discusses why unbounded concentration is a risk, not
a trophy.

## 3. Migration protocol

Migration is a three-phase decision repeated every tick:

1. **Decide.** The policy inspects the world and returns a list of
   migrations `(service_id, from_node, to_node, reason)`. The reason
   string must name the numbers behind the decision, so a run can be
   audited after the fact rather than trusted.
2. **Migrate.** Each listed service moves; its migration cost is
   charged in that tick. A service moves at most once per tick.
3. **Cooldown.** Under the gravity policy, a service that has
   migrated may not migrate again for `cooldown` ticks, whatever
   the costs say. Cooldown is memory: it is what stops a service
   from immediately reversing a move when the world twitches.

### 3.1 Policies

All policies share the interface `decide(world, tick) -> [Migration]`.

- **Static** — never migrates. The baseline every claim is measured
  against. Any policy that cannot beat static on total cost has no
  reason to exist.
- **Greedy** — migrate to the cheapest-locality node whenever it is
  strictly cheaper *this tick*. No memory, no regard for migration
  cost beyond the instant comparison. Expected to thrash (§4),
  especially when a dataset ping-pongs between nodes.
- **Gravity** (`horizon=50`, `hysteresis=1.5`, `cooldown=20`) —
  migrate to the best node only if the projected saving repays the
  move with margin:

  ```
  (current_cost - best_cost) * horizon > migration_cost * hysteresis
  ```

  and the service has not migrated within `cooldown` ticks. The
  horizon says "assume today's saving persists for 50 ticks"; the
  hysteresis factor (1.5×) demands the saving clear the migration
  cost by half again, so marginal moves don't happen; the cooldown
  bounds move frequency even when the inequality keeps firing.

The constants are chosen to be legible, not tuned. Nothing in this
document claims 50/1.5/20 is optimal for any workload, simulated or
otherwise; the benchmark exists so that claim can be checked rather
than vibes-based.

### 3.2 Determinism

Same world + same policy + same shifts ⇒ identical result.
`simulate` deep-copies the world; the caller's world is untouched.
There is no randomness inside a run — randomness enters only through
seeded world generation — so every benchmark number is reproducible
from its seed list.

## 4. Thrashing

Thrashing is migration without progress: a service leaves a node and
returns within 30 ticks, paying migration cost twice (or more) for
no durable locality gain. It arises when the cheapest node flips
faster than migration cost can be amortised — classically when a
heavy dataset oscillates between two sites, or when two wells are
nearly equal and tiny demand changes flip the argmin.

Greedy thrashes by construction: it has no memory, so every flip of
the argmin is a move. Gravity resists thrashing three ways —
hysteresis refuses marginal moves, the horizon requires the saving
to be large enough to matter over time, and cooldown caps the move
rate. None of these *eliminates* thrash: if a dataset genuinely
ping-pongs with a period longer than the cooldown and the saving
each time clears hysteresis, gravity will follow it and pay each
time. Whether that is thrash or correct tracking depends on the
period versus the horizon, which is precisely what the `oscillating`
benchmark scenario measures. The honest summary is: gravity trades
responsiveness for stability, and the trade is quantified, not
hidden.

## 5. Well formation

Start from scattered placement with skewed demand toward one heavy
dataset, and cost-minimising policies pull services into that
dataset's node: concentration rises, locality cost falls, migration
cost is paid once up front. That cluster is a well. Secondary wells
form around secondary mass for services whose demand points there.

Two consequences follow. First, wells are *sticky*: once services
have paid to fall in, hysteresis means a modest change in mass
distribution won't pull them back out — the well persists past the
point where a from-scratch placement would differ. Second, wells
are *fragile to shifts*: when the heavy dataset relocates, the old
well is suddenly a cluster of services in the wrong place, and the
policy must decide how fast to dissolve it. Static never does;
greedy does instantly and possibly repeatedly; gravity does it once
the saving clears the bar, then waits out cooldowns. The `shifting`
scenario measures exactly this recovery.

Note the model has **no capacity limits**: a well can absorb every
service at no marginal penalty. Real sites saturate. Concentration
approaching 1.0 in this simulation should be read as "the model
wants everything in one place", not as a deployable placement.

## 6. Scenarios

The benchmark (`bench/benchmark.py`) runs three scenarios over
several seeded worlds, for each of the three policies:

- **stable** — no shifts. Measures steady-state well formation:
  does migration pay for itself when nothing moves?
- **shifting** — the heavy dataset relocates to the farthest node
  at mid-run. Measures recovery: how much does each policy pay, in
  locality and in migrations, before it re-settles?
- **oscillating** — the heavy dataset ping-pongs between its home
  node and the farthest node every 40 ticks. Measures thrash
  resistance under a moving target.

Results are averaged over seeds and written to `bench/results.json`
with their methodology. If the core package is absent, the
benchmark exits with code 2 and writes nothing — **results are
never fabricated**. A missing `results.json` means "not yet
generated from the real core", and that is the correct state until
integration runs it.

## 7. Security and abuse considerations

This is a simulation with no adversaries in the loop, but the model
it simulates would have them in any real deployment, and the failure
modes are worth naming because they follow directly from the
equations:

- **Mass lying.** Placement follows declared mass and demand. A
  tenant who inflates a dataset's mass, or a service's demand for
  it, attracts compute (and the capacity, cache warmth, and network
  position that come with it) at others' expense. Mitigation in a
  real system: mass and demand must be *measured* by the platform,
  not declared by tenants; capped per tenant; and audited, with
  placement decisions attributable to the measurements that caused
  them (the reason strings in §3 are a toy version of that audit
  trail).
- **Migration storms.** A shift is correlated by nature: when a
  heavy dataset moves, *every* dependent service sees the same
  inequality flip in the same tick, and a naive policy migrates all
  of them at once — a self-inflicted thundering herd that saturates
  bandwidth and the destination node precisely when it is least
  able to cope. Cooldowns bound per-service frequency but not
  aggregate concurrency. A real system needs admission control:
  rate-limited, jittered, prioritised migrations with a global
  budget per tick, and backpressure when the destination is hot.
  The simulation charges migration cost linearly and never congests,
  so it *understates* storm cost — see §8.
- **Sybil wells.** If nodes or datasets can be created cheaply, an
  attacker can mint fake mass to lure services onto attacker-run
  nodes (where their traffic can be observed) or to drain a
  victim well. Identity and mass must be expensive or attested;
  the model assumes both for free.
- **Concentration risk.** Cost-optimal placement concentrates
  services in few wells, creating single points of failure and
  correlated blast radius. A real scheduler must trade locality
  against fault-domain spread explicitly; this model reports
  concentration but does not constrain it, so its "optimal" is
  optimal only for the cost function it was given.
- **Demand leakage.** Demand maps reveal who reads what, how often.
  Placement decisions leak that information to anyone who can
  observe migrations. Real deployments would need to treat demand
  as sensitive telemetry, not public input.

None of these are solved here. They are listed so nobody mistakes a
clean simulation result for a deployable design.

## 8. Honest limits

- **Simulation only.** No real datasets, networks, schedulers, or
  measurements. Numbers compare policies inside the model; they say
  nothing about any production system.
- **Ms-space is a fiction.** Real latency is not Euclidean, not
  symmetric, not static, and not the whole cost: bandwidth, queueing,
  and tail latency dominate exactly when migration storms happen.
- **Linear costs.** Locality cost is linear in demand × mass ×
  distance; migration cost is linear in size and independent of
  distance and contention. No caching, replication, compression,
  incremental/stateful migration, cold-start cost, or downtime.
- **No capacity, no failures.** Nodes never fill up, slow down, or
  die. Wells can absorb everything. There is no load balancing,
  fairness, or multi-tenancy.
- **Mass is one scalar.** Size × intensity conflates storage gravity
  with access gravity; a huge cold archive and a tiny hot counter
  can have equal mass and utterly different placement implications.
- **Constants are illustrative.** `G = 1.0`, `EPS = 1.0`,
  `MIGRATION_RATE = 10.0`, horizon/hysteresis/cooldown, the 30-tick
  thrash window: chosen for legibility, not fitted to data. The
  pull equation in particular is a metaphor with a softening term,
  not physics and not an optimiser.
- **Deterministic, discrete, small.** Ticks are synchronous,
  decisions are instantaneous and globally informed (the policy sees
  the whole world), and the default world is 12 nodes / 6 datasets /
  24 services. Real placement is asynchronous, partial-information,
  and much larger; behaviour at scale is unexamined.
- **Benchmark scope.** Three scenarios, a handful of seeds, one
  world generator. Averages over seeds smooth world-generation
  variance only; they do not make the conclusions general.

## 9. Implementation notes

- Python standard library only.
- Core (`gravitywells/`): model, policies, `simulate`, `make_world`
  — per `CONTRACT.md`.
- Benchmark (`bench/benchmark.py`): scenarios in §6, seeds averaged,
  writes `bench/results.json` with methodology; exits 2 with a clear
  message if the core is absent.
- CLI (`bin/wells`): `demo` runs a small simulation printout,
  `bench` runs the benchmark. Exit codes: 0 success, 2 core absent,
  1 usage/other error.
- Demo (`web/`): in-browser simulation mirroring these rules in
  miniature, labelled as such.

## 10. References

- `CONTRACT.md` — the binding contract for this repository.
- The data-gravity idea is due to Dave McCrory's writing on data
  gravity (2010); this simulation is an independent toy model of
  the concept, not an implementation of any system described there.
