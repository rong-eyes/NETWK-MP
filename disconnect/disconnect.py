import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Callable, Iterable, Optional

from common.constants import INCIDENT_ID_HEX_LEN, DisconnectReason, ErrorCode
from message.messages import DETAIL_MAX_BYTES, Disconnect, ErrorReport, Ping
from common.protocol import MIN_PLAYERS, MsgType

# Delete this block later, just to try verbose
try:
    import verbose as _verbose
except ImportError:
    _verbose = None



def _default_log(text: str) -> None:
    fn = getattr(_verbose, "info", None)
    (fn or logging.getLogger("7wd.disconnect").info)(text)


def _clip(text, limit: int = DETAIL_MAX_BYTES) -> str:
    """Truncate to the ERROR.detail byte limit without cutting a UTF-8 character in half."""
    return str(text).encode("utf-8")[:limit].decode("utf-8", "ignore")


def _chain(previous: Optional[Callable], new: Callable) -> Callable:
    """Compose with a callback someone else already installed instead of replacing it."""
    def both(*args):
        for fn in (previous, new):
            if fn is not None:
                try:
                    fn(*args)
                except Exception as exc:
                    _default_log(f"callback {getattr(fn, '__name__', fn)} raised {exc!r}")
    return both


# Records and Rules (plain data)

class State(StrEnum):
    ACTIVE = "ACTIVE"
    ABORTED = "ABORTED"
        # quorum lost
    LEFT = "LEFT" 
        # when the peer leaves

@dataclass(frozen=True)
class DisconnectRecord:
    peer_id: int
    reason: DisconnectReason
    detail: str
    at: float


@dataclass(frozen=True)
class ErrorRecord:
    """One ERROR, ours or received, kept in full (Section 11.2: log the whole detail)."""
    reporter: int                       
        # peer id that raised it (our own id for local reports)
    code: ErrorCode
    offending_seat: Optional[int]
    offending_peer: Optional[int]       
        # resolved from the seat when the ring is known
    detail: str
    incident_id: Optional[str]
    at: float


@dataclass(frozen=True)
class BarrierRule:
    name: str
    strikes: int                        
        # consecutive misses that disconnect the peer


DEFAULT_BARRIER_RULES = (
    BarrierRule("HELLO", 1),            
        # 7.5: drop participants never heard from
    BarrierRule("SEED_COMMIT", 1),      
        # 11.3: once-per-session barriers, a single miss is enough
    BarrierRule("SEED_REVEAL", 1),
    BarrierRule("CARD_COMMIT", 2),      
        # 11.3: two consecutive T_TURN_TIMEOUT barriers
    BarrierRule("SCORE_REPORT", 1),
)

class _Phase(StrEnum):
    TESTING = "TESTING"                 
        # PING-testing the offender
    CORROBORATED = "CORROBORATED"       
        # we confirmed it; waiting for the other peers
    VETOED = "VETOED"                   
        # offender answered a PING: we will never corroborate

@dataclass
class _Incident:
    id: str
    offender: int
    created: float
    phase: _Phase = _Phase.TESTING
    reporters: set = field(default_factory=set)     # peers whose ERROR carried this incident_id
    attempt: int = 0
    probe_at: float = 0.0
    mine: bool = False                              # we raised it (report_timeout)


class PingProbe:
    """Default LivenessProbe (Section 7.9): an unreliable PING, answered by the Node with a PONG
    that stamps channels[pid].last_pong."""

    def __init__(self, node, clock: Callable[[], float] = time.monotonic):
        self.node, self.clock = node, clock

    def start(self, peer_id: int) -> bool:
        return bool(self.node.send_message(peer_id, Ping(sent_at_ms=int(self.clock() * 1000))))

    def answered_since(self, peer_id: int, since: float) -> bool:
        last = self.node.channels[peer_id].last_pong
        return last is not None and last >= since


# Disconnect Manager

class DisconnectManager:
    def __init__(self, node, *, min_players: int = MIN_PLAYERS, probe=None,
                 clock: Callable[[], float] = time.monotonic, log: Optional[Callable[[str], None]] = None,
                 consume_control_messages: bool = True, error_rate_limit: float = 1.0,
                 incident_ttl: Optional[float] = None):
        self.node, self.min_players, self._clock = node, min_players, clock
        self._log = log or _default_log
        self.consume = consume_control_messages          # False: ERROR/DISCONNECT also reach the inbox
        self.probe = probe or PingProbe(node, clock)
        self._t_probe = node.t.t_resource_timeout        # Section 10: also the PING-test window
        self._ttl = incident_ttl if incident_ttl is not None else 4 * self._t_probe + 1
        self._rate = error_rate_limit
        self._lock = threading.RLock()                   # never held while calling listeners
        self.state = State.ACTIVE
        self.disconnected: dict = {}                     # peer_id -> DisconnectRecord
        self.errors: deque = deque(maxlen=500)           # ErrorRecord history
        self._seat_of: dict = {}
        self._peer_of: dict = {}
        self._strikes: dict = {}                         # (barrier, peer_id) -> consecutive misses
        self._rules = {r.name: r for r in DEFAULT_BARRIER_RULES}
        self._incidents: dict = {}
        self._closed: deque = deque(maxlen=256)          # resolved/expired incident ids; stale echoes are ignored
        self._last_error_at: dict = {}                   # (code, peer_id) -> time, for the rate limit
        self._disconnect_listeners, self._abort_listeners, self._error_listeners = [], [], []
        self._error_handlers = {ErrorCode.TIMEOUT: [self._on_timeout_report]}
        self._thread: Optional[threading.Thread] = None
        self._running = False

    # Wiring 
    def attach(self) -> "DisconnectManager":
        """Hook into the node: consume ERROR/DISCONNECT, and observe channel failures and
        malformed datagrams WITHOUT displacing callbacks other modules already installed."""
        self.node.subscribe((MsgType.ERROR, MsgType.DISCONNECT), self.handle)
        self.node.on_channel_failed = _chain(self.node.on_channel_failed, self.on_channel_failed)
        self.node.on_malformed = _chain(self.node.on_malformed, self.on_malformed)
        return self

    def start(self) -> "DisconnectManager":
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1)

    def _run(self) -> None:
        while self._running:
            self.tick()
            time.sleep(0.05)

    def set_ring(self, seat_of: dict) -> None:
        """peer_id -> seat, once Section 7.6 has produced the ring. ERROR payloads name SEATS,
        so nothing can be reported or understood before this is called."""
        with self._lock:
            self._seat_of = dict(seat_of)
            self._peer_of = {seat: pid for pid, seat in seat_of.items()}

    def _seat(self, peer_id):
        return self._seat_of.get(peer_id)

    def _peer(self, seat):
        return self._peer_of.get(seat)

    # extension points
    def add_barrier_rule(self, rule: BarrierRule) -> None:
        self._rules[rule.name] = rule

    def add_disconnect_listener(self, fn: Callable[[DisconnectRecord], None]) -> None:
        self._disconnect_listeners.append(fn)

    def add_abort_listener(self, fn: Callable[[DisconnectReason], None]) -> None:
        self._abort_listeners.append(fn)

    def add_error_listener(self, fn: Callable[[ErrorRecord], None]) -> None:
        self._error_listeners.append(fn)

    def add_error_handler(self, code: ErrorCode, fn: Callable[[ErrorRecord], None]) -> None:
        """Extra behaviour for one ErrorCode (e.g. SCORE_MISMATCH -> start a dispute)."""
        self._error_handlers.setdefault(ErrorCode(code), []).append(fn)

    def _notify(self, listeners: list, arg) -> None:
        for fn in list(listeners):
            try:
                fn(arg)
            except Exception as exc:
                self._log(f"listener {getattr(fn, '__name__', fn)} raised {exc!r}")

    # queries
    def is_connected(self, peer_id: int) -> bool:
        return peer_id in self.node.live

    def alive_count(self) -> int:
        return len(self.node.live) + 1


    # trigger 1: barriers
    def barrier_result(self, barrier: str, expected: Iterable[int], received: Iterable[int]) -> list:
        """Report the outcome of one broadcast barrier. Returns the peers disconnected by it.
        `expected` and `received` are peer ids; our own id is ignored."""
        rule = self._rules.get(barrier)
        if rule is None:
            raise ValueError(f"unknown barrier {barrier!r}; register it with add_barrier_rule()")
        received, newly = set(received), []
        for pid in sorted(set(expected) - {self.node.my_id}):
            if pid not in self.node.live:
                continue
            key = (barrier, pid)
            if pid in received:
                self._strikes[key] = 0
                continue
            self._strikes[key] = self._strikes.get(key, 0) + 1
            if self._strikes[key] >= rule.strikes and self._disconnect(
                    pid, DisconnectReason.TIMEOUT, f"missed {self._strikes[key]} consecutive {barrier} barrier(s)"):
                newly.append(pid)
        return newly


    # trigger: DISCONNECT
    def leave(self, reason: DisconnectReason = DisconnectReason.USER_QUIT) -> None:
        """Announce our own departure (best effort: DISCONNECT is unreliable by design)."""
        with self._lock:
            if self.state is State.LEFT:
                return
            self.state = State.LEFT
        self._announce(reason)

    def _announce(self, reason: DisconnectReason) -> None:
        try:
            self.node.broadcast_message(Disconnect(reason=reason))
        except Exception as exc:
            self._log(f"could not broadcast DISCONNECT({reason}): {exc!r}")

    # The one place a peer is disconnected
    def _disconnect(self, peer_id: int, reason: DisconnectReason, detail: str) -> bool:
        with self._lock:
            if self.state is not State.ACTIVE or peer_id not in self.node.live:
                return False                              # idempotent: already gone, unknown, or we are done
            rec = DisconnectRecord(peer_id, DisconnectReason(reason), detail, self._clock())
            self.disconnected[peer_id] = rec
            self.node.mark_disconnected(peer_id)
        self._log(f"peer {peer_id} DISCONNECTED ({rec.reason}): {detail}")
        self._notify(self._disconnect_listeners, rec)
        self._reevaluate()                                # fewer live peers may complete open incidents
        self.check_quorum()
        return True

    def check_quorum(self) -> bool:
        """Section 11.1 / 11.3: fewer than min_players live peers aborts the session. True if aborted."""
        with self._lock:
            if self.state is not State.ACTIVE or self.alive_count() >= self.min_players:
                return False
            self.state = State.ABORTED
        self._log(f"QUORUM LOST: {self.alive_count()} < {self.min_players}; aborting session")
        self._announce(DisconnectReason.QUORUM_LOST)
        self._notify(self._abort_listeners, DisconnectReason.QUORUM_LOST)
        return True


    # Incoming control message
    def handle(self, inc) -> bool:
        """Node subscriber for ERROR and DISCONNECT. Returns True when the message is consumed."""
        msg = inc.message
        if msg is None:
            return False
        if inc.msg_type == MsgType.DISCONNECT:
            self._disconnect(inc.peer_id, msg.reason, f"peer announced DISCONNECT({msg.reason})")
        elif inc.msg_type == MsgType.ERROR:
            rec = ErrorRecord(inc.peer_id, msg.code, msg.offending_peer, self._peer(msg.offending_peer),
                              msg.detail, msg.incident_id, self._clock())
            self._record(rec)
            for fn in list(self._error_handlers.get(msg.code, ())):
                try:
                    fn(rec)
                except Exception as exc:
                    self._log(f"error handler for {msg.code} raised {exc!r}")
        else:
            return False
        return self.consume

    def _record(self, rec: ErrorRecord) -> None:
        with self._lock:
            self.errors.append(rec)
        self._log(f"ERROR {rec.code} from peer {rec.reporter} about seat {rec.offending_seat}"
                  f" (peer {rec.offending_peer}) incident={rec.incident_id}: {rec.detail}")
        self._notify(self._error_listeners, rec)


    # Raising Errors
    def report_violation(self, code, *, peer_id: Optional[int] = None, seat: Optional[int] = None,
                         detail: str = "", disconnect: bool = False) -> bool:
        """Log and broadcast an ERROR about a peer (name it by peer_id or by seat). Always logged;
        the broadcast is rate-limited per (code, peer) so a noisy offender cannot make us flood the
        mesh. disconnect=True also drops the peer (reason PROTOCOL_VIOLATION): use it only for a
        cheat this peer verified itself from broadcast data, such as a failed SEED_REVEAL hash.
        Returns True if an ERROR was broadcast. Accepts scoring.Violation fields directly."""
        code = ErrorCode(code)
        if peer_id is None and seat is not None:
            peer_id = self._peer(seat)
        if seat is None and peer_id is not None:
            seat = self._seat(peer_id)
        if code == ErrorCode.TIMEOUT:                     # TIMEOUT has its own procedure (Section 7.9)
            return peer_id is not None and self.report_timeout(peer_id, detail) is not None
        now = self._clock()
        self._record(ErrorRecord(self.node.my_id, code, seat, peer_id, detail, None, now))
        sent = False
        with self._lock:
            quiet = now - self._last_error_at.get((code, peer_id), -1e9) >= self._rate
            if quiet:
                self._last_error_at[(code, peer_id)] = now
        if seat is not None and quiet:
            sent = self._send_error(ErrorReport(code=code, offending_peer=seat, detail=_clip(detail)))
        if disconnect and peer_id is not None:
            self._disconnect(peer_id, DisconnectReason.PROTOCOL_VIOLATION, f"{code}: {detail}")
        return sent

    def on_malformed(self, addr: tuple, reason: str) -> None:
        """Node.on_malformed hook (Section 11.2): attribute the datagram to a peer through the
        manifest; anything we cannot attribute is logged only."""
        pid = next((p for p, i in self.node.manifest.items() if (i.host, i.port) == tuple(addr)), None)
        self._log(f"MALFORMED datagram from {addr} (peer {pid}): {reason}")
        if pid is not None and pid != self.node.my_id:
            self.report_violation(ErrorCode.MALFORMED_MESSAGE, peer_id=pid, detail=reason)

    def _send_error(self, msg: ErrorReport) -> bool:
        try:
            self.node.broadcast_message(msg)
            return True
        except Exception as exc:
            self._log(f"could not broadcast ERROR {msg.code}: {exc!r}")
            return False


    # Trigger: Timeout Incidents
    def on_channel_failed(self, peer_id: int) -> None:
        """Node.on_channel_failed hook (Section 6.3): one failed channel is NOT a disconnection.
        It is evidence, so it opens a TIMEOUT incident and the other peers test it themselves."""
        self._log(f"channel to peer {peer_id} exceeded RETRY_MAX")
        if self.report_timeout(peer_id, "channel exceeded RETRY_MAX (Section 6.3)") is None:
            self._log(f"no incident opened for peer {peer_id} (not live, or ring not formed yet);"
                      f" the barrier rules will decide")

    def report_timeout(self, peer_id: int, detail: str) -> Optional[str]:
        """We observed peer_id silent (e.g. a RESOURCE_OFFER that never came). Opens an incident and
        broadcasts ERROR{TIMEOUT, incident_id}. Returns the incident id, or None if none was opened.
        Calling it again while our incident for that peer is open returns the same id."""
        with self._lock:
            if self.state is not State.ACTIVE or peer_id not in self.node.live:
                return None
            for inc in self._incidents.values():
                if inc.mine and inc.offender == peer_id and inc.phase is not _Phase.VETOED:
                    return inc.id
            seat = self._seat(peer_id)
            if seat is None:
                return None
            inc = _Incident(secrets.token_hex(INCIDENT_ID_HEX_LEN // 2), peer_id, self._clock(),
                            phase=_Phase.CORROBORATED, mine=True)
            inc.reporters.add(self.node.my_id)
            self._incidents[inc.id] = inc
        self._record(ErrorRecord(self.node.my_id, ErrorCode.TIMEOUT, seat, peer_id, detail, inc.id, self._clock()))
        self._send_error(ErrorReport(code=ErrorCode.TIMEOUT, offending_peer=seat, detail=_clip(detail),
                                     incident_id=inc.id))
        self._evaluate(inc)
        return inc.id
    
    def _on_timeout_report(self, rec: ErrorRecord) -> None:
        """Someone else's TIMEOUT ERROR (original report or echo; both count the same)."""
        if rec.incident_id is None:
            self._log("TIMEOUT ERROR without incident_id: logged, never counted (Section 7.9)")
            return
        if rec.offending_peer is None:
            self._log(f"TIMEOUT ERROR names unknown seat {rec.offending_seat}: ignored")
            return
        if rec.offending_peer == self.node.my_id:
            self._log(f"!! peer {rec.reporter} reports THIS peer as silent (incident {rec.incident_id})")
            return
        with self._lock:
            if (self.state is not State.ACTIVE or rec.offending_peer not in self.node.live
                    or rec.incident_id in self._closed):
                return
            inc = self._incidents.get(rec.incident_id)
            fresh = inc is None
            if fresh:
                inc = self._incidents[rec.incident_id] = _Incident(rec.incident_id, rec.offending_peer,
                                                                   self._clock())
            elif inc.offender != rec.offending_peer:
                self._log(f"incident {inc.id} reused for a different peer: ignored")
                return
            inc.reporters.add(rec.reporter)
        if fresh:
            self._start_probe(inc)
        self._evaluate(inc)

    def _start_probe(self, inc: _Incident, attempt: int = 1) -> None:
        with self._lock:
            inc.attempt, inc.probe_at = attempt, self._clock()    # stamp BEFORE sending: a fast PONG must count
        if not self.probe.start(inc.offender):
            if inc.offender in getattr(self.node, "failed_channels", ()):
                self._corroborate(inc)                    # our own channel already exhausted RETRY_MAX
            else:
                self._close(inc, "cannot send a probe to the offender")

    def tick(self, now: Optional[float] = None) -> None:
        """Advance timers: PING tests (re-send once, then corroborate) and incident expiry."""
        now = self._clock() if now is None else now
        with self._lock:
            open_incidents = list(self._incidents.values())
        for inc in open_incidents:
            if now - inc.created > self._ttl:
                self._close(inc, "expired without consensus; peer stays connected")
            elif inc.phase is _Phase.TESTING:
                self._advance_probe(inc, now)

    def _advance_probe(self, inc: _Incident, now: float) -> None:
        if self.probe.answered_since(inc.offender, inc.probe_at):
            with self._lock:
                inc.phase = _Phase.VETOED
            self._log(f"incident {inc.id}: peer {inc.offender} answered our PING; we will not corroborate")
        elif now - inc.probe_at >= self._t_probe:
            if inc.attempt < 2:
                self._start_probe(inc, attempt=2)         # Section 7.9: re-send the PING once
            else:
                self._corroborate(inc)

    def _corroborate(self, inc: _Incident) -> None:
        with self._lock:
            if inc.phase is not _Phase.TESTING:
                return
            inc.phase = _Phase.CORROBORATED
            inc.reporters.add(self.node.my_id)
            seat = self._seat(inc.offender)
        if seat is not None:                              # echo the SAME incident_id (Section 7.9)
            detail = "corroborated: no PONG after one retry"
            self._record(ErrorRecord(self.node.my_id, ErrorCode.TIMEOUT, seat, inc.offender, detail,
                                     inc.id, self._clock()))                     # Section 8.3: log our own ERROR too
            self._send_error(ErrorReport(code=ErrorCode.TIMEOUT, offending_peer=seat, incident_id=inc.id,
                                         detail=detail))
        self._evaluate(inc)

    def _evaluate(self, inc: _Incident) -> None:
        """Consensus: every other live peer (not us, not the offender) has corroborated."""
        with self._lock:
            if inc.phase is not _Phase.CORROBORATED or inc.offender not in self.node.live:
                return
            agreed = (set(self.node.live) - {inc.offender}) <= inc.reporters
            who = sorted(inc.reporters)
        if agreed:
            self._disconnect(inc.offender, DisconnectReason.TIMEOUT,
                             f"consensus on incident {inc.id} (corroborated by peers {who})")
            self._close(inc, "resolved")

    def _reevaluate(self) -> None:
        with self._lock:
            open_incidents = list(self._incidents.values())
        for inc in open_incidents:
            if inc.offender not in self.node.live:
                self._close(inc, "offender already disconnected")
            else:
                self._evaluate(inc)

    def _close(self, inc: _Incident, why: str) -> None:
        with self._lock:
            if self._incidents.pop(inc.id, None) is None:
                return
            self._closed.append(inc.id)
        self._log(f"incident {inc.id} about peer {inc.offender} closed: {why}")
