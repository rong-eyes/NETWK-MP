import hashlib
import json
import secrets
import struct
import time
from dataclasses import dataclass
from typing import Optional

from verbose import verbose
from common.node import Incoming, Node
from common.protocol import MAX_PLAYERS, MIN_PLAYERS, MsgType

_HEX = set("0123456789abcdef")


def _is_hex(value, length: int) -> bool:
    return isinstance(value, str) and len(value) == length and set(value) <= _HEX


class SeedingAborted(Exception):
    """Raised when quorum is lost or a fatal protocol violation aborts seeding."""


@dataclass
class SeedResult:
    seed: bytes
    ring: list[int]                         
    seat_of: dict[int, int]                
    my_seat: int
    wonders: dict[int, tuple[str, str]]      
    selected_guilds: list[str]             
    age_decks: dict[int, list[str]]       
    my_hands: dict[int, list[str]]           


class DeterministicPRNG:

    def __init__(self, seed: bytes, domain: bytes = b""):
        self.seed = seed
        self.domain = domain
        self.counter = 0

    def next_u64(self) -> int:
        digest = hashlib.sha256(
            self.seed + self.domain + struct.pack("!Q", self.counter)
        ).digest()
        self.counter += 1
        return struct.unpack("!Q", digest[:8])[0]

    def randbelow(self, n: int) -> int:
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            x = self.next_u64()
            if x < limit:
                return x % n

    def shuffle(self, items: list) -> list:
        arr = list(items)
        for i in range(len(arr) - 1, 0, -1):
            j = self.randbelow(i + 1)
            arr[i], arr[j] = arr[j], arr[i]
        return arr


def load_json(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def derive_game_setup(
    seed: bytes,
    live_peer_ids: list[int],
    my_peer_id: int,
    cards_data: list[dict],
    wonders_data: list[dict],
    both_sides: bool = True,
) -> SeedResult:
    """Deterministically derives Ring, Wonders, Guilds, and Age decks from shared seed (Sec 7.6-7.7)."""
    participants = sorted(live_peer_ids)
    k = len(participants)
    if not (MIN_PLAYERS <= k <= MAX_PLAYERS):
        raise SeedingAborted(f"Cannot derive setup: {k} players is outside [{MIN_PLAYERS}, {MAX_PLAYERS}]")

    # ring order: sort k live peer_ids ascending by SHA256(seed || peer_id_byte)
    ring = sorted(
        participants,
        key=lambda pid: hashlib.sha256(seed + bytes([pid])).digest(),
    )
    seat_of = {pid: seat for seat, pid in enumerate(ring)}
    my_seat = seat_of[my_peer_id]

    # wonder board assignment: sort 7 boards ascending by SHA256(seed || board_name)
    board_names = [w["name"] for w in wonders_data]
    chosen_boards = sorted(
        board_names,
        key=lambda name: hashlib.sha256(seed + name.encode("utf-8")).digest(),
    )[:k]

    wonders: dict[int, tuple[str, str]] = {}
    for seat, bname in enumerate(chosen_boards):
        if both_sides:
            side_digest = hashlib.sha256(seed + bname.encode("utf-8") + b"side").digest()
            side = "B" if (side_digest[-1] & 1) else "A"
        else:
            side = "A"
        wonders[seat] = (bname, side)

    # guild card selection: sort 10 Guilds ascending by SHA256(seed || card_name), take k + 2
    guild_names = [c["name"] for c in cards_data if c["color"] == "PURPLE"]
    selected_guilds = sorted(
        guild_names,
        key=lambda name: hashlib.sha256(seed + name.encode("utf-8")).digest(),
    )[: k + 2]

    #build and shuffle Age I, II, and III decks (Sec 7.6 & 7.7)
    age_decks: dict[int, list[str]] = {}
    my_hands: dict[int, list[str]] = {}
    for age in (1, 2, 3):
        pool: list[str] = []
        for card in cards_data:
            if card["age"] == age and card["color"] != "PURPLE":
                qty = card["counts"][str(k)]
                pool.extend([card["name"]] * qty)
        if age == 3:
            pool.extend(selected_guilds)

        prng = DeterministicPRNG(seed, domain=f"age-{age}".encode("utf-8"))
        shuffled = prng.shuffle(pool)
        if len(shuffled) != 7 * k:
            raise ValueError(f"Age {age} deck built {len(shuffled)} cards, expected {7 * k}")
        age_decks[age] = shuffled
        my_hands[age] = shuffled[my_seat * 7 : (my_seat + 1) * 7]

    return SeedResult(
        seed=seed,
        ring=ring,
        seat_of=seat_of,
        my_seat=my_seat,
        wonders=wonders,
        selected_guilds=selected_guilds,
        age_decks=age_decks,
        my_hands=my_hands,
    )


class RandomnessCeremony:
    """Executes Section 7.6 commit-reveal randomness and RING_CONFIRM verification over Node."""

    def __init__(
        self,
        node: Node,
        cards_data: list[dict],
        wonders_data: list[dict],
        both_sides: bool = True,
        min_players: int = MIN_PLAYERS,
    ):
        self.node = node
        self.cards_data = cards_data
        self.wonders_data = wonders_data
        self.both_sides = both_sides
        self.min_players = min_players
        self.my_nonce = secrets.token_bytes(32)
        self.my_commitment = hashlib.sha256(self.my_nonce).hexdigest()
        self.deferred: list[Incoming] = []  

    def _drop_peer(self, pid: int, reason: str) -> None:
        verbose.info(f"SEEDING: marking peer {pid} DISCONNECTED ({reason})")
        self.node.mark_disconnected(pid)
        if len(self.node.live) + 1 < self.min_players:
            self.node.broadcast(MsgType.DISCONNECT, {"reason": "QUORUM_LOST"})
            raise SeedingAborted(f"Quorum lost during seeding ({reason})")

    def _broadcast_error(self, code: str, offending_peer: int, detail: str) -> None:
        verbose.info(f"SEEDING ERROR [{code}] offending={offending_peer}: {detail}")
        self.node.broadcast(
            MsgType.ERROR,
            {"code": code, "offending_peer": offending_peer, "detail": detail},
        )

    def _collect_barrier(self, expected_type: MsgType, timeout: float, validator) -> dict[int, dict]:
        """Collects one valid message of `expected_type` from every live peer within `timeout`."""
        received: dict[int, dict] = {}
        deadline = time.monotonic() + timeout

        while not (self.node.live <= set(received)):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            msg = self.node.recv(timeout=min(remaining, 0.1))
            if msg is None:
                continue
            if msg.peer_id not in self.node.live:
                continue
            if msg.msg_type in (MsgType.DIRECT_MESSAGE, MsgType.GROUP_MESSAGE):
                self.deferred.append(msg)
                continue
            if msg.msg_type != expected_type:
                self._broadcast_error(
                    "OUT_OF_PHASE",
                    msg.peer_id,
                    f"expected {expected_type.name}, got {msg.msg_type.name}",
                )
                continue
            if msg.peer_id in received:
                continue
            if validator(msg.peer_id, msg.payload):
                received[msg.peer_id] = msg.payload

        # any live peer that missed the barrier before timeout is dropped 
        missing = sorted(self.node.live - set(received))
        for pid in missing:
            self._drop_peer(pid, f"missed {expected_type.name} barrier")

        return received

    def run(self) -> SeedResult:
        timeout = self.node.t.t_seed_timeout

        self.node.broadcast(MsgType.SEED_COMMIT, {"commitment": self.my_commitment})
        commits: dict[int, str] = {}

        def valid_commit(pid: int, body: dict) -> bool:
            c = body.get("commitment")
            if not _is_hex(c, 64):
                self._broadcast_error("MALFORMED_MESSAGE", pid, "invalid SEED_COMMIT commitment")
                return False
            commits[pid] = c
            return True

        self._collect_barrier(MsgType.SEED_COMMIT, timeout, valid_commit)

        self.node.broadcast(MsgType.SEED_REVEAL, {"nonce": self.my_nonce.hex()})
        nonces: dict[int, bytes] = {self.node.my_id: self.my_nonce}
        mismatched: list[int] = []

        def valid_reveal(pid: int, body: dict) -> bool:
            n_hex = body.get("nonce")
            if not _is_hex(n_hex, 64):
                self._broadcast_error("MALFORMED_MESSAGE", pid, "invalid SEED_REVEAL nonce")
                return False
            raw_nonce = bytes.fromhex(n_hex)
            if hashlib.sha256(raw_nonce).hexdigest() != commits[pid]:
                self._broadcast_error(
                    "COMMITMENT_MISMATCH",
                    pid,
                    f"SEED_REVEAL from peer {pid} did not match SEED_COMMIT",
                )
                mismatched.append(pid)
                return True 
            nonces[pid] = raw_nonce
            return True

        self._collect_barrier(MsgType.SEED_REVEAL, timeout, valid_reveal)

        for pid in mismatched:
            self._drop_peer(pid, "COMMITMENT_MISMATCH on SEED_REVEAL")

        surviving_ids = sorted([self.node.my_id] + list(self.node.live))
        h = hashlib.sha256()
        for pid in surviving_ids:
            h.update(nonces[pid])
        shared_seed = h.digest()

        result = derive_game_setup(
            seed=shared_seed,
            live_peer_ids=surviving_ids,
            my_peer_id=self.node.my_id,
            cards_data=self.cards_data,
            wonders_data=self.wonders_data,
            both_sides=self.both_sides,
        )

        my_board, my_side = result.wonders[result.my_seat]
        self.node.broadcast(
            MsgType.RING_CONFIRM,
            {
                "seat": result.my_seat,
                "wonder_board": my_board,
                "wonder_side": my_side,
            },
        )

        def valid_ring_confirm(pid: int, body: dict) -> bool:
            seat = body.get("seat")
            board = body.get("wonder_board")
            side = body.get("wonder_side")
            if (
                not isinstance(seat, int)
                or isinstance(seat, bool)
                or not isinstance(board, str)
                or side not in ("A", "B")
            ):
                self._broadcast_error("MALFORMED_MESSAGE", pid, f"malformed RING_CONFIRM: {body}")
                return False

            expected_seat = result.seat_of[pid]
            expected_board, expected_side = result.wonders[expected_seat]
            if (seat, board, side) != (expected_seat, expected_board, expected_side):
                self._broadcast_error(
                    "RING_MISMATCH",
                    expected_seat,
                    f"peer {pid} claimed ({seat}, {board}, {side}), expected ({expected_seat}, {expected_board}, {expected_side})",
                )
                raise SeedingAborted(f"RING_MISMATCH from peer {pid}")
            return True

        self._collect_barrier(MsgType.RING_CONFIRM, timeout, valid_ring_confirm)
        verbose.info("SEEDING", f"SEEDING complete: seat={result.my_seat}, wonder={my_board} ({my_side}), ring={result.ring}")
        return result


def run_randomness_ceremony(
    node: Node,
    cards_path: str = "randomness_ceremony/cards.json",
    wonders_path: str = "randomness_ceremony/wonders.json",
    both_sides: bool = True,
) -> tuple[SeedResult, list[Incoming]]:
    """Convenience entrypoint returning (SeedResult, any_buffered_chat_messages)."""
    cards_data = load_json(cards_path)
    wonders_data = load_json(wonders_path)
    ceremony = RandomnessCeremony(node, cards_data, wonders_data, both_sides=both_sides)
    return ceremony.run(), ceremony.deferred
