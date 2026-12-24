"""In-memory deployment peer shared by the transport and replay tests."""

import base64
import hashlib
import json

from emulator.devices.usb_serial import SimulatedPort
from emulator.devices.wifi import SimulatedEndpoint


FLASH = "arduino_flash"
UPLOAD = "micropython_upload"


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
