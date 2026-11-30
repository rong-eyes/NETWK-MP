import queue # for queueing where messages wait their turn
import random # mainly used for testing; checking if rehandling packets work (ARQ)
import socket # network library for sockets programming
import threading # library to enable a program can do several things at once, like having helpers
import time # for clocks and timers (TTLs)
from functools import partial # pre-fills part of a function; Say you are in LPEP lunch and you offer your blockmates help by PARTIALLY filling in their registration 
                                # forms while they all get food. Instead of calling the default function register(name: Str, block: int) 39 times, you create a 
                                # customized function: helpBlockThree = partial(register, block = 3).
from typing import Callable, NamedTuple, Optional # Callable basically is a formal parameter for a function (Check protocol.py comments to expoung) 
                                                  # Named tuple says "this is a labeled box of values"; helps access tuples just by a given variable name 
                                                  # Optional enables variables to be legally empty (None)

import verbose # helper that prints every message sent/received
from channel import Channel # import channel class from channel.py
from protocol import (DIRECTED_TYPES, LOBBY_PORT, LOBBY_TYPES, UNRELIABLE_TYPES, MalformedPacket, MsgType, # which messages go to one player, 
                                                                                                          #the lobby door number, lobby message kinds, which 
                                                                                                          # messages skip reliability, a broken-packet error, 
                                                                                                          # and message type names
                      Packet, PeerInfo, Timing, decode, encode) # the packet shape, a player info card, the timer settings, and tools to turn packets into bytes and back


def local_ip() -> str: # find out my own address on the network, like finding my house number
    for target in ("8.8.8.8", "10.255.255.255"): # try two pretend "far away" addresses, one at a time; 8.8.8.8 is for the internet, 10.255.255.255 is a broadcast to your local network
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) # make a temporary UDP mailbox
        try: # try the part that might fail
            s.connect((target, 9)) # "connect" to the far address. Since it is UDP, nothing is actually sent, but the computer gets to pick which network door it would use.
            return s.getsockname()[0] # ask the mailbox "what is MY address?" and return the answer
        except OSError: # if that didn't work 
            continue # try the next pretend address
        finally: # no matter what happens
            s.close() # throw away the temporary mailbox
    return "127.0.0.1" # if both tries fail, use "localhost," which means run on my local machine instead


def open_lobby_socket(port: int = LOBBY_PORT) -> socket.socket: # make the special mailbox for the waiting room (RFC 7.1), on door 7777 by default
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) # create a UDP mailbox
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) # allow other programs to share this door number too
    if hasattr(socket, "SO_REUSEPORT"): # does this computer know the "share the port" setting?
        try: # try turning it on
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1) # allow many players on one computer to listen on the same lobby door (RFC 7.1 says every idle client binds it)
        except OSError: # if the computer says no
            pass # that's okay, do nothing.
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1) # allow shouting to everyone on the network at once (broadcast)
    s.bind(("", port)) # attach the mailbox to the door number, on all of this computer's network addresses
    s.settimeout(0.05) # don't wait more than 0.05 seconds when checking for mail, so the program never freezes
    return s # hand the finished mailbox back

def open_game_socket(host: str = "0.0.0.0", port: int = 0) -> socket.socket: # make the mailbox used DURING the game (RFC Section 4, one socket for all game related trsffic)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) # create a UDP mailbox
    s.bind((host, port)) # attach it to an address and door number. Port 0 means "pick any free door for me" (an ephemeral port from RFC 7.1)
    s.settimeout(0.2) # wait at most 0.2 seconds when checking for mail
    return s # hand the finished mailbox back


class Incoming(NamedTuple): # a class for one received message, ready to hand to the game
    peer_id: int # which player sent it
    msg_type: MsgType # what kind of message it is (like CARD_COMMIT, CARD_REVEAL, etc.)
    payload: dict # the message contents (the JSON part from RFC Section 5)
    packet: Packet # the whole original packet, in case we need more details


class Node: # the "post office" for the game: it owns the mailbox and one channel to every other player.
    def __init__(self, sock: socket.socket, session_id: bytes, my_id: int, manifest: dict, # intializing: needs the mailbox, the game ID, my player number, and the list of players (the manifest from the lobby)
                 timing: Optional[Timing] = None, drop_rate: float = 0.0, # optional timer settings and a fake message-loss chance for testing ARQ capability
                 rng: Optional[random.Random] = None, # random number generator for ARQ testing
                 on_channel_failed: Optional[Callable[[int], None]] = None, # optional function to call when a channel gives up (for testing again)
                 on_malformed: Optional[Callable[[tuple, str], None]] = None): # optional function to call when someone sends malformed packets
        self.sock, self.session_id, self.my_id = sock, session_id, my_id # remember the mailbox, the game ID, and my own ID
        self.manifest: dict = dict(manifest) # keep my own copy of the player list
        self.t = timing or Timing() # use the given timer settings, or the standard ones from RFC Section 10
        self.drop_rate, self._rng = drop_rate, rng or random.Random() # take note of the set drop_rate and the random number used for testing 
        self.on_channel_failed, self.on_malformed = on_channel_failed, on_malformed # remember the two "tell me when something goes wrong" functions
        self.peer_ids = sorted(p for p in self.manifest if p != my_id) # make a sorted list of everyone else's numbers (except mine)
        self.channels = {pid: Channel(pid, my_id, session_id, partial(self._transmit, pid), self.t, # build one Channel per other player: a full mesh of unicast UDP associations (RFC Section 4). 
                                                                                                    # Each is given a "send" function already filled in with that player's number
                                      on_failed=self._channel_failed) for pid in self.peer_ids} # and each is told to call us if it gives up after too many retries (RFC 6.3)
        self.live = set(self.peer_ids) # everyone starts out "alive" (not disconnected)
        self.failed_channels: set = set() # an initially empty list of channels that have given up
        self.inbox: "queue.Queue[Incoming]" = queue.Queue() # the waiting line for received game messages, to be picked up by the game logic
        self._cond = threading.Condition() # a "wait and wake-up" signal helper, like a bell to tell sleepers something has happened
        self._hello_acked: set = set() # who has already answered my HELLO (starts empty)
        self._hello_sent: set = set() # who i have already sent HELLO to (starts empty)
        self._running = False # a flag: the node is not running yet
        self._threads: list = [] # an empty list to keep track of my helper threadsah

    def start(self) -> None: # open the "post office" for business
        self._running = True # flip the flag to "running"
        for fn in (self._recv_loop, self._timer_loop): # for each of the two background jobs: listening and timekeeping
            th = threading.Thread(target=fn, daemon=True) # create a helper to do that job (daemon means it stops when the program ends)
            th.start() # start the helper working
            self._threads.append(th) # and write it down in my list

    def stop(self) -> None: # Closing the post office
        self._running = False # flip the flag so the helpers know to stop
        for th in self._threads: # go through each helper
            th.join(timeout=1) # and wait up to 1 second for it to finish
        try: # try to close the mailbox
            self.sock.close() # close it
        except OSError: # if it was already closed or broken
            pass # its fine, do nothing

    def send(self, peer_id: int, msg_type: MsgType, payload: dict) -> bool: # send one message to one specific player (a "directed" send, RFC Section 4)
        ch = self.channels[peer_id] # find the channel for that player
        if msg_type in UNRELIABLE_TYPES: # is this a message that skips the reliability rules (PING and PONG, RFC 8.1)?
            return ch.send_unreliable(msg_type, payload) # send it once with no retries
        return ch.send(msg_type, payload) # otherwise send it reliably, with acknowledgements and retries (RFC Section 6)

    def broadcast(self, msg_type: MsgType, payload: dict) -> list: # send the same message to EVERY live player, one by one (RFC Section 4: N-1 unicast sends)
        if msg_type in DIRECTED_TYPES or msg_type in LOBBY_TYPES: # is this the wrong kind of message to broadcast, like HAND_PASS or a lobby message?
            raise ValueError(f"{msg_type.name} is not a game broadcast message") # raise a value error and print the complaint
        return [pid for pid in sorted(self.live) if self.send(pid, msg_type, payload)] # send to each live player in order, and return the list of players it was successfully sent to

    def ping(self, peer_id: int) -> bool: # knock on one player's door to ask if they are still theree (RFC Section 10)
        return self.send(peer_id, MsgType.PING, {"sent_at_ms": time.monotonic_ns() // 1_000_000}) # send a PING stamped with the current time in milliseconds, so the PONG can tell us how long the round trip took

    def mark_disconnected(self, peer_id: int) -> None: # mark a player as gone (RFC 11.3 says this needs mesh-wide agreement, so the caller must check that out first)
        self.live.discard(peer_id) # take them off the "alive" list (no error if they're not there)

    def recv(self, timeout: Optional[float] = None) -> Optional[Incoming]: # pick up the next received game message, waiting up to a timeout
        try: # try waiting in line
            return self.inbox.get(timeout=timeout) # take the next message from the waiting line
        except queue.Empty: # if nothing showed up in time
            return None # return nothing

    def _transmit(self, peer_id: int, pkt: Packet) -> None: # the real "put it in the mail" step, used by each channel
        info: PeerInfo = self.manifest[peer_id] # look up that player's address and door number
        verbose.packet("SEND", pkt, f"peer {peer_id}") # print what we're sending (verbose mode)
        try: # try sending
            self.sock.sendto(encode(pkt), (info.host, info.port)) # turn the packet into bytes and send it to that player's game address
        except OSError as exc: # if the network complains
            verbose.info(f"sendto peer {peer_id} failed: {exc}") # print a note instead of crashing out

    def _channel_failed(self, peer_id: int) -> None: # called when a channel gives up on a player after too many retries
        self.failed_channels.add(peer_id) # write them on the "failed channels" list. This does NOT mean they are disconnected (RFC 6.3)
        verbose.info(f"channel to peer {peer_id} FAILED after {self.t.retry_max} timeouts") # print a note saying how many tries it took (RETRY_MAX is 6 from RFC Section 10)
        if self.on_channel_failed: # did someone ask to be told?
            self.on_channel_failed(peer_id) # tell them if so

    def _recv_loop(self) -> None: # function that helps keep checking the mailbox while the node runs
        while self._running: # keep going until the node is stopped running
            try: # try to read mail
                data, addr = self.sock.recvfrom(2048) # grab up to 2048 bytes and see who sent them
            except socket.timeout: # if nothing arrived in time
                continue # just check again
            except ConnectionResetError: # a UDP message bounced
                continue # just ignore it and keep listening
            except OSError: # some other 'mailbox" problem
                if self._running: # if we're still supposed to be running (because the node is running)
                    continue # try again
                break # otherwise we're shutting down, so leave the loop
            if self.drop_rate and self._rng.random() < self.drop_rate: # [for testing purposes]: for some random packet
                continue # drop it ON PURPOSE, this is to test the program's capability to retransmit properly (ARQ)
            self._handle_datagram(data, addr) # deal with the message we received

    def _timer_loop(self) -> None: # the timekeeping helper: makes sure resends happen on time
        while self._running: # keep going until the node is stopped
            for ch in self.channels.values(): # visit every channel
                ch.tick() # and let it check its timers (resend if a message was not acknowledged in time, RFC 6.3)
            time.sleep(0.02) # rest for 0.02 seconds before the next round

    def _handle_datagram(self, data: bytes, addr: tuple) -> None: # figure out what to do with raw received bytes
        try: # try to understand the bytes
            pkt = decode(data) # turn the bytes into a packet (header plus JSON, RFC Section 5)
        except MalformedPacket as exc: # if the packet is malformed
            verbose.info(f"MALFORMED datagram from {addr[0]}:{addr[1]}: {exc}") # print a note with who sent it
            if self.on_malformed: # and if someone asked to be told
                self.on_malformed(addr, str(exc)) # tell them (this can lead to a MALFORMED_MESSAGE ERROR, RFC 11.2)
            return # stop handling this message
        if pkt.session_id != self.session_id or pkt.msg_type in LOBBY_TYPES: # is it from a different game, or an old lobby message?
            return # ignore it (lobby messages don't belong on game channels, RFC 7.1)
        ch = self.channels.get(pkt.sender) # find the channel for the sender, if there is one
        if ch is None or pkt.sender not in self.live: # is the sender a stranger, or someone already marked disconnected?
            verbose.info(f"ignoring datagram from unknown/disconnected peer id {pkt.sender}") # print a note about it
            return # and ignore it
        verbose.packet("RECV", pkt, f"peer {pkt.sender}") # print what we have received (verbose mode)
        for p in ch.on_packet(pkt): # give the packet to the channel, which sends ACKs, drops duplicates, and puts things in order (RFC 6.2 and 6.4), and hands back the packets ready for the game
            self._dispatch(pkt.sender, p) # and deal with each ready packet

    def _dispatch(self, pid: int, pkt: Packet) -> None: # decide where each in-order packet goes, depending on its kind
        t, body = pkt.msg_type, pkt.payload or {} # get the message type and its contents (or an empty box)
        ch = self.channels[pid] # find the channel for that sender
        if t == MsgType.PING: # is it an "are you there?" knock?
            echo = body.get("sent_at_ms") # get the timestamp they sent
            if isinstance(echo, int): # is it a proper whole number?
                self.send(pid, MsgType.PONG, {"echo_sent_at_ms": echo}) # answer right away with a PONG that copies the timestamp back (RFC Section 10)
            else: # if the timestamp is missing or wrong
                self._malformed(pid, "PING without integer sent_at_ms") # report it as a broken message
        elif t == MsgType.PONG: # is it an "I'm here!" answer?
            echo = body.get("echo_sent_at_ms") # get the timestamp that was copied back
            if isinstance(echo, int): # is it a proper whole number?
                rtt = max((time.monotonic_ns() // 1_000_000 - echo) / 1000.0, 0.0005) # work out the round-trip time in seconds, never less than a tiny minimum
                ch.note_rtt(rtt) # tell the channel so it can set its retry timer wisely (RFC Section 10: seed RTO from PING/PONG)
                ch.last_pong = time.monotonic() # remember when this player last answered, useful for the RFC 7.9 corroboration test
                self.inbox.put(Incoming(pid, MsgType.PONG, body, pkt)) # also put the PONG in the waiting line, so game logic can see it
            else: # if the timestamp is missing or wrong
                self._malformed(pid, "PONG without integer echo_sent_at_ms") # report it as a broken message
        elif t == MsgType.HELLO: # is it a "hello, I'm joining!" message (RFC 7.5)?
            self._send_hello(pid) # make sure I have said hello to them too (only once)
            self.send(pid, MsgType.HELLO_ACK, {}) # reply with HELLO_ACK, which finishes the introduction for this pair
        elif t == MsgType.HELLO_ACK: # is it a "hello back!" reply?
            with self._cond: # take the shared bell safely, so only one helper changes things at a time
                self._hello_acked.add(pid) # write down that this player has answered
                self._cond.notify_all() # ring the bell to wake up anyone waiting in handshake()
        else: # any other kind of message is a real game message
            self.inbox.put(Incoming(pid, MsgType(t), body, pkt)) # put it in the waiting line for the game logic

    def _malformed(self, pid: int, reason: str) -> None: # report that a player sent a message with a bad payload
        verbose.info(f"MALFORMED payload from peer {pid}: {reason}") # print a note about it
        if self.on_malformed: # did someone ask to be told?
            self.on_malformed((self.manifest[pid].host, self.manifest[pid].port), reason) # tell them the sender's address and what was wrong

    def _send_hello(self, pid: int) -> None: # say HELLO to one player, but only once
        with self._cond: # take the shared bell safely
            if pid in self._hello_sent: # did I already say hello to them?
                return # then don't say it again
            self._hello_sent.add(pid) # write down that I'm saying hello now
        self.send(pid, MsgType.HELLO, {}) # send the HELLO (empty payload, RFC 8.3), the first reliable message on that channel

    def handshake(self, timeout: Optional[float] = None) -> set: # tntroduce myself to everyone and wait for their replies (RFC Section 7.5)
        
        timeout = self.t.t_join_timeout if timeout is None else timeout # use the given waiting time, or the default T_JOIN_TIMEOUT of 10 seconds
        for pid in self.peer_ids: # go through every other player
            self._send_hello(pid) # and say hello
        deadline = time.monotonic() + timeout # calculate the time when we must stop waiting
        with self._cond: # take the shared bell safely
            while not set(self.peer_ids) <= self._hello_acked: # keep going until EVERY other player has replied
                left = deadline - time.monotonic() # see how much waiting time is left
                if left <= 0: # if out of time
                    break # stop waiting. The RFC says to drop silent peers and continue if enough remain (7.5)
                self._cond.wait(left) # sleep until either someone rings the bell or time runs out
            return set(self._hello_acked) # return everyone who replied, so the caller can drop the ones who snubbed us