import dataclasses
import ipaddress
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Optional, Union

from common.constants import (INCIDENT_ID_HEX_LEN, LOBBY_PEER_ID_HEX_LEN, SHA256_HEX_LEN, Action,
                              DisconnectReason, ErrorCode, Resource)
from protocol import (MAX_PLAYERS, TYPE_BARE_ACK, MalformedPacket, MsgType, Packet, decode, encode)

INT_MIN, INT_MAX = -(2 ** 63), 2 ** 63 - 1   # sanity bound so a hostile peer cannot send a huge int
HAND_SIZE = 7                                # cards dealt per Age (Section 3)
TURNS_PER_AGE = 6
TEXT_MAX_BYTES = 1000                        # DIRECT_MESSAGE / GROUP_MESSAGE, Section 8.3
DETAIL_MAX_BYTES = 1000                      # ERROR.detail (RFC gives no limit; this is ours)
DISPLAY_NAME_MAX_BYTES = 256                 # LOBBY_PRESENCE.display_name (RFC gives no limit)
CARD_ID_MAX_BYTES = 64                       # longest name in card_database.py is 19
QTY_MAX = 99                                 # resource quantity sanity bound
MAX_STAGE_INDEX = 4                          # boards have 2-4 stages; 0- or 1-based both fit

class WonderSide(StrEnum):
    """RING_CONFIRM.wonder_side. Not in common.constants yet; may move there later."""
    A = "A"
    B = "B"

"""
    Errors Here
"""

class PayloadError(MalformedPacket, ValueError):
    """
        A payload that breaks the RFC. Subclasses Malformed so existing 'except MalformedPacket' handlers still catch it, and ValueError coz buildinga nd invalid message in game code is a programming error"
    """

    error_code = ErrorCode.MALFORMED_MESSAGE

    def __init__(self, reason: str, field: str = "", msg_type: Optional[int] = None):
        super().__init__(reason)
        self.reason, self.field, self.msg_type = reason, field, msg_type

    def with_prefix(self, prefix: str) -> "PayloadError":
        """Called while an error bubbles up through a container so the path reads
        cost_paid.resources_bought[1].qty rather than just qty."""

        if not self.field:
            field = prefix
        elif self.field.startswith("["):
            field = prefix + self.field
        else:
            field = f"{prefix}.{self.field}"
        return PayloadError(self.reason, field, self.msg_type)

    def in_message(self, msg_type: int) -> "PayloadError":
        return PayloadError(self.reason, self.field, msg_type)

    def __str__(self) -> str:
        name = getattr(self.msg_type, "name", None) or (f"0x{int(self.msg_type):02x}" if self.msg_type is not None else "") 
        where = ".".join(p for p in (name, self.field) if p)
        return f"{where}: {self.reason}" if where else self.reason



class Codec: 
    def check(self, value: Any) -> Any:
        raise NotImplementedError

    def dump(self, value: Any) -> Any:
        return value

class Int(Codec):
    """Unsigned/signed decimal integer. bool is rejected (True is an int in Python, not in JSON)
    and so are floats"""

    def __init__(self, minimum: int = INT_MIN, maximum: int = INT_MAX):
        self.min, self.max = minimum, maximum


    def check(self, value):
        if isinstance(value, bool) or not isinstance(value, int):
            raise PayloadError(f"expected an integer, got {type(value).__name__}")
        
        if not self.min <= value <= self.max:
            raise PayloadError(f"{value} is outside {self.min}..{self.max}")
        return value


class Str(Codec):
    """UTF-8 text bounded in BYTES (Section 8.3 states chat limits in bytes, not characters)."""

    def __init__(self, min_bytes: int = 0, max_bytes: int = TEXT_MAX_BYTES):
        self.min, self.max = min_bytes, max_bytes

    def check(self, value):
        if not isinstance(value, str):
            raise PayloadError(f"expected a string, got {type(value).__name__}")
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:               # lone surrogate smuggled in via a JSON \ud800 escape
            raise PayloadError("string is not valid UTF-8") from None
        if not self.min <= size <= self.max:
            raise PayloadError(f"string is {size} bytes, allowed {self.min}..{self.max}")
        return value

class Hex(Codec):
    """Lowercase hex, no 0x prefix, exact length (Section 8.2). Uppercase is rejected on purpose:
    commitments are compared as strings, so one canonical spelling avoids ambiguity."""

    def __init__(self, length: int):
        self.length, self._re = length, re.compile(rf"[0-9a-f]{{{length}}}")

    def check(self, value):
        if not isinstance(value, str):
            raise PayloadError(f"expected a hex string, got {type(value).__name__}")
        if not self._re.fullmatch(value):
            raise PayloadError(f"expected {self.length} lowercase hex characters")
        return value

class IPv4(Codec):
    """Dotted IPv4 literal (the game sockets are AF_INET). The empty string is kept as 'use the
    datagram's source address', which lobby.py already relies on. Requiring a literal also means
    a hostile LOBBY_PRESENCE can never make sendto() perform a blocking DNS lookup."""

    def check(self, value):
        if not isinstance(value, str):
            raise PayloadError(f"expected an IPv4 string, got {type(value).__name__}")
        if value:
            try:
                ipaddress.IPv4Address(value)
            except ValueError:
                raise PayloadError(f"{value[:40]!r} is not an IPv4 address") from None
        return value


class Choice(Codec):
    """One member of a StrEnum from common.constants. Accepts the member or its string value,
    always returns the member (which still == the plain string, so existing code keeps working)."""

    def __init__(self, enum_cls):
        self.enum_cls = enum_cls

    def check(self, value):
        if not isinstance(value, str):
            raise PayloadError(f"expected one of {[m.value for m in self.enum_cls]}")
        try:
            return self.enum_cls(value)
        except ValueError:
            raise PayloadError(f"{value[:40]!r} is not one of {[m.value for m in self.enum_cls]}") from None

    def dump(self, value):
        return str(value.value)


class ListOf(Codec):
    """Bounded JSON array. Stored as a tuple so a received message is genuinely immutable."""

    def __init__(self, item: Codec, min_len: int = 0, max_len: int = 64, unique: bool = False):
        self.item, self.min, self.max, self.unique = item, min_len, max_len, unique

    def check(self, value):
        if not isinstance(value, (list, tuple)):
            raise PayloadError(f"expected an array, got {type(value).__name__}")
        if not self.min <= len(value) <= self.max:
            raise PayloadError(f"array has {len(value)} items, allowed {self.min}..{self.max}")
        out = []
        for i, element in enumerate(value):
            try:
                out.append(self.item.check(element))
            except PayloadError as exc:
                raise exc.with_prefix(f"[{i}]") from None
        if self.unique and len(set(out)) != len(out):
            raise PayloadError("array items must be unique")
        return tuple(out)

    def dump(self, value):
        return [self.item.dump(v) for v in value]


class Nested(Codec):
    """A JSON object described by a Record (a message body that is not itself a message)."""

    def __init__(self, record_cls: type):
        self.record_cls = record_cls

    def check(self, value):
        if isinstance(value, self.record_cls):
            return value
        if not isinstance(value, dict):
            raise PayloadError(f"expected an object, got {type(value).__name__}")
        return self.record_cls.from_dict(value)

    def dump(self, value):
        return value.to_dict()


_CODEC = "codec"

def spec(codec: Codec, *, optional: bool = False):
    """Declare one field: `age: int = spec(Int(1, 3))`. optional=True means it may be omitted
    (the attribute is then None)."""
    meta = {_CODEC: codec}
    return dataclasses.field(default=None, metadata=meta) if optional else dataclasses.field(metadata=meta)



"""
Record / Message base classes: the generic machinery. Concrete messages never override it.
"""

class Record: 
    """Base for every schema'd JSON object. Subclasses are frozen kw_only dataclasses whose
    fields are declared with spec()."""   

    def __post_init__(self):
        for f in dataclasses.fields(self):
            codec = f.metadata.get(_CODEC)
            if codec is None:
                raise TypeError(f"{type(self).__name__}.{f.name} was declared without spec(...)")
            value = getattr(self, f.name)
            if value is None:
                if f.default is dataclasses.MISSING:
                    raise PayloadError("missing required field", f.name)
                continue
            try:
                value = codec.check(value)
            except PayloadError as exc:
                raise exc.with_prefix(f.name) from None
            object.__setattr__(self, f.name, value)      # frozen dataclass: normalise via object.__setattr__
        self.check()

    def check(self) -> None:
        """Structural, single-message rules enforced in BOTH directions. Raise PayloadError."""

    @classmethod
    def from_dict(cls, raw: dict):
        if not isinstance(raw, dict):
            raise PayloadError("expected a JSON object")
        kwargs = {}
        for f in dataclasses.fields(cls):
            if raw.get(f.name) is not None:
                kwargs[f.name] = raw[f.name]
            elif f.default is dataclasses.MISSING:
                raise PayloadError("missing required field", f.name)
        return cls(**kwargs)                 # unknown keys in `raw` are never read, i.e. ignored

    def to_dict(self) -> dict:
        out = {}
        for f in dataclasses.fields(self):
            value = getattr(self, f.name)
            if value is not None:
                out[f.name] = f.metadata[_CODEC].dump(value)
        return out


class Message(Record):
    """Base for the 25 wire messages. Class attributes are filled in by @message / .variant()."""

    TYPE: ClassVar[Optional[MsgType]] = None
    TAG_FIELD: ClassVar[Optional[str]] = None     # set on a discriminated base, e.g. "action"
    TAG: ClassVar[Any] = None                     # set on each variant, e.g. Action.BUILD
    _variants: ClassVar[dict] = {}

    def __post_init__(self):
        try:
            super().__post_init__()
        except PayloadError as exc:
            raise exc.in_message(self.TYPE) from None

    # ---- decoding ----
    @classmethod
    def decode(cls, payload: dict) -> "Message":
        """Entry point used by the registry; resolves a variant first when the base has one."""
        if not isinstance(payload, dict):
            raise PayloadError("payload is not a JSON object", msg_type=cls.TYPE)
        target = cls
        if cls.TAG_FIELD is not None:
            tag = payload.get(cls.TAG_FIELD)
            if not isinstance(tag, str):
                raise PayloadError("missing required field", cls.TAG_FIELD, cls.TYPE)
            target = cls._variants.get(tag)
            if target is None:
                raise PayloadError(f"unknown {cls.TAG_FIELD} {tag[:40]!r}", cls.TAG_FIELD, cls.TYPE)
        try:
            return target.from_dict(payload)
        except PayloadError as exc:
            raise exc.in_message(cls.TYPE) from None

    # ---- encoding ----
    def check_outgoing(self) -> None:
        """Rules enforced only when WE send (see POLICY in the module docstring)."""

    def to_payload(self, strict: bool = True) -> dict:
        if self.TAG_FIELD is not None and self.TAG is None:
            raise TypeError(f"{type(self).__name__} is a discriminated base; send one of its variants")
        try:
            if strict:
                self.check_outgoing()
            out = {self.TAG_FIELD: str(self.TAG)} if self.TAG_FIELD else {}
            out.update(self.to_dict())
            if strict:
                _assert_fits(self.TYPE, out)
        except PayloadError as exc:
            raise exc.in_message(self.TYPE) from None
        return out

    @classmethod
    def variant(cls, tag):
        """Register a subclass as the shape used when payload[TAG_FIELD] == tag."""
        if cls.TAG_FIELD is None:
            raise TypeError(f"{cls.__name__} was not registered with a discriminator")

        def register_variant(sub):
            sub.TAG = tag
            cls._variants[str(tag)] = sub
            return sub
        return register_variant


"""
    Registry Here
"""

_REGISTRY: dict = {}

def message(msg_type: MsgType, *, discriminator: Optional[str] = None):
    """Class decorator that binds a Message class to a wire type. Apply it ABOVE @dataclass."""

    def register(cls):
        if msg_type in _REGISTRY:
            raise ValueError(f"{msg_type!r} is already registered to {_REGISTRY[msg_type].__name__}")
        cls.TYPE = msg_type
        if discriminator is not None:
            cls.TAG_FIELD, cls._variants = discriminator, {}
        _REGISTRY[msg_type] = cls
        return cls
    return register


def has_codec(msg_type: int) -> bool:
    return msg_type in _REGISTRY


def message_class(msg_type: int) -> type:
    try:
        return _REGISTRY[msg_type]
    except KeyError:
        raise PayloadError("no codec registered for this message type", msg_type=msg_type) from None


def unregistered_types() -> list:
    """MsgType values with no codec yet; the test-suite asserts this is empty."""
    return [t for t in MsgType if t not in _REGISTRY]


def _assert_fits(msg_type, payload: dict) -> None:
    """Dry-run protocol.encode so the 1200-byte limit is enforced HERE, on the caller's thread,
    instead of surfacing later as a ValueError inside Channel's timer thread. JSON escaping can
    make a 1000-byte chat line larger than 1000 bytes on the wire, so checking the text alone
    would not be enough."""
    try:
        encode(Packet(msg_type, b"\x00" * 16, 0, payload=payload))
    except ValueError as exc:
        raise PayloadError(str(exc)) from None


# Public API Here

def deserialize(msg_type: int, payload: dict) -> Message:
    """payload dict -> typed Message. Raises PayloadError."""
    return message_class(msg_type).decode(payload)


def serialize(msg: Message, strict: bool = True) -> tuple:
    """typed Message -> (MsgType, payload dict)."""
    return msg.TYPE, msg.to_payload(strict)


def normalize_payload(msg_type: int, payload: dict) -> dict:
    """Validate a hand-built dict and return its canonical form (unknown fields dropped).
    Lets code that still builds raw dicts get the same checking as typed messages."""
    return deserialize(msg_type, payload).to_payload()


def to_packet(msg: Message, session_id: bytes, sender: int, seq: int = 0, ack: int = 0, flags: int = 0) -> Packet:
    return Packet(msg.TYPE, session_id, sender, seq, ack, flags, msg.to_payload())


def from_packet(pkt: Packet) -> Message:
    if pkt.msg_type == TYPE_BARE_ACK or pkt.payload is None:
        raise PayloadError("a bare ACK carries no message")
    return deserialize(pkt.msg_type, pkt.payload)


def to_bytes(msg: Message, session_id: bytes, sender: int, seq: int = 0, ack: int = 0, flags: int = 0) -> bytes:
    return encode(to_packet(msg, session_id, sender, seq, ack, flags))


def from_bytes(data: bytes) -> tuple:
    """bytes -> (Packet, Message). Raises MalformedPacket (framing) or PayloadError (payload)."""
    pkt = decode(data)
    return pkt, from_packet(pkt)



# Shared field specs (Section 8.2). Codecs are stateless, so instances are shared.

AGE = Int(1, 3)
TURN = Int(1, TURNS_PER_AGE)
SEAT = Int(0, MAX_PLAYERS - 1)
QTY = Int(1, QTY_MAX)
COINS = Int(0)
SHA256_HEX = Hex(SHA256_HEX_LEN)
LOBBY_PEER_ID = Hex(LOBBY_PEER_ID_HEX_LEN)
INCIDENT_ID = Hex(INCIDENT_ID_HEX_LEN)
CARD_ID = Str(1, CARD_ID_MAX_BYTES)           # opaque identifier (Section 8.2); NOT looked up in the card DB
CARD_LIST = ListOf(CARD_ID, max_len=HAND_SIZE)
FRAMEKW = dict(frozen=True, kw_only=True)




# Nested records

@dataclass(**FRAMEKW)
class ResourcePurchase(Record):
    """One entry of ACTION_ANNOUNCE.cost_paid.resources_bought."""
    from_seat: int = spec(SEAT)
    resource: Resource = spec(Choice(Resource))
    qty: int = spec(QTY)


@dataclass(**FRAMEKW)
class CostPaid(Record):
    coins: int = spec(COINS)
    resources_bought: tuple = spec(ListOf(Nested(ResourcePurchase), max_len=32))

    @property
    def is_free(self) -> bool:
        """True when nothing was paid at all: the chain_from case of Section 7.8 step 5."""
        return self.coins == 0 and not self.resources_bought


@dataclass(**FRAMEKW)
class FinalScore(Record):
    """One entry of GAME_END.final_scores."""
    seat: int = spec(SEAT)
    total: int = spec(Int())                  # military tokens can make a total negative
    coins: int = spec(COINS)




# Lobby phase (0x01-0x04): unreliable broadcasts, header sender is the 0xFFFF sentinel
@message(MsgType.LOBBY_PRESENCE)
@dataclass(**FRAMEKW)
class LobbyPresence(Message):
    lobby_peer_id: str = spec(LOBBY_PEER_ID)
    display_name: str = spec(Str(0, DISPLAY_NAME_MAX_BYTES))
    host: str = spec(IPv4())
    port: int = spec(Int(1, 65535))


@message(MsgType.LOBBY_LEAVE)
@dataclass(**FRAMEKW)
class LobbyLeave(Message):
    lobby_peer_id: str = spec(LOBBY_PEER_ID)


@message(MsgType.LOBBY_START_VOTE)
@dataclass(**FRAMEKW)
class LobbyStartVote(Message):
    participants: tuple = spec(ListOf(LOBBY_PEER_ID, min_len=1, max_len=MAX_PLAYERS, unique=True))

    def __post_init__(self):
        super().__post_init__()
        # Section 7.4: "sorted ascending". Normalising here means we always SEND sorted and
        # still ACCEPT an unsorted list from a sloppier implementation.
        object.__setattr__(self, "participants", tuple(sorted(self.participants)))


@message(MsgType.LOBBY_START_ACK)
@dataclass(**FRAMEKW)
class LobbyStartAck(Message):
    participants_hash: str = spec(SHA256_HEX)
    # Not in the RFC; lobby.py already sends it so a receiver can tell ACKs apart without
    # guessing from the source IP. Section 8.3 allows extra fields, and it is optional here.
    lobby_peer_id: Optional[str] = spec(LOBBY_PEER_ID, optional=True)



# Session setup (0x05-0x09)


@message(MsgType.HELLO)
@dataclass(**FRAMEKW)
class Hello(Message):
    """Empty payload: its only job is to open the channel (Section 8.3)."""


@message(MsgType.HELLO_ACK)
@dataclass(**FRAMEKW)
class HelloAck(Message):
    pass


@message(MsgType.SEED_COMMIT)
@dataclass(**FRAMEKW)
class SeedCommit(Message):
    commitment: str = spec(SHA256_HEX)


@message(MsgType.SEED_REVEAL)
@dataclass(**FRAMEKW)
class SeedReveal(Message):
    nonce: str = spec(Hex(64))


@message(MsgType.RING_CONFIRM)
@dataclass(**FRAMEKW)
class RingConfirm(Message):
    seat: int = spec(SEAT)
    wonder_board: str = spec(Str(1, 64))
    wonder_side: WonderSide = spec(Choice(WonderSide))


# Draft Turn (0x0A-0x0D)

@message(MsgType.CARD_COMMIT)
@dataclass(**FRAMEKW)
class CardCommit(Message):
    age: int = spec(AGE)
    turn: int = spec(TURN)
    commitment: str = spec(SHA256_HEX)


@message(MsgType.CARD_REVEAL)
@dataclass(**FRAMEKW)
class CardReveal(Message):
    age: int = spec(AGE)
    turn: int = spec(TURN)
    action: Action = spec(Choice(Action))
    nonce: str = spec(Hex(64))
    card_id: Optional[str] = spec(CARD_ID, optional=True)

    def check(self):
        # Section 7.8 step 3: a wonder-stage card is tucked face down and a discard is never
        # shown, so card_id is present ONLY for BUILD. Accepting it elsewhere would leak the card.
        if self.action == Action.BUILD and self.card_id is None:
            raise PayloadError("card_id is required when action is BUILD", "card_id")
        if self.action != Action.BUILD and self.card_id is not None:
            raise PayloadError(f"card_id must be omitted when action is {self.action.value}", "card_id")


@message(MsgType.ACTION_ANNOUNCE, discriminator="action")
@dataclass(**FRAMEKW)
class ActionAnnounce(Message):
    """Base of the three ACTION_ANNOUNCE shapes. Decoding returns one of the subclasses below."""
    age: int = spec(AGE)
    turn: int = spec(TURN)


@ActionAnnounce.variant(Action.BUILD)
@dataclass(**FRAMEKW)
class BuildAnnounce(ActionAnnounce):
    card_id: str = spec(CARD_ID)
    cost_paid: CostPaid = spec(Nested(CostPaid))


@ActionAnnounce.variant(Action.WONDER_STAGE)
@dataclass(**FRAMEKW)
class WonderStageAnnounce(ActionAnnounce):
    stage_index: int = spec(Int(0, MAX_STAGE_INDEX))     # no card_id on purpose (7.8 step 3)


@ActionAnnounce.variant(Action.DISCARD)
@dataclass(**FRAMEKW)
class DiscardAnnounce(ActionAnnounce):
    """No card_id and no resource detail: a discard is always exactly +3 coins."""


@message(MsgType.HAND_PASS)
@dataclass(**FRAMEKW)
class HandPass(Message):
    age: int = spec(AGE)
    turn: int = spec(TURN)
    cards: tuple = spec(CARD_LIST)

    def check_outgoing(self):
        # After playing one card on turn t (1..5), 7 - t remain. Turn 6 is special: the second
        # card is silently set aside, so the array MUST be empty (Section 7.8).
        limit = 0 if self.turn == TURNS_PER_AGE else HAND_SIZE - self.turn
        if len(self.cards) > limit:
            raise PayloadError(f"turn {self.turn} may pass at most {limit} cards", "cards")



# Resource Trading (0x0E-0x10)

@message(MsgType.RESOURCE_QUERY)
@dataclass(**FRAMEKW)
class ResourceQuery(Message):
    resource: Resource = spec(Choice(Resource))
    qty: int = spec(QTY)


@message(MsgType.RESOURCE_OFFER)
@dataclass(**FRAMEKW)
class ResourceOffer(Message):
    resource: Resource = spec(Choice(Resource))
    qty_available: int = spec(Int(0, QTY_MAX))
    price_per_unit: int = spec(Int(1, 2))                # 1 with a discount, else 2 (Section 7.9)


@message(MsgType.RESOURCE_BUY)
@dataclass(**FRAMEKW)
class ResourceBuy(Message):
    resource: Resource = spec(Choice(Resource))
    qty: int = spec(QTY)
    coins: int = spec(COINS)

    def check_outgoing(self):
        # coins MUST equal qty * the price most recently offered. The offer is channel state
        # this module cannot see, but the price can only have been 1 or 2.
        if self.coins not in (self.qty, 2 * self.qty):
            raise PayloadError(f"{self.coins} coins is not {self.qty} x 1 or {self.qty} x 2", "coins")


# Scoring (0x11-0x13)
@message(MsgType.AGE_END)
@dataclass(**FRAMEKW)
class AgeEnd(Message):
    age: int = spec(AGE)
    shields: int = spec(Int(0))


@message(MsgType.SCORE_REPORT)
@dataclass(**FRAMEKW)
class ScoreReport(Message):
    military: int = spec(Int())                          # defeat tokens make this negative
    treasury: int = spec(Int(0))
    wonder: int = spec(Int(0))
    civilian: int = spec(Int(0))
    scientific: int = spec(Int(0))
    commercial: int = spec(Int(0))
    guilds: int = spec(Int(0))
    total: int = spec(Int())

    CATEGORIES: ClassVar[tuple] = ("military", "treasury", "wonder", "civilian", "scientific",
                                   "commercial", "guilds")

    @property
    def categories_sum(self) -> int:
        return sum(getattr(self, c) for c in self.CATEGORIES)

    def check_outgoing(self):
        # On receipt a wrong total is SCORE_MISMATCH (7.11), decided by scoring.py, so decoding
        # deliberately lets it through.
        if self.total != self.categories_sum:
            raise PayloadError(f"total {self.total} != sum of categories {self.categories_sum}", "total")


@message(MsgType.GAME_END)
@dataclass(**FRAMEKW)
class GameEnd(Message):
    winner_seat: int = spec(SEAT)
    final_scores: tuple = spec(ListOf(Nested(FinalScore), min_len=1, max_len=MAX_PLAYERS))

    def check_outgoing(self):
        if self.winner_seat not in {s.seat for s in self.final_scores}:
            raise PayloadError("winner_seat is not in final_scores", "winner_seat")




# Errors, liveness, disconnect (0x14-0x17)

@message(MsgType.ERROR)
@dataclass(**FRAMEKW)
class ErrorReport(Message):
    """Named ErrorReport so it does not shadow the builtin ERROR notion or common.constants.ErrorCode."""
    code: ErrorCode = spec(Choice(ErrorCode))
    offending_peer: int = spec(SEAT)
    detail: str = spec(Str(0, DETAIL_MAX_BYTES))
    incident_id: Optional[str] = spec(INCIDENT_ID, optional=True)

    def check_outgoing(self):
        # Section 8.3: incident_id is REQUIRED for TIMEOUT. On receipt it stays optional so a
        # TIMEOUT without one decodes and is simply never counted towards the 7.9 consensus.
        if self.code == ErrorCode.TIMEOUT and self.incident_id is None:
            raise PayloadError("incident_id is required when code is TIMEOUT", "incident_id")


@message(MsgType.PING)
@dataclass(**FRAMEKW)
class Ping(Message):
    sent_at_ms: int = spec(Int(0))


@message(MsgType.PONG)
@dataclass(**FRAMEKW)
class Pong(Message):
    echo_sent_at_ms: int = spec(Int(0))


@message(MsgType.DISCONNECT)
@dataclass(**FRAMEKW)
class Disconnect(Message):
    reason: DisconnectReason = spec(Choice(DisconnectReason))


# Chat Here
# @message(MsgType.DIRECT_MESSAGE)
# @dataclass(**FRAMEKW)
# class DirectMessage(Message):
#     text: str = spec(Str(0, TEXT_MAX_BYTES))


# @message(MsgType.GROUP_MESSAGE)
# @dataclass(**FRAMEKW)
# class GroupMessage(Message):
#     text: str = spec(Str(0, TEXT_MAX_BYTES))



AnyActionAnnounce = Union[BuildAnnounce, WonderStageAnnounce, DiscardAnnounce]
