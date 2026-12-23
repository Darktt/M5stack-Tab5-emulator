"""Synchronous, one-shot deployment simulation over in-memory transports only."""

import base64
import hashlib
import secrets
from dataclasses import dataclass

from . import DeviceError, DeviceInfo, DeviceSession
from .usb_serial import SerialTab5
from .wifi import WifiTab5


TARGETS = {"arduino_flash": "firmware.bin", "micropython_upload": "main.py"}
MAX_BYTES = 1024 * 1024
CHUNK = 1024


@dataclass(frozen=True)
class Deployment:
    device: DeviceInfo
    operation: str
    target: str
    size: int
    sha256: str


class DeploymentError(DeviceError):
    def __init__(self, stage, reason, *, outcome_unknown=False):
        super().__init__(reason)
        self.stage = stage
        self.outcome_unknown = outcome_unknown


def simulate_deployment(session: DeviceSession, operation: str, payload: bytes, *, approve=None):
    """The caller supplies a trusted decision callback, never a reusable grant."""
    stage = "validate"
    sent_finish = False
    try:
        if not isinstance(operation, str) or operation not in TARGETS:
            raise DeviceError("unsupported")
        if type(payload) is not bytes or not 0 < len(payload) <= MAX_BYTES:
            raise DeviceError("invalid_payload")
        if operation == "micropython_upload":
            try:
                payload.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise DeviceError("invalid_payload") from exc
            if b"\0" in payload:
                raise DeviceError("invalid_payload")

        stage = "select"
        device = session._current()
        if type(device) not in (SerialTab5, WifiTab5):
            raise DeviceError("unsupported")
        selection = session._selection
        plan = Deployment(device.info, operation, TARGETS[operation], len(payload),
                          hashlib.sha256(payload).hexdigest())

        def exchange(op, **fields):
            def send(current):
                nonlocal sent_finish
                if current is not device or session._selection is not selection:
                    raise DeviceError("selection_changed")
                if op == "finish":
                    sent_finish = True
                try:
                    return current._request(op, **fields)
                except TimeoutError as exc:
                    raise DeviceError("timeout") from exc

            result = session._query(send)
            if session._selection is not selection:
                raise DeviceError("selection_changed")
            return result

        def identify():
            capabilities = exchange("identify")
            if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
                raise DeviceError("invalid_response")
            if operation not in capabilities:
                raise DeviceError("unsupported")

        stage = "identify"
        identify()
        stage = "authorize"
        if not callable(approve) or approve(plan) is not True:
            raise DeviceError("denied")
        stage = "recheck"
        identify()

        transfer = secrets.token_hex(12)

        def acknowledge(op, **fields):
            reply = exchange(op, transfer=transfer, **fields)
            if not isinstance(reply, dict) or reply.get("transfer") != transfer:
                raise DeviceError("invalid_response")
            if reply.get("error") in ("rejected", "write_failed", "verify_failed"):
                raise DeploymentError(stage, reply["error"])
            if "error" in reply:
                raise DeviceError("invalid_response")
            return reply

        stage = "begin"
        ready = acknowledge("begin", action=operation, target=plan.target,
                            size=plan.size, sha256=plan.sha256, device_id=plan.device.device_id)
        if ready.get("ready") is not True:
            raise DeviceError("invalid_response")
        stage = "transfer"
        for offset in range(0, plan.size, CHUNK):
            part = payload[offset:offset + CHUNK]
            ack = acknowledge("chunk", offset=offset, content=base64.b64encode(part).decode("ascii"))
            if type(ack.get("next")) is not int or ack["next"] != offset + len(part):
                raise DeviceError("invalid_response")
        stage = "verify"
        receipt = acknowledge("finish")
        if receipt.get("sha256") != plan.sha256 or receipt.get("target") != plan.target:
            raise DeviceError("verify_failed")
        return plan
    except DeploymentError:
        raise
    except DeviceError as exc:
        raise DeploymentError(stage, exc.reason, outcome_unknown=sent_finish) from exc
