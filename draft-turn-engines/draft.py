import time
import threading #for barriers and syncing
import hashlib #for SHA 256
import secrets #for generating nonce
from common.protocol import MsgType
import hmac
from typing import Optional
from common.node import Node, Incoming
from randomness_ceremony.seed import SeedResult
from message.messages import normalize_payload
from common import constants as const
from collections import defaultdict, deque
from disconnect.disconnect import DisconnectManager
from verbose import verbose

class DraftError(Exception):
    '''RAISED WHEN DRAFT PHASE CANNOT CONTINUE SAFELY'''

class ResourceTradingPeerAdapter:
    """
    Adapts the Node API to the peer interface expected by ResourceTrading.

    ResourceTrading expects:
        peer.seat
        peer.send_direct(seat, message_name, payload)
        peer.wait_for_direct(from_seat, message_name, timeout)
        peer.broadcast(message_name, payload)

    Node instead uses peer IDs and MsgType enum values.
    """

    def __init__(self, draft):
        self.draft = draft
        self.node = draft.peer

        self.seat = draft.my_seat

        self.seat_to_peer = {
            seat: peer_id
            for peer_id, seat in draft.seat_of.items()
        }

        self.offer_condition = threading.Condition()
        self.pending_offers = defaultdict(deque)

    @staticmethod
    def get_msg_type(message_name):
        """Converts a string message name into its MsgType enum."""
        if isinstance(message_name, MsgType):
            return message_name

        try:
            return MsgType[message_name]
        except KeyError:
            raise ValueError(
                f"Unknown message type: {message_name}"
            )

    def get_peer_id(self, seat):
        """Converts a seat number into its corresponding peer ID."""
        peer_id = self.seat_to_peer.get(seat)

        if peer_id is None:
            raise ValueError(f"No peer is assigned to seat {seat}.")

        return peer_id

    def send_direct(self, target_seat, message_name, payload):
        """
        Sends a message to a particular seat.

        ResourceTrading uses seat numbers, while Node.send() requires
        the destination peer ID.
        """
        target_peer_id = self.get_peer_id(target_seat)
        msg_type = self.get_msg_type(message_name)

        payload = normalize_payload(msg_type, payload)

        return self.node.send(target_peer_id, msg_type, payload)

    def deliver_offer(self, sender_seat, payload):
        """Called by Draft when a RESOURCE_OFFER arrives."""
        key = (sender_seat, "RESOURCE_OFFER")

        with self.offer_condition:
            self.pending_offers[key].append(dict(payload))
            self.offer_condition.notify_all()

    def wait_for_direct(self, from_seat, msg_type, timeout):
        """
        Waits for a direct reply from a particular seat.

        ResourceTrading currently uses this for RESOURCE_OFFER.
        """
        message_name = (
            msg_type.name
            if isinstance(msg_type, MsgType)
            else msg_type
        )

        key = (from_seat, message_name)
        deadline = time.monotonic() + timeout

        with self.offer_condition:
            while not self.pending_offers[key]:
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    return None

                self.offer_condition.wait(timeout=remaining)

            return self.pending_offers[key].popleft()

    def broadcast(self, message_name, payload):
        """
        Broadcasts a message through Node.

        ResourceTrading uses this for TIMEOUT ERROR reports.
        The timeout is handled by DisconnectManager, not broadcast
        directly by this adapter.
        """
        msg_type = self.get_msg_type(message_name)

        if msg_type == MsgType.ERROR and payload.get("code") == "TIMEOUT":
            offending_seat = payload.get("offending_peer")
            target_peer_id = self.get_peer_id(offending_seat)

            return self.draft.disconnect.report_timeout(
                target_peer_id,
                payload.get("detail", ""),
            )

        payload = normalize_payload(msg_type, payload)
        return self.node.broadcast(msg_type, payload)


class Draft:
    def __init__(self, node: Node, public_log, seed_result: SeedResult, resource_trading, game_logic, game_session):
        self.peer = node
        self.public_log = public_log
        self.resource_trading = resource_trading
        self.game_logic = game_logic
        self.game_session = game_session
        self.seed_result = seed_result

        #seating
        self.seat_order = list(seed_result.ring) #contains the peer id
        self.seat_of = dict(seed_result.seat_of) #returns a map of who is on what seat
        self.my_seat = seed_result.my_seat

        if self.peer.my_id not in self.seat_of:
            raise ValueError("Peer not included in the ring")

        #basically when this is first ran this is the default state, the player info
        self.age: Optional[int] = None
        self.phase: Optional[str] = None #tracker for turn phase, for validating incoming messages
        self.current_turn = 1
        self.current_hand = []
        self.current_selection = {"card_id": None, "action": None, "nonce": None} #to be accessed in parts like resource_trading
        self.cost_paid = {"coins": 0, "resources_bought": []} #recent payment made, for verification
        self.resolved_action = None #in the case that the desired action is not doable
        self.stage_index = None
        self.voluntary_disclosure = None

        #information that needs to be known that is not in the public_log
        self.commits = {} #records both your and other peers commits
        self.reveals = {} #records both your and other peers' reveals
        self.announcements = {}
        self.incoming_hand = None
        self.expected_hand_sender = None
        self.condition = threading.Condition() #keeps every other module of the program in sync

        #this next part maps UDP messages to a function that processes them
        self.handlers = {
            MsgType.CARD_COMMIT: self.handle_card_commit,
            MsgType.CARD_REVEAL: self.handle_card_reveal,
            MsgType.ACTION_ANNOUNCE: self.handle_action_announce,
            MsgType.HAND_PASS: self.handle_hand_pass
        }

        self.running = False
        self.dispatch_thread = None
        self.deferred_messages = [] #for messages that belong to another module or phase
        self.processed_announcements = set() #prevents the same announcement from being applied twice
        self.pending_messages = defaultdict(list)
        self.dispatch_lock = threading.Lock() #prevents two threads from reading or modifying at the same time

        # Track which local actions have already changed local state.
        # ResourceTrading modifies the local state for BUILD and its
        # fallback DISCARD, so GameLogic must not apply those twice.
        self.local_action_applied = False

        #DISCONNECT PORTION
        self.disconnect = DisconnectManager(node).attach()
        self.disconnect.set_ring(seed_result.seat_of)
        self.disconnect.add_disconnect_listener(self.on_peer_disconnected)
        self.disconnect.start()

        self.resource_peer = ResourceTradingPeerAdapter(self)
        self.resource_trading.peer = self.resource_peer

    @property
    def current_nonce(self):
        """
        Compatibility property used by ResourceTrading's fallback logic.

        The nonce is stored as raw bytes internally.
        """
        return self.current_selection["nonce"]

    #FOR VERBOSE
    def log(self, message):
        verbose.info("DRAFT",f"Age {self.age}, Turn {self.current_turn}, "f"Phase {self.phase}: {message}")

    def on_peer_disconnected(self, record):
        with self.condition:
            self.condition.notify_all()

        with self.resource_peer.offer_condition:
            self.resource_peer.offer_condition.notify_all()

        verbose.warn("DRAFT",f"Peer {record.peer_id} disconnected: {record.reason}.")

    def validate_payload(self, msg_type: MsgType, payload: dict) -> dict:
        """
        Validates and canonicalizes an outgoing payload using the
        message serialization module.
        """
        try:
            return normalize_payload(msg_type, payload)
        except Exception as exc:
            raise DraftError(
                f"Invalid outgoing {msg_type.name} payload: {exc}"
            ) from exc

    def broadcast_message(self, msg_type: MsgType, payload: dict):
        #Validates a payload before broadcasting
        normalized = self.validate_payload(msg_type, payload)
        return self.peer.broadcast(msg_type, normalized)

    #DISPATCHES
    def send_message(self, peer_id: int, msg_type: MsgType, payload: dict) -> bool:
        #Validates a payload before sending it to one peer.
        normalized = self.validate_payload(msg_type, payload)
        return self.peer.send(peer_id, msg_type, normalized)

    def dispatch_messages(self):
        message_phases = {
            MsgType.CARD_COMMIT: "COMMIT",
            MsgType.CARD_REVEAL: "REVEAL",
            MsgType.ACTION_ANNOUNCE: "ANNOUNCE",
            MsgType.HAND_PASS: "PASS",
        }

        phase_order = {
            "COMMIT": 0,
            "REVEAL": 1,
            "RESOLVE": 2,
            "ANNOUNCE": 3,
            "PASS": 4,
        }

        while self.running:
            incoming = self.peer.recv(timeout=0.1)

            if incoming is None:
                continue

            if incoming.peer_id not in self.peer.live:
                continue

            try:
                payload = normalize_payload(
                    incoming.msg_type,
                    incoming.payload
                )
            except (ValueError, TypeError) as exc:
                verbose.warn("DRAFT",f"Rejected malformed message: {exc}")
                continue

            if incoming.msg_type not in message_phases:
                self.route_non_draft_message(incoming.peer_id,incoming.msg_type,payload)
                continue

            required_phase = message_phases[incoming.msg_type]
            message_position = (payload["age"], payload["turn"])
            current_position = (self.age, self.current_turn)

            if self.age is None:
                self.queue_pending_message(
                    incoming.peer_id,
                    incoming.msg_type,
                    payload
                )
                continue

            if message_position > current_position:
                self.queue_pending_message(
                    incoming.peer_id,
                    incoming.msg_type,
                    payload
                )
                continue

            if message_position < current_position:
                continue

            if self.phase is None:
                self.queue_pending_message(
                    incoming.peer_id,
                    incoming.msg_type,
                    payload
                )
                continue

            if phase_order[required_phase] < phase_order[self.phase]:
                continue

            if required_phase == self.phase:
                handler = self.handlers.get(incoming.msg_type)

                if handler is not None:
                    handler(incoming.peer_id, payload)
            else:
                self.queue_pending_message(
                    incoming.peer_id,
                    incoming.msg_type,
                    payload
                )

    def route_non_draft_message(self, sender_id, msg_type, payload):
        """
        Routes messages owned by ResourceTrading.

        ResourceTrading uses seat numbers, so sender peer IDs are
        converted before invoking its handlers.
        """
        sender_seat = self.seat_of.get(sender_id)

        if sender_seat is None:
            return

        if msg_type == MsgType.RESOURCE_QUERY:
            self.resource_trading.on_resource_query(
                sender_seat,
                payload,
            )
            return

        if msg_type == MsgType.RESOURCE_OFFER:
            self.resource_peer.deliver_offer(
                sender_seat,
                payload,
            )
            return

        if msg_type == MsgType.RESOURCE_BUY:
            self.resource_trading.on_resource_buy(
                sender_seat,
                payload,
            )
            return

        # Other messages may belong to GameSession or another phase.
        with self.dispatch_lock:
            self.deferred_messages.append(
                Incoming(sender_id, msg_type, payload, None, None)
            )

    def queue_pending_message(self, sender_id, msg_type, payload):
        key = (payload["age"], payload["turn"], msg_type)

        with self.dispatch_lock:
            self.pending_messages[key].append(
                (sender_id, dict(payload))
            )

    def process_pending_messages(self):
        message_types = {
            "COMMIT": MsgType.CARD_COMMIT,
            "REVEAL": MsgType.CARD_REVEAL,
            "ANNOUNCE": MsgType.ACTION_ANNOUNCE,
            "PASS": MsgType.HAND_PASS,
        }

        msg_type = message_types.get(self.phase)

        if msg_type is None:
            return

        message_key = (
            self.age,
            self.current_turn,
            msg_type
        )

        with self.dispatch_lock:
            messages = self.pending_messages.pop(
                message_key,
                []
            )

        for sender_id, payload in messages:
            self.handlers[msg_type](sender_id, payload)

    def start_dispatcher(self):
        if self.running:
            return

        self.running = True
        self.dispatch_thread = threading.Thread(
            target=self.dispatch_messages,
            daemon=True
        )

        self.dispatch_thread.start()

    def stop_dispatcher(self):
        self.running = False

        if self.dispatch_thread is not None:
            self.dispatch_thread.join(timeout=1)

        self.dispatch_thread = None

    def reset_turn_state(self):
        with self.condition:
            self.phase = None
            self.current_selection = {
                "card_id": None,
                "action": None,
                "nonce": None
            }

            self.commits.clear()
            self.reveals.clear()
            self.announcements.clear()

            self.incoming_hand = None
            self.expected_hand_sender = None
            self.cost_paid = {
                "coins": 0,
                "resources_bought": []
            }

            self.resolved_action = None
            self.stage_index = None
            self.voluntary_disclosure = None
            self.local_action_applied = False

    def run_current_age(self, age, dealt_hand=None):
        #because you get dealt with a new hand every age
        if age not in (1, 2, 3):
            raise DraftError(f"Invalid Age: {age}")

        if dealt_hand is None:
            dealt_hand = self.seed_result.my_hands[age]

        if len(dealt_hand) != 7:
            raise DraftError(
                f"Must begin with 7 cards, received only {len(dealt_hand)}"
            )

        self.age = age
        self.current_hand = list(dealt_hand)

        self.log(
            f"Starting Age {age}. Initial hand: "
            f"{len(self.current_hand)} cards."
        )

        if not self.running:
            self.start_dispatcher()

        for turn in range(1, 7):
            self.current_turn = turn

            expected_hand_size = 8 - turn

            if expected_hand_size != len(self.current_hand):
                raise DraftError(
                    f"Invalid hand size. Expected size: {expected_hand_size}, "
                    f"Received size: {len(self.current_hand)}"
                )

            self.run_turn()

        if self.current_hand:
            raise DraftError(
                f"Ended the Age with {self.current_hand} still in hand"
            )

    def run_turn(self):
        self.reset_turn_state()

        self.log(
            f"Starting turn with {len(self.current_hand)} cards."
        )

        self.phase = "COMMIT"
        self.process_pending_messages()
        self.run_commit_phase()

        #BARRIER
        self.wait_for_commits()

        expected_reveals = (
            set(self.commits.keys()) - {self.peer.my_id}
        )

        self.phase = "REVEAL"
        self.process_pending_messages()
        self.run_reveal_phase()

        #BARRIER
        if not self.wait_for_reveals(expected_reveals):
            raise DraftError(
                f"Timed out waiting for CARD_REVEAL messages "
                f"during Age {self.age}, turn {self.current_turn}."
            )

        self.phase = "RESOLVE"
        self.resolve_action()

        self.phase = "ANNOUNCE"
        self.process_pending_messages()
        self.announce_action()

        #BARRIER
        if not self.wait_for_announcements():
            raise DraftError(
                f"Timed out waiting for ACTION_ANNOUNCE messages "
                f"during Age {self.age}, turn {self.current_turn}."
            )

        self.phase = "PASS"
        self.process_pending_messages()
        self.hand_pass()

    #COMMIT PHASE
    def run_commit_phase(self):
        selected_card, action = self.game_session.choose_action(
            self.current_hand.copy(),
            self.current_turn
        )

        if selected_card not in self.current_hand:
            raise DraftError(
                f"Selected card {selected_card!r} is not in the current hand."
            )

        if isinstance(action, const.Action):
            action = action.value

        if action not in ("BUILD", "WONDER_STAGE", "DISCARD"):
            raise DraftError(f"Invalid action: {action!r}")

        if action == "BUILD":
            if not hasattr(self.game_logic, "can_build"):
                raise NotImplementedError(
                    "GameLogic must implement can_build(seat, card_id)."
                )

            if not self.game_logic.can_build(
                self.my_seat,
                selected_card
            ):
                raise DraftError(
                    f"Cannot commit BUILD for {selected_card!r}: "
                    "GameLogic reports that it is not affordable."
                )

        nonce = secrets.token_bytes(32)

        self.current_selection = {
            "card_id": selected_card,
            "action": action,
            "nonce": nonce
        }

        commitment = self.calculate_commit(
            selected_card,
            action,
            nonce
        )

        #Store the local commit before broadcasting.
        self.commits[self.peer.my_id] = commitment

        self.broadcast_message(
            MsgType.CARD_COMMIT,
            {
                "age": self.age,
                "turn": self.current_turn,
                "commitment": commitment
            }
        )

        self.log(
            f"Committed action {action} for card {selected_card}. "
            f"Commitment: {commitment}"
        )

    def calculate_commit(self, card_id, action, nonce):
        data = self.encode_commit(card_id, action, nonce)
        return hashlib.sha256(data).hexdigest()

    def encode_commit(self, card_id, action, nonce):
        if not isinstance(card_id, str):
            raise TypeError("card_id must be a string.")

        if isinstance(action, const.Action):
            action = action.value

        if not isinstance(action, str):
            raise TypeError("action must be a string.")

        if not isinstance(nonce, bytes):
            raise TypeError("nonce must be bytes.")

        return (
            card_id.encode("utf-8")
            + action.encode("utf-8")
            + nonce
        )

    def wait_for_commits(self):
        expected = set(self.peer.live)
        deadline = time.monotonic() + const.T_TURN_TIMEOUT

        with self.condition:
            while True:
                current_expected = expected.intersection(
                    self.peer.live
                )

                received = set(self.commits.keys()) - {
                    self.peer.my_id
                }

                if current_expected.issubset(received):
                    break

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    break

                self.condition.wait(timeout=remaining)

        received = set(self.commits.keys()) - {
            self.peer.my_id
        }

        #DisconnectManager owns the CARD_COMMIT barrier decision.
        self.disconnect.barrier_result(
            "CARD_COMMIT",
            expected,
            received
        )

        missing = expected.intersection(self.peer.live) - received

        if missing:
            verbose.warn(
                "DRAFT",
                f"Peers {sorted(missing)} did not send CARD_COMMIT messages in time."
            )

        return missing

    #REVEAL PHASE
    def run_reveal_phase(self):
        reveal = {
            "age": self.age,
            "turn": self.current_turn,
            "action": self.current_selection["action"],
            "nonce": self.current_selection["nonce"].hex()
        }

        if reveal["action"] == "BUILD":
            reveal["card_id"] = self.current_selection["card_id"]

        self.reveals[self.peer.my_id] = reveal

        self.broadcast_message(
            MsgType.CARD_REVEAL,
            reveal
        )

        self.log(
            f"Broadcast CARD_REVEAL for action {reveal['action']}."
        )

    def wait_for_reveals(self, expected_peers):
        deadline = time.monotonic() + const.T_TURN_TIMEOUT

        with self.condition:
            while True:
                expected = expected_peers.intersection(
                    self.peer.live
                )

                received = (
                    set(self.reveals.keys()) - {self.peer.my_id}
                )

                if expected.issubset(received):
                    return True

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    return False

                self.condition.wait(timeout=remaining)

    #RESOLVE
    def resolve_action(self):
        self.log(
            f"Resolving action: {self.current_selection['action']}."
        )

        action = self.current_selection["action"]
        card = self.current_selection["card_id"]

        self.resolved_action = action

        if action == "BUILD":
            payment = self.resource_trading.run(card, self)

            if payment is None:
                #ResourceTrading already performed the fallback discard.
                self.resolved_action = "DISCARD"
                self.cost_paid = {
                    "coins": 0,
                    "resources_bought": []
                }
                self.local_action_applied = True

            else:
                self.cost_paid = self.validate_cost_paid(payment)
                self.local_action_applied = True

            self.current_hand.remove(card)

        elif action == "WONDER_STAGE":
            result = self.game_logic.build_next_wonder_stage(
                self.my_seat,
                card,
                self.resource_trading
            )

            if not isinstance(result, tuple) or len(result) != 2:
                raise DraftError(
                    "GameLogic.build_next_wonder_stage() must return "
                    "(stage_index, cost_paid)."
                )

            self.stage_index, payment = result
            self.cost_paid = self.validate_cost_paid(payment)
            self.local_action_applied = True

            self.current_hand.remove(card)

        elif action == "DISCARD":
            self.game_session.discard(card)

            self.cost_paid = {
                "coins": 0,
                "resources_bought": []
            }

            self.local_action_applied = True
            self.current_hand.remove(card)

        #The sixth turn has one remaining card which is discarded
        #face-down. It is not the selected card and is not revealed.
        if self.current_turn == 6:
            if len(self.current_hand) != 1:
                raise DraftError(
                    "The sixth turn must leave exactly one card "
                    "for the hidden discard."
                )

            hidden_card = self.current_hand[0]

            if not hasattr(self.game_session, "discard_hidden"):
                raise NotImplementedError(
                    "GameSession must implement discard_hidden(card_id) "
                    "for the sixth-turn face-down discard."
                )

            self.game_session.discard_hidden(hidden_card)
            self.current_hand.clear()

    @staticmethod
    def validate_cost_paid(payment):
        """Validates ResourceTrading's returned cost_paid dictionary."""
        if not isinstance(payment, dict):
            raise DraftError(
                "ResourceTrading must return a dictionary or None."
            )

        coins = payment.get("coins")
        resources_bought = payment.get("resources_bought")

        if (
            not isinstance(coins, int)
            or isinstance(coins, bool)
            or coins < 0
        ):
            raise DraftError("Invalid coins value from ResourceTrading.")

        if not isinstance(resources_bought, list):
            raise DraftError(
                "resources_bought must be a list."
            )

        for purchase in resources_bought:
            if not isinstance(purchase, dict):
                raise DraftError("Invalid resource purchase entry.")

            if not all(
                key in purchase
                for key in ("from_seat", "resource", "qty")
            ):
                raise DraftError(
                    "A resource purchase needs from_seat, resource, and qty."
                )

            if (
                not isinstance(purchase["qty"], int)
                or isinstance(purchase["qty"], bool)
                or purchase["qty"] <= 0
            ):
                raise DraftError(
                    "Resource purchase quantity must be a positive integer."
                )

        return {
            "coins": coins,
            "resources_bought": resources_bought,
        }

    #ANNOUNCE
    def announce_action(self):
        action = self.resolved_action

        announcement = {
            "action": action,
            "age": self.age,
            "turn": self.current_turn
        }

        if action == "BUILD":
            announcement["card_id"] = self.current_selection["card_id"]
            announcement["cost_paid"] = self.cost_paid

        elif action == "WONDER_STAGE":
            announcement["stage_index"] = self.stage_index

        elif action == "DISCARD":
            pass

        #Store the local announcement before broadcasting.
        self.announcements[self.peer.my_id] = dict(announcement)

        self.broadcast_message(
            MsgType.ACTION_ANNOUNCE,
            announcement
        )

        self.process_action_announcement(
            self.peer.my_id,
            announcement,
            local=True
        )

        with self.condition:
            self.condition.notify_all()

        self.log(
            f"Broadcast ACTION_ANNOUNCE: {action}."
        )

    def process_action_announcement(self, sender_id, payload, local=False):
        #handles both appending to the public log and updating game state
        if (
            payload.get("age") != self.age
            or payload.get("turn") != self.current_turn
        ):
            return False

        event_id = (
            sender_id,
            payload["age"],
            payload["turn"]
        )

        if event_id in self.processed_announcements:
            return False

        added = self.public_log.append_action(
            sender_id,
            payload
        )

        if added and not (local and self.local_action_applied):
            self.game_logic.apply_public_action(
                self.seat_of[sender_id],
                payload
            )

        self.processed_announcements.add(event_id)
        return True

    def wait_for_announcements(self):
        expected = set(self.peer.live)
        deadline = time.monotonic() + const.T_TURN_TIMEOUT

        with self.condition:
            while True:
                current_expected = expected.intersection(
                    self.peer.live
                )

                received = (
                    set(self.announcements.keys())
                    - {self.peer.my_id}
                )

                if current_expected.issubset(received):
                    return True

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    missing = current_expected - received

                    verbose.warn(
                        "DRAFT",
                        f"Missing ACTION_ANNOUNCE from {sorted(missing)}"
                    )

                    return False

                self.condition.wait(timeout=remaining)

    #HAND PASS
    def hand_pass(self):
        outgoing_id = self.get_outgoing_neighbour()
        incoming_id = self.get_incoming_neighbour()

        if outgoing_id is None or incoming_id is None:
            raise DraftError(
                "Cannot determine active neighbours for hand passing"
            )

        if self.current_turn == 6:
            if self.current_hand:
                raise DraftError(
                    "The sixth-turn hand pass must contain zero cards."
                )
        elif len(self.current_hand) != 7 - self.current_turn:
            raise DraftError(
                f"Invalid outgoing hand size: {len(self.current_hand)}."
            )

        payload = {
            "age": self.age,
            "turn": self.current_turn,
            "cards": list(self.current_hand)
        }

        payload = self.validate_payload(
            MsgType.HAND_PASS,
            payload
        )

        self.expected_hand_sender = incoming_id

        sent = self.peer.send(
            outgoing_id,
            MsgType.HAND_PASS,
            payload
        )

        if not sent:
            raise DraftError(
                f"Could not send hand pass to peer {outgoing_id}"
            )

        self.current_hand = self.wait_incoming_hand(incoming_id)

        expected_size = (
            0 if self.current_turn == 6
            else 7 - self.current_turn
        )

        if len(self.current_hand) != expected_size:
            raise DraftError(
                f"Invalid received hand size: expected {expected_size}, "
                f"received {len(self.current_hand)}."
            )

        self.incoming_hand = None
        self.expected_hand_sender = None

        self.log(
            f"Hand pass completed. New hand size: {len(self.current_hand)}."
        )

    def get_neighbour(self, direction):
        if direction == "LEFT":
            step = -1
        elif direction == "RIGHT":
            step = 1
        else:
            raise ValueError("Invalid Direction")

        current_index = self.seat_order.index(self.peer.my_id)
        total_peers = len(self.seat_order)

        for offset in range(1, total_peers):
            index = (current_index + step * offset) % total_peers
            candidate_id = self.seat_order[index]

            if candidate_id in self.peer.live:
                return candidate_id

        return None

    def get_outgoing_neighbour(self):
        if self.age in (1, 3):
            return self.get_neighbour("LEFT")

        if self.age == 2:
            return self.get_neighbour("RIGHT")

        return None

    def get_incoming_neighbour(self):
        if self.age in (1, 3):
            return self.get_neighbour("RIGHT")

        if self.age == 2:
            return self.get_neighbour("LEFT")

        return None

    def wait_incoming_hand(self, incoming_id):
        deadline = time.monotonic() + const.T_TURN_TIMEOUT

        with self.condition:
            while (
                self.incoming_hand is None
                and incoming_id in self.peer.live
            ):
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    break

                self.condition.wait(timeout=remaining)

            if self.incoming_hand is None:
                raise DraftError(
                    f"Timed out waiting for hand from peer {incoming_id}."
                )

            self.log(
                f"Received hand containing {len(self.incoming_hand)} cards."
            )

            return list(self.incoming_hand)

    #HANDLERS
    def handle_card_commit(self, sender_id, payload):
        #this is a security check
        if (
            payload["age"] != self.age
            or payload["turn"] != self.current_turn
        ):
            return

        commitment = payload.get("commitment")

        if (
            not isinstance(commitment, str)
            or len(commitment) != 64
        ):
            return

        try:
            int(commitment, 16)
        except ValueError:
            return

        with self.condition:
            if sender_id in self.commits:
                return

            self.commits[sender_id] = commitment

            self.log(
                f"Received CARD_COMMIT from peer {sender_id}."
            )

            self.condition.notify_all()

    def verify_commit(self, commitment, card_id, action, nonce):
        calculated = self.calculate_commit(
            card_id,
            action,
            nonce
        )

        return hmac.compare_digest(
            calculated,
            commitment
        )

    def handle_card_reveal(self, sender_id, payload):
        if (
            payload["age"] != self.age
            or payload["turn"] != self.current_turn
        ):
            return

        with self.condition:
            if sender_id in self.reveals:
                return

            commitment = self.commits.get(sender_id)

            if commitment is None:
                return

            action = payload.get("action")

            if isinstance(action, const.Action):
                action = action.value

            if action not in ("BUILD", "WONDER_STAGE", "DISCARD"):
                return

            try:
                nonce = bytes.fromhex(payload["nonce"])
            except (KeyError, TypeError, ValueError):
                return

            if action == "BUILD":
                card_id = payload.get("card_id")

                if not isinstance(card_id, str):
                    return

                if not self.verify_commit(
                    commitment,
                    card_id,
                    action,
                    nonce,
                ):
                    self.disconnect.report_violation(
                        const.ErrorCode.COMMITMENT_MISMATCH,
                        peer_id=sender_id,
                        detail="CARD_REVEAL does not match CARD_COMMIT.",
                        disconnect=True,
                    )
                    return

            # WONDER_STAGE and DISCARD omit card_id by design.
            # Their commitments cannot be reconstructed from the reveal.

            self.reveals[sender_id] = dict(payload)

            self.log(
                f"Accepted CARD_REVEAL from peer {sender_id}."
            )

            self.condition.notify_all()

    def verify_all_reveals(self):
        for sender_id, reveal in self.reveals.items():
            if reveal["action"] == "BUILD":
                commitment = self.commits.get(sender_id)

                if commitment is None:
                    return False

                try:
                    nonce = bytes.fromhex(reveal["nonce"])
                except (KeyError, TypeError, ValueError):
                    return False

                if not self.verify_commit(
                    commitment,
                    reveal["card_id"],
                    reveal["action"],
                    nonce
                ):
                    return False

        return True

    def handle_action_announce(self, sender_id, payload):
        if (
            payload["age"] != self.age
            or payload["turn"] != self.current_turn
        ):
            return

        with self.condition:
            if sender_id in self.announcements:
                return

            self.announcements[sender_id] = dict(payload)
            self.condition.notify_all()

        self.process_action_announcement(
            sender_id,
            payload
        )

    def handle_hand_pass(self, sender_id, payload):
        cards = payload.get("cards")

        if not isinstance(cards, (list, tuple)):
            return

        if any(not isinstance(card_id, str) for card_id in cards):
            return

        if (
            payload["age"] != self.age
            or payload["turn"] != self.current_turn
            or self.phase != "PASS"
            or sender_id != self.expected_hand_sender
            or sender_id != self.get_incoming_neighbour()
        ):
            return

        expected_size = (
            0 if self.current_turn == 6
            else 7 - self.current_turn
        )

        if len(cards) != expected_size:
            return

        with self.condition:
            if self.incoming_hand is not None:
                return

            self.incoming_hand = list(cards)
            self.condition.notify_all()

    #SHUTDOWN
    def stop(self):
        self.stop_dispatcher()
        self.disconnect.stop()
