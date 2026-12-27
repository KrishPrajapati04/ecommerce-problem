"""Return-aware promotion reconciliation using original order terms."""
from dataclasses import dataclass
from threading import RLock
from .models import Cart, Context
from .optimizer import optimize


@dataclass(frozen=True)
class ReturnAdjustment:
    new_payable: int
    refund: int
    amount_unrecovered: int


def instant_return_adjustment(net_paid, remaining_cart, original_offers,
                              original_context=Context(), original_limits=None):
    """Compute the signed reconciliation; never issue a negative refund or charge."""
    if type(net_paid) is not int or net_paid < 0:
        raise ValueError("net paid must be a non-negative integer")
    quote = optimize(remaining_cart, original_offers, original_context,
                     original_limits).quote
    delta = net_paid - quote.payable
    return ReturnAdjustment(quote.payable, max(0, delta), max(0, -delta))


class DeferredOrder:
    """Demonstrate disclosed deferred cashback: pay gross, refund returned gross,
    then settle eligible reward once the return window has closed.

    Shipping remains payable on partial returns and is refunded on full return.
    New offers or today's prices are never used. After settlement, exception
    returns need a separately authorized policy; this demo does not process them.
    No payment gateways are called.
    """
    def __init__(self, cart, offers, context=Context(), limits=None):
        self._cart = cart
        self._offers = tuple(offers)
        if limits or any(o.max_total is not None or o.max_per_customer is not None or o.budget is not None
                         for o in self._offers):
            raise ValueError("deferred limited campaigns require durable reward reservations (not implemented)")
        self._context = context
        self._limits = dict(limits or {})
        self._remaining = cart
        self._net_paid = cart.gross
        self._pending = optimize(cart, self._offers, context, self._limits).quote.discount
        self._settled = None
        self._returns = {}
        self._lock = RLock()

    @property
    def net_paid(self):
        return self._net_paid

    @property
    def pending_reward(self):
        return self._pending

    def return_items(self, return_id, unit_ids):
        ids = frozenset(unit_ids)
        if not return_id or not ids:
            raise ValueError("return ID and units required")
        with self._lock:
            if return_id in self._returns:
                old_ids, refund = self._returns[return_id]
                if ids != old_ids:
                    raise ValueError("return ID already used for a different return")
                return refund
            if self._settled is not None:
                raise ValueError("reward settled; use an authorized exception process")
            remaining_ids = {u.id for u in self._remaining.units}
            if not ids <= remaining_ids:
                raise ValueError("invalid or already returned unit")
            units = tuple(u for u in self._remaining.units if u.id not in ids)
            updated = Cart(units, self._remaining.shipping if units else 0)
            # Calculate before mutating the refund ledger (failure leaves state unchanged).
            new_quote = optimize(updated, self._offers, self._context, self._limits).quote
            refund = self._remaining.gross - updated.gross
            self._remaining = updated
            self._net_paid -= refund
            self._pending = new_quote.discount
            self._returns[return_id] = (ids, refund)
            return refund

    def settle(self, *, return_window_closed=False):
        """Caller must establish window closure and resolution of pending returns."""
        with self._lock:
            if self._settled is not None:
                return self._settled
            if not return_window_closed:
                raise ValueError("return window not closed")
            self._settled = self._pending
            self._net_paid -= self._pending
            self._pending = 0
            return self._settled
