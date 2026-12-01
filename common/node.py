import queue
import random
import socket
import threading
import time
from functools import partial
from typing import Callable, NamedTuple, Optional

from verbose import verbose
from .channel import Channel
from message.messages import (Message, Ping, Pong, Hello, HelloAck, PayloadError, deserialize, has_codec,
                              normalize_payload)
from .protocol import (DIRECTED_TYPES, LOBBY_PORT, LOBBY_TYPES, UNRELIABLE_TYPES, MalformedPacket, MsgType,
                      Packet, PeerInfo, Timing, decode, encode)


def local_ip() -> str:
    for target in ("8.8.8.8", "10.255.255.255"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 9))
            return s.getsockname()[0]
        except OSError:
            continue
        finally:
            s.close()
    return "127.0.0.1"


def open_lobby_socket(port: int = LOBBY_PORT) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", port))
    s.settimeout(0.05)
    return s

def open_game_socket(host: str = "0.0.0.0", port: int = 0) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.bind((host, port))
    s.settimeout(0.2)
    return s


class Incoming(NamedTuple):
    peer_id: int
    msg_type: MsgType
    payload: dict
    packet: Packet
    message: Optional[Message] = None      # typed, validated view of `payload` (None if no codec exists)


class Node:
    def __init__(self, sock: socket.socket, session_id: bytes, my_id: int, manifest: dict,
                 timing: Optional[Timing] = None, drop_rate: float = 0.0,
                 rng: Optional[random.Random] = None,
                 on_channel_failed: Optional[Callable[[int], None]] = None,
                 on_malformed: Optional[Callable[[tuple, str], None]] = None,
                 validate_outgoing: bool = True):
        self.sock, self.session_id, self.my_id = sock, session_id, my_id
        self.validate_outgoing = validate_outgoing   # False lets a test client send deliberately bad payloads
        self.manifest: dict = dict(manifest)                
        self.t = timing or Timing()
        self.drop_rate, self._rng = drop_rate, rng or random.Random()   
        self.on_channel_failed, self.on_malformed = on_channel_failed, on_malformed
        self.peer_ids = sorted(p for p in self.manifest if p != my_id)
        self.channels = {pid: Channel(pid, my_id, session_id, partial(self._transmit, pid), self.t,
                                      on_failed=self._channel_failed) for pid in self.peer_ids}
        self.live = set(self.peer_ids)                       
        self.failed_channels: set = set()                    
        self.inbox: "queue.Queue[Incoming]" = queue.Queue()
        self._subscribers: dict = {}  
        self._cond = threading.Condition()
        self._hello_acked: set = set()
        self._hello_sent: set = set()
        self._running = False
        self._threads: list = []

    def start(self) -> None:
        self._running = True
        for fn in (self._recv_loop, self._timer_loop):
            th = threading.Thread(target=fn, daemon=True)
            th.start()
            self._threads.append(th)

    def stop(self) -> None:
        self._running = False
        for th in self._threads:
            th.join(timeout=1)
        try:
            self.sock.close()
        except OSError:
            pass

    def _encode_payload(self, msg_type: MsgType, payload) -> dict:
        """The single outgoing choke point: Message or dict -> validated payload dict."""
        if isinstance(payload, Message):
            if payload.TYPE != msg_type:
                raise ValueError(f"{type(payload).__name__} is a {payload.TYPE.name}, not a {msg_type.name}")
            return payload.to_payload(strict=self.validate_outgoing)
        if self.validate_outgoing and has_codec(msg_type):
            return normalize_payload(msg_type, payload)
        return payload

    def _send_encoded(self, peer_id: int, msg_type: MsgType, body: dict) -> bool:
        ch = self.channels[peer_id]
        if msg_type in UNRELIABLE_TYPES:
            return ch.send_unreliable(msg_type, body)
        return ch.send(msg_type, body)

    def send(self, peer_id: int, msg_type: MsgType, payload) -> bool:
        """`payload` may be a typed Message (preferred) or a plain dict (still accepted)."""
        return self._send_encoded(peer_id, msg_type, self._encode_payload(msg_type, payload))

    def broadcast(self, msg_type: MsgType, payload) -> list:
        if msg_type in DIRECTED_TYPES or msg_type in LOBBY_TYPES:
            raise ValueError(f"{msg_type.name} is not a game broadcast message")
        body = self._encode_payload(msg_type, payload)        # validate once, not once per peer
        return [pid for pid in sorted(self.live) if self._send_encoded(pid, msg_type, body)]

    def send_message(self, peer_id: int, msg: Message) -> bool:
        return self.send(peer_id, msg.TYPE, msg)

    def broadcast_message(self, msg: Message) -> list:
        return self.broadcast(msg.TYPE, msg)

    def ping(self, peer_id: int) -> bool:
        return self.send_message(peer_id, Ping(sent_at_ms=time.monotonic_ns() // 1_000_000))

    def subscribe(self, msg_types, handler: Callable[["Incoming"], bool]) -> None:
        """Route incoming messages of these types to `handler` BEFORE they reach the inbox.
        The handler returns True if it consumed the message (it is then not queued), False to
        let it continue to the inbox. It runs on the receive thread, so it must not block.
        This lets control-plane modules (disconnect/error handling) work in every game phase."""
        for t in msg_types:
            self._subscribers.setdefault(MsgType(t), []).append(handler)

    def _consumed_by_subscriber(self, inc: "Incoming") -> bool:
        for handler in self._subscribers.get(inc.msg_type, ()):
            try:
                if handler(inc):
                    return True
            except Exception as exc:                          # a buggy subscriber must not kill the receive loop
                verbose.info("SUBSCRIBER", f"subscriber for {inc.msg_type.name} raised {exc!r}")
        return False

    def mark_disconnected(self, peer_id: int) -> None:
        self.live.discard(peer_id)

    def recv(self, timeout: Optional[float] = None) -> Optional[Incoming]:
        try:
            return self.inbox.get(timeout=timeout)
        except queue.Empty:
            return None

    def _transmit(self, peer_id: int, pkt: Packet) -> None:
        info: PeerInfo = self.manifest[peer_id]
        verbose.packet("SEND",f"peer {peer_id}", pkt.msg_type, pkt.seq, f"ack={pkt.ack}")
        try:
            self.sock.sendto(encode(pkt), (info.host, info.port))
        except OSError as exc:      
            verbose.info("SEND", f"sendto peer {peer_id} failed: {exc}")

    def _channel_failed(self, peer_id: int) -> None:
        self.failed_channels.add(peer_id)
        verbose.info("CHANNEL", f"channel to peer {peer_id} FAILED after {self.t.retry_max} timeouts")
        if self.on_channel_failed:
            self.on_channel_failed(peer_id)

    def _recv_loop(self) -> None:
        while self._running:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except ConnectionResetError:
                continue             
            except OSError:
                if self._running:
                    continue
                break
            if self.drop_rate and self._rng.random() < self.drop_rate:
                continue
            self._handle_datagram(data, addr)

    def _timer_loop(self) -> None:
        while self._running:
            for ch in self.channels.values():
                ch.tick()
            time.sleep(0.02)

    def _handle_datagram(self, data: bytes, addr: tuple) -> None:
        try:
            pkt = decode(data)
        except MalformedPacket as exc:
            verbose.info("MALFORMED", f"MALFORMED datagram from {addr[0]}:{addr[1]}: {exc}")
            if self.on_malformed:
                self.on_malformed(addr, str(exc))
            return
        if pkt.session_id != self.session_id or pkt.msg_type in LOBBY_TYPES:
            return                  
        ch = self.channels.get(pkt.sender)
        if ch is None or pkt.sender not in self.live:
            verbose.info("PEER", f"ignoring datagram from unknown/disconnected peer id {pkt.sender}")
            return
        verbose.packet("RECV", f"peer {pkt.sender}", pkt.msg_type, pkt.seq, f"ack={pkt.ack}")
        for p in ch.on_packet(pkt):
            self._dispatch(pkt.sender, p)

    def _dispatch(self, pid: int, pkt: Packet) -> None:
        t, body = pkt.msg_type, pkt.payload or {}
        try:
            msg = deserialize(t, body) if has_codec(t) else None   # one validation point for every type
        except PayloadError as exc:
            # The channel already ACKed this packet, so the sender will not retransmit it;
            # we drop it and report it (Section 11.2: MALFORMED_MESSAGE).
            self._malformed(pid, str(exc))
            return
        ch = self.channels[pid]
        if t == MsgType.PING:
            self.send_message(pid, Pong(echo_sent_at_ms=msg.sent_at_ms))
        elif t == MsgType.PONG:
            rtt = max((time.monotonic_ns() // 1_000_000 - msg.echo_sent_at_ms) / 1000.0, 0.0005)
            ch.note_rtt(rtt)
            ch.last_pong = time.monotonic()
            self.inbox.put(Incoming(pid, MsgType.PONG, body, pkt, msg))
        elif t == MsgType.HELLO:
            self._send_hello(pid)
            self.send_message(pid, HelloAck())
        elif t == MsgType.HELLO_ACK:
            with self._cond:
                self._hello_acked.add(pid)
                self._cond.notify_all()
        else:
            inc = Incoming(pid, MsgType(t), body, pkt, msg)
            if not self._consumed_by_subscriber(inc):
                self.inbox.put(inc)

    def _malformed(self, pid: int, reason: str) -> None:
        verbose.info("MALFORMED",f"MALFORMED payload from peer {pid}: {reason}")
        if self.on_malformed:
            self.on_malformed((self.manifest[pid].host, self.manifest[pid].port), reason)

    def _send_hello(self, pid: int) -> None:
        with self._cond:
            if pid in self._hello_sent:
                return
            self._hello_sent.add(pid)
        self.send_message(pid, Hello())

    def handshake(self, timeout: Optional[float] = None) -> set:
        
        timeout = self.t.t_join_timeout if timeout is None else timeout
        for pid in self.peer_ids:
            self._send_hello(pid)
        deadline = time.monotonic() + timeout
        with self._cond:
            while not set(self.peer_ids) <= self._hello_acked:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            return set(self._hello_acked)
