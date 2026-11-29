import hashlib # library that makes hashes for data, functions like a blender for messages
import json # turns python data to text and text into python
import random # to generate random numbers
import secrets # generate cryptographically strong random numbers for managing sensitive data like passwords
import socket # network toolbox; used for socket programming ofc
import threading # attribute for socket programming, such that we can do server functions
import time # for timers 
from dataclasses import dataclass # to be able to make shortcuts; In Java terms, we do not have to explicitly write default constructors anymore, ex. calling init() is enough
from typing import Callable, Optional # Callable basically is a formal parameter for a function. Think of composite functions in MTH101A, f(g(x)) where g(x) returns a DOUBLE 
                                    # In python, we can write this as f(g: Callable[[int], DOUBLE]) which means g can be any callable functions that accepts exactly 1 int and 
                                    # returns DOUBLE only; for Optional, it just indicates that a certain variable can be equal to None and should not be flagged as an error

import verbose # helper file that prints every message we send/receive (RFC says verbose mode is REQUIRED)
from node import open_lobby_socket # helper that opens the special lobby mailbox everybody listens on.
from protocol import (LOBBY_PORT, LOBBY_SENTINEL, LOBBY_TYPES, MAX_PLAYERS, MIN_PLAYERS, MalformedPacket, # Start borrowing shared rules from the protocol file: the lobby door number (7777), the 0xFFFF "no ID yet" code, the lobby message kinds, player limits (3 to 7), and an error type for broken packets
                      MsgType, Packet, PeerInfo, Timing, decode, encode, lobby_id_from_room) # More borrowing: message type names, the packet shape, a player info card, the timer settings, and tools to turn packets into bytes and back, plus the room-code-to-lobby-ID maker (RFC 7.2)

_HEX = set("0123456789abcdef") # A set of the only letters/numbers allowed in a "hex" code (lowercase, as per waht RFC says)


def _is_hex(value, length: int) -> bool: # A little checker: is this thing a proper hex code of exactly the right length?
    return isinstance(value, str) and len(value) == length and set(value) <= _HEX # It must be text, the right length, and made ONLY of allowed characters


def participants_hash(ids) -> str: # Makes one fingerprint for the whole list of players, so everyone can check "do we agree on the same list?" (RFC 8.3, LOBBY_START_ACK).
    return hashlib.sha256(json.dumps(sorted(ids), separators=(",", ":")).encode("utf-8")).hexdigest() # Sort the IDs (so order never matters), pack them tightly as text, turn into bytes, then stamp them with a SHA-256 fingerprint

@dataclass # "make this class a simple labeled box automatically."; No more constructors like __init__
class _Entry: # One line in our guest list: info about one player in the lobby
    display_name: str # The player's nickname
    host: str # The player's address on the network (IP address), like their house address
    port: int # The door number at that address where their game mailbox lives
    last_seen: float # The time we last heard from them, so we can tell if they went quiet or what

@dataclass # make this class a simple labeled box.
class LobbyResult: # The final "ticket" we hand back when the lobby successfully closes
    session_id: bytes # The game's ID (same as the lobby ID, RFC 7.2)
    my_peer_id: int # Which number (1, 2, 3...) I am in the game (RFC 7.4: assigned by sorting)
    manifest: dict # The full list of everyone playing and how to reach them.

class Lobby: # The waiting room itself: it gathers players and agrees when to start (RFC Section 7.1 to 7.4)
    def __init__(self, room_code: str, display_name: str, game_host: str, game_port: int, *, # setting up a new lobby: needs the room code, my nickname, and my game address and door number. Everything after the * must be named
                 timing: Optional[Timing] = None, bcast_addr: str = "255.255.255.255", # optional timer settings, and the "shout to everyone on the Wi-Fi network" address aka broadcast
                 lobby_port: int = LOBBY_PORT, min_players: int = MIN_PLAYERS, # The lobby door number (default 7777) and the smallest group allowed (3)
                 max_players: int = MAX_PLAYERS, on_status: Optional[Callable[[str], None]] = None, # The biggest group allowed (7), and an optional function to report news to the user
                 drop_rate: float = 0.0, rng: Optional[random.Random] = None): # for testing: chance to pretend a message got lost, and an optional dice roller.
        self.t = timing or Timing() # save the timer settings; if none were given, use the standard ones from the RFC (Section 10)
        self.lobby_id = lobby_id_from_room(room_code) # turn the secret room word into a 128-bit ID using SHA256 (RFC 7.2)
        self.my_id = secrets.token_hex(16) # make my own random 128-bit "name tag" (the lobby_peer_id from RFC 7.3), 32 hex characters long
        self.min_players, self.max_players = min_players, max_players # remember the smallest and biggest group sizes ah
        self.bcast = (bcast_addr, lobby_port) # remember where to shout: the broadcast address + the lobby door number
        self.on_status = on_status or (lambda s: None) # save the news-reporter function, or a "do nothing" one if none was given
        self.drop_rate, self._rng = drop_rate, rng or random.Random() # save the fake message-loss chance and a dice roller for it
        self.sock = open_lobby_socket(lobby_port) # Open the lobby mailbox so we can send and hear shouts (from RFC 7.1)
        now = time.monotonic() # look at the clock right now
        self.roster = {self.my_id: _Entry(display_name, game_host, game_port, now)} # start my own guest list (the Lobby Roster from RFC 7.3) with just me on it
        self.last_change = now # remember when the guest list last changed (used for the "quiet time" rule)
        self.acks: dict = {} # A notebook/list of "yes, I agree" replies, sorted by which list they agreed to
        self._proposal: Optional[tuple] = None # start a voting chain with you as the first on the list (no one else yet initially)
        self._forced = False # A flag: have we hit the time limit and been forced to vote? Not yet initially
        self._forced_at = 0.0 # when that forced vote happened (not yet)
        self.forced_wait = 3 * self.t.t_lobby_quiet # how long we give a forced vote to succeed: 3 chances
        self.ack_ttl = 4 * self.t.t_lobby_quiet # how long a "yes" reply stays fresh before we stop trusting it
        self.linger = 2 * self.t.t_lobby_quiet # after closing, we stick around a bit to help slow friends catch up 
        self._frozen = False # flag: has the guest list been locked? Set to false initially
        self._lingering = False # flag: are we in the extra "sticking around" time? Initially false

    def run(self, cancel: Optional[threading.Event] = None) -> Optional[LobbyResult]: # The main loop: keep "gossiping" until the lobby closes, or we give up. Returns the ticket or nothing
        start = time.monotonic() # start a timer; note when we started waiting
        next_announce = start # the next time to shout "I'm here!" is right when this line is called
        self._status(f"searching for players... (1/{self.min_players} needed)") # tell the user we're looking for friends
        try: # ccprog3
            while True: # ccprog2
                now = time.monotonic() # check the clock....
                if cancel is not None and cancel.is_set(): # did the user press a "stop" button?
                    return self._give_up("cancelled") # Yes: say goodbye and leave
                if now >= next_announce: # is it time to shout "I'm here!" again?
                    self._announce() # shout it (LOBBY_PRESENCE, RFC 7.3).
                    next_announce = now + self.t.t_lobby_announce_interval # Plan the next shout, 2 seconds later (RFC Section 10)
                self._prune(now) # cross off anyone who has been quiet too long
                self._recv_once() # check the mailbox for one message
                now = time.monotonic() # check the clock again, since time passed
                result = self._try_close(now) # Ask: does everyone agree so we can start?
                if result is not None: # If yes...
                    self._start_linger() # ...keep helping others for a short while in the background
                    return result # ...and hand over the game ticket
                self._drive_proposals(now) # otherwise, maybe send or resend a "let's start!" vote
                if now - start >= self.t.t_lobby_timeout: # uhh have we been waiting longer than the time limit (120 seconds, RFC 7.4)?
                    if not self._forced: # is this the first time we hit the limit?
                        if len(self.roster) < self.min_players: # do we have fewer than 3 players?
                            return self._give_up("not enough players were found") # then we must give up, as the RFC demands.
                        self._forced, self._forced_at, self._proposal = True, now, None # otherwise remember that we're forcing a vote, note when, and clear the old proposal
                        self._status("timeout reached: forcing a final vote on the current roster") # tell the user what's happening
                    elif now - self._forced_at >= self.forced_wait: # already forced a vote, and it's been waiting too long?
                        return self._give_up("the forced vote did not reach agreement") # the RFC says we only get one forced try, so leave na
        except KeyboardInterrupt: # if the user presses Ctrl+C...
            return self._give_up("cancelled") # ...leave politely
        finally: # No matter how we leave this function...
            if not self._lingering: # ...if we are not staying around to help others
                self.sock.close() # ...we at the very least close the mailbox so we don't leave it open

    def _give_up(self, reason: str) -> None: # The "I'm leaving" routine; the reason is for the user to read
        self._send(MsgType.LOBBY_LEAVE, {"lobby_peer_id": self.my_id}) # shout LOBBY_LEAVE so others cross me off right away (RFC 7.3)
        self._status(f"left the lobby: {reason}") # tell the user why we left
        return None # hand back nothing, meaning "no game happened"

    def _send(self, msg_type: MsgType, payload: dict) -> None: # our one place for shouting any lobby message to everyone
        pkt = Packet(msg_type, self.lobby_id, LOBBY_SENTINEL, 0, 0, 0, payload) # build the packet: type, room ID, the 0xFFFF "I have no ID yet" code (RFC 5), zeros for sequence numbers (no reliability in lobby), and the content.
        verbose.packet("SEND", pkt, "broadcast") # print it on screen so we can see what we sent (verbose mode)
        try: # try this
            self.sock.sendto(encode(pkt), self.bcast) # turn the packet into bytes and shout it to the whole network
        except OSError as exc: # If the network complains...
            verbose.info(f"lobby broadcast failed: {exc}") # ...just print a note instead of crashing

    def _announce(self) -> None: # shout "Hi, I'm here, i wanna playyyy!""
        me = self.roster[self.my_id] # look up my own entry on the guest list
        me.last_seen = time.monotonic() # update my own "last seen" so I never look stale to myself
        self._send(MsgType.LOBBY_PRESENCE, {"lobby_peer_id": self.my_id, "display_name": me.display_name, # send LOBBY_PRESENCE (RFC 8.3) with my name tag and nickname
                                            "host": me.host, "port": me.port}) # plus my game address and door number, so friends know where to send HELLO later

    def _send_vote(self, ids: list, h: str, now: float) -> None: # send a "let's start with this exact list of players" vote
        self._proposal = (h, now) # remember what I proposed and when
        self.acks.setdefault(h, {})[self.my_id] = now # count my own "yes" for this list (I agree with myself lol)
        self._send(MsgType.LOBBY_START_VOTE, {"participants": ids}) # shout LOBBY_START_VOTE with the sorted player list (RFC 7.4)

    def _send_ack(self, h: str) -> None: # send a "Yes, I agree with that list!" reply
        self._send(MsgType.LOBBY_START_ACK, {"participants_hash": h, "lobby_peer_id": self.my_id}) # Shout LOBBY_START_ACK with the list's fingerprint, plus my name tag so others know who said yes.

    def _recv_once(self) -> None: # check the mailbox for one message and deal with it
        try: # Try this
            data, addr = self.sock.recvfrom(2048) # grab up to 2048 bytes and see who sent them
        except (socket.timeout, ConnectionResetError, OSError): # if nothing arrived in time or something went wrong
            return # just stop, there's nothing to read
        if self.drop_rate and self._rng.random() < self.drop_rate: # for testing: pretend the message got lost
            return # by ignoring it
        try: # Try
            pkt = decode(data) # turn the raw bytes back into a packet
        except MalformedPacket as exc: # if the packet is garbled nonsense
            verbose.info(f"MALFORMED lobby datagram from {addr[0]}: {exc}") # print a error message 
            return # and ignore it
        if pkt.session_id != self.lobby_id or pkt.msg_type not in LOBBY_TYPES or pkt.sender != LOBBY_SENTINEL: # is it from a different room, not a lobby message, or missing the 0xFFFF code?
            return # then it isn't for us, so ignore it
        verbose.packet("RECV", pkt, f"{addr[0]}") # print what we recieved and who from (verbosde mode)
        now, body = time.monotonic(), pkt.payload or {} # note the time, and get the message contents (or an empty box if none)
        if pkt.msg_type == MsgType.LOBBY_START_VOTE: # Is it a "let's start!" vote?
            self._on_vote(body, now) # handle it. This happens even if frozen, so we can keep helping the slower friends...
        elif self._frozen: # is our guest list locked already?
            return # then ignore everyone else
        elif pkt.msg_type == MsgType.LOBBY_PRESENCE: # is it an "I'm here!" shout?
            self._on_presence(body, addr, now) # Add or refresh that player on the list
        elif pkt.msg_type == MsgType.LOBBY_LEAVE: # is it a "goodbye!" shout?
            pid = body.get("lobby_peer_id") # find out who is leaving
            if pid in self.roster and pid != self.my_id: # are they on my list, and not me?
                del self.roster[pid] # cross them off right away (RFC 7.3). lemme inn
                self._roster_changed(now) # note that the list changed
        elif pkt.msg_type == MsgType.LOBBY_START_ACK: # is it a "yes, I agree!" reply?
            self._on_ack(body, addr, now) # Record that yes

    def _on_presence(self, body: dict, addr: tuple, now: float) -> None: # someone shouted "I'm here!" so update the guest list
        pid, name, host, port = (body.get(k) for k in ("lobby_peer_id", "display_name", "host", "port")) # pull out their name tag, nickname, address, and door number from the message
        if (not _is_hex(pid, 32) or pid == self.my_id or not isinstance(name, str) # is their name tag broken, is it actually me, or is their nickname not text?
                or not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536): # or is the door number not a real whole number between 1 and 65535?
            return # if anything looks wrong, ignore the message
        if not isinstance(host, str) or host in ("", "0.0.0.0"): # is the address missing or a useless placeholder?
            host = addr[0] # then use the address the message actually came from
        entry = self.roster.get(pid) # look for this player on my list
        if entry is None: # never seen them before?
            self.roster[pid] = _Entry(name, host, port, now) # welcome them and add them to the list
            self._roster_changed(now) # note that the list changed
        else: # already know them?
            entry.display_name, entry.host, entry.port, entry.last_seen = name, host, port, now # just refresh their info and "last seen" time so they aren't prunnd (RFC 7.3)

    def _on_vote(self, body: dict, now: float) -> None: # someone proposed starting. Do I agree?
        parts = body.get("participants") # first, get the list of players they proposed.
        if not isinstance(parts, list) or sorted(parts) != sorted(self.roster): # is it not a list, or is it different from MY guest list?
            return # then I do NOT say yes (RFC 7.4: a peer whose roster disagrees must not ack)
        h = participants_hash(parts) # make the fingerprint of the list we both agree on
        self.acks.setdefault(h, {})[self.my_id] = now # write down my own "yes" in my notebook
        self._send_ack(h) # shout my "yes" to everyone (resent on every vote, RFC 7.4)

    def _on_ack(self, body: dict, addr: tuple, now: float) -> None: # someone said "yes!" Let's write it down
        h, sender = body.get("participants_hash"), body.get("lobby_peer_id") # get the list's fingerprint and who said yes
        if not _is_hex(h, 64): # is the fingerprint not a proper 64-character hex code?
            return # then ignore it
        if not _is_hex(sender, 32): # is the sender's name tag missing or broken?
            by_ip = [p for p, e in self.roster.items() if e.host == addr[0]] # find who on my list has the address this came from
            if len(by_ip) != 1: # if it isn't exactly one person (zero or many)
                verbose.info(f"cannot tell who sent LOBBY_START_ACK from {addr[0]}; ignored") # we can't be sure, so print a note
                return # ...and ignore it.
            sender = by_ip[0] # exactly one match, so that's our sender
        self.acks.setdefault(h, {})[sender] = now # write their "yes" and the time into the notebook

    
    def _roster_changed(self, now: float) -> None: # called whenever the guest list changes
        self.last_change = now # restart the "quiet time" clock (RFC 7.4: list must be stable for T_LOBBY_QUIET)
        self._proposal = None # throw away my old vote, since it was about an old list
        names = ", ".join(e.display_name for e in self.roster.values()) # make a comma-separated list of everyone's nicknames
        self._status(f"{len(self.roster)} player(s) in lobby: {names}") # tell the user how many players are here and who they are

    def _prune(self, now: float) -> None: # remove players who have gone quiet
        stale = [p for p, e in self.roster.items() if p != self.my_id and now - e.last_seen > self.t.t_lobby_stale] # find everyone (except me) we haven't heard from in more than 6 seconds (RFC 7.3)
        for p in stale: # Go through each quiet player
            del self.roster[p] # and cross them off the list.
        if stale: # If ever we removed anybody
            self._roster_changed(now) # note that the list changed.

    def _drive_proposals(self, now: float) -> None: # decide whether to send (or resend) a start vote
        if not self.min_players <= len(self.roster) <= self.max_players: # is the group too small or too big?
            self._proposal = None # then drop any vote of mine
            return # and don't propose anything
        ids = sorted(self.roster) # sort all the name tags, so everybody makes the same list
        if self._proposal is None: # haven't sent a vote for this list yet?
            if self._forced or now - self.last_change >= self.t.t_lobby_quiet: # are we forced by the timeout, or has the list stayed the same for 3 quiet seconds?
                self._send_vote(ids, participants_hash(ids), now) # then send the vote (RFC 7.4)
        elif now - self._proposal[1] >= self.t.t_lobby_quiet: # already voted, but waited 3 seconds with no full agreement?
            self._send_vote(ids, self._proposal[0], now) # send the same vote again, because a message may have been lost (RFC 7.4 re-proposal)

    def _try_close(self, now: float) -> Optional[LobbyResult]: # check if everyone agreed, if so, close the lobby and make the game ticket
        ids = sorted(self.roster) # get the sorted list of everyone in the lobby
        if not self.min_players <= len(ids) <= self.max_players: # Wrong number of players?
            return None # then you are not ready yet
        got = {p for p, ts in self.acks.get(participants_hash(ids), {}).items() # make a set of everyone who said "yes" to exactly this list
               if p == self.my_id or now - ts <= self.ack_ttl} # counting me always, and others only if their "yes" is still fresh
        if not set(ids) <= got: # is anybody on the list missing a "yes"?
            return None # then keep waiting (RFC 7.4 says we need an ACK from EVERY peer)
        
        manifest = {i + 1: PeerInfo(i + 1, self.roster[p].display_name, self.roster[p].host, self.roster[p].port) # build the game roster: each player gets a number starting at 1, in sorted name-tag order (RFC 7.4)
                    for i, p in enumerate(ids)} # going through every player in order
        self._frozen = True # lock the guest list; no more changes
        self._status(f"lobby closed with {len(ids)} players; you are peer {ids.index(self.my_id) + 1}") # tell the user the lobby is closed and which number they are
        return LobbyResult(self.lobby_id, ids.index(self.my_id) + 1, manifest) # hand back the ticket: game ID, my number, and everybody's info, ready for HELLO (RFC 7.5)

    def _start_linger(self) -> None: # begin the "stick around to help friends" mode
        self._lingering = True # note that we're lingering, so run() won't close the mailbox yet
        threading.Thread(target=self._linger, daemon=True).start() # start a helper that does the lingering in the background and stops if the program ends

    def _linger(self) -> None: # the helper's job: keep answering for a little while after closing
        end, next_announce = time.monotonic() + self.linger, 0.0 # work out when to stop, and set the next shout to "now"
        while time.monotonic() < end: # keep going until the lingering time is over
            if time.monotonic() >= next_announce: # time to shout again?
                self._announce() # shout "i'm still here!" so slower friends still see me
                next_announce = time.monotonic() + self.t.t_lobby_announce_interval # plan the next shout
            self._recv_once() # keep reading messages, so I can re-ACK any repeated votes (RFC 7.4)
        self.sock.close() # time's up: close the mailbox

    def _status(self, text: str) -> None: # A helper function for telling the user a message
        self.on_status(text) # pass the message to whoever is still listening 