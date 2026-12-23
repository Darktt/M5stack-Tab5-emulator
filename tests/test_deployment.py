"""Offline deployment transactions. The peer stores bytes, never executes them."""

import base64
import hashlib
import json
import unittest
from functools import wraps
from unittest.mock import Mock

from emulator.devices import DeviceSession
from emulator.devices.deployment import DeploymentError, simulate_deployment
from emulator.devices.usb_serial import SerialDiscovery, SimulatedPort
from emulator.devices.wifi import SimulatedEndpoint, WifiDiscovery


FLASH = "arduino_flash"
UPLOAD = "micropython_upload"
IMAGE = bytes(range(256)) * 9
SCRIPT = "print('測試')\n".encode() * 100
CASES = [(FLASH, IMAGE, "firmware.bin"), (UPLOAD, SCRIPT, "main.py")]


class Peer:
    def __init__(self, serial="A"):
        self.serial = serial
        self.model = "M5Stack Tab5"
        self.features = [FLASH, UPLOAD, "imu"]
        self.calls = []
        self.files = {}
        self.fail = None
        self.pending = None
        self.port = SimulatedPort(serial, lambda wire: [self.reply(wire) + b"\n"])
        self.endpoint = SimulatedEndpoint(
            serial, ("192.0.2.1", 7000), 60,
            lambda wire: (self.endpoint.address, self.reply(wire)),
        )

    def reply(self, wire):
        req = json.loads(wire)
        op = req["op"]
        self.calls.append(op)
        if self.fail == (op, "disconnect"):
            self.port.connected = self.endpoint.online = False
            raise ConnectionError()
        data = self.process(req)
        if self.fail == (op, "lost_ack"):
            raise TimeoutError()
        header = {k: req[k] for k in ("op", "version", "seq", "session") if k in req}
        return json.dumps(dict(header, serial=self.serial, model=self.model, data=data)).encode()

    def process(self, req):
        op = req["op"]
        if op == "identify":
            return self.features
        ack = {"transfer": req["transfer"]}
        if self.fail == (op, "reject"):
            return dict(ack, error="rejected")
        if op == "begin":
            if (req["device_id"] != self.serial or req["action"] not in self.features
                    or req["target"] != {FLASH: "firmware.bin", UPLOAD: "main.py"}[req["action"]]):
                return dict(ack, error="rejected")
            self.pending = req
            self.buffer = bytearray()
            return dict(ack, ready=True)
        if not self.pending or self.pending["transfer"] != req["transfer"]:
            return dict(ack, error="rejected")
        if op == "chunk":
            if self.fail == (op, "write") or len(self.buffer) != req["offset"]:
                return dict(ack, error="write_failed")
            self.buffer.extend(base64.b64decode(req["content"], validate=True))
            if self.fail == (op, "stale"):
                return {"transfer": "old", "next": len(self.buffer)}
            if self.fail == (op, "corrupt"):
                self.buffer[-1] ^= 1
            return dict(ack, next=len(self.buffer))
        if op != "finish":
            raise AssertionError(op)
        plan, self.pending = self.pending, None
        digest = hashlib.sha256(self.buffer).hexdigest()
        if len(self.buffer) != plan["size"] or digest != plan["sha256"]:
            return dict(ack, error="verify_failed")
        self.files[plan["target"]] = bytes(self.buffer)
        if self.fail == (op, "wrong_digest"):
            digest = "0" * 64
        return dict(ack, target=plan["target"], sha256=digest)


def all_transports_and_actions(test):
    @wraps(test)
    def run(self):
        for link in ("serial", "wifi"):
            for action, payload, target in CASES:
                with self.subTest(link=link, action=action):
                    self.peer = Peer()
                    if link == "serial":
                        provider = SerialDiscovery(lambda: [self.peer.port])
                    else:
                        provider = WifiDiscovery(lambda: [self.peer.endpoint], lambda: 0)
                    self.session = DeviceSession(provider)
                    self.session.select("A")
                    self.action, self.payload, self.target = action, payload, target
                    test(self)
    return run


class DeploymentTests(unittest.TestCase):

    def run_deploy(self, approve=None):
        return simulate_deployment(self.session, self.action, self.payload, approve=approve)

    def fails(self, stage, reason, approve=None, unknown=False):
        with self.assertRaises(DeploymentError) as caught:
            self.run_deploy(approve)
        error = caught.exception
        self.assertEqual((error.stage, error.reason, error.outcome_unknown), (stage, reason, unknown))

    @all_transports_and_actions
    def test_success_and_independent_approval(self):
        decision = Mock(return_value=True)
        plan = self.run_deploy(decision)
        decision.assert_called_once_with(plan)
        self.assertEqual(plan.device.device_id, "A")
        self.assertEqual((plan.operation, plan.target), (self.action, self.target))
        self.assertEqual(plan.sha256, hashlib.sha256(self.payload).hexdigest())
        self.assertEqual(self.peer.files, {self.target: self.payload})
        self.assertGreater(self.peer.calls.count("chunk"), 1)
        self.fails("authorize", "denied")
        self.action, self.payload = (FLASH, IMAGE) if self.action == UPLOAD else (UPLOAD, SCRIPT)
        self.fails("authorize", "denied")
        self.assertEqual(self.peer.calls.count("begin"), 1)

    @all_transports_and_actions
    def test_missing_or_denied_approval(self):
        for decision in (None, True, lambda plan: False, lambda plan: 1):
            self.fails("authorize", "denied", decision)
        self.assertEqual(set(self.peer.calls), {"identify"})
        self.assertFalse(self.peer.files)

    @all_transports_and_actions
    def test_wrong_identity_or_capability(self):
        decision = Mock(return_value=True)
        self.peer.features.remove(self.action)
        self.fails("identify", "unsupported", decision)
        self.peer.serial = "B"
        self.fails("identify", "disconnected", decision)
        self.fails("select", "disconnected", decision)
        decision.assert_not_called()
        self.assertNotIn("begin", self.peer.calls)

    @all_transports_and_actions
    def test_reselect_during_approval(self):
        def reselect(plan):
            self.session.select("A")
            return True

        self.fails("recheck", "selection_changed", reselect)
        self.assertEqual(self.peer.calls, ["identify"])

    @all_transports_and_actions
    def test_replacement_during_approval(self):
        original = self.peer

        def replace(plan):
            self.peer = Peer()
            return True

        self.fails("recheck", "disconnected", replace)
        self.assertEqual(original.calls, ["identify"])
        self.assertEqual(self.peer.calls, [])

    @all_transports_and_actions
    def test_recheck_model_and_capabilities(self):
        def revoke(plan):
            self.peer.features.remove(plan.operation)
            return True

        self.fails("recheck", "unsupported", revoke)
        self.peer.features.append(self.action)

        def change_model(plan):
            self.peer.model = "Other"
            return True

        self.fails("recheck", "disconnected", change_model)
        self.assertNotIn("begin", self.peer.calls)

    @all_transports_and_actions
    def test_rejection_write_failure_and_corruption(self):
        self.peer.files[self.target] = b"original"
        for op, failure, stage, reason in (
            ("begin", "reject", "begin", "rejected"),
            ("chunk", "write", "transfer", "write_failed"),
            ("chunk", "corrupt", "verify", "verify_failed"),
        ):
            self.peer.fail = op, failure
            self.fails(stage, reason, lambda plan: True)
            self.assertEqual(self.peer.files[self.target], b"original")

    @all_transports_and_actions
    def test_disconnect_stops_transfer(self):
        self.peer.fail = "chunk", "disconnect"
        self.fails("transfer", "disconnected", lambda plan: True)
        self.assertEqual(self.peer.calls, ["identify", "identify", "begin", "chunk"])
        self.assertFalse(self.peer.files)
        self.fails("select", "disconnected", lambda plan: True)

    @all_transports_and_actions
    def test_disconnect_during_finish_requires_reselection(self):
        self.peer.fail = "finish", "disconnect"
        self.fails("verify", "disconnected", lambda plan: True, unknown=True)
        self.assertEqual(self.session.status()["state"], "disconnected")
        self.assertEqual(self.peer.calls.count("finish"), 1)

    @all_transports_and_actions
    def test_lost_final_ack_is_indeterminate_and_never_retried(self):
        self.peer.fail = "finish", "lost_ack"
        self.fails("verify", "timeout", lambda plan: True, unknown=True)
        self.assertEqual(self.peer.files[self.target], self.payload)
        self.assertEqual(self.peer.calls.count("finish"), 1)

    @all_transports_and_actions
    def test_no_selection(self):
        self.session = DeviceSession(lambda: [])
        self.fails("select", "not_selected", lambda plan: True)
        self.assertEqual(self.peer.calls, [])

    @all_transports_and_actions
    def test_lost_chunk_ack_stops_before_finish(self):
        self.peer.fail = "chunk", "lost_ack"
        self.fails("transfer", "timeout", lambda plan: True)
        self.assertEqual(self.peer.calls.count("chunk"), 1)
        self.assertNotIn("finish", self.peer.calls)
        self.assertFalse(self.peer.files)

    @all_transports_and_actions
    def test_stale_transaction_and_bad_receipt(self):
        self.peer.fail = "chunk", "stale"
        self.fails("transfer", "invalid_response", lambda plan: True)
        self.assertFalse(self.peer.files)
        self.peer.fail = "finish", "wrong_digest"
        self.fails("verify", "verify_failed", lambda plan: True, unknown=True)

    @all_transports_and_actions
    def test_invalid_payload_before_contact(self):
        for value in (b"", b"x" * (1024 * 1024 + 1), bytearray(b"x")):
            self.payload = value
            self.fails("validate", "invalid_payload")
        if self.action == UPLOAD:
            self.payload = b"\xff"
            self.fails("validate", "invalid_payload")
        self.assertEqual(self.peer.calls, [])
