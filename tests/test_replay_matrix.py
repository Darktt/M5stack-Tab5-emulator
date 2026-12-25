"""Compare four independent offline runs of the same hardware scenario."""

import hashlib
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from functools import wraps
from unittest.mock import patch

from emulator.devices import DeviceError, DeviceSession
from emulator.devices.confirmation import ConfirmOnce
from emulator.devices.deployment import Deployment, DeploymentError, simulate_deployment
from emulator.devices.operation_prompt import OperationPrompt, terminal_confirm
from emulator.devices.serial_monitor import SerialLog, SerialMonitor, Stream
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
    tolerances = None
    for case in CASES:
        report = reports[case]
        stages[case] = {key: report[key] for key in STAGES}
        if report["comparison"] == "pending":
            failures[case] = (report["stage"], report["reason"])
            continue
        # Only complete readings have passed compare_hardware's tolerance validation.
        if tolerances is None:
            tolerances = report["imu_tolerances"]
        elif tolerances != report["imu_tolerances"]:
            raise ValueError("Cannot compare results with different IMU tolerances")
        samples[case] = fields(report["readings"])
        for diff in report.get("differences", ()):
            delta = None
            if type(diff.actual) in (int, float) and type(diff.expected) in (int, float):
                delta = diff.actual - diff.expected
            differences.setdefault(case, {})[diff.field] = {
                "expected": diff.expected, "actual": diff.actual, "delta": delta,
            }
            if diff.field.startswith("imu."):
                differences[case][diff.field]["tolerance"] = diff.tolerance

    # Never substitute zeros for unavailable runs, or use a majority as ground truth.
    divergent = {}
    imu_spans = {}
    for field in sorted(set().union(*samples.values())):
        observed = {case: values.get(field) for case, values in samples.items()}
        if field.startswith("imu.") and None not in observed.values():
            # The extreme pair bounds every pairwise absolute difference.
            span = max(observed.values()) - min(observed.values())
            tolerance = tolerances[field.split(".")[1]]
            if span <= tolerance:
                continue
            imu_spans[field] = {"span": span, "tolerance": tolerance}
        if len(set(observed.values())) > 1:
            divergent[field] = observed
    success = {"deployment": "verified", "execution": "completed", "comparison": "matched"}
    return {
        "scenario": scenarios.pop(),
        "passed": all(row == success for row in stages.values()) and not divergent and not differences,
        "stages": stages, "failures": failures, "differences": differences,
        "divergent": divergent, "imu_spans": imu_spans,
    }


class MatrixLinks(ArduinoBuild):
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


class ReplayMatrixTests(MatrixLinks, unittest.TestCase):
    def run_cases(self, faults=None, *, scenario=INITIAL, accel_tol=0, gyro_tol=0):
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
                                   approve_logs=approve_logs, include_readings=True, scenario=scenario,
                                   accel_tol=accel_tol, gyro_tol=gyro_tol)
            self.assertEqual(session.status()["state"], "disconnected", case)
            self.assertFalse(other.calls, case)
            if fault == "lost_ack":
                self.assertEqual(peer.calls[calls:].count("finish"), 1)
                self.assertEqual(peer.calls[-1], "finish")
                self.assertEqual(peer.generation, generation)
        return reports

    def offset_runs(self, offsets, **options):
        """Perturb hardware telemetry after the fixture has produced its serial log."""
        by_peer = {self.links[case][1]: shifts for case, shifts in offsets.items()}
        start = ReplayPeer.start

        def start_with_offsets(peer, receipt, pins):
            run = start(peer, receipt, pins)
            for sensor, axis, delta in by_peer.get(peer, ()):
                peer.channels["imu"][sensor]["xyz".index(axis)] += delta
            return run

        with patch.object(ReplayPeer, "start", start_with_offsets):
            return compare_runs(self.run_cases(**options))

    def test_imu_signed_boundaries(self):
        # Binary fractions give an exact boundary for both signs and all six axes.
        for sensor, limit in (("accel_g", 0.125), ("gyro_dps", 0.5)):
            for sign in (-1, 1):
                for factor in (0.5, 1, 1.5):
                    delta = sign * factor * limit
                    with self.subTest(sensor=sensor, delta=delta):
                        offsets = {"py/wifi": [(sensor, axis, delta) for axis in "xyz"]}
                        result = self.offset_runs(offsets, accel_tol=0.125, gyro_tol=0.5)
                        self.assertEqual(result["passed"], factor <= 1, result)
                        if factor <= 1:
                            self.assertFalse(result["differences"])
                            self.assertFalse(result["divergent"])
                            continue
                        for axis in "xyz":
                            field = f"imu.{sensor}.{axis}"
                            diff = result["differences"]["py/wifi"][field]
                            self.assertEqual((diff["delta"], diff["tolerance"]), (delta, limit))
                            self.assertEqual(result["imu_spans"][field],
                                             {"span": abs(delta), "tolerance": limit})

    def test_opposing_offsets_can_fail_only_between_runs(self):
        for positive, span in ((0.0625, 0.125), (0.125, 0.1875)):
            result = self.offset_runs({
                "cpp/usb": [("accel_g", "x", -0.0625)],
                "py/wifi": [("accel_g", "x", positive)],
            }, accel_tol=0.125)
            self.assertTrue(all(row["comparison"] == "matched" for row in result["stages"].values()))
            self.assertFalse(result["differences"])
            self.assertEqual(result["passed"], span <= 0.125)
            if span > 0.125:
                self.assertEqual(result["imu_spans"], {
                    "imu.accel_g.x": {"span": span, "tolerance": 0.125},
                })
                self.assertEqual(result["divergent"], {"imu.accel_g.x": {
                    "cpp/usb": 0.6875, "cpp/wifi": 0.75, "py/usb": 0.75, "py/wifi": 0.875,
                }})

    def test_tolerance_cannot_mask_disconnect(self):
        result = self.offset_runs({"cpp/usb": [("gyro_dps", "y", 0.5)]},
                                  faults={"py/wifi": "unplug"}, gyro_tol=0.5)
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"], {"py/wifi": ("hardware.imu", "disconnected")})
        self.assertFalse(result["differences"])
        self.assertFalse(result["divergent"])
        self.assertFalse(result["imu_spans"])

    def test_common_gyro_bias_fails_reference_only(self):
        result = self.offset_runs(dict.fromkeys(CASES, [("gyro_dps", "z", -0.75)]), gyro_tol=0.5)
        self.assertFalse(result["passed"])
        self.assertFalse(result["divergent"])
        self.assertFalse(result["imu_spans"])
        for case in CASES:
            self.assertEqual(result["differences"][case], {"imu.gyro_dps.z": {
                "expected": -30, "actual": -30.75, "delta": -0.75, "tolerance": 0.5,
            }})

    def test_imu_limits_are_independent_and_default_to_zero(self):
        offsets = {"cpp/wifi": [("accel_g", "z", 0.0625)], "py/usb": [("gyro_dps", "y", -0.25)]}
        for options, unexpected in (({}, set(offsets)), ({"accel_tol": 1}, {"py/usb"}),
                                    ({"gyro_tol": 1}, {"cpp/wifi"})):
            result = self.offset_runs(offsets, **options)
            self.assertFalse(result["passed"])
            self.assertEqual(set(result["differences"]), unexpected)
            self.assertEqual(len(result["imu_spans"]), len(unexpected))

    def test_mixed_tolerances_rejected(self):
        reports = self.run_cases(accel_tol=0.125)
        reports["cpp/usb"] = self.run_cases()["cpp/usb"]
        with self.assertRaisesRegex(ValueError, "different IMU tolerances"):
            compare_runs(reports)

    def test_invalid_tolerance_is_not_a_reading_mismatch(self):
        result = compare_runs(self.run_cases(gyro_tol=-1))
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"], dict.fromkeys(CASES, ("hardware.imu", "invalid_tolerance")))
        self.assertFalse(result["differences"])
        self.assertFalse(result["divergent"])

    def test_tolerance_keeps_threshold_gpio_and_touch_exact(self):
        scenario = Scenario("threshold", 0, accel_x=0.5)
        result = self.offset_runs({"py/usb": [("accel_g", "x", 0.125)]},
                                  scenario=scenario, accel_tol=0.125)
        self.assertTrue(result["passed"], result)
        peer = self.links["cpp/wifi"][1]
        original = peer.process

        def wrong_level(request):
            data = original(request)
            if request.get("channel") == "gpio":
                data["outputs"] = {"54": 1}
            return data

        with patch.object(peer, "process", wrong_level):
            reports = self.run_cases({"py/usb": "mismatch"}, scenario=scenario, accel_tol=2, gyro_tol=2)
        result = compare_runs(reports)
        self.assertFalse(result["passed"])
        self.assertEqual(set(result["divergent"]), {"gpio.outputs.54", "touch.x"})
        self.assertEqual(result["differences"]["cpp/wifi"]["gpio.outputs.54"]["delta"], 1)
        self.assertEqual(result["differences"]["py/usb"]["touch.x"]["delta"], 1)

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
        self.assertEqual(set(result), {"scenario", "passed", "stages", "failures", "differences", "divergent",
                                       "imu_spans"})

    def test_incomplete_matrix_rejected(self):
        with self.assertRaises(ValueError):
            compare_runs({"cpp/usb": {}})


def each_link(test):
    """Every rejected operation must allow a fresh deployment and log confirmation."""
    @wraps(test)
    def run(self):
        for case, (session, peer, other) in self.links.items():
            with self.subTest(case=case):
                self.session, self.peer, self.other = session, peer, other
                self.case = case
                self.fixture = peer.fixture
                self.device = session.select(peer.serial)
                try:
                    test(self)
                    session.select(peer.serial)
                    stream = self.start_run()
                    with closing(self.open_logs(self.confirm(stream))) as monitor:
                        first, last = monitor.read(), monitor.read()
                        self.assertEqual(first.stream, stream)
                        self.assertEqual(first.lines[0], "start")
                        self.assertEqual(last.lines, ("done",))
                        self.assertTrue(last.eof)
                    self.assertFalse(other.files)
                    self.assertFalse(set(other.calls) - {"identify"})
                finally:
                    session.disconnect()
    return run


class OperationCases(MatrixLinks):
    def plan(self, payload):
        return Deployment(self.device, self.fixture.operation, self.fixture.target,
                          len(payload), hashlib.sha256(payload).hexdigest())

    def confirm(self, expected, decide=lambda request: True):
        return ConfirmOnce(self.session, expected, decide)

    def deploy(self, confirmation, payload=None):
        if payload is None:
            payload = self.fixture.payload
        return simulate_deployment(self.session, self.fixture.operation, payload, approve=confirmation)

    def start_run(self):
        plan = self.plan(self.fixture.payload)
        receipt = self.deploy(self.confirm(plan))
        self.assertEqual(receipt, plan)
        run = self.peer.start(receipt, INITIAL.pins)
        return Stream(self.device, run, self.fixture.language)

    def reconnect(self):
        # Replace the transport handle, preserving the device's serial and run.
        self.peer.port.connected = self.peer.endpoint.online = False
        self.assertEqual(self.session.status()["state"], "disconnected")
        self.peer.port = replace(self.peer.port, connected=True)
        self.peer.endpoint = replace(self.peer.endpoint, online=True)
        self.assertEqual(self.session.select(self.peer.serial), self.device)

    def open_logs(self, confirmation):
        return SerialMonitor(self.session, approve=confirmation)

    @contextmanager
    def blocked(self, reason):
        before = len(self.peer.calls)
        files = self.peer.files.copy()
        with self.assertRaises(DeviceError) as error:
            yield
        self.assertEqual(error.exception.reason, reason)
        if isinstance(error.exception, DeploymentError):
            self.assertEqual(error.exception.stage, "authorize")
            self.assertFalse(error.exception.outcome_unknown)
        self.assertFalse({"begin", "chunk", "finish", "serial_logs"} & set(self.peer.calls[before:]))
        self.assertEqual(self.peer.files, files)


class ConfirmationTests(OperationCases, unittest.TestCase):
    @each_link
    def test_decline_and_cancel_consume_confirmation(self):
        for decision in (False, None, 1):
            approval = self.confirm(self.plan(self.fixture.payload), lambda plan: decision)
            with self.blocked("denied"):
                self.deploy(approval)
            with self.blocked("confirmation_used"):
                self.deploy(approval)
        stream = self.start_run()
        logs = self.confirm(stream, lambda request: False)
        with self.blocked("denied"):
            self.open_logs(logs)
        with self.blocked("confirmation_used"):
            self.open_logs(logs)

    @each_link
    def test_same_size_new_content_needs_fresh_confirmation(self):
        payload = self.fixture.payload
        # Keep the Python edit in a comment. Never execute modified bytes.
        changed = payload[:3] + bytes([payload[3] ^ 1]) + payload[4:]
        old = self.confirm(self.plan(payload), lambda plan: self.fail("unexpected prompt"))
        with self.blocked("confirmation_changed"):
            self.deploy(old, changed)
        with self.blocked("confirmation_used"):
            self.deploy(old)
        updated = self.plan(changed)
        self.assertEqual(self.deploy(self.confirm(updated), changed), updated)
        self.assertEqual(self.peer.files[self.fixture.target], changed)

    @each_link
    def test_deployment_and_monitor_confirmations_cannot_be_exchanged(self):
        stream = self.start_run()
        with self.blocked("operation_changed"):
            self.deploy(self.confirm(stream))
        with self.blocked("operation_changed"):
            self.open_logs(self.confirm(self.plan(self.fixture.payload)))

    @each_link
    def test_success_cannot_be_reused_even_for_identical_request(self):
        approval = self.confirm(self.plan(self.fixture.payload))
        receipt = self.deploy(approval)
        with self.blocked("confirmation_used"):
            self.deploy(approval)
        run = self.peer.start(receipt, INITIAL.pins)
        logs = self.confirm(Stream(self.device, run, self.fixture.language))
        self.open_logs(logs).close()
        with self.blocked("confirmation_used"):
            self.open_logs(logs)

    @each_link
    def test_same_plan_on_another_transport_needs_own_confirmation(self):
        alternate, peer, _ = next(
            link for link in self.links.values()
            if link[1].fixture is self.fixture and link[0] is not self.session
        )
        try:
            self.assertEqual(alternate.select(peer.serial), self.device)
            confirmation = ConfirmOnce(alternate, self.plan(self.fixture.payload),
                                       lambda request: self.fail("wrong transport"))
            with self.blocked("selection_changed"):
                self.deploy(confirmation)
        finally:
            alternate.disconnect()

    @each_link
    def test_switch_target_during_decision(self):
        def switch(request):
            self.session.select(self.other.serial)
            return True

        with self.blocked("selection_changed"):
            self.deploy(self.confirm(self.plan(self.fixture.payload), switch))
        self.session.select(self.peer.serial)
        stream = self.start_run()
        with self.blocked("selection_changed"):
            self.open_logs(self.confirm(stream, switch))

    @each_link
    def test_reconnect_same_serial_invalidates_pending_and_open_access(self):
        stream = self.start_run()
        monitor = self.open_logs(self.confirm(stream))
        logs = self.confirm(stream)
        deployment = self.confirm(self.plan(self.fixture.payload))
        self.reconnect()
        with self.blocked("selection_changed"):
            self.deploy(deployment)
        with self.blocked("selection_changed"):
            self.open_logs(logs)
        with self.blocked("selection_changed"):
            monitor.read()
        with self.blocked("closed"):
            monitor.read()

    @each_link
    def test_new_run_invalidates_pending_and_open_monitor(self):
        stream = self.start_run()
        logs = self.confirm(stream)
        monitor = self.open_logs(self.confirm(stream))
        self.assertNotEqual(self.start_run().run_id, stream.run_id)
        with self.blocked("confirmation_changed"):
            self.open_logs(logs)
        # The old cursor sends its original run ID. The peer returns no new lines.
        with self.assertRaises(DeviceError) as error:
            monitor.read()
        self.assertEqual(error.exception.reason, "run_changed")
        with self.blocked("closed"):
            monitor.read()


class PromptTests(OperationCases, unittest.TestCase):
    def confirm(self, expected, decide=lambda text: True):
        return OperationPrompt(self.session, expected, decide)

    def header(self):
        transport = "USB Serial" if self.case.endswith("/usb") else "Wi-Fi"
        return f"模擬裝置操作確認\n通道　{transport}\n型號　M5Stack Tab5\n序號　fixture\n"

    @each_link
    def test_review_deployment_excludes_source_and_credentials(self):
        payload = b'# FAKE_KEY=private-test-value\nprint("secret payload")'
        plan = self.plan(payload)
        action = ("燒錄 Arduino C++ 韌體" if self.fixture.language == "cpp"
                  else "上傳 MicroPython 程式")
        expected = (self.header() + f"操作　{action}\n目標　{self.fixture.target}\n"
                    f"大小　{len(payload)} 位元組\nSHA-256　{hashlib.sha256(payload).hexdigest()}")
        prompt = self.confirm(plan, terminal_confirm)
        self.assertEqual(prompt.summary, expected)
        with patch("builtins.input", return_value="確認") as user:
            self.assertEqual(self.deploy(prompt, payload), plan)
            user.assert_called_once()
            self.assertEqual(user.call_args.args[0].splitlines()[:8], expected.splitlines())
            self.assertNotIn("private-test-value", user.call_args.args[0])
            with self.blocked("confirmation_used"):
                self.deploy(prompt, payload)
        self.assertEqual(self.peer.files[plan.target], payload)

    @each_link
    def test_review_logs_excludes_log_content_and_packet_metadata(self):
        stream = self.start_run()
        self.peer.log = SerialLog(stream.run_id, stream.language)
        self.peer.log.feed(b"FAKE_KEY=private-log-value\n")
        self.peer.log.finish()
        language = "Arduino C++" if stream.language == "cpp" else "MicroPython"
        expected = self.header() + f"操作　讀取序列日誌\n語言　{language}\n執行編號　{stream.run_id}"
        shown = []

        def review(text):
            self.assertNotIn("serial_logs", self.peer.calls)
            shown.append(text)
            return True

        prompt = self.confirm(stream, review)
        self.assertEqual(prompt.summary, expected)
        with closing(self.open_logs(prompt)) as monitor:
            self.assertEqual(monitor.read().lines, ("FAKE_KEY=private-log-value",))
        self.assertEqual(shown, [expected])

    @each_link
    def test_cancel_close_and_non_boolean_decisions(self):
        plan = self.plan(self.fixture.payload)
        stream = self.start_run()
        for request, perform in ((plan, self.deploy), (stream, self.open_logs)):
            for response in ("", "取消", "yes", EOFError(), KeyboardInterrupt()):
                prompt = self.confirm(request, terminal_confirm)
                with patch("builtins.input", side_effect=[response]) as user:
                    with self.blocked("denied"):
                        perform(prompt)
                    with self.blocked("confirmation_used"):
                        perform(prompt)
                    user.assert_called_once()
            for answer in (1, None, "確認"):
                with self.blocked("denied"):
                    perform(self.confirm(request, lambda text: answer))

    @each_link
    def test_changed_payload_requires_review_of_new_digest(self):
        payload = self.fixture.payload
        changed = payload[:3] + bytes([payload[3] ^ 1]) + payload[4:]
        old = self.confirm(self.plan(payload), lambda text: self.fail("stale prompt"))
        with self.blocked("confirmation_changed"):
            self.deploy(old, changed)
        with self.blocked("confirmation_used"):
            self.deploy(old)
        fresh = self.confirm(self.plan(changed))
        self.assertNotEqual(old.summary, fresh.summary)
        self.assertEqual(self.deploy(fresh, changed), self.plan(changed))

    @each_link
    def test_switch_while_prompt_visible(self):
        def switch(text):
            self.session.select(self.other.serial)
            return True

        stream = self.start_run()
        with self.blocked("selection_changed"):
            self.open_logs(self.confirm(stream, switch))
        self.session.select(self.peer.serial)
        with self.blocked("selection_changed"):
            self.deploy(self.confirm(self.plan(self.fixture.payload), switch))

    @each_link
    def test_identical_display_after_reconnect_needs_new_prompt(self):
        stream = self.start_run()
        plan = self.plan(self.fixture.payload)
        old = [self.confirm(request, lambda text: self.fail("stale prompt"))
               for request in (plan, stream)]
        self.reconnect()
        for prompt, request, perform in zip(old, (plan, stream), (self.deploy, self.open_logs)):
            self.assertEqual(prompt.summary, self.confirm(request).summary)
            with self.blocked("selection_changed"):
                perform(prompt)

    @each_link
    def test_restart_before_and_during_review(self):
        first = self.start_run()
        old = self.confirm(first, lambda text: self.fail("stale prompt"))
        current = self.start_run()
        with self.blocked("confirmation_changed"):
            self.open_logs(old)

        def restart(text):
            self.peer.start(self.plan(self.fixture.payload), INITIAL.pins)
            return True

        prompt = self.confirm(current, restart)
        with self.blocked("run_changed"):
            self.open_logs(prompt)
        with self.blocked("confirmation_used"):
            self.open_logs(prompt)
        fresh = Stream(self.device, self.peer.log.run_id, current.language)
        with closing(self.open_logs(self.confirm(fresh))) as monitor:
            self.assertEqual(monitor.read().stream, fresh)

    @each_link
    def test_reject_untrusted_summary_fields(self):
        plan = self.plan(self.fixture.payload)
        stream = self.start_run()
        for invalid in (replace(plan, target="private/path"), replace(plan, sha256="FAKE_KEY"),
                        replace(stream, run_id="run-1\n確認"), replace(stream, language="secret")):
            with self.blocked("invalid_summary"):
                self.confirm(invalid, lambda text: self.fail("invalid prompt"))
