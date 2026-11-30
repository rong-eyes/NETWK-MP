import socket
import threading #for barriers and syncing
import hashlib #for SHA 256
import secrets #for generating nonce
from protocol import MsgType
import error_handling as error
import hmac
#import the game resource , resource trading, and other files here

import constants as const #might change

#game_session is the game logic? idk subject to changre
class Draft:
    def __init__(self, peer, public_log, resource_trading, game_session):
        self.peer = peer
        self.public_log = public_log
        self.resource_trading = resource_trading
        self.game_session = game_session

        #basically when this is first ran this is the default state
        self.age = None
        self.phase = None #tracker for turn phase, for validating incoming messages
        self.current_turn = 1 
        self.current_hand = []
        self.current_selection = {"card_id": None, "action": None, "nonce": None} #to be accessed in parts like resource_trading
        self.cost_paid = {"coins": 0, "resources_bought": []} #recent payment made, for verifcation
        self.resolved-action = None #in the case that the desired action is not doable

        #information that needs to be known that is not in the public_log
        self.commits = {} #records both your and other peers commits
        self.reveals = {} #recorss hoth your andf other peers commits
        self.incoming_hand = None
        self.missed_commit_barriers = {}
        self.condition = threading.Condition()#keeps every other modukle of the program in sync

        #this next part maps  UDP message to a function that process them
        self.handlers = {
            MsgType.CARD_COMMIT: self.handle_card_commit,
            MsgType.CARD_REVEAL: self.handle_card_reveal,
            MsgType.ACTION_ANNOUNCE: self.handle_action_announce,
            MsgType.HAND_PASS: self.handle_hand_pass
        }

        self.running = False
        self.dispatch_thread = None

    def dispatch_messages(self):
        while self.running:
            incoming = self.peer.recv(timeout=0.1)
            if incoming is None:
                continue 

            handler = self.handlers.get(incoming.msg_type) #stores te function that it got mapped to
            if handler:
                message = incoming.payload.copy()
                message["sender_id"] = incoming.my_id
                handler(incoming.my_id, incoming.payload) #executes the actual function

    def start_dispatcher(self):
        self.running = True
        self.dispatch_thread = threading.Thread(target = self.dispatch_messages, daemon=True)
        #daemon=true means immediately terminated thread if game finishes

        self.dispatch_thread.start()

    def reset_turn_state(self):
        self.phase = None
        self.current_selection = {"card_id": None, "action": None, "nonce": None}
        self.commits.clear()
        self.reveals.clear()

        self.incoming_hand = None
        self.cost_paid = {"coins": 0, "resources_bought": []}

        self.resolved_action = None
        self.stage_index = None
    
    def run_current_age(self, age, dealt_hand): #because you get dealt with a new hand eveyr age
        self.age = age
        self.current_hand = dealt_hand.copy()

        for turn in range(1,7):
            self.current_turn = turn
            self.run_turn()

    def run_turn(self):
        self.reset_turn_state()

        self.phase = "COMMIT"
        self.run_commit_phase()

        #BARRIER
        expected_peers = set(self.public_log.get_active_peers()) - {self.peer.my_id} 
        completed, missing_peers = self.wait_for_commits(expected_peers)

        if not completed:
            pass

        expected_reveals = set(self.commits.keys())
        self.phase="REVEAL"
        self.run_reveal_phase()

        #BARRIER
        completed, missing_peers = self.wait_for_commits(expected_reveals)
        if not completed: #im not sure if this is needed
            pass
        if not self.verify_all_reveals():
            #protocl vio;lationm
            return

        self.phase="RESOLVE"
        self.resolve_action()

        self.phase="ANNOUNCE"
        self.announce_action()

        self.phase="PASS"
        self.hand_pass()

        if not self.hand_pass():
            return

    #COMMIT PHASE
    def run_commit_phase(self):
        selected_card, action = self.game_session.choose_action(self.current_hand, self.current_turn)

        nonce = secrets.token_bytes(32)
        self.current_selection = {"card_id": selected_card, "action": action, "nonce": nonce}
        commitment = self.calculate_commit(selected_card, action, nonce)
        self.commits[self.peer.my_id] = commitment

        self.peer.broadcast(MsgType.CARD_COMMIT, {"age": self.age, "turn": self.current_turn, "commitment": commitment})

    def calculate_commit(self, card_id, action, nonce):
        data = self.encode_commit(card_id, action,nonce)
        return hashlib.sha256(data).hexdigest()

    def encode_commit(self, card_id, action,nonce):
        if isinstance(nonce, str):
            nonce = bytes.fromhex(nonce)
        return(str(card_id).encode("utf-8") + action.encode("utf-8") + nonce) #or action.encode("ascii")

    def wait_for_commits(self, expected_peers): 
        with self.condition:
            completed=self.condition.wait_for( lambda: expected_peers.issubset(self.commits.keys()),
                                              timeout = const.T_TURN_TIMEOUT )
            missing_peers = expected_peers - self.commits.keys()
            return completed, missing_peers

    #REVEAL PHASE
    def run_reveal_phase(self):
        reveal = { "age": self.age, "turn": self.turn, "action": self.current_selection["action"], "nonce": self.current_selection["nonce"].hex() }

        if (reveal["action"] == "BUILD"):
                reveal["card_id"] = self.current_selection["card_id"] #assigns it/ just adds it if it doesnt exist

        self.peer.broadcast(MsgType.CARD_REVEAL, reveal)

    def wait_for_reveal(self, expected_peers):
            with self.condition:
                completed = self.condition.wait_for( lambda: expected_peers.issubset(self.reveals.keys()), timeout=const.T_TURN_TIMEOUT)
                missing_peers = expected_peers - self.reveals.keys()
                return completed, missing_peers

    #RESOLVE
   
    def resolve_action(self):
        action = self.current_selection["action"]
        card = self.current_selection["card_id"]
        self.resolve_action = action
    
        if (action == "BUILD"):
            if(not self.game_session.build_card(card,self)): #returns false if not enough resources
                self.cost_paid = self.resource_trading.run(card, self) #TO BE CHANGED WHEN RESOURCE TRADING IS DONE
    
                if self.cost_paid is None:
                    self.resolved_action = "DISCARD"
                else:
                    self.cost_paid["coins"] = self.game_session.get_coin_cost(card) 
                self.current_hand.remove(card)
    
        elif(action == "WONDER_STAGE"):
            self.stage_index = self.game_session.wonder_stage(self.peer)
            self.current_hand.remove(card)
    
        elif(action=="DISCARD"):
            self.game_session.discard(card)
            self.current_hand.remove(card)
    

    #ANNOUNCE
    def announce_action(self):
        action = self.resolved_action
        announcement = {"action": action, "age": self.age, "turn": self.current_turn}

        if(action == "BUILD"):
            announcement["card_id"] = self.current_selection["card_id"]
            announcement["cost_paid"] = self.cost_paid
        elif(action == "WONDER_STAGE"):
            announcement["stage_index"] = self.peer.stage_index

        self.peer.broadcast(MsgType.ACTION_ANNOUNCE, announcement)
        self.public_log.append_action(self.peer.my_id, announcement) #appends locally

    #HAND PASS
    def hand_pass(self):
        outgoing = self.get_outgoing_neighbour()
        if outgoing is None:
            return False

        if self.current_turn == 6:
            passing_hand =[]
            self.current_hand.clear()
        else:
            passing_hand = self.current_hand.copy()

        message = {"age": self.age, "turn": self.current_turn, "cards": passing_hand}

        if not self.peer.send(outgoing.my_id, MsgType.HAND_PASS , message):
            return False

        return self.wait_incoming_hand()
        

    def get_neighbour(self, direction):
        i = self.seat_order.index(self.my_id) #SUBJECT TO CHANGE AFTER SEATING IS IMPLEMENTED
    
        if direction == "LEFT":
            step = -1
        elif direction == "RIGHT":
                step = 1
        else:
            raise ValueError("Invalid Direction")
    
        total_peers = len(self.seat_order)
        for offset in range(1, total_peers):
            idx = (i + (step * offset)) % total_peers #module makes it circular
            candiate = self.seat_order[idx]
        
            if candiate in self.active_peers:
                    return candiate
            
        return None

    def get_outgoing_neighbour(self):
        if self.age in(1,3):
            return self.get_neightbour("LEFT")
        if self.age == 2:
            return self.get_neighbour("RIGHT")

    def get_expected_incoming_neighbour(self):
        if self.age in(1,3):
            return self.get_neightbour("RIGHT")
        if self.age == 2:
            return self.get_neighbour("LEFT")

    def wait_incoming_hand(self):
        with self.condition: 
            received = self.condition.wait_for(lambda: self.incoming_hand is not None, timeout=const.T_TURN_TIMEOUT)

            if not received:
                return False
            self.current_hand = self.incoming_hand.copy()
            return True
            
    #HANDLERS
    def handle_card_commit(self, sender, payload):
        #this is a security check
        if payload["age"] != self.age or payload["turn"] != self.turn:
            return
        
        with self.condition:
            if sender not in self.commits: #prevents a retransmission or a duplicate cqrd_commit
                self.commits[sender] = payload["commitment"]
                self.condition.notify_all()

    def verify_commit(self, sender_id, reveal):
        expected = self.commits.get(sender_id)
        if expected is None: #if a sender has previously committed
            error.report_error(self.peer, error.ErrorCode.COMMITMENT_MISMATCH, sender_id, "CARD_REVEAL commitment does not have a CARD_COMMIT")
            return False

        card = reveal.get("card_id")
        action = reveal.get("action")
        nonce = reveal.get("nonce")
        if card is None and action == "BUILD": #if a build does not have a card
            error.report_error(self.peer, error.ErrorCode.COMMITMENT_MISMATCH, sender_id, "CARD_REVEAL for BUILD has no card")
            return False
        
        payload=f"{card}:{action}:{nonce}".encode("utf-8")
        computed_commit = hashlib.sha256(payload).hexdigest()
        #to compare the card reveal hash and the previous commit hash
        if not hmac.compare_digest(computed_commit, expected):
            error.report_error(self.peer, error.ErrorCode.COMMITMENT_MISMATCH, sender_id, "CARD_REVEAL does not match CARD_COMMIT")
            return False

        return True
    
    def handle_card_reveal(self, sender_id, payload):
        if payload["age"] != self.age or payload["turn"] != self.turn:
            return
        
        #essentially ignores if its a retransmit
        with self.condition:
            if sender_id in self.reveals:
                return
            if sender_id not in self.commits:
               return
            self.reveals[sender_id]=payload
            self.condition.notify_all()

    def verify_all_reveals(self):
        for sender_id, reveal in self.reveals.items():
            if reveal["action"] == "BUILD":
                if not self.verify_commit(sender_id, reveal):
                    return False
            else:
                pass #do nothing

        return True
        
    def handle_action_announce(self, sender_id, payload):
        if payload["age"] != self.age or payload["turn"] != self.turn:
            return
        
        with self.condition:
            self.public_log.append_action(sender_id, payload)
            self.condition.notify_all()
        
    def handle_hand_pass(self, sender_id, payload): 
        if payload["age"] != self.age or payload["turn"] != self.turn or sender_id != self.get_expected_incoming_neighbour() or self.incoming_hand is not None:
           return

        if not isinstance(payload.get("cards"), list):
            return
        
        with self.condition:
            self.incoming_hand = payload["cards"]
            self.condition.notify_all()
