"""Static checks for the Slice C browser demo (web/).

The demo is an in-browser simulation mirroring CONTRACT.md in miniature.
These tests only inspect the shipped files: they exist, reference nothing
external, carry the honest simulation label, and expose the controls and
rules the contract requires. No browser, no network.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
INDEX = WEB / "index.html"
SCRIPT = WEB / "wells.js"
STYLE = WEB / "style.css"


def read(path):
    return path.read_text(encoding="utf-8")


class DemoFilesExist(unittest.TestCase):
    def test_demo_files_exist(self):
        for path in (INDEX, SCRIPT, STYLE):
            self.assertTrue(path.is_file(), f"missing {path.relative_to(ROOT)}")
            self.assertGreater(path.stat().st_size, 0, f"empty {path.name}")

    def test_index_loads_local_assets_only(self):
        html = read(INDEX)
        self.assertIn('href="style.css"', html)
        self.assertIn('src="wells.js"', html)


class NoExternalResources(unittest.TestCase):
    def test_no_external_urls_anywhere_in_web(self):
        for path in (INDEX, SCRIPT, STYLE):
            text = read(path)
            self.assertNotRegex(text, r"https?://", f"external URL in {path.name}")
            self.assertNotRegex(text, r"""(?:src|href)\s*=\s*["']//""",
                                f"protocol-relative URL in {path.name}")
            self.assertNotRegex(text, r"@import", f"CSS import in {path.name}")
            self.assertNotRegex(text, r"url\(\s*['\"]?https?:",
                                f"external CSS url() in {path.name}")


class HonestLabel(unittest.TestCase):
    def test_in_browser_simulation_label_present(self):
        html = read(INDEX).lower()
        self.assertIn("in-browser simulation", html)
        # The label must say the numbers are simulated, not measured.
        self.assertIn("simulated, not measured", html)


class ControlsPresent(unittest.TestCase):
    def test_canvas_and_loading_state(self):
        html = read(INDEX)
        self.assertRegex(html, r"<canvas[^>]+id=\"stage\"")
        self.assertIn('id="loading"', html)
        self.assertIn("Loading simulation", html)

    def test_policy_toggle_controls(self):
        html = read(INDEX)
        for policy in ("static", "greedy", "gravity"):
            self.assertIn(f'id="policy-{policy}"', html)
            self.assertIn(f'data-policy="{policy}"', html)

    def test_run_controls(self):
        html = read(INDEX)
        for control_id in ("play-pause", "step", "reset", "shift-heavy"):
            self.assertIn(f'id="{control_id}"', html)
        self.assertIn("Shift heavy dataset", html)

    def test_live_counters(self):
        html = read(INDEX)
        for counter_id in ("count-tick", "count-total", "count-migrations",
                           "count-thrash", "count-concentration"):
            self.assertIn(f'id="{counter_id}"', html)

    def test_status_in_words_region(self):
        html = read(INDEX)
        self.assertRegex(html, r'id="status"[^>]*aria-live="polite"')


class ContractRulesMirrored(unittest.TestCase):
    """The JS must mirror the contract constants, not invent new physics."""

    def setUp(self):
        self.js = read(SCRIPT)

    def test_world_shape(self):
        # 12 nodes, 6 datasets, 24 services.
        self.assertRegex(self.js, r"cols = 4, rows = 3")
        self.assertRegex(self.js, r"i < 24")
        self.assertIn("masses = [18,", self.js)  # one heavy dataset first

    def test_policy_constants(self):
        self.assertRegex(self.js, r"MIGRATION_RATE = 10\.0")
        self.assertRegex(self.js, r"HORIZON = 50")
        self.assertRegex(self.js, r"HYSTERESIS = 1\.5")
        self.assertRegex(self.js, r"COOLDOWN = 20")
        self.assertRegex(self.js, r"THRASH_WINDOW = 30")

    def test_all_three_policies_implemented(self):
        for policy in ("static", "greedy", "gravity"):
            self.assertIn(f"'{policy}'", self.js)

    def test_well_radius_proportional_to_mass(self):
        self.assertRegex(self.js, r"ds\.mass \* 0\.62")

    def test_reduced_motion_and_keyboard_support(self):
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("prefers-reduced-motion", read(STYLE))
        self.assertRegex(self.js, r"addEventListener\('keydown'")

    def test_no_network_calls(self):
        for banned in ("fetch(", "XMLHttpRequest", "WebSocket"):
            self.assertNotIn(banned, self.js)


if __name__ == "__main__":
    unittest.main()
