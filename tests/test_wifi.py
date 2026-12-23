"""Wi-Fi discovery and datagrams with a manual clock and in-memory peers."""

import json
import unittest

from emulator.devices import DeviceError, DeviceSession
from emulator.devices.wifi import MAX_DATAGRAM, SimulatedEndpoint, WifiDiscovery


class Peer:
    def __init__(self, serial, number):
        self.endpoint = SimulatedEndpoint(serial, (f"192.0.2.{number}", 7000), 30, self.reply)
        self.requests = []
        self.override = {}

    def reply(self, packet):
        request = json.loads(packet)
        self.requests.append(request)
        data = ["touch", "flash"] if request["op"] == "identify" else {"pressed": True}
        return self.endpoint.address, json.dumps({
            **request, "model": "M5Stack Tab5", "serial": self.endpoint.serial,
            "data": data, **self.override,
        }).encode()


class WifiTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.a, self.b = Peer("A", 1), Peer("B", 2)
        self.endpoints = [self.a.endpoint, self.b.endpoint]
        discovery = WifiDiscovery(lambda: self.endpoints, lambda: self.now)
        self.session = DeviceSession(discovery)

    def fails(self, reason, call, *args):
        with self.assertRaises(DeviceError) as caught:
            call(*args)
        self.assertEqual(caught.exception.reason, reason)

    def test_passive_discovery(self):
        self.endpoints.clear()
        self.assertEqual(self.session.discover(), ())
        for change in ({"serial": ""}, {"model": "Other"}, {"online": False},
                       {"address": ("example.invalid", 80)}, {"address": ("192.0.2.1", 0)},
                       {"address": ("224.0.0.1", 80)}, {"expires_at": 0}):
            peer = Peer("C", 3)
            vars(peer.endpoint).update(change)
            self.endpoints.append(peer.endpoint)
        self.endpoints.extend([self.a.endpoint, self.b.endpoint])
        self.assertEqual([d.device_id for d in self.session.discover()], ["A", "B"])
        self.fails("not_selected", self.session.capabilities)
        self.session.select("B")
        self.assertEqual(self.a.requests + self.b.requests, [])

    def test_duplicate_identity_and_address(self):
        self.session.select("A")
        self.endpoints.append(Peer("A", 3).endpoint)
        self.fails("invalid_device_id", self.session.discover)
        self.endpoints[-1] = Peer("C", 1).endpoint
        self.fails("ambiguous_endpoint", self.session.select, "A")
        self.assertEqual(self.a.requests + self.b.requests, [])

    def test_explicit_selection_and_read_only_capabilities(self):
        self.session.select("B")
        self.endpoints.reverse()
        self.assertEqual(self.session.capabilities(), {"touch"})
        self.fails("unsupported", self.session.read, "flash")
        self.assertEqual(self.session.read("touch"), {"pressed": True})
        identify, read = self.b.requests
        self.assertEqual((identify["version"], identify["op"], identify["seq"]), (1, "identify", 1))
        self.assertEqual((read["op"], read["seq"], read["channel"]), ("read", 2, "touch"))
        self.assertEqual(identify["session"], read["session"])
        self.assertEqual(self.a.requests, [])

    def test_wrong_identity_clears_selection(self):
        for override in ({"model": "Other"}, {"serial": "B"}):
            self.a.override = override
            self.session.select("A")
            self.fails("disconnected", self.session.read, "touch")
            self.fails("disconnected", self.session.capabilities)
        self.assertEqual([q["op"] for q in self.a.requests], ["identify", "identify"])
        self.assertEqual(self.b.requests, [])

    def test_invalid_reply_never_populates_capabilities(self):
        self.session.select("A")
        for override in ({"version": 2}, {"op": "read"}, {"seq": 0}, {"data": [1]}):
            self.a.override = override
            self.fails("invalid_response", self.session.capabilities)
        self.a.override = {}
        for bad in (b"\xff", b"x" * (MAX_DATAGRAM + 1), b"[]"):
            self.a.endpoint.respond = lambda packet: (self.a.endpoint.address, bad)
            self.fails("invalid_response", self.session.capabilities)
        self.a.endpoint.respond = lambda packet: (self.b.endpoint.address, self.a.reply(packet)[1])
        self.fails("invalid_response", self.session.capabilities)
        self.a.endpoint.respond = self.a.reply
        self.assertEqual(self.session.capabilities(), {"touch"})

    def test_lost_packet_does_not_automatically_retry(self):
        self.session.select("A")

        def drop(packet):
            self.a.reply(packet)
            return None

        self.a.endpoint.respond = drop
        self.fails("failed", self.session.capabilities)
        self.assertEqual(len(self.a.requests), 1)
        self.assertEqual(self.session.status()["state"], "connected")
        self.a.endpoint.respond = self.a.reply
        self.assertEqual(self.session.capabilities(), {"touch"})
        self.assertEqual(self.a.requests[-1]["seq"], 2)

    def test_renewal_and_expiry(self):
        self.session.select("A")
        self.session.capabilities()
        self.now = 29
        self.a.endpoint.expires_at = 60
        self.now = 30
        self.assertEqual(self.session.capabilities(), {"touch"})
        self.now = 60
        self.fails("disconnected", self.session.read, "touch")
        self.assertEqual(self.session.discover(), ())
        self.assertEqual(len(self.a.requests), 1)

    def test_address_change_requires_reselection(self):
        self.session.select("A")
        self.session.capabilities()
        self.a.endpoint.address = ("192.0.2.8", 7001)
        self.fails("disconnected", self.session.read, "touch")
        self.session.select("A")
        self.session.capabilities()
        self.assertEqual([q["op"] for q in self.a.requests], ["identify", "identify"])
        self.assertEqual(self.b.requests, [])

    def test_loss_during_identification(self):
        def offline(packet):
            self.a.endpoint.online = False
            return None

        self.a.endpoint.respond = offline
        self.session.select("A")
        self.fails("disconnected", self.session.capabilities)
        self.fails("disconnected", self.session.read, "touch")
        self.assertEqual(self.b.requests, [])

    def test_identity_change_invalidates_cached_channels(self):
        self.session.select("A")
        self.session.capabilities()
        self.a.override = {"serial": "B"}
        self.fails("disconnected", self.session.read, "touch")
        self.a.override = {}
        self.session.select("A")
        self.assertEqual(self.session.capabilities(), {"touch"})
        self.assertEqual([q["op"] for q in self.a.requests], ["identify", "read", "identify"])

    def test_expiry_during_read_discards_reply(self):
        self.session.select("A")
        self.session.capabilities()

        def expire(packet):
            self.now = self.a.endpoint.expires_at
            return self.a.reply(packet)

        self.a.endpoint.respond = expire
        self.fails("disconnected", self.session.read, "touch")
        self.assertEqual(self.session.status()["state"], "disconnected")

    def test_replacement_during_read_rejects_old_response(self):
        self.session.select("A")
        self.session.capabilities()
        replacement = Peer("A", 1)

        def replace(packet):
            self.endpoints[0] = replacement.endpoint
            return self.a.reply(packet)

        self.a.endpoint.respond = replace
        self.fails("disconnected", self.session.read, "touch")
        self.fails("disconnected", self.session.capabilities)
        self.assertEqual(replacement.requests + self.b.requests, [])
        self.session.select("A")
        # Same address, serial and sequence 1, but from the previous association.
        stale = self.a.reply(json.dumps(self.a.requests[0]).encode())
        replacement.endpoint.respond = lambda packet: stale
        self.fails("invalid_response", self.session.capabilities)
        replacement.endpoint.respond = replacement.reply
        self.assertEqual(self.session.read("touch"), {"pressed": True})
