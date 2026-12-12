"""Gravity Wells: data gravity as a cost-model simulation.

Compute autonomously migrates toward heavy datasets when the locality
saving over a horizon beats the migration cost -- and hysteresis plus
a cooldown keep it from thrashing when the data moves.  Simulation,
standard library only.
"""

from .core import (
    EPS,
    G,
    MIGRATION_RATE,
    THRASH_WINDOW,
    Dataset,
    GravityPolicy,
    GreedyPolicy,
    Migration,
    Node,
    Result,
    Service,
    StaticPolicy,
    World,
    best_node,
    concentration,
    distance,
    gravitational_pull,
    locality_cost,
    make_world,
    migration_cost,
    pull,
    simulate,
    well_strength,
)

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
