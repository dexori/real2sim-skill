# SPDX-License-Identifier: Apache-2.0
"""Black-box checks against the same command that a user runs."""

import csv
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/real2sim-debug/scripts/audit.py"
EX = ROOT / "examples"


class AuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), *map(str, args)],
            cwd=self.tmp,
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        if code == 2:
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
            return
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def table(self, name, change):
        with (EX / name).open() as f:
            records = list(csv.DictReader(f))
        change(records)
        path = self.tmp / name
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
        return path

    def document(self, obj):
        path = self.tmp / "input.json"
        path.write_text(json.dumps(obj))
        return path

    def test_surface_separates_missing_hits_and_unsampled_positions(self):
        result = self.cli("surface", EX / "surface.csv", "--tol-mm", 5)
        ch = result["channels"]
        self.assertEqual(ch["visual"]["missing"], 2)
        self.assertEqual(ch["visual"]["within"], 3)
        self.assertEqual(ch["ray"]["within"], 5)
        self.assertEqual(ch["contact"]["outside"], 3)
        self.assertEqual(ch["contact"]["missing"], 0)
        self.assertEqual(ch["contact"]["skipped"], 2)
        self.assertEqual(ch["contact"]["worst"]["point_id"], "west")
        self.assertEqual(result["contact_minus_ray_mm"]["n"], 3)
        self.assertAlmostEqual(result["contact_minus_ray_mm"]["p50"], 8)

    def test_surface_no_contact_is_unknown(self):
        def remove_contacts(rows):
            for row in rows:
                row.update(contact_z_m="")

        p = self.table("surface.csv", remove_contacts)
        result = self.cli("surface", p)
        contact = result["channels"]["contact"]
        self.assertIsNone(result["contact_minus_ray_mm"])
        self.assertIsNone(contact["absolute_mm"])
        self.assertIsNone(contact["worst"])
        self.assertEqual(contact["missing"], 5)

    def test_surface_tolerance_boundary_and_unique_ids(self):
        r = self.cli("surface", EX / "surface.csv", "--tol-mm", 1)
        self.assertEqual(r["channels"]["ray"]["within"], 5)
        p = self.table("surface.csv", lambda rows: rows.append(rows[0]))
        self.cli("surface", p, code=2)

    def test_constant_offset_cancels_only_in_motion(self):
        r = self.cli("replay", EX / "replay.csv", "--steps", 2, "--tol-mm", 5)
        self.assertEqual(r["initial_offset_mm"], [0, 0, 12])
        self.assertEqual(r["first_above"]["frame"], 0)
        self.assertEqual(r["position_mm"]["p95"], 12)
        self.assertEqual(r["motion_residual_mm"]["n"], 3)
        self.assertEqual(r["motion_residual_mm"]["max"], 0)
        self.assertEqual(r["rotation_deg"]["max"], 0)
        self.assertAlmostEqual(r["window_ms"]["p50"], 100)

    def test_motion_uses_vector_not_difference_of_norms(self):
        def change(rows):
            rows[-1].update(sim_z_m="-0.012", sim_qw="0", sim_qx="2", t_s="0.24")

        r = self.cli("replay", self.table("replay.csv", change), "--steps", 1, "--tol-mm", 12)
        self.assertIsNone(r["first_above"])
        self.assertEqual(r["motion_residual_mm"]["max"], 24)
        self.assertAlmostEqual(r["window_ms"]["max"], 90)
        self.assertAlmostEqual(r["rotation_deg"]["max"], 180)
        self.assertEqual(r["max_quaternion_norm_error"], 1)

    def test_replay_rejects_bad_traces(self):
        for changes in [
            dict(real_qw=0),
            dict(real_x_m="NaN"),
            dict(t_s="0.0"),
            dict(sim_z_m="inf"),
        ]:
            with self.subTest(changes=changes):
                path = self.table("replay.csv", lambda rows, patch=changes: rows[1].update(patch))
                self.cli("replay", path, "--steps", 1, code=2)
        for h in [0, -1, 5]:
            self.cli("replay", EX / "replay.csv", "--steps", h, code=2)

    def test_partial_rotation_and_multiple_episodes(self):
        def drop(rows):
            for row in rows:
                row.pop("real_qw")

        self.cli("replay", self.table("replay.csv", drop), "--steps", 1, code=2)

        def mix(rows):
            for i, row in enumerate(rows):
                row.update(episode_id=str(i // 3))

        self.cli("replay", self.table("replay.csv", mix), "--steps", 1, code=2)

    def test_three_distinct_command_frames_and_feedback(self):
        r = self.cli("grasp", EX / "grasp.csv", "--hold", 3, "--max-dt-s", 0.05)
        self.assertEqual(
            [r[k]["frame"] for k in ("first", "sustained_start", "confirmed", "half_feedback")],
            [1, 3, 5, 6],
        )
        self.assertEqual(r["sustained_start"]["dz_mm"], 32)
        self.assertEqual(r["confirmed"]["dz_mm"], 16)
        self.assertAlmostEqual(r["sustained_start"]["speed_m_s"], math.hypot(0.006, 0.018) / 0.05)

    def test_incomplete_streak_is_not_confirmation(self):
        r = self.cli("grasp", EX / "grasp.csv", "--hold", 6)
        self.assertIsNone(r["confirmed"])
        self.assertIsNone(r["sustained_start"])
        self.assertEqual(r["first"]["frame"], 1)

    def test_empty_command_and_missing_feedback(self):
        def no_close(rows):
            for row in rows:
                row.pop("closure")
                row.update(close_cmd="0")

        r = self.cli("grasp", self.table("grasp.csv", no_close), "--hold", 1)
        for key in ("first", "sustained_start", "confirmed", "half_feedback"):
            self.assertIsNone(r[key])
        self.assertFalse(r["feedback_available"])
        self.assertAlmostEqual(r["closest_until_first"]["dz_mm"], 14)

    def test_first_frame_has_no_speed(self):
        p = self.table("grasp.csv", lambda rows: rows[0].update(close_cmd="1"))
        r = self.cli("grasp", p, "--hold", 1)
        self.assertTrue(r["starts_closed"])
        self.assertEqual(r["first"], r["confirmed"])
        self.assertIsNone(r["first"]["speed_m_s"])

    def test_gap_and_bad_binary_fields(self):
        self.cli("grasp", EX / "grasp.csv", "--hold", 3, "--max-dt-s", 0.04, code=2)
        for changes in [dict(closure="1.2"), dict(close_cmd="0.8")]:
            p = self.table("grasp.csv", lambda rows, patch=changes: rows[1].update(patch))
            self.cli("grasp", p, "--hold", 3, code=2)

    def test_narrow_active_and_constant_dimensions(self):
        r = self.cli(
            "norm",
            EX / "norm_stats.json",
            "--samples",
            EX / "samples.json",
            "--eps",
            1e-6,
            "--min-width",
            1e-5,
        )
        s = r["features"]["state"]
        self.assertEqual(s["zero_dims"], [1, 2])
        self.assertEqual(s["narrow_dims"], [3])
        self.assertEqual(s["changed_zero_dims"], [1])
        self.assertAlmostEqual(s["peak_abs_normalized"][1], 3999)
        self.assertEqual(r["features"]["actions"]["zero_dims"], [])

    def test_stats_alone_are_not_measured_inputs(self):
        p = self.document({"state": {"q01": [-2], "q99": [-2]}})
        r = self.cli("norm", p)
        self.assertEqual(r["features"]["state"]["samples"], 0)
        self.assertNotIn("changed_zero_dims", r["features"]["state"])
        self.cli("norm", p, "--eps", 1e-6, code=2)

    def test_invalid_quantiles_and_samples(self):
        for lo, hi in [([0], [-1]), ([1], [1, 2]), ([], []), ([True], [1]), ([0], [float("nan")])]:
            self.cli("norm", self.document({"state": {"q01": lo, "q99": hi}}), code=2)
        for samples in [{"state": [[9]]}, {"extra": [[1]]}, {"state": []}]:
            self.cli("norm", EX / "norm_stats.json", "--samples", self.document(samples), code=2)

    def test_exact_policy_window_ignores_committed_and_padded_steps(self):
        r = self.cli("policy", EX / "policy.json")
        for k, n in dict(image=3, state=4, image_and_state=10, interaction=5).items():
            self.assertAlmostEqual(r["translation_rmse_mm"][k]["p50"], n)

    def test_policy_cancellation_is_computed_before_norm(self):
        a = dict(
            id="p",
            steps=1,
            rr=[[0, 0, 0]],
            sr=[[0.003, 0, 0]],
            rs=[[-0.004, 0, 0]],
            ss=[[-0.001, 0, 0]],
        )
        r = self.cli("policy", self.document([a]))
        self.assertAlmostEqual(r["translation_rmse_mm"]["interaction"]["max"], 0)

    def test_policy_rejects_truncation_and_duplicate_anchors(self):
        a = json.loads((EX / "policy.json").read_text())[0]
        for case in [[a, a], [dict(a, steps=5)], [dict(a, start=-1)], [dict(a, rr=[[0, 0, 0]])]]:
            self.cli("policy", self.document(case), code=2)

    def test_source_and_layout_are_different_claims(self):
        src = self.cli("split", EX / "split.csv")
        self.assertTrue(src["disjoint"])
        self.assertEqual(src["sources"], 4)
        both = self.cli("split", EX / "split.csv", "--by-layout", code=1)
        self.assertFalse(both["disjoint"])
        self.assertEqual(
            both["overlaps"], [dict(key="layout_id", value="L2", splits=["train", "valid"])]
        )

    def test_mirror_leak_and_duplicate_id(self):
        p = self.table("split.csv", lambda rows: rows[1].update(split="valid"))
        self.assertEqual(self.cli("split", p, code=1)["overlaps"][0]["value"], "source-1")
        p = self.table("split.csv", lambda rows: rows.append(rows[0]))
        self.cli("split", p, code=2)

    def test_only_one_split_is_inconclusive(self):
        def retain_train(rows):
            del rows[2:]

        p = self.table("split.csv", retain_train)
        self.assertIsNone(self.cli("split", p)["disjoint"])

    def test_paired_gains_losses_and_inactive_trigger(self):
        r = self.cli("compare", EX / "baseline.csv", EX / "candidate.csv")
        self.assertEqual(r["overall"]["gains"], 2)
        self.assertEqual(r["overall"]["losses"], 1)
        active = r["by_candidate_trigger"]["active"]
        self.assertEqual(active["n"], 2)
        self.assertEqual(active["baseline"]["success"], active["candidate"]["success"])
        self.assertEqual(active["candidate"]["first_failure"], {"carry": 1})
        self.assertEqual(
            [v["layout_id"] for v in r["changes"] if v["candidate_triggered"] == 0], ["L4"]
        )

    def test_pairing_fails_closed(self):
        for change in [
            lambda r: r.pop(),
            lambda r: r.append(r[0]),
            lambda r: r[-1].update(protocol="other"),
            lambda r: r[0].update(first_failure="grasp"),
            lambda r: r[2].update(success="unknown"),
        ]:
            self.cli("compare", EX / "baseline.csv", self.table("candidate.csv", change), code=2)

    def test_missing_input_and_ambiguous_headers(self):
        self.cli("grasp", self.tmp / "absent", "--hold", 2, code=2)
        p = self.tmp / "bad.csv"
        p.write_text("t_s,t_s\n0,1\n")
        self.cli("grasp", p, "--hold", 2, code=2)
        p.write_text('{"state":{"q01":[0],"q01":[1],"q99":[5]}}')
        self.cli("norm", p, code=2)


if __name__ == "__main__":
    unittest.main()
