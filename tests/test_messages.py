"""
Tests for message/messages.py and its integration with node.py and lobby.py.

Run from the project root:
    python -m unittest discover -s tests -p "test_*.py" -v
"""
import os
import socket
import sys
import threading
import time
import types
import unittest
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# verbose/verbose.py is still empty, so `import verbose` resolves to the bare folder and
# verbose.packet() / verbose.info() do not exist. Stub them for tests only.
import verbose  # noqa: E402
if not hasattr(verbose, "packet"):
    sys.modules["verbose"] = types.SimpleNamespace(packet=lambda *a, **k: None, info=lambda *a, **k: None)

from common.constants import Action, DisconnectReason, ErrorCode, Resource  # noqa: E402
from message import messages as M  # noqa: E402
from message.messages import (FRAMEKW, AgeEnd, BuildAnnounce, CardCommit, CardReveal, CostPaid, DirectMessage,  # noqa: E402
                              DiscardAnnounce, Disconnect, ErrorReport, FinalScore, GameEnd, GroupMessage,
                              HandPass, Hello, HelloAck, Int, LobbyLeave, LobbyPresence, LobbyStartAck,
                              LobbyStartVote, Message, PayloadError, Ping, Pong, ResourceBuy, ResourceOffer,
                              ResourcePurchase, ResourceQuery, RingConfirm, ScoreReport, SeedCommit, SeedReveal,
                              WonderSide, WonderStageAnnounce, deserialize, from_bytes, message, spec, to_bytes,
                              unregistered_types)
from protocol import MsgType, Packet, PeerInfo, Timing, encode  # noqa: E402

H64, N64, PEER_A, PEER_B, PEER_C = "ab" * 32, "cd" * 32, "a" * 32, "b" * 32, "c" * 32
SID = bytes(range(16))

SAMPLES = [
    LobbyPresence(lobby_peer_id=PEER_A, display_name="Ana", host="192.168.1.5", port=50001),
    LobbyLeave(lobby_peer_id=PEER_A),
    LobbyStartVote(participants=[PEER_A, PEER_B, PEER_C]),
    LobbyStartAck(participants_hash=H64, lobby_peer_id=PEER_A),
    LobbyStartAck(participants_hash=H64),
    Hello(), HelloAck(),
    SeedCommit(commitment=H64), SeedReveal(nonce=N64),
    RingConfirm(seat=2, wonder_board="Olympia", wonder_side="B"),
    CardCommit(age=1, turn=1, commitment=H64),
    CardReveal(age=1, turn=1, action="BUILD", nonce=N64, card_id="Clay Pit"),
    CardReveal(age=2, turn=3, action="WONDER_STAGE", nonce=N64),
    CardReveal(age=3, turn=6, action="DISCARD", nonce=N64),
    BuildAnnounce(age=1, turn=2, card_id="Aqueduct", cost_paid=CostPaid(coins=0, resources_bought=[])),
    BuildAnnounce(age=1, turn=2, card_id="Barracks", cost_paid=CostPaid(
        coins=3, resources_bought=[ResourcePurchase(from_seat=1, resource="ORE", qty=1)])),
    M.WonderStageAnnounce(age=2, turn=4, stage_index=1),
    DiscardAnnounce(age=3, turn=5),
    HandPass(age=1, turn=1, cards=["Clay Pit", "Clay Pit", "Lumber Yard"]),
    HandPass(age=1, turn=6, cards=[]),
    ResourceQuery(resource="WOOD", qty=2), ResourceOffer(resource="WOOD", qty_available=1, price_per_unit=2),
    ResourceBuy(resource="WOOD", qty=2, coins=4),
    AgeEnd(age=2, shields=5),
    ScoreReport(military=-1, treasury=2, wonder=3, civilian=4, scientific=5, commercial=6, guilds=7, total=26),
    GameEnd(winner_seat=1, final_scores=[FinalScore(seat=0, total=30, coins=4), FinalScore(seat=1, total=41, coins=0)]),
    ErrorReport(code="TIMEOUT", offending_peer=3, detail="no offer", incident_id="0123456789abcdef"),
    ErrorReport(code="SCORE_MISMATCH", offending_peer=3, detail="x"),
    Ping(sent_at_ms=123456), Pong(echo_sent_at_ms=123456),
    Disconnect(reason="USER_QUIT"), DirectMessage(text="hi"), GroupMessage(text="héllo 世界"),
]


class RegistryTests(unittest.TestCase):
    def test_every_wire_type_has_a_codec(self):
        self.assertEqual(unregistered_types(), [])

    def test_every_sample_round_trips_through_bytes(self):
        for msg in SAMPLES:
            with self.subTest(msg=msg):
                pkt, back = from_bytes(to_bytes(msg, SID, 7, seq=3, ack=2))
                self.assertEqual(back, msg)
                self.assertEqual((pkt.msg_type, pkt.sender, pkt.seq, pkt.ack), (msg.TYPE, 7, 3, 2))

    def test_every_msgtype_is_covered_by_a_sample(self):
        self.assertEqual({m.TYPE for m in SAMPLES}, set(MsgType))

    def test_duplicate_registration_is_refused(self):
        with self.assertRaises(ValueError):
            message(MsgType.PING)(type("Dup", (Message,), {}))


class FieldValidationTests(unittest.TestCase):
    def bad(self, msg_type, payload, fragment=""):
        with self.assertRaises(PayloadError) as cm:
            deserialize(msg_type, payload)
        self.assertIn(fragment, str(cm.exception))
        return cm.exception

    def test_missing_and_null_required_field(self):
        self.bad(MsgType.CARD_COMMIT, {"age": 1, "turn": 1}, "commitment")
        self.bad(MsgType.CARD_COMMIT, {"age": 1, "turn": 1, "commitment": None}, "commitment")

    def test_bool_float_and_string_are_not_integers(self):
        for v in (True, 1.0, "1", None):
            with self.subTest(v=v):
                self.bad(MsgType.CARD_COMMIT, {"age": v, "turn": 1, "commitment": H64})

    def test_ranges(self):
        self.bad(MsgType.CARD_COMMIT, {"age": 4, "turn": 1, "commitment": H64}, "age")
        self.bad(MsgType.CARD_COMMIT, {"age": 1, "turn": 7, "commitment": H64}, "turn")
        self.bad(MsgType.RESOURCE_OFFER, {"resource": "WOOD", "qty_available": 1, "price_per_unit": 3}, "price_per_unit")
        self.bad(MsgType.LOBBY_PRESENCE, {"lobby_peer_id": PEER_A, "display_name": "x", "host": "1.2.3.4", "port": 0}, "port")
        self.bad(MsgType.PING, {"sent_at_ms": -1}, "sent_at_ms")

    def test_hex_rules(self):
        self.bad(MsgType.SEED_COMMIT, {"commitment": H64.upper()}, "lowercase hex")
        self.bad(MsgType.SEED_COMMIT, {"commitment": H64[:-1]}, "64")
        self.bad(MsgType.SEED_COMMIT, {"commitment": "0x" + H64[2:]}, "hex")

    def test_enum_rules(self):
        self.bad(MsgType.DISCONNECT, {"reason": "BORED"}, "reason")
        self.bad(MsgType.RESOURCE_QUERY, {"resource": "wood", "qty": 1}, "resource")   # case-sensitive
        self.bad(MsgType.RING_CONFIRM, {"seat": 0, "wonder_board": "X", "wonder_side": "C"}, "wonder_side")

    def test_string_limits_are_in_bytes(self):
        DirectMessage(text="a" * 1000)
        self.bad(MsgType.DIRECT_MESSAGE, {"text": "a" * 1001}, "text")
        self.bad(MsgType.DIRECT_MESSAGE, {"text": "é" * 501}, "text")                 # 1002 bytes, 501 chars
        self.bad(MsgType.DIRECT_MESSAGE, {"text": "\ud800"}, "UTF-8")                 # lone surrogate

    def test_host_must_be_an_ip_literal(self):
        self.bad(MsgType.LOBBY_PRESENCE, {"lobby_peer_id": PEER_A, "display_name": "x", "host": "evil.example", "port": 1}, "host")
        LobbyPresence(lobby_peer_id=PEER_A, display_name="x", host="", port=1)         # empty = use source address

    def test_unknown_fields_are_ignored(self):
        self.assertEqual(deserialize(MsgType.PING, {"sent_at_ms": 1, "future_field": [1, 2]}), Ping(sent_at_ms=1))

    def test_payload_must_be_an_object(self):
        self.bad(MsgType.PING, [1, 2], "JSON object")

    def test_error_paths_name_the_nested_field(self):
        e = self.bad(MsgType.ACTION_ANNOUNCE, {
            "action": "BUILD", "age": 1, "turn": 1, "card_id": "X",
            "cost_paid": {"coins": 1, "resources_bought": [{"from_seat": 0, "resource": "ORE", "qty": 1},
                                                          {"from_seat": 0, "resource": "ORE", "qty": 0}]}},
            "cost_paid.resources_bought[1].qty")
        self.assertEqual(e.error_code, ErrorCode.MALFORMED_MESSAGE)
        self.assertEqual(e.msg_type, MsgType.ACTION_ANNOUNCE)

    def test_lobby_vote_rules(self):
        self.bad(MsgType.LOBBY_START_VOTE, {"participants": []}, "participants")
        self.bad(MsgType.LOBBY_START_VOTE, {"participants": [PEER_A, PEER_A]}, "unique")
        self.bad(MsgType.LOBBY_START_VOTE, {"participants": [PEER_A] * 8}, "participants")
        self.assertEqual(deserialize(MsgType.LOBBY_START_VOTE, {"participants": [PEER_B, PEER_A]}).participants,
                         (PEER_A, PEER_B))                                              # unsorted is accepted, normalised


class StructuralRuleTests(unittest.TestCase):
    def test_card_id_only_for_build(self):
        with self.assertRaises(PayloadError):
            CardReveal(age=1, turn=1, action="BUILD", nonce=N64)
        for action in ("DISCARD", "WONDER_STAGE"):
            with self.assertRaises(PayloadError):                    # would leak the hidden card
                deserialize(MsgType.CARD_REVEAL, {"age": 1, "turn": 1, "action": action, "nonce": N64, "card_id": "Clay Pit"})

    def test_action_announce_variants(self):
        self.assertIsInstance(deserialize(MsgType.ACTION_ANNOUNCE, {"action": "DISCARD", "age": 1, "turn": 1}), DiscardAnnounce)
        self.assertIsInstance(deserialize(MsgType.ACTION_ANNOUNCE, {"action": "WONDER_STAGE", "age": 1, "turn": 1, "stage_index": 0}),
                              WonderStageAnnounce)
        for bad in ({"age": 1, "turn": 1}, {"action": "STEAL", "age": 1, "turn": 1},
                    {"action": "BUILD", "age": 1, "turn": 1, "card_id": "X"}):
            with self.assertRaises(PayloadError):
                deserialize(MsgType.ACTION_ANNOUNCE, bad)
        with self.assertRaises(TypeError):
            M.ActionAnnounce(age=1, turn=1).to_payload()             # the discriminated base cannot be sent

    def test_build_announce_free_flag(self):
        self.assertTrue(CostPaid(coins=0, resources_bought=[]).is_free)
        self.assertFalse(CostPaid(coins=1, resources_bought=[]).is_free)

    def test_messages_are_immutable_and_use_tuples(self):
        hp = HandPass(age=1, turn=1, cards=["a", "b"])
        self.assertEqual(hp.cards, ("a", "b"))
        with self.assertRaises(Exception):
            hp.turn = 2


class SendStrictDecodeLenientTests(unittest.TestCase):
    """Policy: conservative in what we send, liberal in what we accept (module docstring)."""

    def test_score_report_total_mismatch(self):
        wire = {"military": 1, "treasury": 1, "wonder": 1, "civilian": 1, "scientific": 1, "commercial": 1, "guilds": 1, "total": 99}
        msg = deserialize(MsgType.SCORE_REPORT, wire)               # decodes: scoring.py must raise SCORE_MISMATCH
        self.assertNotEqual(msg.total, msg.categories_sum)
        with self.assertRaises(PayloadError):
            msg.to_payload()                                        # but an honest client cannot send it
        self.assertEqual(msg.to_payload(strict=False)["total"], 99) # a test client can forge it

    def test_hand_pass_turn_6_must_be_empty(self):
        wire = {"age": 1, "turn": 6, "cards": ["Clay Pit"]}
        self.assertEqual(len(deserialize(MsgType.HAND_PASS, wire).cards), 1)
        with self.assertRaises(PayloadError):
            HandPass(age=1, turn=6, cards=["Clay Pit"]).to_payload()
        HandPass(age=1, turn=1, cards=["a"] * 6).to_payload()
        HandPass(age=1, turn=5, cards=["a"] * 2).to_payload()
        with self.assertRaises(PayloadError):
            HandPass(age=1, turn=1, cards=["a"] * 7).to_payload()

    def test_resource_buy_price(self):
        ResourceBuy(resource="ORE", qty=3, coins=3).to_payload()
        ResourceBuy(resource="ORE", qty=3, coins=6).to_payload()
        with self.assertRaises(PayloadError):
            ResourceBuy(resource="ORE", qty=3, coins=4).to_payload()

    def test_timeout_error_needs_incident_id_only_when_sending(self):
        wire = {"code": "TIMEOUT", "offending_peer": 1, "detail": "x"}
        self.assertIsNone(deserialize(MsgType.ERROR, wire).incident_id)
        with self.assertRaises(PayloadError):
            ErrorReport(code="TIMEOUT", offending_peer=1, detail="x").to_payload()

    def test_game_end_winner_must_be_listed(self):
        with self.assertRaises(PayloadError):
            GameEnd(winner_seat=5, final_scores=[FinalScore(seat=0, total=1, coins=0)]).to_payload()

    def test_oversize_payload_is_caught_on_the_callers_thread(self):
        with self.assertRaises(PayloadError):
            DirectMessage(text='"' * 1000).to_payload()             # 1000 bytes of text, ~2000 once JSON-escaped

    def test_normalize_payload_drops_unknown_fields(self):
        self.assertEqual(M.normalize_payload(MsgType.PING, {"sent_at_ms": 1, "junk": True}), {"sent_at_ms": 1})


class OpenClosedTests(unittest.TestCase):
    def test_a_new_message_needs_no_change_to_the_machinery(self):
        FAKE = 0x7F                                                 # a type number the core has never heard of

        @message(FAKE)
        @dataclass(**FRAMEKW)
        class Wave(Message):
            volume: int = spec(Int(0, 11))
            note: str = spec(M.Str(max_bytes=10), optional=True)

        try:
            wire = Wave(volume=11).to_payload()
            self.assertEqual(deserialize(FAKE, wire), Wave(volume=11))
            with self.assertRaises(PayloadError):
                deserialize(FAKE, {"volume": 12})
        finally:
            M._REGISTRY.pop(FAKE)

    def test_a_new_field_kind_is_just_a_codec(self):
        class Even(M.Codec):
            def check(self, v):
                if not isinstance(v, int) or v % 2:
                    raise PayloadError("must be even")
                return v

        @dataclass(**FRAMEKW)
        class Pair(M.Record):
            n: int = spec(Even())

        self.assertEqual(Pair(n=2).to_dict(), {"n": 2})
        with self.assertRaises(PayloadError):
            Pair(n=3)


# ---------------------------------------------------------------------------------------------
# Integration with node.py (real UDP sockets on 127.0.0.1)
# ---------------------------------------------------------------------------------------------
class NodeIntegrationTests(unittest.TestCase):
    def setUp(self):
        from node import Node
        self.malformed = []
        socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(3)]
        for s in socks:
            s.bind(("127.0.0.1", 0))
            s.settimeout(0.1)
        manifest = {i + 1: PeerInfo(i + 1, f"P{i + 1}", "127.0.0.1", s.getsockname()[1]) for i, s in enumerate(socks)}
        t = Timing(rto_init=0.05, t_ack_delay=0.01, t_join_timeout=5)
        self.nodes = [Node(s, SID, i + 1, manifest, t, on_malformed=lambda addr, why, i=i: self.malformed.append((i + 1, why)))
                      for i, s in enumerate(socks)]
        for n in self.nodes:
            n.start()
        threads = [threading.Thread(target=n.handshake) for n in self.nodes]
        [th.start() for th in threads]
        [th.join(8) for th in threads]
        self.a, self.b, self.c = self.nodes

    def tearDown(self):
        for n in self.nodes:
            n.stop()

    def test_handshake_used_typed_hello(self):
        self.assertEqual(self.a._hello_acked, {2, 3})

    def test_typed_broadcast_arrives_typed(self):
        msg = CardCommit(age=1, turn=1, commitment=H64)
        self.assertEqual(self.a.broadcast_message(msg), [2, 3])
        for node in (self.b, self.c):
            inc = node.recv(timeout=3)
            self.assertEqual((inc.peer_id, inc.msg_type, inc.message), (1, MsgType.CARD_COMMIT, msg))
            self.assertEqual(inc.payload, msg.to_payload())          # old dict view is still there

    def test_variant_and_nested_arrive_typed(self):
        msg = BuildAnnounce(age=1, turn=2, card_id="Barracks", cost_paid=CostPaid(
            coins=3, resources_bought=[ResourcePurchase(from_seat=1, resource=Resource.ORE, qty=1)]))
        self.b.send_message(3, msg)
        self.assertEqual(self.c.recv(timeout=3).message, msg)

    def test_old_dict_style_still_works_and_is_validated(self):
        self.a.send(2, MsgType.RESOURCE_QUERY, {"resource": "ORE", "qty": 1})
        self.assertEqual(self.b.recv(timeout=3).message, ResourceQuery(resource=Resource.ORE, qty=1))
        with self.assertRaises(PayloadError):                         # trading.py-style key typo is caught at the source
            self.a.send(2, MsgType.RESOURCE_OFFER, {"resource": "ORE", "available_qty": 1, "price_per_unit": 2})
        with self.assertRaises(ValueError):                           # mismatched type/message pair
            self.a.send(2, MsgType.PING, Hello())

    def test_ping_pong_still_measures_rtt(self):
        self.assertTrue(self.a.ping(2))
        deadline = time.monotonic() + 3
        while self.a.channels[2].srtt is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertIsNotNone(self.a.channels[2].srtt)
        self.assertIsInstance(self.a.recv(timeout=1).message, Pong)

    def test_malformed_reliable_payload_is_acked_dropped_and_reported(self):
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)       # a hand-crafted peer-1 datagram: valid frame, bad payload
        seq = self.b.channels[1].last_delivered + 1                  # seq 1 was used by the HELLO handshake
        bad = Packet(MsgType.CARD_COMMIT, SID, 1, seq=seq, ack=0, flags=0, payload={"age": 9, "turn": 1, "commitment": H64})
        raw.sendto(encode(bad), ("127.0.0.1", self.b.manifest[2].port))
        deadline = time.monotonic() + 3
        while not self.malformed and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.malformed), 1)
        self.assertIn("CARD_COMMIT.age", self.malformed[0][1])
        self.assertIsNone(self.b.recv(timeout=0.2))                  # never reaches the game layer
        self.assertEqual(self.b.channels[1].last_delivered, seq)     # but the channel consumed it (sender will not retransmit)
        raw.close()

    def test_validate_outgoing_can_be_disabled_for_fault_injection(self):
        self.a.validate_outgoing = False
        self.a.send(2, MsgType.CARD_COMMIT, {"age": 9, "turn": 1, "commitment": H64})
        deadline = time.monotonic() + 3
        while not self.malformed and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertIn("CARD_COMMIT.age", self.malformed[0][1])       # receiver still defends itself


# ---------------------------------------------------------------------------------------------
# Integration with lobby.py (real UDP broadcast on the loopback interface)
# ---------------------------------------------------------------------------------------------
class LobbyIntegrationTests(unittest.TestCase):
    def test_three_lobbies_converge_using_typed_messages(self):
        from lobby import Lobby
        t = Timing(t_lobby_announce_interval=0.2, t_lobby_stale=1.5, t_lobby_quiet=0.6, t_lobby_timeout=15)
        results = {}

        def run(i):
            try:
                lobby = Lobby("cs-netwk-test", f"P{i}", "127.0.0.1", 9100 + i, timing=t,
                              bcast_addr="127.255.255.255", lobby_port=17778)
                results[i] = lobby.run()
            except OSError as exc:
                results[i] = exc

        threads = [threading.Thread(target=run, args=(i,)) for i in range(3)]
        [th.start() for th in threads]
        [th.join(30) for th in threads]
        if any(isinstance(r, OSError) for r in results.values()):
            self.skipTest(f"loopback broadcast unavailable here: {results}")
        self.assertTrue(all(r is not None for r in results.values()), results)
        manifests = [{k: (v.display_name, v.host, v.port) for k, v in r.manifest.items()} for r in results.values()]
        self.assertTrue(all(m == manifests[0] for m in manifests))
        self.assertEqual(sorted(r.my_peer_id for r in results.values()), [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
