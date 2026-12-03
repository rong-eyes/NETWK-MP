import argparse
import json
import os
import queue
import random
import socket
import sys
import threading
import time

import common.constants as const
import verbose.verbose as verbose
from draft_turn_engines.draft import Draft, DraftError
from lobby.lobby import Lobby
from common.node import Node, local_ip, open_game_socket
from common.protocol import MIN_PLAYERS, MsgType, Timing
from military_resolution_and_scoring.scoring import (
    AgeEndTracker,
    ScoreConsensus,
    apply_age_end,
    card_db_from_raw,
    score_all,
    seat_views_from_game,
)
from randomness_ceremony.seed import SeedingAborted, run_randomness_ceremony

ROMAN = {1: "I", 2: "II", 3: "III"}
ACTIONS = {"b": "BUILD", "build": "BUILD", "w": "WONDER_STAGE", "wonder": "WONDER_STAGE",
           "d": "DISCARD", "discard": "DISCARD"}

class UserQuit(Exception):
    """Raised on the main thread when the player types /quit."""


def _load_named_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        return data
    return {str(entry["name"]): entry for entry in data}


def build_game_objects(node, seed_result, args, chooser):
    """Create the public log, game logic and resource trading. Adjust constructors to your files."""
    from game_logic import GameLogic        
    from draft_turn_engines.public_log import PublicLog
    from resource_trading.trading import ResourceTrading

    card_db = _load_named_json(args.cards)
    wonders = _load_named_json(args.wonders)
    public_log = PublicLog(seed_result=seed_result, card_db=card_db, wonders=wonders)
    game_logic = GameLogic(my_seat=seed_result.my_seat, seed_result=seed_result, public_log=public_log,
                           chooser=chooser, cards_path=args.cards, wonders_path=args.wonders)
    trading = ResourceTrading(peer=node, public_log=public_log, game_logic=game_logic)
    return public_log, game_logic, trading

class ConsoleIO:
    """One stdin reader for everything: lines starting with '/' are commands; other lines answer the
    pending card prompt (if any). This stops the chat loop and the card prompt fighting over stdin."""

    def __init__(self, on_command, quit_event):
        self._print_lock = threading.Lock()
        self._waiting = None
        self.on_command, self.quit_event = on_command, quit_event
        threading.Thread(target=self._reader, daemon=True).start()

    def say(self, text):
        with self._print_lock:
            print(text, flush=True)

    def _reader(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            if line.startswith("/"):
                try:
                    self.on_command(line)
                except Exception as exc:
                    self.say(f"command failed: {exc}")
            elif self._waiting is not None:
                self._waiting.put(line)
            else:
                self.say("(no prompt is waiting; try /help)")

    @staticmethod
    def _parse_choice(line, hand):
        parts = line.lower().split()
        if len(parts) != 2 or not parts[0].isdigit() or parts[1] not in ACTIONS:
            return None
        idx = int(parts[0])
        if not 1 <= idx <= len(hand):
            return None
        return hand[idx - 1], ACTIONS[parts[1]]

    def prompt_action(self, hand, turn, can_build, think_time):
        """Blocks for the player's choice. On timeout it discards the first card so we still beat the
        other peers' T_TURN_TIMEOUT barrier (RFC 7.8 step 2 / 11.3)."""
        self.say(f"\n--- Turn {turn}: your hand ({len(hand)} cards) ---")
        for i, card in enumerate(hand, 1):
            self.say(f"  {i}. {card}{'' if can_build(card) else '   (cannot afford)'}")
        self.say(f"Type: <number> build|wonder|discard   (b/w/d work too; {think_time:.0f}s, then auto-discard)")
        q = queue.Queue()
        self._waiting = q
        deadline = time.monotonic() + think_time
        try:
            while True:
                if self.quit_event.is_set():
                    raise UserQuit()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.say("time is up: discarding the first card")
                    return hand[0], "DISCARD"
                try:
                    line = q.get(timeout=min(remaining, 0.2))
                except queue.Empty:
                    continue
                choice = self._parse_choice(line, hand)
                if choice is None:
                    self.say("didn't understand; example:  2 build")
                elif choice[1] == "BUILD" and not can_build(choice[0]):
                    self.say("you cannot afford that BUILD (RFC 7.9: checked before committing); pick again")
                else:
                    return choice
        finally:
            self._waiting = None


def auto_choose(hand, turn, can_build):
    """--auto bot: build something affordable if possible, otherwise discard. Handy for demos and tests."""
    card = random.choice(hand)
    return (card, "BUILD") if can_build(card) else (card, "DISCARD")

class Mailbox:
    """Drains Draft.deferred_messages (Draft owns the node inbox once it starts) and routes them.
    Chat is only displayed: it never touches the Public Log or any barrier (RFC 7.12). AGE_END,
    SCORE_REPORT and GAME_END are stored by sender because peers finish at different times and can
    send them before we are ready to read them."""

    def __init__(self, draft, names, io):
        self.draft, self.names, self.io = draft, names, io
        self.cond = threading.Condition()
        self._age_end, self._scores, self._game_end = {}, {}, {}
        self._running = False

    def start(self):
        self._running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._running = False

    def _run(self):
        while self._running:
            with self.draft.dispatch_lock:
                items = list(self.draft.deferred_messages)
                self.draft.deferred_messages.clear()
            for inc in items:
                self.deliver(inc)
            time.sleep(0.05)

    def deliver(self, inc):
        pid, kind, body = inc.peer_id, inc.msg_type, inc.payload or {}
        name = self.names.get(pid, f"peer {pid}")
        if kind == MsgType.DIRECT_MESSAGE:
            self.io.say(f"[DM from {name} (peer {pid})] {body.get('text', '')}")
        elif kind == MsgType.GROUP_MESSAGE:
            self.io.say(f"[GM {name}] {body.get('text', '')}")
        elif kind in (MsgType.AGE_END, MsgType.SCORE_REPORT, MsgType.GAME_END):
            with self.cond:
                if kind == MsgType.AGE_END:
                    self._age_end.setdefault(body.get("age"), {}).setdefault(pid, body)
                elif kind == MsgType.SCORE_REPORT:
                    self._scores.setdefault(pid, body)
                else:
                    self._game_end.setdefault(pid, body)
                self.cond.notify_all()

    def age_end(self, age):
        with self.cond:
            return dict(self._age_end.get(age, {}))

    def scores(self):
        with self.cond:
            return dict(self._scores)

    def game_ends(self):
        with self.cond:
            return dict(self._game_end)

    def wait_change(self, timeout):
        with self.cond:
            self.cond.wait(timeout)

class Session:
    def __init__(self, args):
        self.args = args
        self.timing = Timing(t_turn_timeout=args.turn_timeout, t_lobby_timeout=args.lobby_timeout)
        self.cancel, self.quit, self.abort = threading.Event(), threading.Event(), threading.Event()
        self.state = "IDLE"
        self.sock = self.node = self.draft = self.mailbox = self.game = self.scoring_db = None
        self.result = self.seed = None
        self.names, self.chat_enabled = {}, False
        self.io = ConsoleIO(self.on_command, self.quit)


    def set_state(self, state):
        self.state = state
        verbose.info("STATE", state)
        self.io.say(f"[state] {state}")

    def live_seats(self):
        pids = [self.node.my_id] + sorted(self.node.live)
        return sorted(self.seed.seat_of[p] for p in pids)   

    def pid_of(self, seat):
        return next(p for p, s in self.seed.seat_of.items() if s == seat)

    def on_abort(self, reason):
        self.io.say(f"[!] session aborted: {reason}")
        self.abort.set()

    def on_disconnect(self, record):
        self.io.say(f"[!] peer {record.peer_id} ({self.names.get(record.peer_id, '?')}) "
                    f"disconnected: {record.reason}")

    def on_command(self, line):
        cmd, _, rest = line.partition(" ")
        rest = rest.strip()
        if cmd == "/help":
            self.io.say("/dm <peer_id> <text> | /gm <text> | /peers | /verbose [on|off] | /quit")
        elif cmd == "/verbose":
            on = (not verbose.is_verbose()) if rest == "" else rest.lower() == "on"
            verbose.set_verbose(on)
            self.io.say(f"verbose mode {'ON' if on else 'OFF'}")
        elif cmd == "/peers":
            for pid, info in sorted((self.result.manifest if self.result else {}).items()):
                live = pid == getattr(self.node, "my_id", None) or pid in getattr(self.node, "live", ())
                seat = self.seed.seat_of.get(pid, "-") if self.seed else "-"
                self.io.say(f"  peer {pid}  seat {seat}  {info.display_name}  {'live' if live else 'GONE'}")
        elif cmd in ("/dm", "/gm"):
            self._chat(cmd, rest)
        elif cmd == "/quit":
            self._quit()
        else:
            self.io.say("unknown command; try /help")

    def _chat(self, cmd, rest):
        if not self.chat_enabled:
            self.io.say("chat is only available after the HELLO handshake (RFC 7.12)")
            return
        if cmd == "/gm":
            text, target = rest, None
        else:
            who, _, text = rest.partition(" ")
            if not who.isdigit() or not text.strip():
                self.io.say("usage: /dm <peer_id> <text>")
                return
            target = int(who)
            if target == self.node.my_id or target not in self.node.live:
                self.io.say(f"peer {target} is not a live peer")
                return
        text = text.strip()
        if not text or len(text.encode("utf-8")) > 1000:
            self.io.say("message must be 1..1000 bytes")
            return
        if target is None:
            self.node.broadcast(MsgType.GROUP_MESSAGE, {"text": text})
        else:
            self.node.send(target, MsgType.DIRECT_MESSAGE, {"text": text})

    def _quit(self):
        self.io.say("quitting...")
        self.quit.set()
        self.cancel.set()                                         
        try:
            if self.draft is not None:
                self.draft.disconnect.leave()                     
            elif self.node is not None:
                self.node.broadcast(MsgType.DISCONNECT, {"reason": const.DisconnectReason.USER_QUIT})
        except Exception as exc:
            verbose.warn("MAIN", f"leave failed: {exc!r}")
        threading.Timer(3.0, lambda: os._exit(0)).start()         

    # ---- phases
    def lobby(self):                                              
        self.set_state("LOBBY_SEARCHING")
        a = self.args
        host = a.host or local_ip()
        self.sock = open_game_socket("0.0.0.0", a.port)           
        port = self.sock.getsockname()[1]
        lobby = Lobby(a.room, a.name, host, port, timing=self.timing, bcast_addr=a.bcast,
                      on_status=self.io.say)
        self.result = lobby.run(self.cancel)
        if self.result is None:
            self.set_state("IDLE")                                
            return False
        self.names = {pid: info.display_name for pid, info in self.result.manifest.items()}
        self.set_state("INIT")
        self.io.say(f"you are peer {self.result.my_peer_id}; players: "
                    + ", ".join(f"{p}={n}" for p, n in sorted(self.names.items())))
        return True

    def discover(self):                                          
        self.set_state("DISCOVERING")
        self.node = Node(self.sock, self.result.session_id, self.result.my_peer_id, self.result.manifest,
                         timing=self.timing, drop_rate=self.args.drop_rate)
        self.node.start()
        acked = self.node.handshake()                             
        for pid in sorted(set(self.node.peer_ids) - acked):
            self.node.mark_disconnected(pid)                      
            self.io.say(f"[!] no HELLO_ACK from peer {pid}: dropped")
        if len(self.node.live) + 1 < MIN_PLAYERS:                 
            self.node.broadcast(MsgType.DISCONNECT, {"reason": const.DisconnectReason.QUORUM_LOST})
            self.io.say("fewer than 3 players answered; session aborted")
            self.set_state("ABORTED")
            return False
        self.chat_enabled = True
        self.io.say("channels established. chat is on: /dm <peer_id> <text>, /gm <text>")
        return True

    def seeding(self):                                           
        self.set_state("SEEDING")
        try:
            self.seed, deferred = run_randomness_ceremony(self.node, self.args.cards, self.args.wonders,
                                                          both_sides=not self.args.side_a)
        except SeedingAborted as exc:
            self.io.say(f"[!] seeding aborted: {exc}")
            self.set_state("ABORTED")
            return False
        self.deferred_early = deferred
        board, side = self.seed.wonders[self.seed.my_seat]
        ring = " -> ".join(self.names.get(p, str(p)) for p in self.seed.ring)
        self.io.say(f"seat {self.seed.my_seat}, wonder {board} (side {side})")
        self.io.say(f"ring (left to right): {ring}")
        return True

    def build(self):
        a = self.args
        think = max(1.0, self.timing.t_turn_timeout - 1.0)
        if a.auto:
            chooser = auto_choose
        else:
            chooser = lambda hand, turn, can_build: self.io.prompt_action(hand, turn, can_build, think)
        public_log, self.game, trading = build_game_objects(self.node, self.seed, a, chooser)
        self.scoring_db = card_db_from_raw(self.game.card_db)
        self.draft = Draft(self.node, public_log, self.seed, trading, self.game)
        self.draft.disconnect.add_abort_listener(self.on_abort)
        self.draft.disconnect.add_disconnect_listener(self.on_disconnect)
        self.draft.start_dispatcher()                             
        self.mailbox = Mailbox(self.draft, self.names, self.io)
        self.mailbox.start()
        for inc in self.deferred_early:                           
            self.mailbox.deliver(inc)

    def play_age(self, age):                                     
        self.set_state(f"DEALT(Age={ROMAN[age]})")
        self.game.current_age = age
        self.draft.run_current_age(age)                           
        return not self.abort.is_set()

    def age_end(self, age):                                      
        self.set_state(f"AGE_END(Age={ROMAN[age]})")
        views, db = seat_views_from_game(self.game), self.scoring_db
        live = self.live_seats()
        my_seat = self.seed.my_seat
        tracker = AgeEndTracker(age, views, db, live)
        mine = tracker.my_payload(my_seat)
        self.node.broadcast(MsgType.AGE_END, mine)
        tracker.on_age_end(my_seat, mine)
        seen = set()
        deadline = time.monotonic() + self.timing.t_turn_timeout
        while not tracker.complete() and time.monotonic() < deadline and not self.abort.is_set():
            for pid, payload in self.mailbox.age_end(age).items():
                if pid in seen or pid not in self.node.live:
                    continue
                seen.add(pid)
                bad = tracker.on_age_end(self.seed.seat_of[pid], payload)
                if bad:                                          
                    self.draft.disconnect.report_violation(bad.code, seat=bad.offending_seat, detail=bad.detail)
            self.mailbox.wait_change(0.1)
        if not tracker.complete():
            self.io.say("[!] not every AGE_END arrived; using the shields computed from the Public Log")
        results = apply_age_end(age, views, db, live)             
        for seat, r in sorted(results.items()):
            tag = " (you)" if seat == my_seat else ""
            self.io.say(f"  seat {seat}{tag}: {r.shields} shields, tokens vs left/right = {r.tokens}")

    def scoring(self):                                           
        self.set_state("SCORING")
        views, db = seat_views_from_game(self.game), self.scoring_db
        live = self.live_seats()
        my_seat = self.seed.my_seat
        scores = score_all(views, db, live)
        mine = scores[my_seat].to_payload()
        self.node.broadcast(MsgType.SCORE_REPORT, mine)
        consensus = ScoreConsensus(scores, {s: views[s].coins for s in live}, live,
                                   timeout=self.timing.t_score_timeout)
        consensus.on_report(my_seat, mine)
        expected_pids = [self.pid_of(s) for s in live if s != my_seat]
        start = time.monotonic()
        hard_stop = start + 2 * self.timing.t_score_timeout       # bounds a dispute that never resolves
        seen, expired = set(), False
        while not consensus.ready() and time.monotonic() < hard_stop and not self.abort.is_set():
            for pid, payload in self.mailbox.scores().items():
                if pid in seen or pid not in self.node.live:
                    continue
                seen.add(pid)
                bad = consensus.on_report(self.seed.seat_of[pid], payload)
                if bad:                                           
                    self.draft.disconnect.report_violation(bad.code, seat=bad.offending_seat, detail=bad.detail)
            if not expired and consensus.expire():              
                expired = True
                self.draft.disconnect.barrier_result("SCORE_REPORT", expected_pids, list(seen))
            self.mailbox.wait_change(0.1)
        if not consensus.ready():
            self.io.say(f"[!] scores never agreed; disputes: {consensus.disputes}")
            self.set_state("ABORTED")
            return False
        game_end = consensus.take_game_end()                      
        self.node.broadcast(MsgType.GAME_END, game_end)
        self.show_results(game_end, scores)
        self.cross_check_game_end(game_end)
        self.set_state("DONE")
        return True

    def show_results(self, game_end, scores):
        self.io.say("\n=========== FINAL SCORES ===========")
        ranked = sorted(game_end["final_scores"], key=lambda e: (-e["total"], -e["coins"], e["seat"]))
        for e in ranked:
            name = self.names.get(self.pid_of(e["seat"]), "?")
            b = scores[e["seat"]]
            self.io.say(f"seat {e['seat']} {name}: {e['total']} pts "
                        f"(mil {b.military}, tre {b.treasury}, won {b.wonder}, civ {b.civilian}, "
                        f"sci {b.scientific}, com {b.commercial}, gui {b.guilds}; coins {e['coins']})")
        winner = self.names.get(self.pid_of(game_end["winner_seat"]), "?")
        self.io.say(f"winner: seat {game_end['winner_seat']} ({winner})")

    def cross_check_game_end(self, mine):
        deadline = time.monotonic() + 2.0
        others = [p for p in self.node.live]
        while time.monotonic() < deadline and not all(p in self.mailbox.game_ends() for p in others):
            self.mailbox.wait_change(0.1)
        for pid, body in self.mailbox.game_ends().items():
            if body.get("winner_seat") != mine["winner_seat"]:
                self.io.say(f"[!] peer {pid} announced a different winner: {body.get('winner_seat')}")

    # ---- driver
    def run(self):
        code = 0
        try:
            if not (self.lobby() and self.discover() and self.seeding()):
                return 1
            self.build()
            for age in (1, 2, 3):
                if not self.play_age(age):
                    self.set_state("ABORTED")
                    return 1
                self.age_end(age)
                if self.abort.is_set():
                    self.set_state("ABORTED")
                    return 1
            code = 0 if self.scoring() else 1
            time.sleep(1.5)                                    
        except (UserQuit, KeyboardInterrupt):
            self._quit()
            code = 0
        except DraftError as exc:
            if not self.quit.is_set():
                self.io.say(f"[!] draft failed: {exc}")
                self.set_state("ABORTED")
                code = 1
        finally:
            self.shutdown()
        return code

    def shutdown(self):
        if self.mailbox:
            self.mailbox.stop()
        if self.draft:
            self.draft.stop()
        if self.node:
            self.node.stop()
        elif self.sock:
            self.sock.close()


def parse_args():
    p = argparse.ArgumentParser(description="7WD (7 Wonders Draft) peer")
    p.add_argument("--room", help="room code shared by all players (hashed into the session id, RFC 7.2)")
    p.add_argument("--name", default=socket.gethostname(), help="display name (LOBBY_PRESENCE)")
    p.add_argument("-v", "--verbose", action="store_true", help="print every message sent/received (REQUIRED for the demo)")
    p.add_argument("--host", help="IP advertised to peers (default: auto-detected)")
    p.add_argument("--port", type=int, default=0, help="game UDP port (default: any free port)")
    p.add_argument("--bcast", default="255.255.255.255", help="broadcast address for the lobby")
    p.add_argument("--turn-timeout", type=float, default=9.0,
                help="T_TURN_TIMEOUT seconds (RFC default 8; 30 gives users time to think). "
                    "Use the SAME value on every peer")
    p.add_argument("--lobby-timeout", type=float, default=120.0, help="T_LOBBY_TIMEOUT seconds")
    p.add_argument("--cards", default="randomness_ceremony/cards.json")
    p.add_argument("--wonders", default="randomness_ceremony/wonders.json")
    p.add_argument("--side-a", action="store_true", help="always use Side A of every Wonder board")
    p.add_argument("--auto", action="store_true", help="bot mode: no prompts, picks cards automatically")
    p.add_argument("--drop-rate", type=float, default=0.0, help="simulate inbound packet loss (0..1) to test the ARQ layer")
    return p.parse_args()


def main():
    args = parse_args()
    verbose.set_verbose(args.verbose)                            
    if not args.room:
        args.room = input("Room code: ").strip()
    return Session(args).run()


if __name__ == "__main__":
    sys.exit(main())
