import uuid

RAW_MATERIALS = {"WOOD", "ORE", "STONE", "CLAY"}
MANUFACTURED_GOODS = {"GLASS", "PAPYRUS", "TEXTILE"}

T_RESOURCE_TIMEOUT = 2.0  # Section 10 timeout in seconds


class ResourceTrading:
    def __init__(self, peer, public_log, game_logic):
        """
        peer: Local network peer interface (handles send_direct, broadcast, wait_for_reply, etc.)
        public_log: Read-only view of all players' built cards, wonders, and seats
        game_logic: Game state manager (coins, card costs, discard logic)
        """
        self.peer = peer
        self.public_log = public_log
        self.game_logic = game_logic

    def get_adjacent_seats(self):
        """Returns (left_seat, right_seat) based on 7 Wonders seating order."""
        num_players = self.public_log.num_players
        my_seat = self.peer.seat
        left_seat = (my_seat - 1) % num_players
        right_seat = (my_seat + 1) % num_players
        return left_seat, right_seat

    def compute_unit_price(self, buyer_seat, resource, direction):
        """
        Computes unit price (1 or 2) from the buyer's Public Log.
        direction: 'LEFT' or 'RIGHT'
        """
        buyer_tableau = self.public_log.get_tableau(buyer_seat)
        buyer_wonder = self.public_log.get_wonder(buyer_seat)

        if resource in RAW_MATERIALS:
            if direction == "LEFT" and (
                "West Trading Post" in buyer_tableau or "WEST_TRADING_POST" in buyer_tableau
            ):
                return 1
            if direction == "RIGHT" and (
                "East Trading Post" in buyer_tableau or "EAST_TRADING_POST" in buyer_tableau
            ):
                return 1
            if (
                buyer_wonder is not None
                and buyer_wonder.id in ("Olympia", "OLYMPIA_B")
                and getattr(buyer_wonder, "side", "B") == "B"
                and buyer_wonder.stages_built >= 1
            ):
                return 1

        if resource in MANUFACTURED_GOODS:
            if "Marketplace" in buyer_tableau or "MARKETPLACE" in buyer_tableau:
                return 1

        return 2


    # SELLER SIDE: Handlng incoming RESORCE_QEURY & RESOURCE_BUYY
    def on_resource_query(self, sender_seat, payload):
        """Triggered when an adjacent neighbor queries us for a resource."""
        left_seat, right_seat = self.get_adjacent_seats()
        if sender_seat not in (left_seat, right_seat):
            return  # Ignore non-adjacent queries

        resource = payload["resource"]
        # Determine direction relative to the buyer (sender)
        # If sender is our left neighbor, we are to their RIGHT
        direction_from_buyer = "RIGHT" if sender_seat == left_seat else "LEFT"

        available_qty = self.public_log.get_tradable_production(self.peer.seat, resource)
        price_per_unit = self.compute_unit_price(sender_seat, resource, direction_from_buyer)

        self.peer.send_direct(sender_seat, "RESOURCE_OFFER", {
            "resource": resource,
            "qty_available": available_qty,
            "price_per_unit": price_per_unit
        })

    def on_resource_buy(self, sender_seat, payload):
        """
        Triggered when a neighbor commits to buying from our offer.
        Refusal is illegal; record the incoming coins.
        """
        left_seat, right_seat = self.get_adjacent_seats()
        if sender_seat not in (left_seat, right_seat):
            return  # Ignore non-adjacent buys

        coins_received = payload["coins"]
        if coins_received > 0:
            self.game_logic.add_coins(coins_received)

    # BUYER SIDE: Main entry point called from DraftEngine.resolve_action
    def pay_for_resources(self, cost, seat, card_id, draft_engine, direct_coin_cost=0):
        """
        Pays a resource cost using local production and neighbor trading.

        Returns the payment details on success.
        Returns None and performs a DISCARD fallback if resources or coins
        cannot be obtained.
        """
        missing_resources = self.game_logic.get_missing_resources_from_cost(cost, seat)

        total_coins_spent = direct_coin_cost
        resources_bought = []
        planned_purchases = []

        left_seat, right_seat = self.get_adjacent_seats()
        neighbors = [("LEFT", left_seat)]
        if right_seat != left_seat:
            neighbors.append(("RIGHT", right_seat))

        # First, find offers for every missing resource.
        # Do not send RESOURCE_BUY messages yet.
        for resource, qty_needed in missing_resources.items():
            producers = [
                (direction, neighbor_seat)
                for direction, neighbor_seat in neighbors
                if self.public_log.get_tradable_production(neighbor_seat, resource) > 0
            ]

            offers = []

            for direction, neighbor_seat in producers:
                offer = self._query_neighbor_with_retry(
                    neighbor_seat, resource, qty_needed
                )
                if offer and offer.get("qty_available", 0) > 0:
                    offers.append((neighbor_seat, offer))

            offers.sort(key=lambda item: item[1]["price_per_unit"])

            remaining_qty = qty_needed

            for neighbor_seat, offer in offers:
                if remaining_qty <= 0:
                    break

                buy_qty = min(remaining_qty, offer["qty_available"])
                trade_coins = buy_qty * offer["price_per_unit"]

                planned_purchases.append({
                    "seat": neighbor_seat,
                    "resource": resource,
                    "qty": buy_qty,
                    "coins": trade_coins
                })

                total_coins_spent += trade_coins
                remaining_qty -= buy_qty

            # If any resource cannot be obtained, fallback before
            # committing any purchases.
            if remaining_qty > 0:
                self._fallback_to_discard(card_id, draft_engine)
                return None

        # Verify coin affordability before committing any RESOURCE_BUY messages.
        available_coins = self._get_local_coins(seat)
        if available_coins is not None and total_coins_spent > available_coins:
            self._fallback_to_discard(card_id, draft_engine)
            return None

        # All resources and coins are available. Now commit the purchases.
        for purchase in planned_purchases:
            self.peer.send_direct(
                purchase["seat"],
                "RESOURCE_BUY",
                {
                    "resource": purchase["resource"],
                    "qty": purchase["qty"],
                    "coins": purchase["coins"]
                }
            )

            resources_bought.append({
                "from_seat": purchase["seat"],
                "resource": purchase["resource"],
                "qty": purchase["qty"]
            })

        # Deduct the total coins after all purchases are committed.
        if total_coins_spent > 0:
            self.game_logic.spend_coins(total_coins_spent)

        return {
            "coins": total_coins_spent,
            "resources_bought": resources_bought
        }

    def run(self, card_id, draft_engine):
        """
        Executes private RESOLVE trading for a normal card build.

        Returns the cost_paid dictionary on success,
        or None if forced to fallback to DISCARD.
        """
        card = self.game_logic._card(card_id)

        cost = card.get("cost", {}) or {}
        required_resources = cost.get("resources", {}) or {}

        direct_coin_cost = self.game_logic.get_card_coin_cost(card_id)

        payment = self.pay_for_resources(
            cost=required_resources,
            seat=self.peer.seat,
            card_id=card_id,
            draft_engine=draft_engine,
            direct_coin_cost=direct_coin_cost
        )

        if payment is None:
            return None

        # Only normal BUILD actions reach this line.
        age = self._resolve_current_age(card, draft_engine)
        self.game_logic.force_build_card(card_id, self.peer.seat, age)

        return payment

    def _resolve_current_age(self, card, draft_engine):
        """Resolves the active age from draft_engine, game_logic, or card metadata."""
        candidates = (
            getattr(draft_engine, "current_age", None),
            getattr(draft_engine, "age", None),
            getattr(self.game_logic, "current_age", None),
            getattr(self.game_logic, "age", None),
            card.get("age") if isinstance(card, dict) else getattr(card, "age", None),
        )
        for value in candidates:
            if value is not None:
                return value
        raise ValueError(
            "Unable to determine current age for force_build_card(); "
            "ensure DraftEngine stores self.current_age in run_current_age()."
        )

    def _get_local_coins(self, seat):
        """Safely reads the local player's available coins if exposed by game_logic."""
        if hasattr(self.game_logic, "get_coins"):
            try:
                return self.game_logic.get_coins(seat)
            except TypeError:
                return self.game_logic.get_coins()
        if hasattr(self.game_logic, "coins"):
            return self.game_logic.coins
        return None

    # TIMEOUT, RETRY & CONSENSUS HELPERS
    def _query_neighbor_with_retry(self, target_seat, resource, qty):
        """
        Sends RESOURCE_QUERY, waits T_RESOURCE_TIMEOUT, retries once.
        Triggers consensus ERROR broadcast if silent twice.
        """
        for attempt in range(2):
            self.peer.send_direct(target_seat, "RESOURCE_QUERY", {
                "resource": resource,
                "qty": qty
            })
            reply = self.peer.wait_for_direct(
                from_seat=target_seat,
                msg_type="RESOURCE_OFFER",
                timeout=T_RESOURCE_TIMEOUT
            )
            if reply is not None and reply.get("resource") == resource:
                return reply

        # Unresponsive after 1 retry: initiate consensus timeout check (Section 11.3)
        incident_id = uuid.uuid4().hex
        self.peer.broadcast("ERROR", {
            "code": "TIMEOUT",
            "offending_peer": target_seat,
            "detail": f"No RESOURCE_OFFER for {resource} after retry",
            "incident_id": incident_id
        })
        return None

    def _fallback_to_discard(self, card_id, draft_engine):
        """
        Converts uncompletable BUILD into a legal DISCARD (+3 coins)
        and updates draft_engine selection for announce_action().
        """
        self.game_logic.discard(card_id)  # Grants +3 coins
        draft_engine.current_selection["action"] = "DISCARD"
        draft_engine.cost_paid = {"coins": 0, "resources_bought": []}
        # Optional disclosure per Section 7.8 step 3:
        draft_engine.voluntary_disclosure = {
            "card_id": card_id,
            "nonce": draft_engine.current_nonce
        }
