"""Compare four independent offline runs of the same fixed hardware scenario."""

import unittest

from emulator.devices import DeviceSession
from emulator.devices.usb_serial import SerialDiscovery
from emulator.devices.wifi import WifiDiscovery
from tests.deployment_peer import Peer
from tests.device_replay import ArduinoBuild, MicroPythonCases, ReplayPeer, replay


CASES = ("cpp/usb", "cpp/wifi", "py/usb", "py/wifi")
STAGES = ("deployment", "execution", "comparison")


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
        "passed": all(row == success for row in stages.values()) and not divergent and not differences,
        "stages": stages, "failures": failures, "differences": differences,
        "divergent": divergent,
    }


class ReplayMatrixTests(ArduinoBuild, unittest.TestCase):
    def run_cases(self, faults=None):
        reports = {}
        for index, case in enumerate(CASES):
            language, link = case.split("/")
            fixture = self.fixture if language == "cpp" else MicroPythonCases.fixture
            peer = ReplayPeer(fixture)
            # Make the run IDs and sample revisions deliberately different.
            peer.generation = index
            other = Peer("other")
            if link == "usb":
                provider = SerialDiscovery(lambda: [other.port, peer.port])
            else:
                other.endpoint.address = ("192.0.2.2", 7000)
                provider = WifiDiscovery(lambda: [other.endpoint, peer.endpoint], clock=lambda: 0)
            session = DeviceSession(provider)
            fault = (faults or {}).get(case)
            if fault == "lost_ack":
                peer.fail = ("finish", "lost_ack")
            else:
                peer.fault = fault

            def approve_deploy(plan):
                return (plan.device.device_id == peer.serial and plan.operation == fixture.operation
                        and plan.target == fixture.target and fault != "deny_deploy")

            def approve_logs(stream):
                return (stream.device.device_id == peer.serial and stream.language == language
                        and fault != "deny_logs")

            reports[case] = replay(session, peer, approve_deploy=approve_deploy,
                                   approve_logs=approve_logs, include_readings=True)
            self.assertEqual(session.status()["state"], "disconnected", case)
            self.assertFalse(other.calls, case)
            if fault == "lost_ack":
                self.assertEqual(peer.calls.count("finish"), 1)
                self.assertEqual(peer.calls[-1], "finish")
                self.assertEqual(peer.generation, index)
        return reports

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
        self.assertEqual(set(result), {"passed", "stages", "failures", "differences", "divergent"})

    def test_incomplete_matrix_rejected(self):
        with self.assertRaises(ValueError):
            compare_runs({"cpp/usb": {}})
