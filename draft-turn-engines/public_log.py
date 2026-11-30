import threading
from protocol import MsgType

class PublicLog:
    def __init__(self, peer):
        self.events = [] #list of message types
        self.seen_actions = set()
        self.lock = threading.Lock() #prevents two threads from reading or modifying at the same tim e
                                     #like a "wait for yout turn"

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
            elif action == "WONDER_STAGE":
                event["stage_index"] = payload["stage_index"]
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
