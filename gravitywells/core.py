"""Gravity Wells core model, policies, and simulation.

Data gravity, as a simulation: compute autonomously migrates toward
heavy datasets.  Space is a 2-D plane whose coordinates are abstract
"ms-space" units (distance approximates network latency between sites).

The decision rule is a cost model, not a metaphor:

* staying put costs, every tick, ``sum(demand * mass * distance)`` over
  the datasets a service reads -- heavy, hot data far away is expensive
  forever;
* moving costs ``size * MIGRATION_RATE`` once, in the tick it moves.

``GreedyPolicy`` chases the cheapest node every tick and thrashes when
the data moves.  ``GravityPolicy`` only falls into a well when the
saving over a horizon clearly beats the migration cost (hysteresis),
and then refuses to move again for a cooldown period.

Everything here is deterministic and standard-library only.  This is a
simulation of the idea, not a measurement of any real system.
"""

from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "G",
    "EPS",
    "MIGRATION_RATE",
    "THRASH_WINDOW",
    "Node",
    "Dataset",
    "Service",
    "World",
    "Migration",
    "Result",
    "distance",
    "locality_cost",
    "pull",
    "gravitational_pull",
    "migration_cost",
    "well_strength",
    "concentration",
    "best_node",
    "StaticPolicy",
    "GreedyPolicy",
    "GravityPolicy",
    "simulate",
    "make_world",
]

#: Gravitational constant for the diagnostic pull formula.
G = 1.0
#: Softening term so pull stays finite at zero distance.
EPS = 1.0
#: One-off migration cost per unit of service size.
MIGRATION_RATE = 10.0
#: A migration back to a node left within this many ticks is thrash.
THRASH_WINDOW = 30


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """A site compute can live on, at ``(x, y)`` in ms-space."""

    id: str
    x: float
    y: float


@dataclass
class Dataset:
    """Data hosted on a node.  ``mass`` is size x access intensity."""

    id: str
    node: str
    mass: float

    def __post_init__(self) -> None:
        if self.mass < 0:
            raise ValueError("dataset mass must be >= 0")


@dataclass
class Service:
    """Compute living on a node.

    ``size`` is the migration payload; ``demand`` maps dataset id to
    accesses per tick.
    """

    id: str
    node: str
    size: float
    demand: Dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.size < 0:
            raise ValueError("service size must be >= 0")
        # Copy so later mutation of the caller's dict cannot leak in.
        self.demand = dict(self.demand)
        for dataset_id, accesses in self.demand.items():
            if accesses < 0:
                raise ValueError(
                    "demand for %r must be >= 0" % (dataset_id,)
                )


def _as_index(items, kind):
    """Normalise a mapping or iterable of model objects to an id dict."""
    if items is None:
        return {}
    if isinstance(items, Mapping):
        return dict(items)
    index = {}
    for item in items:
        if item.id in index:
            raise ValueError("duplicate %s id: %r" % (kind, item.id))
        index[item.id] = item
    return index


@dataclass
class World:
    """Nodes, datasets, and services, indexed by id.

    Each collection may be passed either as a mapping of id -> object
    or as an iterable of objects; it is stored as a dict keyed by id.
    """

    nodes: Union[Mapping[str, Node], Iterable[Node]] = field(default_factory=dict)
    datasets: Union[Mapping[str, Dataset], Iterable[Dataset]] = field(
        default_factory=dict
    )
    services: Union[Mapping[str, Service], Iterable[Service]] = field(
        default_factory=dict
    )
    # Memoised pairwise distances, keyed by coordinates.  Pure cache:
    # excluded from equality/repr, safe to deep-copy with the world.
    _distance_cache: Dict[Tuple[float, float, float, float], float] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        self.nodes = _as_index(self.nodes, "node")
        self.datasets = _as_index(self.datasets, "dataset")
        self.services = _as_index(self.services, "service")

    # -- lookups ------------------------------------------------------
    def node(self, node_id: str) -> Node:
        return self.nodes[node_id]

    def dataset(self, dataset_id: str) -> Dataset:
        return self.datasets[dataset_id]

    def service(self, service_id: str) -> Service:
        return self.services[service_id]

    def heavy_dataset(self) -> Optional[Dataset]:
        """The most massive dataset (ties broken by id), or None."""
        if not self.datasets:
            return None
        return min(
            self.datasets.values(), key=lambda d: (-d.mass, d.id)
        )

    # -- derived quantities -------------------------------------------
    def locality_cost(self, service, node_id: Optional[str] = None) -> float:
        return locality_cost(self, service, node_id)

    def well_strength(self, node_id: str) -> float:
        return well_strength(self, node_id)

    def concentration(self) -> float:
        return concentration(self)

    def copy(self) -> "World":
        return copy.deepcopy(self)


@dataclass(frozen=True)
class Migration:
    """A policy's decision to move one service."""

    service_id: str
    from_node: str
    to_node: str
    reason: str = ""


@dataclass
class Result:
    """Outcome of :func:`simulate`.  Costs are in abstract units."""

    policy: str
    ticks: int
    total_cost: float
    locality_cost: float
    migration_cost: float
    migrations: int
    thrash: int
    mean_tick_cost: float
    final_concentration: float
    # Per-tick dicts: {"tick", "cost"/"total_cost", "locality_cost",
    # "migration_cost", "concentration"}.
    history: List[Dict[str, float]] = field(default_factory=list)


# --------------------------------------------------------------------------
# Cost model
# --------------------------------------------------------------------------


def distance(a, b) -> float:
    """Euclidean distance between two nodes (or ``(x, y)`` pairs)."""
    ax, ay = (a.x, a.y) if isinstance(a, Node) else (a[0], a[1])
    bx, by = (b.x, b.y) if isinstance(b, Node) else (b[0], b[1])
    return math.hypot(ax - bx, ay - by)


def _cached_distance(world: World, a: Node, b: Node) -> float:
    key = (a.x, a.y, b.x, b.y)
    cached = world._distance_cache.get(key)
    if cached is None:
        cached = math.hypot(a.x - b.x, a.y - b.y)
        world._distance_cache[key] = cached
    return cached


def _resolve_service(world: World, service) -> Service:
    if isinstance(service, Service):
        return service
    return world.services[service]


def _resolve_node_id(world: World, node) -> str:
    if node is None:
        raise ValueError("node is required")
    if isinstance(node, Node):
        return node.id
    return node


def locality_cost(world: World, service, node_id: Optional[str] = None) -> float:
    """Per-tick locality cost of ``service`` placed on ``node_id``.

    ``sum(demand[d] * mass[d] * distance(node, dataset_node[d]))``.
    ``node_id`` defaults to the service's current node.  Demand entries
    naming unknown datasets raise ``KeyError`` -- silently ignoring
    them would understate the cost.
    """
    svc = _resolve_service(world, service)
    here = world.nodes[svc.node if node_id is None else _resolve_node_id(world, node_id)]
    total = 0.0
    for dataset_id in sorted(svc.demand):
        accesses = svc.demand[dataset_id]
        if accesses == 0:
            continue
        dataset = world.datasets[dataset_id]
        total += (
            accesses
            * dataset.mass
            * _cached_distance(world, here, world.nodes[dataset.node])
        )
    return total


def pull(world_or_mass, service_or_demand=None, dataset_or_distance=None) -> float:
    """Gravitational pull of a dataset on a service.

    Two call shapes:

    * ``pull(world, service, dataset)`` -- ids or objects;
    * ``pull(mass, demand, distance)`` -- the raw formula
      ``G * mass * demand / (distance**2 + EPS)``.

    Pull is explanatory/diagnostic; migration decisions use the cost
    model, not pull.
    """
    if isinstance(world_or_mass, World):
        world = world_or_mass
        svc = _resolve_service(world, service_or_demand)
        dataset = (
            dataset_or_distance
            if isinstance(dataset_or_distance, Dataset)
            else world.datasets[dataset_or_distance]
        )
        demand = svc.demand.get(dataset.id, 0.0)
        dist = distance(world.nodes[svc.node], world.nodes[dataset.node])
        return G * dataset.mass * demand / (dist * dist + EPS)
    mass = float(world_or_mass)
    demand = float(service_or_demand)
    dist = float(dataset_or_distance)
    return G * mass * demand / (dist * dist + EPS)


#: Alias spelling out what :func:`pull` computes.
gravitational_pull = pull


def migration_cost(service) -> float:
    """One-off cost of moving a service: ``size * MIGRATION_RATE``."""
    size = service.size if isinstance(service, Service) else float(service)
    return size * MIGRATION_RATE


def well_strength(world: World, node_id: str) -> float:
    """Total dataset mass hosted on a node -- how deep its well is."""
    node_id = _resolve_node_id(world, node_id)
    return sum(d.mass for d in world.datasets.values() if d.node == node_id)


def concentration(world: World) -> float:
    """Herfindahl index over services-per-node shares.

    1.0 means every service sits in one well; values near
    ``1 / n_nodes`` mean services are spread evenly.  An empty world
    has concentration 0.0.
    """
    total = len(world.services)
    if total == 0:
        return 0.0
    counts: Dict[str, int] = {}
    for svc in world.services.values():
        counts[svc.node] = counts.get(svc.node, 0) + 1
    return sum((count / total) ** 2 for count in counts.values())


def best_node(world: World, service) -> Tuple[str, float]:
    """Cheapest-locality node for a service, and that cost.

    Ties are broken by node id so results are deterministic.
    """
    svc = _resolve_service(world, service)
    # Per-dataset coefficients (demand * mass) are node-independent;
    # compute them once, then score every node against them.
    terms = []
    for dataset_id in sorted(svc.demand):
        accesses = svc.demand[dataset_id]
        if accesses == 0:
            continue
        dataset = world.datasets[dataset_id]
        terms.append((accesses * dataset.mass, world.nodes[dataset.node]))
    best_id = None
    best_cost = None
    for node_id in sorted(world.nodes):
        here = world.nodes[node_id]
        cost = 0.0
        for coefficient, dataset_node in terms:
            cost += coefficient * _cached_distance(world, here, dataset_node)
        if best_cost is None or cost < best_cost:
            best_id, best_cost = node_id, cost
    if best_id is None:
        raise ValueError("world has no nodes")
    return best_id, best_cost


# --------------------------------------------------------------------------
# Policies
# --------------------------------------------------------------------------


class StaticPolicy:
    """Never migrates.  The baseline every other policy must beat."""

    name = "static"

    def reset(self) -> None:
        pass

    def decide(self, world: World, tick: int) -> List[Migration]:
        return []


class GreedyPolicy:
    """Migrate to the cheapest-locality node whenever it is strictly
    cheaper this tick.  No memory, no regard for migration cost.
    Expected to thrash when the data moves."""

    name = "greedy"

    def reset(self) -> None:
        pass

    def decide(self, world: World, tick: int) -> List[Migration]:
        migrations = []
        for service_id in sorted(world.services):
            svc = world.services[service_id]
            current_cost = locality_cost(world, svc, svc.node)
            target, target_cost = best_node(world, svc)
            if target != svc.node and target_cost < current_cost:
                migrations.append(
                    Migration(
                        service_id=svc.id,
                        from_node=svc.node,
                        to_node=target,
                        reason=(
                            "greedy: locality %.2f -> %.2f at %s "
                            "(saving %.2f/tick, migration %.2f ignored)"
                            % (
                                current_cost,
                                target_cost,
                                target,
                                current_cost - target_cost,
                                migration_cost(svc),
                            )
                        ),
                    )
                )
        return migrations


class GravityPolicy:
    """Fall into a well only when it clearly pays, then stay a while.

    Migrate only if ``(current_cost - best_cost) * horizon`` exceeds
    ``migration_cost * hysteresis``, and the service has not migrated
    within ``cooldown`` ticks.  Hysteresis stops marginal moves;
    cooldown stops ping-ponging after a hotspot relocates.
    """

    name = "gravity"

    def __init__(
        self,
        horizon: float = 50,
        hysteresis: float = 1.5,
        cooldown: int = 20,
    ) -> None:
        if horizon <= 0:
            raise ValueError("horizon must be > 0")
        if hysteresis < 0:
            raise ValueError("hysteresis must be >= 0")
        if cooldown < 0:
            raise ValueError("cooldown must be >= 0")
        self.horizon = horizon
        self.hysteresis = hysteresis
        self.cooldown = cooldown
        self._last_migration: Dict[str, int] = {}

    def reset(self) -> None:
        self._last_migration = {}

    def decide(self, world: World, tick: int) -> List[Migration]:
        migrations = []
        for service_id in sorted(world.services):
            svc = world.services[service_id]
            last = self._last_migration.get(svc.id)
            if last is not None and tick - last < self.cooldown:
                continue
            current_cost = locality_cost(world, svc, svc.node)
            target, target_cost = best_node(world, svc)
            if target == svc.node:
                continue
            saving = current_cost - target_cost
            benefit = saving * self.horizon
            threshold = migration_cost(svc) * self.hysteresis
            if benefit > threshold:
                migrations.append(
                    Migration(
                        service_id=svc.id,
                        from_node=svc.node,
                        to_node=target,
                        reason=(
                            "gravity: saving %.2f/tick * horizon %s = %.2f "
                            "> migration %.2f * hysteresis %s = %.2f; "
                            "locality %.2f -> %.2f toward well %s "
                            "(strength %.2f)"
                            % (
                                saving,
                                self.horizon,
                                benefit,
                                migration_cost(svc),
                                self.hysteresis,
                                threshold,
                                current_cost,
                                target_cost,
                                target,
                                well_strength(world, target),
                            )
                        ),
                    )
                )
                # Recorded at decision time: the cooldown clock starts
                # when the service commits to falling in.
                self._last_migration[svc.id] = tick
        return migrations


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------


def _policy_name(policy) -> str:
    name = getattr(policy, "name", None)
    if isinstance(name, str) and name:
        return name
    cls = type(policy).__name__
    if cls.endswith("Policy"):
        cls = cls[: -len("Policy")]
    return cls.lower()


def simulate(
    world: World,
    policy,
    ticks: int,
    shifts: Sequence[Tuple[int, str, str]] = (),
) -> Result:
    """Run ``policy`` on a deep copy of ``world`` for ``ticks`` ticks.

    A shift is ``(tick, dataset_id, new_node)``: at the start of that
    tick the dataset relocates (data moves / a hotspot moves), before
    the policy decides and before that tick's locality cost is paid.
    Ticks are numbered ``0 .. ticks - 1``; shifts outside that range
    never fire.  Unknown dataset/node ids in a firing shift raise
    ``KeyError``.

    Each tick, in order: apply shifts, ask the policy, apply its
    migrations (paying each migration cost in that tick), then pay the
    locality cost of the resulting placement.  A migration back to a
    node the service left within ``THRASH_WINDOW`` ticks counts as
    thrash.

    Deterministic: same world + policy + shifts gives an identical
    result.  The caller's world is never modified.  If the policy has
    a ``reset()`` method it is called first, so reusing one policy
    object across runs is safe.
    """
    if ticks < 0:
        raise ValueError("ticks must be >= 0")
    sim_world = copy.deepcopy(world)
    reset = getattr(policy, "reset", None)
    if callable(reset):
        reset()

    shifts_by_tick: Dict[int, List[Tuple[str, str]]] = {}
    for shift_tick, dataset_id, new_node in shifts:
        shifts_by_tick.setdefault(shift_tick, []).append((dataset_id, new_node))

    total_locality = 0.0
    total_migration = 0.0
    migration_count = 0
    thrash = 0
    history: List[Dict[str, float]] = []
    # service_id -> [(node_left, tick_left), ...]
    departures: Dict[str, List[Tuple[str, int]]] = {}

    for tick in range(ticks):
        for dataset_id, new_node in shifts_by_tick.get(tick, ()):
            if new_node not in sim_world.nodes:
                raise KeyError("shift to unknown node: %r" % (new_node,))
            sim_world.datasets[dataset_id].node = new_node

        tick_migration_cost = 0.0
        for migration in policy.decide(sim_world, tick):
            svc = sim_world.services[migration.service_id]
            if migration.to_node not in sim_world.nodes:
                raise KeyError(
                    "migration to unknown node: %r" % (migration.to_node,)
                )
            if migration.to_node == svc.node:
                continue
            left = departures.setdefault(svc.id, [])
            if any(
                node == migration.to_node and tick - left_tick <= THRASH_WINDOW
                for node, left_tick in left
            ):
                thrash += 1
            left.append((svc.node, tick))
            svc.node = migration.to_node
            tick_migration_cost += migration_cost(svc)
            migration_count += 1

        tick_locality = sum(
            locality_cost(sim_world, svc) for svc in sim_world.services.values()
        )
        total_locality += tick_locality
        total_migration += tick_migration_cost
        tick_total = tick_locality + tick_migration_cost
        history.append(
            {
                "tick": tick,
                "cost": tick_total,
                "total_cost": tick_total,
                "locality_cost": tick_locality,
                "migration_cost": tick_migration_cost,
                "concentration": concentration(sim_world),
            }
        )

    total_cost = total_locality + total_migration
    return Result(
        policy=_policy_name(policy),
        ticks=ticks,
        total_cost=total_cost,
        locality_cost=total_locality,
        migration_cost=total_migration,
        migrations=migration_count,
        thrash=thrash,
        mean_tick_cost=(total_cost / ticks) if ticks else 0.0,
        final_concentration=concentration(sim_world),
        history=history,
    )


# --------------------------------------------------------------------------
# Default world
# --------------------------------------------------------------------------


def make_world(seed: int = 42) -> World:
    """Deterministic default world.

    12 nodes on a jittered 4x3 grid, 6 datasets (one heavy, id
    ``"heavy"``), 24 services with demand skewed toward the heavy
    dataset and initial placement scattered across the nodes.
    """
    rng = random.Random(seed)

    nodes = []
    for row in range(3):
        for col in range(4):
            index = row * 4 + col
            nodes.append(
                Node(
                    id="n%d" % index,
                    x=col * 20.0 + rng.uniform(-4.0, 4.0),
                    y=row * 20.0 + rng.uniform(-4.0, 4.0),
                )
            )
    node_ids = [node.id for node in nodes]

    # Distinct homes for the datasets; the heavy one is picked first.
    homes = rng.sample(node_ids, 6)
    # Masses/sizes are scaled so neither term trivially wins: locality
    # savings over the default horizon and migration costs are the
    # same order of magnitude, so hysteresis actually binds for the
    # marginal services instead of every service falling in at once.
    datasets = [Dataset(id="heavy", node=homes[0], mass=2.0)]
    for i in range(1, 6):
        datasets.append(
            Dataset(id="d%d" % i, node=homes[i], mass=rng.uniform(0.3, 0.7))
        )
    light_ids = [d.id for d in datasets[1:]]

    services = []
    for i in range(24):
        # Skewed demand: most services hammer the heavy dataset.
        if rng.random() < 0.8:
            demand = {"heavy": rng.uniform(1.0, 3.0)}
        else:
            demand = {"heavy": rng.uniform(0.1, 0.5)}
        for dataset_id in rng.sample(light_ids, rng.randint(1, 3)):
            demand[dataset_id] = rng.uniform(0.5, 2.5)
        services.append(
            Service(
                id="s%d" % i,
                node=rng.choice(node_ids),
                size=rng.uniform(100.0, 400.0),
                demand=demand,
            )
        )

    return World(nodes=nodes, datasets=datasets, services=services)
