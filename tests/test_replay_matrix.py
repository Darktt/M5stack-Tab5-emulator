"""Compare four independent offline runs of the same hardware scenario."""

import unittest
from unittest.mock import patch

from emulator.devices import DeviceSession
from emulator.devices.usb_serial import SerialDiscovery
from emulator.devices.wifi import WifiDiscovery
from tests.deployment_peer import Peer
from tests.device_replay import INITIAL, ArduinoBuild, MicroPythonCases, ReplayPeer, Scenario, replay


CASES = ("cpp/usb", "cpp/wifi", "py/usb", "py/wifi")
STAGES = ("deployment", "execution", "comparison")


# Expected outputs are independent of the programs and the simulated peer.
BOUNDARIES = (
    INITIAL,
    Scenario("below", 0, accel_x=0.499),
    Scenario("threshold", 0, accel_x=0.5),
    Scenario("above", 1, accel_x=0.501),
    Scenario("gpio_low", 0, g53=0, accel_x=0.501),
    Scenario("gpio_high", 1, accel_x=0.501),
    Scenario("origin", 1, x=0, y=0),
    Scenario("corner", 1, x=1279, y=719),
    Scenario("released", 0, pressed=False, x=1279, y=719),
    Scenario("pressed_again", 1, x=1279, y=719),
    Scenario("imu_min", 0, accel_x=-2, gyro=(-360, -360, -360)),
    Scenario("imu_max", 1, accel_x=2, gyro=(360, 360, 360)),
    Scenario("all_off", 0, g53=0, pressed=False, accel_x=0.5, x=0, y=0),
    Scenario("restored", 1),
)


def fields(readings):
    """Only compare telemetry, using the same field names as compare_hardware."""
    values = {}
    for direction, levels in readings["gpio"].items():
        for pin, level in levels.items():
            values[f"gpio.{direction}.{pin}"] = level
    for sensor, vector in readings["imu"].items():
        for axis, value in zip("xyz", vector):
            values[f"imu.{sensor}.{axis}"] = value
    touch = readings["touch"]
    values["touch.pressed"] = touch["pressed"]
    if touch["pressed"]:
        values.update({"touch.x": touch["x"], "touch.y": touch["y"]})
    return values


def compare_runs(reports):
    """Distinguish incomplete runs, reference mismatches and cross-run differences."""
    if set(reports) != set(CASES):
        raise ValueError("Expected all four replay cases")
    scenarios = {report["scenario"] for report in reports.values()}
    if len(scenarios) != 1:
        raise ValueError("Cannot compare results from different scenarios")
    stages = {}
    failures = {}
    differences = {}
    samples = {}
    for case in CASES:
        report = reports[case]
        stages[case] = {key: report[key] for key in STAGES}
        if report["comparison"] == "pending":
            failures[case] = (report["stage"], report["reason"])
            continue
        samples[case] = fields(report["readings"])
        for diff in report.get("differences", ()):
            delta = None
            if type(diff.actual) in (int, float) and type(diff.expected) in (int, float):
                delta = diff.actual - diff.expected
            differences.setdefault(case, {})[diff.field] = {
                "expected": diff.expected, "actual": diff.actual, "delta": delta,
            }

    # Never substitute zeros for unavailable runs, or use a majority as ground truth.
    divergent = {}
    for field in sorted(set().union(*samples.values())):
        observed = {case: values.get(field) for case, values in samples.items()}
        if len(set(observed.values())) > 1:
            divergent[field] = observed
    success = {"deployment": "verified", "execution": "completed", "comparison": "matched"}
    return {
        "scenario": scenarios.pop(),
        "passed": all(row == success for row in stages.values()) and not divergent and not differences,
        "stages": stages, "failures": failures, "differences": differences,
        "divergent": divergent,
    }


class ReplayMatrixTests(ArduinoBuild, unittest.TestCase):
    def setUp(self):
        # Keep the endpoints across scenarios; replay must still reselect and authorize.
        self.links = {case: self.make_link(case, index) for index, case in enumerate(CASES)}

    def make_link(self, case, index):
        language, link = case.split("/")
        fixture = self.fixture if language == "cpp" else MicroPythonCases.fixture
        peer = ReplayPeer(fixture)
        peer.generation = index
        other = Peer("other")
        if link == "usb":
            provider = SerialDiscovery(lambda: [other.port, peer.port])
        else:
            other.endpoint.address = ("192.0.2.2", 7000)
            provider = WifiDiscovery(lambda: [other.endpoint, peer.endpoint], clock=lambda: 0)
        return DeviceSession(provider), peer, other

    def run_cases(self, faults=None, *, scenario=INITIAL):
        reports = {}
        for case, (session, peer, other) in self.links.items():
            fixture = peer.fixture
            generation = peer.generation
            calls = len(peer.calls)
            fault = (faults or {}).get(case)
            peer.fail = ("finish", "lost_ack") if fault == "lost_ack" else None
            peer.fault = fault

            def approve_deploy(plan):
                return (plan.device.device_id == peer.serial and plan.operation == fixture.operation
                        and plan.target == fixture.target and fault != "deny_deploy")

            def approve_logs(stream):
                return (stream.device.device_id == peer.serial and stream.language == fixture.language
                        and fault != "deny_logs")

            reports[case] = replay(session, peer, approve_deploy=approve_deploy,
                                   approve_logs=approve_logs, include_readings=True, scenario=scenario)
            self.assertEqual(session.status()["state"], "disconnected", case)
            self.assertFalse(other.calls, case)
            if fault == "lost_ack":
                self.assertEqual(peer.calls[calls:].count("finish"), 1)
                self.assertEqual(peer.calls[-1], "finish")
                self.assertEqual(peer.generation, generation)
        return reports

    def test_boundary_sequence_and_restore(self):
        seen = {case: set() for case in CASES}
        baseline = {}
        for scenario in BOUNDARIES:
            with self.subTest(scenario=scenario.name):
                reports = self.run_cases(scenario=scenario)
                result = compare_runs(reports)
                self.assertEqual(result["scenario"], scenario.name)
                self.assertTrue(result["passed"], result)
                for case, report in reports.items():
                    self.assertNotIn(report["run_id"], seen[case], case)
                    seen[case].add(report["run_id"])
                    values = fields(report["readings"])
                    self.assertEqual(values["gpio.inputs.53"], scenario.g53, case)
                    self.assertEqual(values["gpio.outputs.54"], scenario.expected_g54, case)
                    self.assertEqual(values["imu.accel_g.x"], scenario.accel_x, case)
                    self.assertEqual(values["touch.pressed"], scenario.pressed, case)
                    if not scenario.pressed:
                        self.assertNotIn("touch.x", values)
                        self.assertNotIn("touch.y", values)
                    if scenario.name == "initial":
                        baseline[case] = values
                    elif scenario.name == "restored":
                        self.assertEqual(values, baseline[case], case)
        for case, (_, peer, _) in self.links.items():
            self.assertEqual(len(seen[case]), len(BOUNDARIES), case)
            self.assertEqual(peer.calls.count("serial_logs"), 2 * len(BOUNDARIES), case)
            self.assertEqual(peer.calls.count("read"), 3 * len(BOUNDARIES), case)

    def test_mixed_scenarios_rejected_even_with_identical_values(self):
        reports = self.run_cases()
        restored = self.run_cases(scenario=Scenario("restored", 1))
        reports["py/wifi"] = restored["py/wifi"]
        with self.assertRaisesRegex(ValueError, "different scenarios"):
            compare_runs(reports)

    def test_stale_data_and_denials_do_not_follow_into_recovery(self):
        self.assertTrue(compare_runs(self.run_cases())["passed"])
        faults = {"cpp/usb": "old_log", "cpp/wifi": "old_sample",
                  "py/usb": "deny_deploy", "py/wifi": "deny_logs"}
        reports = self.run_cases(faults, scenario=Scenario("low", 0, g53=0))
        result = compare_runs(reports)
        self.assertEqual(result["failures"], {
            "cpp/usb": ("monitor", "run_changed"),
            "cpp/wifi": ("hardware.imu", "run_changed"),
            "py/usb": ("deployment.authorize", "denied"),
            "py/wifi": ("monitor", "denied"),
        })
        for report in reports.values():
            self.assertNotIn("readings", report)
        recovery = self.run_cases(scenario=Scenario("released", 0, pressed=False))
        self.assertTrue(compare_runs(recovery)["passed"])
        for report in recovery.values():
            self.assertEqual(report["readings"]["gpio"]["outputs"]["54"], 0)

    def test_previous_log_content_with_current_run_id(self):
        self.run_cases()
        peer = self.links["py/usb"][1]
        previous = peer.log.read(peer.log.run_id, 0)["lines"]
        original = peer.process

        def stale_lines(request):
            data = original(request)
            if request["op"] == "serial_logs" and not request["after"]:
                data["lines"] = previous
            return data

        with patch.object(peer, "process", stale_lines):
            reports = self.run_cases(scenario=Scenario("threshold", 0, accel_x=0.5))
        result = compare_runs(reports)
        self.assertEqual(result["failures"], {"py/usb": ("monitor", "unexpected_sample")})
        self.assertNotIn("readings", reports["py/usb"])
        self.assertFalse(result["divergent"])

    def test_wrong_output_localized_to_scenario_and_link(self):
        self.run_cases()
        peer = self.links["cpp/wifi"][1]
        previous = peer.channels["gpio"]["outputs"].copy()
        original = peer.process

        def stale_output(request):
            data = original(request)
            if request.get("channel") == "gpio":
                data["outputs"] = previous
            return data

        with patch.object(peer, "process", stale_output):
            reports = self.run_cases(scenario=Scenario("threshold", 0, accel_x=0.5))
        result = compare_runs(reports)
        self.assertEqual(result["scenario"], "threshold")
        self.assertEqual(result["differences"], {
            "cpp/wifi": {"gpio.outputs.54": {"expected": 0, "actual": 1, "delta": 1}},
        })
        self.assertEqual(reports["cpp/wifi"]["reason"], "mismatch")
        self.assertFalse(result["passed"])

    def test_same_results_despite_distinct_run_ids(self):
        reports = self.run_cases()
        self.assertEqual(len({row["run_id"] for row in reports.values()}), 4)
        result = compare_runs(reports)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["failures"], {})
        self.assertEqual(result["divergent"], {})
        self.assertEqual(result["differences"], {})

    def test_locate_single_touch_difference_in_each_combination(self):
        for target in CASES:
            with self.subTest(target=target):
                result = compare_runs(self.run_cases({target: "mismatch"}))
                self.assertFalse(result["passed"])
                self.assertEqual(result["failures"], {})
                self.assertEqual(result["differences"], {
                    target: {"touch.x": {"expected": 640, "actual": 641, "delta": 1}},
                })
                self.assertEqual(result["divergent"], {
                    "touch.x": {case: 641 if case == target else 640 for case in CASES},
                })

    def test_shared_error_cannot_pass_by_consensus(self):
        result = compare_runs(self.run_cases(dict.fromkeys(CASES, "mismatch")))
        self.assertFalse(result["passed"])
        self.assertFalse(result["divergent"])
        self.assertEqual(set(result["differences"]), set(CASES))

    def test_compare_actual_values_even_if_all_stages_match(self):
        reports = self.run_cases()
        # Exercise the comparator independently of the per-run reference checks.
        values = reports["cpp/wifi"]["readings"]
        values["gpio"]["outputs"].pop("54")
        values["imu"]["gyro_dps"][2] = -29
        result = compare_runs(reports)
        self.assertFalse(result["passed"])
        self.assertEqual(set(result["divergent"]), {"gpio.outputs.54", "imu.gyro_dps.z"})
        self.assertIsNone(result["divergent"]["gpio.outputs.54"]["cpp/wifi"])
        self.assertEqual(result["divergent"]["imu.gyro_dps.z"]["cpp/wifi"], -29)

    def test_unknown_deployment_not_reported_as_mismatch(self):
        result = compare_runs(self.run_cases({"py/wifi": "lost_ack"}))
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"], {"py/wifi": ("deployment.verify", "timeout")})
        for case in ("cpp/usb", "cpp/wifi", "py/usb"):
            self.assertEqual(result["stages"][case]["comparison"], "matched")
        self.assertEqual(result["stages"]["py/wifi"], {
            "deployment": "unknown", "execution": "pending", "comparison": "pending",
        })
        self.assertFalse(result["differences"])
        self.assertFalse(result["divergent"])

    def test_authorization_execution_and_disconnect_failures(self):
        result = compare_runs(self.run_cases({
            "cpp/usb": "deny_deploy", "cpp/wifi": "deny_logs",
            "py/usb": "runtime", "py/wifi": "unplug",
        }))
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"], {
            "cpp/usb": ("deployment.authorize", "denied"),
            "cpp/wifi": ("monitor", "denied"),
            "py/usb": ("monitor", "runtime_failed"),
            "py/wifi": ("hardware.imu", "disconnected"),
        })
        self.assertFalse(result["differences"])
        self.assertFalse(result["divergent"])

    def test_exclude_incomplete_samples_from_differences(self):
        result = compare_runs(self.run_cases({"cpp/usb": "mixed", "py/wifi": "mismatch"}))
        self.assertEqual(result["failures"], {"cpp/usb": ("hardware.imu", "state_changed")})
        self.assertNotIn("cpp/usb", result["divergent"]["touch.x"])
        self.assertEqual(set(result["differences"]), {"py/wifi"})

    def test_summary_excludes_raw_output_and_private_metadata(self):
        reports = self.run_cases()
        for row in reports.values():
            row.update(logs="private", source="private", session="private", payload="private")
        result = compare_runs(reports)
        self.assertNotIn("private", repr(result))
        self.assertEqual(set(result), {"scenario", "passed", "stages", "failures", "differences", "divergent"})

    def test_incomplete_matrix_rejected(self):
        with self.assertRaises(ValueError):
            compare_runs({"cpp/usb": {}})
