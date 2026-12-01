import threading
from common.protocol import MsgType
from randomness_ceremony.seed import SeedResult

from dataclasses import dataclass


@dataclass
class WonderState:
    id: str
    side: str = "A"
    stages_built: int = 0


class PublicLog:
    def __init__(self, seed_result: SeedResult, card_db, wonders):
        self.events = []  # list of message types
        self.seen_actions = set()
        self.lock = threading.Lock()  # prevents two threads from reading or modifying at the same time
                                      # like a "wait for your turn"

        self.seed_result = seed_result
        self.num_players = len(seed_result.ring)  # original ring
        self.card_db = card_db
        self.wonders = wonders

        # Map peer_id <-> seat index so both string peer_ids and int seats work cleanly
        self.peer_to_seat = {
            peer_id: seat for seat, peer_id in enumerate(seed_result.ring)
        }
        self.seat_to_peer = {
            seat: peer_id for seat, peer_id in enumerate(seed_result.ring)
        }

        self.tableaus = {seat: [] for seat in range(self.num_players)}
        self.wonder_states = {}

        for seat, peer_id in enumerate(seed_result.ring):
            wonder_id, side = seed_result.wonders[seat]
            self.wonder_states[seat] = WonderState(id=wonder_id, side=side)

    def _resolve_seat(self, peer_or_seat) -> int:
        if peer_or_seat in self.peer_to_seat:
            return self.peer_to_seat[peer_or_seat]

        if peer_or_seat in self.seat_to_peer:
            return peer_or_seat

        raise ValueError(f"Unknown peer ID or seat: {peer_or_seat}")

    def get_tableau(self, seat):
        with self.lock:
            return list(self.tableaus[seat])

    def get_wonder(self, seat):
        with self.lock:
            wonder = self.wonder_states[seat]
            return WonderState(
                id=wonder.id,
                side=wonder.side,
                stages_built=wonder.stages_built,
            )

    def get_tradable_production(self, seat, resource):
        with self.lock:
            total = 0

            # 1. Wonder starting resource (1 tradable unit)
            wonder_state = self.wonder_states[seat]
            wonder_def = self.wonders.get(wonder_state.id, {})
            if wonder_def.get("starting_resource") == resource:
                total += 1

            # 2. Built BROWN and GREY cards (tradable=True); Yellow/Wonder stage resources are not tradable
            for card_id in self.tableaus[seat]:
                card = self.card_db.get(card_id)
                if not card:
                    continue

                if isinstance(card, dict):
                    tradable = card.get("tradable", False)
                    produces = card.get("produces", [])
                else:
                    tradable = getattr(card, "tradable", False)
                    produces = getattr(card, "produces", [])

                if not tradable:
                    continue

                # Dual-choice cards (e.g. Clay Pit) supply at most 1 unit of the queried resource per turn
                max_from_card = max(
                    (option.get(resource, 0) for option in produces),
                    default=0,
                )
                total += max_from_card

            return total

    def append_action(self, sender_id, payload):
        age = payload["age"]
        turn = payload["turn"]
        action = payload["action"]
        seat = self._resolve_seat(sender_id)
        event_id = (seat, age, turn)  # think of it like an SQL primary key

        with self.lock:
            if event_id in self.seen_actions:  # in case of unnecessary retransmission
                return False

            event = {
                "seat": seat,
                "peer_id": self.seat_to_peer[seat],
                "age": age,
                "turn": turn,
                "action": action,
            }

            if action == "BUILD":
                event["card_id"] = payload["card_id"]
                event["cost_paid"] = payload["cost_paid"]
                self.tableaus[seat].append(payload["card_id"])
            elif action == "WONDER_STAGE":
                event["stage_index"] = payload["stage_index"]
                self.wonder_states[seat].stages_built += 1
            elif action == "DISCARD":
                pass
            else:
                raise ValueError("Invalid action type")

            self.events.append(event)
            self.seen_actions.add(event_id)

            return True

    def get_built_cards(self, peer_id):  # helps with chaining
        seat = self._resolve_seat(peer_id)
        with self.lock:
            cards = []
            for events in self.events:
                if events["seat"] == seat and events["action"] == "BUILD":
                    cards.append(events["card_id"])
            return cards

    # Canonical deterministic ordering for replay / end-of-game verification
    def get_ordered_events(self):
        with self.lock:
            return sorted(
                self.events,
                key=lambda event: (
                    event["age"],
                    event["turn"],
                    event["seat"],
                ),
            )
