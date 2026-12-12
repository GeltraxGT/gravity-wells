"""Core tests for Gravity Wells (Slice A).

Covers the contract: cost model arithmetic, policy behaviour
(hysteresis, cooldown, thrash), simulation determinism and isolation,
and the headline comparisons -- gravity beats static on a stable
world, greedy thrashes more than gravity when the hotspot oscillates.
"""

import copy
import unittest

from gravitywells import (
    EPS,
    G,
    MIGRATION_RATE,
    Dataset,
    GravityPolicy,
    GreedyPolicy,
    Migration,
    Node,
    Service,
    StaticPolicy,
    World,
    best_node,
    concentration,
    distance,
    locality_cost,
    make_world,
    migration_cost,
    pull,
    simulate,
    well_strength,
)


def two_node_world(service_size=1.0, demand=1.0, mass=1.0, gap=10.0):
    """Service at ``a``, its only dataset at ``b``, ``gap`` units away."""
    return World(
        nodes=[Node("a", 0.0, 0.0), Node("b", gap, 0.0)],
        datasets=[Dataset("d", "b", mass)],
        services=[Service("s", "a", service_size, {"d": demand})],
    )


def oscillating_shifts(world, ticks=200, period=5):
    """Heavy dataset ping-pongs between its home and the farthest node."""
    home = world.datasets["heavy"].node
    far = max(
        world.nodes.values(),
        key=lambda n: distance(n, world.nodes[home]),
    ).id
    shifts = []
    current = home
    for tick in range(period, ticks, period):
        current = far if current == home else home
        shifts.append((tick, "heavy", current))
    return shifts


class TestDistanceAndCosts(unittest.TestCase):
    def test_distance_pythagorean(self):
        self.assertAlmostEqual(
            distance(Node("a", 0, 0), Node("b", 3, 4)), 5.0
        )

    def test_distance_zero_and_symmetric(self):
        a, b = Node("a", 1, 2), Node("b", -4, 6)
        self.assertEqual(distance(a, a), 0.0)
        self.assertAlmostEqual(distance(a, b), distance(b, a))

    def test_locality_cost_formula(self):
        world = World(
            nodes=[Node("a", 0, 0), Node("b", 3, 4), Node("c", 6, 8)],
            datasets=[Dataset("d1", "b", 2.0), Dataset("d2", "c", 0.5)],
            services=[Service("s", "a", 1.0, {"d1": 3.0, "d2": 4.0})],
        )
        # 3*2*5 + 4*0.5*10 = 30 + 20
        self.assertAlmostEqual(locality_cost(world, "s"), 50.0)
        # On b: 3*2*0 + 4*0.5*5 = 10
        self.assertAlmostEqual(locality_cost(world, "s", "b"), 10.0)

    def test_locality_cost_zero_at_dataset(self):
        world = two_node_world()
        self.assertEqual(locality_cost(world, "s", "b"), 0.0)

    def test_locality_cost_unknown_dataset_raises(self):
        world = World(
            nodes=[Node("a", 0, 0)],
            datasets=[],
            services=[Service("s", "a", 1.0, {"ghost": 1.0})],
        )
        with self.assertRaises(KeyError):
            locality_cost(world, "s")

    def test_migration_cost_formula(self):
        self.assertEqual(migration_cost(Service("s", "a", 7.0, {})), 7.0 * MIGRATION_RATE)
        self.assertEqual(migration_cost(7.0), 7.0 * MIGRATION_RATE)

    def test_well_strength_sums_mass(self):
        world = World(
            nodes=[Node("a", 0, 0), Node("b", 1, 0)],
            datasets=[
                Dataset("d1", "a", 2.0),
                Dataset("d2", "a", 3.5),
                Dataset("d3", "b", 1.0),
            ],
            services=[],
        )
        self.assertAlmostEqual(well_strength(world, "a"), 5.5)
        self.assertAlmostEqual(well_strength(world, "b"), 1.0)

    def test_pull_formula(self):
        # G * mass * demand / (distance^2 + EPS)
        self.assertAlmostEqual(
            pull(2.0, 3.0, 2.0), G * 2.0 * 3.0 / (4.0 + EPS)
        )

    def test_pull_decays_with_distance(self):
        near = pull(5.0, 2.0, 1.0)
        mid = pull(5.0, 2.0, 5.0)
        far = pull(5.0, 2.0, 20.0)
        self.assertGreater(near, mid)
        self.assertGreater(mid, far)
        self.assertGreater(far, 0.0)

    def test_pull_grows_with_mass_and_demand(self):
        self.assertGreater(pull(10.0, 1.0, 3.0), pull(1.0, 1.0, 3.0))
        self.assertGreater(pull(1.0, 10.0, 3.0), pull(1.0, 1.0, 3.0))
        self.assertEqual(pull(10.0, 0.0, 3.0), 0.0)

    def test_pull_world_form_matches_formula(self):
        world = two_node_world(demand=2.0, mass=3.0, gap=4.0)
        self.assertAlmostEqual(
            pull(world, "s", "d"), pull(3.0, 2.0, 4.0)
        )

    def test_best_node_picks_cheapest(self):
        world = two_node_world()
        node_id, cost = best_node(world, "s")
        self.assertEqual(node_id, "b")
        self.assertEqual(cost, 0.0)


class TestConcentration(unittest.TestCase):
    def test_empty_world_is_zero(self):
        self.assertEqual(concentration(World(nodes=[Node("a", 0, 0)])), 0.0)

    def test_all_in_one_well_is_one(self):
        world = World(
            nodes=[Node("a", 0, 0), Node("b", 9, 0)],
            services=[Service("s%d" % i, "a", 1.0, {}) for i in range(5)],
        )
        self.assertAlmostEqual(concentration(world), 1.0)

    def test_even_spread(self):
        world = World(
            nodes=[Node("n%d" % i, i, 0) for i in range(4)],
            services=[
                Service("s%d" % i, "n%d" % (i % 4), 1.0, {}) for i in range(8)
            ],
        )
        self.assertAlmostEqual(concentration(world), 0.25)

    def test_bounds_on_default_world(self):
        world = make_world()
        value = concentration(world)
        self.assertGreaterEqual(value, 1.0 / len(world.nodes))
        self.assertLessEqual(value, 1.0)
        result = simulate(world, GravityPolicy(), 100)
        self.assertGreaterEqual(result.final_concentration, 0.0)
        self.assertLessEqual(result.final_concentration, 1.0)
        for entry in result.history:
            self.assertGreaterEqual(entry["concentration"], 0.0)
            self.assertLessEqual(entry["concentration"], 1.0)


class TestMakeWorld(unittest.TestCase):
    def test_shape(self):
        world = make_world()
        self.assertEqual(len(world.nodes), 12)
        self.assertEqual(len(world.datasets), 6)
        self.assertEqual(len(world.services), 24)

    def test_one_heavy_dataset(self):
        world = make_world()
        masses = sorted((d.mass for d in world.datasets.values()), reverse=True)
        self.assertGreater(masses[0], masses[1] * 2)
        self.assertEqual(world.heavy_dataset().id, "heavy")

    def test_deterministic_per_seed(self):
        first, second = make_world(42), make_world(42)
        self.assertEqual(first, second)
        self.assertEqual(make_world(), make_world(42))

    def test_different_seed_differs(self):
        self.assertNotEqual(make_world(42), make_world(7))

    def test_initial_placement_scattered(self):
        world = make_world()
        occupied = {s.node for s in world.services.values()}
        self.assertGreater(len(occupied), 4)
        for svc in world.services.values():
            self.assertIn(svc.node, world.nodes)
            self.assertIn("heavy", svc.demand)

    def test_demand_skewed_toward_heavy(self):
        world = make_world()
        heavy_demand = sum(s.demand["heavy"] for s in world.services.values())
        light_demand = sum(
            amount
            for s in world.services.values()
            for dataset_id, amount in s.demand.items()
            if dataset_id != "heavy"
        )
        # Per-dataset, the heavy one is demanded far more than any light one.
        self.assertGreater(heavy_demand, light_demand / 5)


class TestPolicies(unittest.TestCase):
    def test_static_never_migrates(self):
        world = make_world()
        for tick in range(10):
            self.assertEqual(StaticPolicy().decide(world, tick), [])
        result = simulate(world, StaticPolicy(), 50)
        self.assertEqual(result.migrations, 0)
        self.assertEqual(result.migration_cost, 0.0)
        self.assertEqual(result.thrash, 0)

    def test_greedy_moves_to_cheapest(self):
        world = two_node_world()
        migrations = GreedyPolicy().decide(world, 0)
        self.assertEqual(len(migrations), 1)
        move = migrations[0]
        self.assertIsInstance(move, Migration)
        self.assertEqual((move.service_id, move.from_node, move.to_node), ("s", "a", "b"))
        self.assertIn("greedy", move.reason)

    def test_greedy_stays_when_already_cheapest(self):
        world = two_node_world()
        world.services["s"].node = "b"
        self.assertEqual(GreedyPolicy().decide(world, 0), [])

    def test_greedy_ignores_migration_cost(self):
        # Enormous payload, tiny saving: greedy moves anyway.
        world = two_node_world(service_size=1e6, demand=0.001, mass=0.001)
        self.assertEqual(len(GreedyPolicy().decide(world, 0)), 1)
        self.assertEqual(GravityPolicy().decide(world, 0), [])

    def test_gravity_moves_when_it_clearly_pays(self):
        # Saving 10/tick * horizon 50 = 500 > migration 10 * 1.5 = 15.
        world = two_node_world(service_size=1.0, demand=1.0, mass=1.0)
        migrations = GravityPolicy().decide(world, 0)
        self.assertEqual(len(migrations), 1)
        self.assertEqual(migrations[0].to_node, "b")
        # Reason names the numbers behind the decision.
        self.assertIn("500", migrations[0].reason)
        self.assertIn("gravity", migrations[0].reason)

    def test_gravity_hysteresis_blocks_marginal_move(self):
        # Saving 10/tick * 50 = 500, migration 400 * 1.5 = 600: no move.
        world = two_node_world(service_size=40.0)
        self.assertEqual(GravityPolicy().decide(world, 0), [])
        # Lower hysteresis lets the same move through.
        self.assertEqual(
            len(GravityPolicy(hysteresis=1.0).decide(world, 0)), 1
        )
        # A longer horizon also lets it through.
        self.assertEqual(
            len(GravityPolicy(horizon=100).decide(world, 0)), 1
        )

    def test_gravity_threshold_is_strict(self):
        # Benefit exactly equal to threshold does not migrate ("only if >").
        # saving 10 * horizon 50 = 500; size s.t. s*10*1.5 = 500.
        world = two_node_world(service_size=500.0 / 15.0)
        self.assertEqual(GravityPolicy().decide(world, 0), [])

    def test_gravity_cooldown_respected(self):
        world = two_node_world()
        policy = GravityPolicy(cooldown=20)
        first = policy.decide(world, 0)
        self.assertEqual(len(first), 1)
        world.services["s"].node = "b"
        # Dataset teleports back to a: moving back would clearly pay,
        # but the cooldown forbids it until tick 20.
        world.datasets["d"].node = "a"
        for tick in (1, 10, 19):
            self.assertEqual(policy.decide(world, tick), [], "tick %d" % tick)
        allowed = policy.decide(world, 20)
        self.assertEqual(len(allowed), 1)
        self.assertEqual(allowed[0].to_node, "a")

    def test_gravity_cooldown_is_per_service(self):
        world = World(
            nodes=[Node("a", 0, 0), Node("b", 10, 0)],
            datasets=[Dataset("d", "b", 1.0)],
            services=[
                Service("s1", "a", 1.0, {"d": 1.0}),
                Service("s2", "b", 1.0, {"d": 1.0}),
            ],
        )
        policy = GravityPolicy(cooldown=20)
        self.assertEqual([m.service_id for m in policy.decide(world, 0)], ["s1"])
        world.services["s1"].node = "b"
        world.datasets["d"].node = "a"
        # s2 never migrated, so it may move at tick 1; s1 may not.
        self.assertEqual([m.service_id for m in policy.decide(world, 1)], ["s2"])

    def test_gravity_reset_clears_cooldown(self):
        world = two_node_world()
        policy = GravityPolicy(cooldown=20)
        policy.decide(world, 0)
        world.services["s"].node = "b"
        world.datasets["d"].node = "a"
        self.assertEqual(policy.decide(world, 1), [])
        policy.reset()
        self.assertEqual(len(policy.decide(world, 1)), 1)

    def test_policy_parameter_validation(self):
        with self.assertRaises(ValueError):
            GravityPolicy(horizon=0)
        with self.assertRaises(ValueError):
            GravityPolicy(hysteresis=-1)
        with self.assertRaises(ValueError):
            GravityPolicy(cooldown=-1)


class TestSimulate(unittest.TestCase):
    def test_result_fields_and_history(self):
        result = simulate(make_world(), GravityPolicy(), 30)
        self.assertEqual(result.policy, "gravity")
        self.assertEqual(result.ticks, 30)
        self.assertEqual(len(result.history), 30)
        self.assertAlmostEqual(
            result.total_cost, result.locality_cost + result.migration_cost
        )
        self.assertAlmostEqual(result.mean_tick_cost, result.total_cost / 30)
        self.assertAlmostEqual(
            sum(entry["total_cost"] for entry in result.history),
            result.total_cost,
        )
        self.assertEqual(
            [entry["tick"] for entry in result.history], list(range(30))
        )

    def test_zero_ticks(self):
        result = simulate(make_world(), GreedyPolicy(), 0)
        self.assertEqual(result.total_cost, 0.0)
        self.assertEqual(result.mean_tick_cost, 0.0)
        self.assertEqual(result.history, [])

    def test_negative_ticks_rejected(self):
        with self.assertRaises(ValueError):
            simulate(make_world(), StaticPolicy(), -1)

    def test_deterministic(self):
        world = make_world()
        shifts = oscillating_shifts(world, ticks=100)
        first = simulate(world, GravityPolicy(), 100, shifts=shifts)
        second = simulate(world, GravityPolicy(), 100, shifts=shifts)
        self.assertEqual(first, second)

    def test_reused_policy_object_is_deterministic(self):
        world = make_world()
        policy = GravityPolicy()
        first = simulate(world, policy, 100)
        second = simulate(world, policy, 100)
        self.assertEqual(first, second)

    def test_caller_world_untouched(self):
        world = make_world()
        snapshot = copy.deepcopy(world)
        shifts = oscillating_shifts(world, ticks=100)
        simulate(world, GreedyPolicy(), 100, shifts=shifts)
        simulate(world, GravityPolicy(), 100, shifts=shifts)
        self.assertEqual(world, snapshot)

    def test_shift_moves_dataset(self):
        # Static service at a, dataset starts at b, shifts to a at tick 5:
        # locality cost drops to zero from that tick on.
        world = two_node_world()
        result = simulate(
            world, StaticPolicy(), 10, shifts=[(5, "d", "a")]
        )
        costs = [entry["locality_cost"] for entry in result.history]
        self.assertTrue(all(cost > 0 for cost in costs[:5]))
        self.assertTrue(all(cost == 0 for cost in costs[5:]))

    def test_shift_to_unknown_node_or_dataset_raises(self):
        world = two_node_world()
        with self.assertRaises(KeyError):
            simulate(world, StaticPolicy(), 10, shifts=[(1, "d", "nowhere")])
        with self.assertRaises(KeyError):
            simulate(world, StaticPolicy(), 10, shifts=[(1, "ghost", "a")])

    def test_migration_cost_paid_in_move_tick(self):
        world = two_node_world(service_size=2.0)
        result = simulate(world, GreedyPolicy(), 5)
        self.assertEqual(result.migrations, 1)
        self.assertAlmostEqual(result.migration_cost, 20.0)
        self.assertAlmostEqual(result.history[0]["migration_cost"], 20.0)
        self.assertTrue(
            all(entry["migration_cost"] == 0 for entry in result.history[1:])
        )
        # After moving onto the dataset, locality cost is zero.
        self.assertTrue(
            all(entry["locality_cost"] == 0 for entry in result.history)
        )

    def test_thrash_counts_return_within_window(self):
        # Dataset ping-pongs every 5 ticks; greedy follows it home.
        world = two_node_world()
        shifts = []
        current = "b"
        for tick in range(5, 60, 5):
            current = "a" if current == "b" else "b"
            shifts.append((tick, "d", current))
        result = simulate(world, GreedyPolicy(), 60, shifts=shifts)
        self.assertGreater(result.migrations, 5)
        self.assertGreater(result.thrash, 0)
        # Every return after the first move is to a recently-left node.
        self.assertEqual(result.thrash, result.migrations - 1)

    def test_no_thrash_when_return_is_late(self):
        world = two_node_world()
        # Move to b at tick 0, dataset returns to a at tick 40 (> 30 later).
        result = simulate(
            world, GreedyPolicy(), 50, shifts=[(40, "d", "a")]
        )
        self.assertEqual(result.migrations, 2)
        self.assertEqual(result.thrash, 0)


class TestHeadlineComparisons(unittest.TestCase):
    def test_gravity_beats_static_on_stable_world(self):
        world = make_world()
        static = simulate(world, StaticPolicy(), 200)
        gravity = simulate(world, GravityPolicy(), 200)
        self.assertGreater(gravity.migrations, 0)
        self.assertLess(gravity.total_cost, static.total_cost)
        self.assertLess(gravity.locality_cost, static.locality_cost)
        # Wells form: services concentrate relative to the scatter.
        self.assertGreater(
            gravity.final_concentration, concentration(world)
        )

    def test_gravity_beats_static_across_seeds(self):
        for seed in (1, 7, 42, 99):
            world = make_world(seed)
            static = simulate(world, StaticPolicy(), 200)
            gravity = simulate(world, GravityPolicy(), 200)
            self.assertLess(
                gravity.total_cost, static.total_cost, "seed %d" % seed
            )

    def test_greedy_thrashes_more_than_gravity_when_oscillating(self):
        world = make_world()
        shifts = oscillating_shifts(world, ticks=200, period=5)
        greedy = simulate(world, GreedyPolicy(), 200, shifts=shifts)
        gravity = simulate(world, GravityPolicy(), 200, shifts=shifts)
        self.assertGreater(greedy.thrash, gravity.thrash)
        self.assertGreater(greedy.migrations, gravity.migrations)
        # Chasing the hotspot also costs more overall here.
        self.assertGreater(greedy.total_cost, gravity.total_cost)

    def test_greedy_thrashes_more_at_slower_oscillation_too(self):
        world = make_world()
        shifts = oscillating_shifts(world, ticks=200, period=10)
        greedy = simulate(world, GreedyPolicy(), 200, shifts=shifts)
        gravity = simulate(world, GravityPolicy(), 200, shifts=shifts)
        self.assertGreater(greedy.thrash, gravity.thrash)


if __name__ == "__main__":
    unittest.main()
