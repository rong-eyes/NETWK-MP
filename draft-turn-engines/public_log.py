import threading
from protocol import MsgType
from randomness_ceremony.seed import SeedResult

from dataclasses import dataclass

@dataclass
class WonderState:
    id: str
    stages_built: int = 0

class PublicLog:
    def __init__(self, seed_result: SeedResult, card_db, wonders):
        self.events = [] #list of message types
        self.seen_actions = set()
        self.lock = threading.Lock() #prevents two threads from reading or modifying at the same tim e
                                     #like a "wait for yout turn"
        
        self.seed_result = seed_result
        self.num_players = len(seed_result.ring) #original ring
        self.card_db = card_db
        self.wonders = wonders

        self.tableaus = {seat: [] for seat in range(self.num_players)}
        self.wonder_states = {}
        self.wonder_states = {}

        for seat, peer_id in enumerate(seed_result.ring):
            wonder_id, side = seed_result.wonders[peer_id]
            self.wonder_states[seat] = WonderState(id=wonder_id)
        

        @property
        def num_players(self):
            return self.num_players

    def get_tableau(self, seat):
        with self.lock:
            return self.tableaus[seat]

    def get_wonder(self, seat):
        with self.lock:
            wonder = self.wonder_states[seat]
            return WonderState(id=wonder.id, stages_built=wonder.stages_built)

    def get_tradable_production(seat, resource):
        pass

    def append_action(self, sender_id, payload):
        age = payload["age"]
        turn = payload ["turn"]
        action = payload ["action"]
        event_id = (sender_id, age, turn) #think of it like an SQL primary key

        with self.lock:
            if event_id in self.seen_actions: #in case of unnecessary retransmissiion
                return False

            event = { 
                "peer_id": sender_id,
                "age": age,
                "turn": turn,
                "action": action
            }

            if action == "BUILD":
                event["card_id"] = payload["card_id"]
                event["cost_paid"] = payload["cost_paid"]
                self.tableaus[sender_id].append(payload["card_id"])
            elif action == "WONDER_STAGE":
                event["stage_index"] = payload["stage_index"]
                self.wonder_states[sender_id].stages_built += 1
            elif action == "DISCARD":
                pass
            else:
                raise ValueError("Invalid action type")

            self.events.append(event)
            self.seen_actions.add(event_id)

            return True

    def get_built_cards(self, peer_id): #helps with chaining
        with self.lock:
            cards = []
            for events in self.events:
                if events["peer_id"] == peer_id and events["action"] == "BUILD":
                    cards.append(events["card_id"])
            return cards

    #IM NOT SURE IF THE CODE BELOWIS NEEDED
    def get_ordered_events(self):
        with self.lock:
            return sorted(
                self.events,
                key=lambda event: (
                    event["age"],
                    event["turn"],
                    event["peer_id"]
                )
            )
