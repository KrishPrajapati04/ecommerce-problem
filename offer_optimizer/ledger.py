"""Thread-safe in-memory redemption ledger for demonstrating commit-time enforcement.

Production needs a durable transactional store and payment idempotency.
"""
from collections import Counter
from threading import RLock
from .models import Limit
from .optimizer import verify_quote


class RedemptionConflict(RuntimeError):
    pass


class RedemptionLedger:
    def __init__(self, offers):
        self.offers = tuple(offers)
        if len({o.id for o in self.offers}) != len(self.offers):
            raise ValueError("duplicate campaign IDs")
        self._total = Counter()
        self._customer = Counter()
        self._spent = Counter()
        self._orders = {}
        self._lock = RLock()

    def limits_for(self, customer_id):
        with self._lock:
            result = {}
            for o in self.offers:
                caps = []
                if o.max_total is not None:
                    caps.append(o.max_total - self._total[o.id])
                if o.max_per_customer is not None:
                    caps.append(o.max_per_customer - self._customer[(customer_id, o.id)])
                budget = None if o.budget is None else max(0, o.budget - self._spent[o.id])
                result[o.id] = Limit(max(0, min(caps)) if caps else None, budget)
            return result

    def commit(self, order_id, cart, context, quote):
        """Commit the supplied quote at most once, or reject stale availability.

        The caller must use trusted, version-checked cart/context and an optimal
        result from optimize(); replay here checks feasibility at the new ledger state.
        """
        if not order_id:
            raise ValueError("order ID required")
        payload = (cart, context, quote)
        with self._lock:
            if order_id in self._orders:
                if self._orders[order_id] != payload:
                    raise RedemptionConflict("order ID has a different payload")
                return quote
            limits = self.limits_for(context.customer_id)
            if not verify_quote(cart, self.offers, context, quote, limits):
                raise RedemptionConflict("quote invalid or redemption capacity changed; re-optimize")
            for application in quote.applied:
                offer_id = application.offer_id
                self._total[offer_id] += 1
                self._customer[(context.customer_id, offer_id)] += 1
                self._spent[offer_id] += application.discount
            self._orders[order_id] = payload
            return quote
