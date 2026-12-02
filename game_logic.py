from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple


RAW_MATERIALS = {"WOOD", "STONE", "ORE", "CLAY"}
MANUFACTURED_GOODS = {"GLASS", "PAPYRUS", "TEXTILE"}
ALL_RESOURCES = RAW_MATERIALS | MANUFACTURED_GOODS

SCIENCE_SYMBOLS = {"COMPASS", "TABLET", "GEAR"}
SPECIAL_WILD_SYMBOLS = {"WILD"}


class GameLogicError(Exception):
    """Raised when a requested game action is not legal."""


@dataclass
class WonderState:
    id: str
    side: str
    stages_built: int = 0


@dataclass
class PlayerView:
    """Local game state for one seat."""

    seat: int
    coins: int = 3  # 7 Wonders starts with 3 coins
    built: List[Tuple[str, int]] = field(default_factory=list)  # (card_id, age built)
    stage_ages: List[int] = field(default_factory=list)  # age of each wonder stage, in build order
    military_tokens: List[int] = field(default_factory=list)
    tableau: List[str] = field(default_factory=list)
    discarded: List[str] = field(default_factory=list)
    wonder: Optional[WonderState] = None
    wonder_stages: List[int] = field(default_factory=list)
    resources: Dict[str, int] = field(
        default_factory=lambda: {resource: 0 for resource in ALL_RESOURCES}
    )
    science: Dict[str, int] = field(
        default_factory=lambda: {symbol: 0 for symbol in SCIENCE_SYMBOLS}
    )
    wild_science: int = 0
    shields: int = 0
    vp: int = 0
    built_card_ids: Set[str] = field(default_factory=set)
    chain_symbols: Set[str] = field(default_factory=set)
    free_builds_used: int = 0
    last_card_available: bool = False
    discarded_card_available: bool = False


class GameLogic:
    def __init__(
        self,
        my_seat: int,
        seed_result: Any,
        public_log: Any,
        chooser: Optional[Callable[..., Any]],
        cards_path: str = "cards.json",
        wonders_path: str = "wonders.json",
    ):
        self.my_seat = int(my_seat)
        self.seed_result = seed_result
        self.public_log = public_log
        self.chooser = chooser
        self.current_age: int = 1

        self.card_db = self._load_cards(cards_path)
        self.wonder_db = self._load_wonders(wonders_path)

        ring = list(getattr(seed_result, "ring", []))
        self.num_players = len(ring) if ring else int(
            getattr(public_log, "num_players", 2)
        )
        self.views: List[PlayerView] = [
            PlayerView(seat=seat) for seat in range(self.num_players)
        ]

        self._initialize_wonders()
        self._initialize_starting_resources()
        self._applied_actions: Set[Tuple[int, int, int, str]] = set()
        self._pending_hidden_discards: Dict[int, str] = {}
        self._last_discarded_card: Dict[int, str] = {}
        self._pending_coin_rules: List[Tuple[int, str]] = []

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    @staticmethod
    def _read_json(path: str) -> Any:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(
                f"Could not find {file_path}. Check the path passed to GameLogic."
            )
        with file_path.open("r", encoding="utf-8") as file:
            return json.load(file)

    @classmethod
    def _load_cards(cls, path: str) -> Dict[str, dict]:
        data = cls._read_json(path)
        if not isinstance(data, list):
            raise ValueError("cards.json must contain a JSON array.")

        result: Dict[str, dict] = {}
        for card in data:
            if not isinstance(card, dict) or "name" not in card:
                raise ValueError("Every card entry must be an object with a name.")
            name = str(card["name"])
            result[name] = card
        return result

    @classmethod
    def _load_wonders(cls, path: str) -> Dict[str, dict]:
        data = cls._read_json(path)
        if not isinstance(data, list):
            raise ValueError("wonders.json must contain a JSON array.")

        result: Dict[str, dict] = {}
        for wonder in data:
            if not isinstance(wonder, dict) or "name" not in wonder:
                raise ValueError("Every wonder entry must be an object with a name.")
            name = str(wonder["name"])
            if name in result:
                raise ValueError(f"Duplicate wonder name in wonders.json: {name}")
            result[name] = wonder
        return result

    def _initialize_wonders(self) -> None:
        assigned = getattr(self.seed_result, "wonders", {})

        for seat in range(self.num_players):
            if isinstance(assigned, dict):
                assignment = assigned.get(seat)
            else:
                assignment = assigned[seat] if seat < len(assigned) else None

            if not assignment:
                continue

            if isinstance(assignment, dict):
                wonder_id = assignment.get("wonder") or assignment.get("name")
                side = assignment.get("side", "A")
            else:
                wonder_id, side = assignment[0], assignment[1]

            if wonder_id not in self.wonder_db:
                raise GameLogicError(f"Unknown assigned Wonder: {wonder_id}")
            if side not in ("A", "B"):
                raise GameLogicError(f"Invalid side {side!r} for Wonder {wonder_id}")

            self.views[seat].wonder = WonderState(
                id=wonder_id,
                side=side,
                stages_built=0,
            )

    def _initialize_starting_resources(self) -> None:
        for view in self.views:
            if view.wonder is None:
                continue
            wonder = self.wonder_db[view.wonder.id]
            side_data = wonder["sides"][view.wonder.side]
            starting_resource = side_data.get("starting_resource")
            if starting_resource in ALL_RESOURCES:
                view.resources[starting_resource] += 1

    # ------------------------------------------------------------------
    # Basic state access
    # ------------------------------------------------------------------

    def _view(self, seat: int) -> PlayerView:
        if not isinstance(seat, int) or seat < 0 or seat >= self.num_players:
            raise GameLogicError(f"Invalid player seat: {seat}")
        return self.views[seat]

    def _card(self, card_id: str) -> dict:
        try:
            return self.card_db[card_id]
        except KeyError:
            raise GameLogicError(f"Unknown card: {card_id}") from None

    def _wonder_side(self, seat: int) -> dict:
        view = self._view(seat)
        if view.wonder is None:
            raise GameLogicError(f"No Wonder is assigned to seat {seat}.")
        return self.wonder_db[view.wonder.id]["sides"][view.wonder.side]

    def get_coins(self, seat: Optional[int] = None) -> int:
        return self._view(self.my_seat if seat is None else seat).coins

    def add_coins(self, amount: int, seat: Optional[int] = None) -> None:
        if amount < 0:
            raise GameLogicError("Cannot add a negative number of coins.")
        self._view(self.my_seat if seat is None else seat).coins += amount

    def spend_coins(self, amount: int, seat: Optional[int] = None) -> None:
        if amount < 0:
            raise GameLogicError("Cannot spend a negative number of coins.")
        view = self._view(self.my_seat if seat is None else seat)
        if view.coins < amount:
            raise GameLogicError("Not enough coins.")
        view.coins -= amount

    # ------------------------------------------------------------------
    # Resource production and card costs
    # ------------------------------------------------------------------

    @staticmethod
    def _resource_choices(entry: Any) -> List[Dict[str, int]]:
        """Normalize one production entry into a list of resource options."""
        if isinstance(entry, dict):
            return [
                {str(resource).upper(): int(quantity)
                 for resource, quantity in entry.items()}
            ]
        if isinstance(entry, str):
            return [{entry.upper(): 1}]
        return []

    def _card_production_options(self, card: dict) -> List[Dict[str, int]]:
        raw = card.get("effects", card.get("produces", [])) or []
        options: List[Dict[str, int]] = []
        for entry in raw:
            options.extend(self._resource_choices(entry))
        return options

    def _wonder_production_options(self, seat: int) -> List[Dict[str, int]]:
        side = self._wonder_side(seat)
        options: List[Dict[str, int]] = []
        view = self._view(seat)
        for stage in side.get("stages", []):
            if int(stage.get("stage", 0)) <= view.wonder.stages_built:
                raw = stage.get("effects", stage.get("produces", [])) or []
                for entry in raw:
                    options.extend(self._resource_choices(entry))
        return options

    def _production_for(self, seat: int) -> Dict[str, int]:
        view = self._view(seat)
        production = {resource: 0 for resource in ALL_RESOURCES}

        if view.wonder is not None:
            starting = self._wonder_side(seat).get("starting_resource")
            if starting in ALL_RESOURCES:
                production[starting] += 1

        for card_id in view.tableau:
            card = self._card(card_id)
            for option in self._card_production_options(card):
                for resource, quantity in option.items():
                    if resource in production:
                        production[resource] += quantity

        for option in self._wonder_production_options(seat):
            for resource, quantity in option.items():
                if resource in production:
                    production[resource] += quantity

        return production

    def get_missing_resources(self, card_id: str, seat: int) -> Dict[str, int]:
        card = self._card(card_id)
        cost = card.get("cost", {}) or {}
        required = cost.get("resources", {}) or {}

        return self.get_missing_resources_from_cost(required, seat)

    def get_missing_resources_from_cost(self, cost: Dict[str, int], seat: int) -> Dict[str, int]:
        production = self._production_for(seat)
        missing: Dict[str, int] = {}

        for resource, quantity in (cost or {}).items():
            resource = str(resource).upper()
            quantity = int(quantity)
            available = production.get(resource, 0)

            if available < quantity:
                missing[resource] = quantity - available

        return missing

    def get_card_coin_cost(self, card_id: str) -> int:
        card = self._card(card_id)
        return int((card.get("cost", {}) or {}).get("coins", 0))

    def get_tradable_production(self, seat: int, resource: str) -> int:
        """Return production count available to a neighbor, respecting tradable."""
        resource = resource.upper()
        if resource not in ALL_RESOURCES:
            return 0

        total = 0
        view = self._view(seat)

        if view.wonder is not None:
            starting = self._wonder_side(seat).get("starting_resource")
            if starting == resource:
                total += 1

        for card_id in view.tableau:
            card = self._card(card_id)
            if card.get("tradable", True):
                for option in self._card_production_options(card):
                    total += int(option.get(resource, 0))

        for option in self._wonder_production_options(seat):
            total += int(option.get(resource, 0))

        return total

    # ------------------------------------------------------------------
    # Action selection
    # ------------------------------------------------------------------

    def can_build_card(self, card_id: str, seat: Optional[int] = None) -> bool:
        """Return True if `seat` can legally build `card_id` using own production,
        neighbor tradable production, and available coins."""
        target_seat = self.my_seat if seat is None else seat
        view = self._view(target_seat)

        if card_id in view.built_card_ids or card_id in view.tableau:
            return False

        missing = self.get_missing_resources(card_id, target_seat)
        total_coin_cost = self.get_card_coin_cost(card_id)

        if not missing:
            return view.coins >= total_coin_cost

        left_seat = (target_seat - 1) % self.num_players
        right_seat = (target_seat + 1) % self.num_players
        neighbors = [("LEFT", left_seat)]
        if right_seat != left_seat:
            neighbors.append(("RIGHT", right_seat))

        buyer_cards = {
            self._card(built_id).get("name", built_id)
            for built_id in view.tableau
        }

        for resource, qty_needed in missing.items():
            offers: List[Tuple[int, int]] = []
            for direction, neighbor_seat in neighbors:
                avail = self.get_tradable_production(neighbor_seat, resource)
                if avail <= 0:
                    continue

                price = 2
                if resource in RAW_MATERIALS:
                    if direction == "LEFT" and (
                        "West Trading Post" in buyer_cards
                        or "WEST_TRADING_POST" in buyer_cards
                    ):
                        price = 1
                    elif direction == "RIGHT" and (
                        "East Trading Post" in buyer_cards
                        or "EAST_TRADING_POST" in buyer_cards
                    ):
                        price = 1
                    elif (
                        view.wonder is not None
                        and view.wonder.id in ("Olympia", "OLYMPIA_B")
                        and view.wonder.side == "B"
                        and view.wonder.stages_built >= 1
                    ):
                        price = 1
                elif resource in MANUFACTURED_GOODS and (
                    "Marketplace" in buyer_cards
                    or "MARKETPLACE" in buyer_cards
                ):
                    price = 1

                offers.append((price, avail))

            offers.sort(key=lambda item: item[0])
            remaining = qty_needed
            for price, avail in offers:
                take = min(remaining, avail)
                total_coin_cost += take * price
                remaining -= take
                if remaining == 0:
                    break

            if remaining > 0:
                return False

        return view.coins >= total_coin_cost

    def choose_action(self, hand: list, turn: int) -> Any:
        if self.chooser is None:
            raise GameLogicError(
                "No chooser was supplied. Pass the ConsoleIO/auto chooser from main.py."
            )

        return self.chooser(hand, turn, self.can_build_card)

    # ------------------------------------------------------------------
    # Building and discarding
    # ------------------------------------------------------------------

    def force_build_card(self, card_id: str, seat: int, age: int) -> None:
        view = self._view(seat)
        card = self._card(card_id)

        if card_id in view.built_card_ids or card_id in view.tableau:
            raise GameLogicError(f"Card already built by seat {seat}: {card_id}")

        view.built_card_ids.add(card_id)
        view.tableau.append(card_id)
        view.built.append((card_id, age))

        # Immediate card effects.
        view.coins += int(card.get("coins_gain", 0))
        view.shields += int(card.get("shields", 0))
        view.vp += int(card.get("vp", 0))

        science = card.get("science")
        if science in SCIENCE_SYMBOLS:
            view.science[science] += 1
        elif science == "WILD":
            view.wild_science += 1

        # Keep chain symbols for free construction by later cards.
        chain_from = card.get("chain_from")
        if chain_from:
            if isinstance(chain_from, str):
                view.chain_symbols.add(chain_from)
            else:
                view.chain_symbols.update(chain_from if isinstance(chain_from, list) else [])

        if isinstance(card.get("coins_rule"), dict):
            self._pending_coin_rules.append((seat, card_id))

    def _apply_coin_rule(self, view: PlayerView, card: dict) -> None:
        rule = card.get("coins_rule")
        if not isinstance(rule, dict):
            return

        amount = int(rule.get("coins", 0))
        per = rule.get("per")
        scope = rule.get("scope", ["own"])

        if amount <= 0 or not per:
            return

        count = 0
        for seat in range(self.num_players):
            if seat == view.seat and "own" in scope:
                target_view = self._view(seat)
            elif seat == (view.seat - 1) % self.num_players and "left" in scope:
                target_view = self._view(seat)
            elif seat == (view.seat + 1) % self.num_players and "right" in scope:
                target_view = self._view(seat)
            else:
                continue

            if per == "WONDER_STAGE":
                count += len(target_view.wonder_stages)
            else:
                for built_id in target_view.tableau:
                    if self._card(built_id).get("color") == per:
                        count += 1

        view.coins += amount * count

    def settle_coin_rules(self) -> None:
        """Pay out coins_rule cards once per turn, after every seat's build is in."""
        for seat, card_id in self._pending_coin_rules:
            self._apply_coin_rule(self._view(seat), self._card(card_id))
        self._pending_coin_rules.clear()

    def discard(self, card_id: str) -> None:
        view = self._view(self.my_seat)
        if card_id not in view.discarded:
            view.discarded.append(card_id)
        view.coins += 3
        self._last_discarded_card[self.my_seat] = card_id

    def discard_hidden(self, card_id: str) -> None:
        """Set aside the unplayed 7th card face-down at the end of Turn 6 (no +3 coins)."""
        view = self._view(self.my_seat)
        if card_id not in view.discarded:
            view.discarded.append(card_id)
        self._last_discarded_card[self.my_seat] = card_id

    # ------------------------------------------------------------------
    # Wonder stages
    # ------------------------------------------------------------------

    def _next_wonder_stage(self, seat: int) -> Optional[dict]:
        view = self._view(seat)
        if view.wonder is None:
            return None
        stages = self._wonder_side(seat).get("stages", [])
        for stage in stages:
            if int(stage.get("stage", 0)) == view.wonder.stages_built + 1:
                return stage
        return None

    def _choose_production(self, options: List[Dict[str, int]]) -> Dict[str, int]:
        if not options:
            return {}
        if len(options) == 1:
            return options[0]
        return options[0]

    def _can_pay_without_trade(self, cost: Dict[str, int], seat: int) -> bool:
        production = self._production_for(seat)
        for resource, quantity in cost.items():
            if production.get(resource.upper(), 0) < int(quantity):
                return False
        return True

    def build_next_wonder_stage(self, seat: int, card_id: str, resource_trading: Any, draft_engine: Any) -> Optional[Tuple[int, Dict[str, Any]]]:
        """
        Build the next Wonder stage using the selected card as its construction
        card. The card is not built as a normal building.

        Pays the Wonder stage's resource cost using local production and
        neighbor trading. If the required resources cannot be obtained,
        the action falls back to DISCARD.
        """
        view = self._view(seat)
        stage = self._next_wonder_stage(seat)

        if stage is None:
            raise GameLogicError(
                f"Seat {seat} has no remaining Wonder stages."
            )

        if card_id in view.built_card_ids:
            raise GameLogicError(
                f"Card already built by seat {seat}: {card_id}"
            )

        cost = {
            str(resource).upper(): int(quantity)
            for resource, quantity in (stage.get("cost", {}) or {}).items()
        }

        payment = resource_trading.pay_for_resources(
            cost=cost,
            seat=seat,
            card_id=card_id,
            draft_engine=draft_engine
        )

        if payment is None:
            return None

        stage_index = int(stage["stage"])

        view.wonder.stages_built += 1
        view.wonder_stages.append(stage_index)
        view.stage_ages.append(self.current_age)

        view.vp += int(stage.get("vp", 0))
        view.shields += int(stage.get("shields", 0))
        view.coins += int(stage.get("coins", 0))
        view.wild_science += int(stage.get("wild_science", 0))

        special = stage.get("special")

        if special == "PLAY_LAST_CARD":
            view.last_card_available = True

        elif special == "PLAY_DISCARDED":
            view.discarded_card_available = True

        view.discarded.append(card_id)
        payment["resources_used"] = cost

        return stage_index, payment

    def _credit_resource_sellers(self, buyer_seat: int, payment: dict) -> int:
        total = 0
        for p in payment.get("resources_bought", []) or []:
            seller = int(p["from_seat"])
            if "coins" in p:                      # exact amount actually paid
                amount = int(p["coins"])
            else:                                 # fallback only
                amount = int(p["qty"]) * self._unit_price_from_announcement(
                    buyer_seat, seller, p["resource"])
            self._view(seller).coins += amount
            total += amount
        return total

    def apply_public_action(self, seat: int, payload: dict) -> None:
        """
        Apply an announced public action to this local game view.

        Payload shape is the Draft ACTION_ANNOUNCE shape:
          BUILD:        {action, age, turn, card_id, cost_paid}
          WONDER_STAGE: {action, age, turn, stage_index}
          DISCARD:      {action, age, turn}
        """
        if not isinstance(payload, dict):
            raise GameLogicError("Action announcement must be a dictionary.")

        view = self._view(seat)
        action = str(payload.get("action", "")).upper()
        age = int(payload.get("age", 0))
        turn = int(payload.get("turn", 0))
        identity = (seat, age, turn, action)

        if identity in self._applied_actions:
            return

        if action == "BUILD":
            card_id = payload.get("card_id")
            if not card_id:
                raise GameLogicError("BUILD announcement is missing card_id.")

            payment = payload.get("cost_paid", {}) or {}
            coins = int(payment.get("coins", 0))

            # Validate coin balance BEFORE mutating state.
            if seat != self.my_seat and coins > view.coins:
                raise GameLogicError(
                    f"Seat {seat} cannot pay the announced {coins} coins (has {view.coins})."
                )

            # Credit sellers BEFORE force_build_card adds any new trading discount cards.
            self._credit_resource_sellers(seat, payment)

            # Local player's coin deduction and card build were already applied by ResourceTrading.
            if seat != self.my_seat:
                if coins:
                    view.coins -= coins
                self.force_build_card(card_id, seat, age)

        elif action == "WONDER_STAGE":
            announced_index = int(payload.get("stage_index", -1))
            payment = payload.get("cost_paid", {}) or {}
            coins = int(payment.get("coins", 0))

            # Avoid double-counting if build_next_wonder_stage already applied our own stage.
            if seat == self.my_seat and announced_index in view.wonder_stages:
                self._credit_resource_sellers(seat, payment)
                self._applied_actions.add(identity)
                return

            stage = self._next_wonder_stage(seat)
            if stage is None:
                raise GameLogicError(f"Seat {seat} has no remaining Wonder stages.")
            if int(stage["stage"]) != announced_index:
                raise GameLogicError(
                    f"Seat {seat} announced Wonder stage {announced_index}, "
                    f"but the next stage is {stage['stage']}."
                )

            if seat != self.my_seat and coins > view.coins:
                raise GameLogicError(
                    f"Seat {seat} cannot pay the announced {coins} coins (has {view.coins})."
                )

            self._credit_resource_sellers(seat, payment)
            if seat != self.my_seat and coins:
                view.coins -= coins

            view.wonder.stages_built += 1
            view.wonder_stages.append(announced_index)
            view.stage_ages.append(age)
            view.vp += int(stage.get("vp", 0))
            view.shields += int(stage.get("shields", 0))
            view.coins += int(stage.get("coins", 0))
            view.wild_science += int(stage.get("wild_science", 0))
            if stage.get("special") == "PLAY_LAST_CARD":
                view.last_card_available = True
            elif stage.get("special") == "PLAY_DISCARDED":
                view.discarded_card_available = True

        elif action == "DISCARD":
            # Local player's +3 coins was already applied by discard() / _fallback_to_discard().
            if seat != self.my_seat:
                view.coins += 3

        else:
            raise GameLogicError(f"Unknown announced action: {action}")

        self._applied_actions.add(identity)

    def _unit_price_from_announcement(
        self, buyer_seat: int, seller_seat: int, resource: str
    ) -> int:
        """
        Reconstruct the standard trade price from the buyer's discounts.
        ResourceTrading remains the authority during the live private trade.
        """
        resource = resource.upper()
        buyer = self._view(buyer_seat)
        buyer_cards = {self._card(card_id).get("name", card_id)
                       for card_id in buyer.tableau}

        if resource in RAW_MATERIALS:
            if seller_seat == (buyer_seat - 1) % self.num_players and (
                "West Trading Post" in buyer_cards or "WEST_TRADING_POST" in buyer_cards
            ):
                return 1
            if seller_seat == (buyer_seat + 1) % self.num_players and (
                "East Trading Post" in buyer_cards or "EAST_TRADING_POST" in buyer_cards
            ):
                return 1
            if (
                buyer.wonder is not None
                and buyer.wonder.id in ("Olympia", "OLYMPIA_B")
                and buyer.wonder.side == "B"
                and buyer.wonder.stages_built >= 1
            ):
                return 1

        if resource in MANUFACTURED_GOODS and (
            "Marketplace" in buyer_cards or "MARKETPLACE" in buyer_cards
        ):
            return 1

        return 2

    def get_tableau(self, seat: int) -> List[str]:
        return list(self._view(seat).tableau)

    def get_wonder(self, seat: int) -> Optional[WonderState]:
        wonder = self._view(seat).wonder
        return deepcopy(wonder)

    def get_player_state(self, seat: int) -> PlayerView:
        return deepcopy(self._view(seat))

    def get_science_symbols(self, seat: int) -> Dict[str, int]:
        return dict(self._view(seat).science)

    def get_total_shields(self, seat: int) -> int:
        return self._view(seat).shields

    def get_total_coins(self, seat: int) -> int:
        return self._view(seat).coins

    def get_total_vp(self, seat: int) -> int:
        return self._view(seat).vp
