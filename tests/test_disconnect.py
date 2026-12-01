"""
Tests for disconnect/disconnect.py (+ Node.subscribe).

  * FakeMesh tests: N managers wired through an in-memory network with a fake clock, so the
    consensus rules (veto, partition, simultaneous deaths, rate limits...) are deterministic.
  * RealNode tests: real Node objects over 127.0.0.1 UDP, proving the actual wiring.

Run from the project root:
    python -m unittest discover -s tests -p "test_disconnect.py" -v
"""
import os
import socket
import sys
import time
import types
import unittest
from collections import deque
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import verbose  # noqa: E402
if not hasattr(verbose, "packet"):                   # verbose/verbose.py may still be empty
    sys.modules["verbose"] = types.SimpleNamespace(packet=lambda *a, **k: None, info=lambda *a, **k: None)

from common.constants import DisconnectReason, ErrorCode  # noqa: E402
from disconnect.disconnect import BarrierRule, DisconnectManager, State, _chain  # noqa: E402
from message.messages import CardCommit, Disconnect, ErrorReport, ResourceQuery  # noqa: E402
from node import Incoming, Node  # noqa: E402
from protocol import MsgType, PeerInfo, Timing  # noqa: E402

H64, SID = "ab" * 32, bytes(range(16))


# ---------------------------------------------------------------------------------------------
# In-memory mesh
# ---------------------------------------------------------------------------------------------
class FakeChannel:
    last_pong = None


class FakeNode:
    """Just the Node surface DisconnectManager uses."""

    def __init__(self, mesh, my_id, ids, manifest):
        self.mesh, self.my_id, self.manifest = mesh, my_id, manifest
        self.peer_ids = sorted(i for i in ids if i != my_id)
        self.live, self.failed_channels = set(self.peer_ids), set()
        self.channels = {p: FakeChannel() for p in self.peer_ids}
        self.t = Timing(t_resource_timeout=1.0)
        self.on_channel_failed = self.on_malformed = None
        self._subs = {}

    def subscribe(self, types_, handler):
        for t in types_:
            self._subs.setdefault(MsgType(t), []).append(handler)

    def mark_disconnected(self, pid):
        self.live.discard(pid)

    def send_message(self, pid, msg):
        return self.mesh.deliver(self, pid, msg)

    def broadcast_message(self, msg):
        return [p for p in sorted(self.live) if self.mesh.deliver(self, p, msg)]


class FakeMesh:
    def __init__(self, n=4, min_players=3, ring=True):
        self.now, self.queue, self.cut, self.pings = 0.0, deque(), set(), {}
        ids = list(range(1, n + 1))
        self.alive = set(ids)
        manifest = {i: PeerInfo(i, f"P{i}", "127.0.0.1", 9000 + i) for i in ids}
        self.logs = {i: [] for i in ids}
        self.nodes = {i: FakeNode(self, i, ids, manifest) for i in ids}
        self.mgrs = {i: DisconnectManager(self.nodes[i], min_players=min_players, clock=lambda: self.now,
                                          log=self.logs[i].append).attach() for i in ids}
        if ring:
            for m in self.mgrs.values():
                m.set_ring({i: i - 1 for i in ids})          # seat = peer_id - 1

    def deliver(self, src, dst, msg):
        msg.to_payload()                                      # outgoing validation, exactly like Node
        if dst not in src.live or dst in src.failed_channels:
            return False
        reachable = dst in self.alive and frozenset((src.my_id, dst)) not in self.cut
        if msg.TYPE == MsgType.PING:
            self.pings[(src.my_id, dst)] = self.pings.get((src.my_id, dst), 0) + 1
            if reachable:                                     # the PONG lands on the next step
                self.queue.append(lambda: setattr(src.channels[dst], "last_pong", self.now))
        elif reachable:
            self.queue.append(lambda: self._receive(dst, src.my_id, msg))
        return True

    def _receive(self, dst, src, msg):
        node = self.nodes[dst]
        if src in node.live:
            inc = Incoming(src, msg.TYPE, msg.to_payload(strict=False), None, msg)
            for handler in node._subs.get(msg.TYPE, ()):
                handler(inc)

    def run(self, seconds, step=0.1):
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now = round(self.now + step, 6)
            while self.queue:
                self.queue.popleft()()
            for i in sorted(self.alive):
                self.mgrs[i].tick(self.now)

    def connected(self, who, peer):
        return all(self.mgrs[i].is_connected(peer) for i in who)


class MeshCase(unittest.TestCase):
    def setUp(self):
        self.mesh = FakeMesh()
        self.m = self.mesh.mgrs


# ---------------------------------------------------------------------------------------------
# Trigger 1: barriers
# ---------------------------------------------------------------------------------------------
class BarrierTests(MeshCase):
    def test_card_commit_needs_two_consecutive_misses(self):
        m = self.m[1]
        self.assertEqual(m.barrier_result("CARD_COMMIT", [2, 3, 4], [2, 3]), [])
        self.assertTrue(m.is_connected(4))
        self.assertEqual(m.barrier_result("CARD_COMMIT", [2, 3, 4], [2, 3, 4]), [])    # recovery resets the count
        m.barrier_result("CARD_COMMIT", [2, 3, 4], [2, 3])
        self.assertEqual(m.barrier_result("CARD_COMMIT", [2, 3, 4], [2, 3]), [4])
        self.assertNotIn(4, self.mesh.nodes[1].live)                                   # Node.live really changed

    def test_once_per_session_barriers_need_one_miss(self):
        for barrier in ("HELLO", "SEED_COMMIT", "SEED_REVEAL", "SCORE_REPORT"):
            with self.subTest(barrier=barrier):
                mesh = FakeMesh()
                self.assertEqual(mesh.mgrs[1].barrier_result(barrier, [2, 3, 4], [2, 3]), [4])

    def test_own_id_in_expected_is_ignored_and_unknown_barrier_refused(self):
        self.assertEqual(self.m[1].barrier_result("SEED_COMMIT", [1, 2, 3, 4], [2, 3, 4]), [])
        with self.assertRaises(ValueError):
            self.m[1].barrier_result("NOT_A_BARRIER", [2], [])

    def test_new_barrier_is_just_data(self):                      # open-closed: no class was edited
        self.m[1].add_barrier_rule(BarrierRule("AGE_END", 3))
        for _ in range(2):
            self.assertEqual(self.m[1].barrier_result("AGE_END", [2, 3, 4], [2, 3]), [])
        self.assertEqual(self.m[1].barrier_result("AGE_END", [2, 3, 4], [2, 3]), [4])

    def test_listener_fires_once_with_a_full_record(self):
        seen = []
        self.m[1].add_disconnect_listener(seen.append)
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2, 3])
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2, 3])                    # idempotent
        self.assertEqual([(r.peer_id, r.reason) for r in seen], [(4, DisconnectReason.TIMEOUT)])
        self.assertIn("SEED_COMMIT", seen[0].detail)

    def test_a_failing_listener_cannot_break_the_manager(self):
        self.m[1].add_disconnect_listener(lambda r: 1 / 0)
        self.assertEqual(self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2, 3]), [4])


# ---------------------------------------------------------------------------------------------
# Trigger 3 and quorum
# ---------------------------------------------------------------------------------------------
class DepartureAndQuorumTests(MeshCase):
    def test_announced_departure_is_immediate_and_needs_no_consensus(self):
        self.m[3].leave()
        self.mesh.run(0.5)
        self.assertEqual(self.m[3].state, State.LEFT)
        self.assertFalse(self.mesh.connected([1, 2, 4], 3))
        self.assertEqual(self.m[1].disconnected[3].reason, DisconnectReason.USER_QUIT)

    def test_losing_quorum_aborts_and_tells_the_others(self):
        aborted = []
        self.m[1].add_abort_listener(aborted.append)
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2, 3])                    # 3 left: still a quorum
        self.assertEqual(self.m[1].state, State.ACTIVE)
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2])                       # 2 left: below min_players
        self.assertEqual(self.m[1].state, State.ABORTED)
        self.assertEqual(aborted, [DisconnectReason.QUORUM_LOST])                     # exactly once
        self.mesh.run(0.5)
        self.assertFalse(self.m[2].is_connected(1))                                   # peer 1 announced DISCONNECT(QUORUM_LOST)

    def test_nothing_changes_after_abort(self):
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [2])
        self.assertEqual(self.m[1].state, State.ABORTED)
        self.assertEqual(self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], []), [])


# ---------------------------------------------------------------------------------------------
# Trigger 2: TIMEOUT incident consensus (Section 7.9)
# ---------------------------------------------------------------------------------------------
class TimeoutConsensusTests(MeshCase):
    def test_everyone_agrees_when_the_peer_is_really_dead(self):
        self.mesh.alive.discard(4)
        iid = self.m[1].report_timeout(4, "no RESOURCE_OFFER after retry")
        self.assertRegex(iid, r"^[0-9a-f]{16}$")
        self.mesh.run(5)
        self.assertFalse(self.mesh.connected([1, 2, 3], 4))
        self.assertEqual(self.m[1].state, State.ACTIVE)                               # 3 live peers >= min_players
        for observer in (1, 2, 3):                                                    # same incident_id everywhere
            self.assertEqual({r.reporter for r in self.m[observer].errors if r.incident_id == iid}, {1, 2, 3})
        self.assertEqual(self.mesh.pings[(2, 4)], 2)                                  # PING, then exactly one re-send

    def test_not_a_single_peer_is_dropped_before_everyone_confirms(self):
        self.mesh.alive.discard(4)
        self.m[1].report_timeout(4, "x")
        self.mesh.run(1.5)                                                            # peers 2,3 are still probing
        self.assertTrue(self.mesh.connected([1, 2, 3], 4))

    def test_a_live_peer_is_not_voted_out_by_one_broken_link(self):                   # Section 12.4 trade-off
        self.mesh.cut.add(frozenset((1, 4)))                                          # only 1 cannot reach 4
        self.m[1].report_timeout(4, "my link is broken")
        self.mesh.run(7)
        self.assertTrue(self.mesh.connected([1, 2, 3], 4))
        self.assertTrue(any("answered our PING" in line for line in self.mesh.logs[2]))
        self.assertEqual(self.m[1]._incidents, {})                                    # expired and forgotten
        self.assertTrue(any("expired" in line for line in self.mesh.logs[1]))

    def test_one_veto_is_enough_to_block_consensus(self):
        self.mesh.cut.update({frozenset((1, 4)), frozenset((3, 4))})                  # 2 can still hear 4
        self.m[1].report_timeout(4, "x")
        self.mesh.run(5)
        self.assertTrue(self.mesh.connected([1, 2, 3], 4))

    def test_a_dead_corroborator_stalls_consensus_and_barrier_rules_take_over(self):
        self.mesh.alive -= {3, 4}                                                     # two peers die together
        self.m[1].report_timeout(4, "x")
        self.mesh.run(7)
        self.assertTrue(self.m[1].is_connected(4))                                    # 3 can never echo
        for _ in range(2):
            self.m[1].barrier_result("CARD_COMMIT", [2, 3, 4], [2])                   # the deterministic fallback
        self.assertFalse(self.m[1].is_connected(3) or self.m[1].is_connected(4))

    def test_consensus_completes_when_the_set_of_live_peers_shrinks(self):
        self.mesh.alive.discard(4)
        self.m[1].report_timeout(4, "x")
        self.m[1].barrier_result("SEED_COMMIT", [2, 3, 4], [4])                       # 1 drops both 2 and 3 for other reasons
        self.assertFalse(self.m[1].is_connected(2) or self.m[1].is_connected(3))
        self.assertEqual(self.m[1].state, State.ABORTED)

    def test_report_timeout_guards(self):
        self.assertEqual(self.m[1].report_timeout(4, "x"), self.m[1].report_timeout(4, "again"))   # deduplicated
        self.assertIsNone(self.m[1].report_timeout(99, "unknown peer"))
        self.assertIsNone(FakeMesh(ring=False).mgrs[1].report_timeout(4, "no ring yet"))

    def test_peers_accusing_me_do_not_start_a_probe_or_a_disconnect(self):
        self.mesh.mgrs[1].report_timeout(4, "x")
        self.mesh.run(0.5)
        self.assertEqual(self.mesh.pings.get((4, 1), 0), 0)
        self.assertTrue(any("reports THIS peer" in line for line in self.mesh.logs[4]))
        self.assertTrue(self.m[4].is_connected(1))

    def test_stale_or_foreign_incident_reports_never_count(self):
        iid = self.m[1].report_timeout(4, "x")
        self.m[2].handle(Incoming(3, MsgType.ERROR, {}, None, ErrorReport(      # same id, but a DIFFERENT offender
            code=ErrorCode.TIMEOUT, offending_peer=1, detail="forged", incident_id=iid)))
        self.m[2].handle(Incoming(3, MsgType.ERROR, {}, None, ErrorReport(      # no incident id at all
            code=ErrorCode.TIMEOUT, offending_peer=3, detail="no id")))
        self.mesh.run(0.5)
        self.assertTrue(self.mesh.connected([1, 2, 3], 4))


# ---------------------------------------------------------------------------------------------
# Section 11.2: raising and logging ERRORs
# ---------------------------------------------------------------------------------------------
@dataclass
class FakeViolation:                                  # same fields as scoring.Violation
    code: str
    offending_seat: int
    detail: str


class ErrorHandlingTests(MeshCase):
    def test_violation_is_broadcast_with_a_seat_and_logged_in_full_everywhere(self):
        self.assertTrue(self.m[1].report_violation(ErrorCode.COMMITMENT_MISMATCH, peer_id=3, detail="bad hash"))
        self.mesh.run(0.2)
        rec = self.m[2].errors[-1]
        self.assertEqual((rec.reporter, rec.code, rec.offending_seat, rec.offending_peer, rec.detail),
                         (1, ErrorCode.COMMITMENT_MISMATCH, 2, 3, "bad hash"))
        self.assertTrue(self.mesh.connected([1, 2, 4], 3))                            # an ERROR alone never disconnects

    def test_scoring_violation_objects_can_be_reported_directly(self):
        v = FakeViolation("SCORE_MISMATCH", 2, "wonder: we computed 3, seat reported 5")
        self.assertTrue(self.m[1].report_violation(v.code, seat=v.offending_seat, detail=v.detail))
        self.mesh.run(0.2)
        self.assertEqual(self.m[4].errors[-1].offending_peer, 3)

    def test_rate_limit_throttles_the_broadcast_but_never_the_log(self):
        self.assertTrue(self.m[1].report_violation(ErrorCode.MALFORMED_MESSAGE, peer_id=3, detail="1"))
        self.assertFalse(self.m[1].report_violation(ErrorCode.MALFORMED_MESSAGE, peer_id=3, detail="2"))
        self.assertTrue(self.m[1].report_violation(ErrorCode.OUT_OF_PHASE, peer_id=3, detail="other code"))
        self.assertEqual(len(self.m[1].errors), 3)
        self.mesh.run(1.5)
        self.assertTrue(self.m[1].report_violation(ErrorCode.MALFORMED_MESSAGE, peer_id=3, detail="3"))

    def test_disconnect_flag_drops_only_the_offender_and_only_on_the_reporter(self):
        self.m[1].report_violation(ErrorCode.COMMITMENT_MISMATCH, peer_id=3, detail="SEED_REVEAL hash", disconnect=True)
        self.mesh.run(0.2)
        self.assertFalse(self.m[1].is_connected(3))
        self.assertEqual(self.m[1].disconnected[3].reason, DisconnectReason.PROTOCOL_VIOLATION)
        self.assertTrue(self.m[2].is_connected(3))        # peer 2 must verify the cheat itself

    def test_timeout_violation_is_routed_to_the_incident_procedure(self):
        self.assertTrue(self.m[1].report_violation(ErrorCode.TIMEOUT, peer_id=4, detail="x"))
        self.assertEqual(len(self.m[1]._incidents), 1)

    def test_oversized_detail_is_clipped_not_rejected(self):
        self.assertTrue(self.m[1].report_violation(ErrorCode.MALFORMED_MESSAGE, peer_id=3, detail="é" * 3000))
        self.mesh.run(0.2)
        self.assertLessEqual(len(self.m[2].errors[-1].detail.encode()), 1000)

    def test_custom_handlers_and_listeners_extend_behaviour_without_edits(self):
        disputes, everything = [], []
        self.m[2].add_error_handler(ErrorCode.SCORE_MISMATCH, disputes.append)
        self.m[2].add_error_listener(everything.append)
        self.m[1].report_violation(ErrorCode.SCORE_MISMATCH, peer_id=3, detail="a")
        self.m[1].report_violation(ErrorCode.OUT_OF_PHASE, peer_id=3, detail="b")
        self.mesh.run(0.2)
        self.assertEqual([r.code for r in disputes], [ErrorCode.SCORE_MISMATCH])
        self.assertEqual(len(everything), 2)

    def test_an_error_naming_an_unknown_seat_is_logged_and_harmless(self):
        self.m[2].handle(Incoming(1, MsgType.ERROR, {}, None, ErrorReport(
            code=ErrorCode.TIMEOUT, offending_peer=6, detail="ghost", incident_id="0" * 16)))
        self.assertIsNone(self.m[2].errors[-1].offending_peer)
        self.assertEqual(self.m[2]._incidents, {})

    def test_malformed_datagram_is_attributed_through_the_manifest(self):
        self.m[1].on_malformed(("127.0.0.1", 9003), "CARD_COMMIT.age: 9 is outside 1..3")
        self.mesh.run(0.2)
        rec = self.m[2].errors[-1]
        self.assertEqual((rec.code, rec.offending_peer), (ErrorCode.MALFORMED_MESSAGE, 3))
        before = len(self.m[2].errors)
        self.m[1].on_malformed(("203.0.113.9", 5555), "garbage")                      # not a participant: log only
        self.mesh.run(0.2)
        self.assertEqual(len(self.m[2].errors), before)
        self.assertTrue(any("garbage" in line for line in self.mesh.logs[1]))

    def test_channel_failure_opens_an_incident_but_never_disconnects_by_itself(self):
        self.mesh.nodes[1].on_channel_failed(4)
        self.assertEqual(len(self.m[1]._incidents), 1)
        self.assertTrue(self.m[1].is_connected(4))
        ringless = FakeMesh(ring=False)
        ringless.nodes[1].on_channel_failed(4)
        self.assertEqual(ringless.mgrs[1]._incidents, {})
        self.assertTrue(any("barrier rules will decide" in line for line in ringless.logs[1]))

    def test_attach_chains_instead_of_replacing_existing_callbacks(self):
        calls = []
        node = self.mesh.nodes[1]
        node.on_channel_failed = lambda pid: calls.append(pid)
        node.on_channel_failed = _chain(node.on_channel_failed, lambda pid: calls.append(f"2nd{pid}"))
        node.on_channel_failed(4)
        self.assertEqual(calls, [4, "2nd4"])

    def test_consume_flag(self):
        inc = Incoming(2, MsgType.DISCONNECT, {}, None, Disconnect(reason=DisconnectReason.USER_QUIT))
        self.assertTrue(self.m[1].handle(inc))
        mesh = FakeMesh()
        mesh.mgrs[1].consume = False
        self.assertFalse(mesh.mgrs[1].handle(inc))


# ---------------------------------------------------------------------------------------------
# Real sockets
# ---------------------------------------------------------------------------------------------
def wait_for(cond, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class RealNodeCase(unittest.TestCase):
    N = 4

    def setUp(self):
        socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(self.N)]
        for s in socks:
            s.bind(("127.0.0.1", 0))
            s.settimeout(0.1)
        ids = list(range(1, self.N + 1))
        manifest = {i: PeerInfo(i, f"P{i}", "127.0.0.1", socks[i - 1].getsockname()[1]) for i in ids}
        t = Timing(rto_init=0.05, rto_max=0.2, retry_max=3, t_ack_delay=0.01, t_join_timeout=5, t_resource_timeout=0.3)
        self.nodes = {i: Node(socks[i - 1], SID, i, manifest, t) for i in ids}
        for n in self.nodes.values():
            n.start()
        import threading
        threads = [threading.Thread(target=n.handshake) for n in self.nodes.values()]
        [th.start() for th in threads]
        [th.join(8) for th in threads]
        self.logs = {i: [] for i in ids}
        self.mgrs = {i: DisconnectManager(self.nodes[i], min_players=3, log=self.logs[i].append).attach()
                     for i in ids}
        for m in self.mgrs.values():
            m.set_ring({i: i - 1 for i in ids})
            m.start()

    def kill(self, pid):
        self.mgrs[pid].stop()
        self.nodes[pid].stop()

    def tearDown(self):
        for i in self.nodes:
            self.mgrs[i].stop()
            self.nodes[i].stop()


class NodeSubscribeTests(RealNodeCase):
    def test_subscriber_can_consume_or_pass_through(self):
        n1, n2 = self.nodes[1], self.nodes[2]
        seen = []
        n2.subscribe([MsgType.RESOURCE_QUERY], lambda inc: seen.append(inc.message) or True)
        n1.send_message(2, ResourceQuery(resource="ORE", qty=1))
        self.assertTrue(wait_for(lambda: seen))
        self.assertIsNone(n2.recv(timeout=0.2))                     # consumed: never queued
        n2._subscribers.clear()
        n2.subscribe([MsgType.RESOURCE_QUERY], lambda inc: False)
        n1.send_message(2, ResourceQuery(resource="ORE", qty=2))
        self.assertEqual(n2.recv(timeout=3).message.qty, 2)         # declined: still reaches the inbox

    def test_a_raising_subscriber_does_not_kill_the_receive_loop(self):
        n1, n2 = self.nodes[1], self.nodes[2]
        n2.subscribe([MsgType.RESOURCE_QUERY], lambda inc: 1 / 0)
        n1.send_message(2, ResourceQuery(resource="ORE", qty=1))
        self.assertIsNotNone(n2.recv(timeout=3))                    # fell through to the inbox
        n1.send_message(2, ResourceQuery(resource="WOOD", qty=1))
        self.assertIsNotNone(n2.recv(timeout=3))                    # and the loop is still alive


class RealConsensusTests(RealNodeCase):
    def test_a_dead_peer_is_dropped_by_all_survivors_after_a_channel_failure(self):
        self.kill(4)
        self.nodes[1].broadcast_message(CardCommit(age=1, turn=1, commitment=H64))     # 1 -> 4 can never be ACKed
        self.assertTrue(wait_for(lambda: all(4 not in self.nodes[i].live for i in (1, 2, 3))),
                        {i: self.logs[i][-4:] for i in (1, 2, 3)})
        self.assertTrue(all(self.mgrs[i].state == State.ACTIVE for i in (1, 2, 3)))     # 3 survivors = quorum
        self.assertEqual(self.mgrs[2].disconnected[4].reason, DisconnectReason.TIMEOUT)
        self.assertIn("consensus", self.mgrs[2].disconnected[4].detail)
        leaked = []                                                                     # control traffic never reaches the game inbox
        while (inc := self.nodes[2].recv(timeout=0.2)) is not None:
            leaked.append(inc.msg_type)
        self.assertNotIn(MsgType.ERROR, leaked)

    def test_losing_a_second_peer_aborts_the_session(self):
        self.kill(4)
        self.nodes[1].broadcast_message(CardCommit(age=1, turn=1, commitment=H64))
        self.assertTrue(wait_for(lambda: 4 not in self.nodes[1].live and 4 not in self.nodes[2].live))
        self.kill(3)
        self.nodes[1].broadcast_message(CardCommit(age=1, turn=2, commitment=H64))
        self.assertTrue(wait_for(lambda: self.mgrs[1].state == State.ABORTED and self.mgrs[2].state == State.ABORTED),
                        {i: self.logs[i][-4:] for i in (1, 2)})

    def test_a_live_peer_accused_by_one_peer_is_never_dropped(self):
        self.mgrs[1].report_timeout(2, "lying accuser")
        self.assertTrue(wait_for(lambda: any(r.offending_peer == 2 for r in self.mgrs[2].errors)))
        time.sleep(1.5)                                                                 # long enough for every probe
        for i in (1, 3, 4):
            self.assertIn(2, self.nodes[i].live)
        self.assertTrue(any("reports THIS peer" in line for line in self.logs[2]))
        self.assertTrue(any("answered our PING" in line for line in self.logs[3] + self.logs[4]))

    def test_voluntary_departure_reaches_everyone_over_udp(self):
        self.mgrs[3].leave(DisconnectReason.USER_QUIT)
        self.assertTrue(wait_for(lambda: all(3 not in self.nodes[i].live for i in (1, 2, 4))))
        self.assertEqual(self.mgrs[1].disconnected[3].reason, DisconnectReason.USER_QUIT)

    def test_a_malformed_reliable_payload_becomes_an_error_for_everyone(self):
        from protocol import Packet, encode
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        seq = self.nodes[2].channels[1].last_delivered + 1
        bad = Packet(MsgType.CARD_COMMIT, SID, 1, seq=seq, ack=0, flags=0, payload={"age": 9, "turn": 1, "commitment": H64})
        raw.sendto(encode(bad), ("127.0.0.1", self.nodes[2].manifest[2].port))
        raw.close()
        self.assertTrue(wait_for(lambda: any(r.code == ErrorCode.MALFORMED_MESSAGE for r in self.mgrs[3].errors)),
                        self.logs[2])
        rec = [r for r in self.mgrs[3].errors if r.code == ErrorCode.MALFORMED_MESSAGE][0]
        self.assertEqual((rec.reporter, rec.offending_peer), (2, 1))                   # 2 accused 1, and 3 heard it


if __name__ == "__main__":
    unittest.main()