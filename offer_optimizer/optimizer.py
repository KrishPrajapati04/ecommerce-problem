"""Exact branch-and-bound across ordered, eligible promotion applications."""
from dataclasses import dataclass
from itertools import combinations
from typing import Mapping
from .models import AppliedOffer, Cart, Context, Limit, Offer, OptimizationResult, Quote

STAGE = {"items": 0, "order": 1, "shipping": 2}


class SearchLimitExceeded(RuntimeError):
    """No optimal quote may be published when the search is incomplete."""


@dataclass(frozen=True)
class Candidate:
    offer: Offer
    group: tuple[int, ...]
    eligible: tuple[int, ...]
    upper: int


@dataclass(frozen=True)
class State:
    prices: tuple[int, ...]
    shipping: int
    applied: tuple[AppliedOffer, ...]
    used: dict[str, int]
    counts: dict[str, int]
    spent: dict[str, int]

    @property
    def payable(self):
        return sum(self.prices) + self.shipping


def _ordered(offers):
    offers = tuple(sorted(offers, key=lambda o: (STAGE[o.scope], o.priority, o.id)))
    by_id = {o.id: i for i, o in enumerate(offers)}
    if len(by_id) != len(offers):
        raise ValueError("offer IDs must be unique")
    for i, offer in enumerate(offers):
        for dep in offer.requires:
            if dep not in by_id or by_id[dep] >= i:
                raise ValueError(f"{offer.id}: dependencies must reference earlier offers")
        for other in offer.incompatible_with:
            if other not in by_id or other == offer.id:
                raise ValueError(f"{offer.id}: invalid incompatible offer {other}")
    return offers


def _combinations_for_offer(offer, eligible, cart):
    if offer.scope != "items":
        yield ()
    elif offer.required_skus:
        requirements = tuple(sorted(offer.required_skus))
        by_sku = {sku: tuple(j for j in eligible if cart.units[j].sku == sku)
                  for sku, _ in requirements}
        if any(len(by_sku[sku]) < qty for sku, qty in requirements):
            return

        def assign(i, current):
            if i == len(requirements):
                yield tuple(sorted(current))
                return
            sku, qty = requirements[i]
            matched = by_sku[sku]
            for group in combinations(matched, qty):
                yield from assign(i + 1, current + group)

        yield from assign(0, ())
    else:
        yield from combinations(eligible, offer.group_size)


def _reward(offer, basis, available):
    raw = offer.value if offer.kind == "fixed" else basis * offer.value // 10000
    return min(raw, available, offer.max_discount if offer.max_discount is not None else raw)


def _candidates(cart, context, offers, max_candidates, max_units, limits):
    if len(cart.units) > max_units:
        raise SearchLimitExceeded("cart exceeds configured exact-search unit limit")

    ordered = _ordered(offers)
    result = []
    examined = 0
    if not cart.units:
        return result
    for offer in ordered:
        limit = limits.get(offer.id, Limit())
        if (not offer.active_for(context) or _usage_cap(offer, limit) == 0 or
                _budget_cap(offer, limit) == 0 or offer.value == 0 or offer.max_discount == 0):
            continue
        eligible = tuple(i for i, u in enumerate(cart.units) if offer.matches(u))
        if not eligible or len(eligible) < offer.min_quantity:
            continue
        # Safe early filtering: prices can only fall. Both threshold bases
        # are bounded above by the original eligible subtotal.
        if sum(cart.units[i].price for i in eligible) < offer.min_subtotal:
            continue
        for group in _combinations_for_offer(offer, eligible, cart):
            examined += 1
            if examined > max_candidates:
                raise SearchLimitExceeded("candidate limit reached; optimality unavailable")
            target = group if offer.scope == "items" else eligible
            maximum = cart.shipping if offer.scope == "shipping" else sum(
                cart.units[i].price for i in target)
            # Whole group is an upper bound even when only its cheapest unit is rewarded.
            upper = _reward(offer, maximum, maximum)
            if upper == 0:
                continue
            result.append(Candidate(offer, group, eligible, upper))
    return result


def _initial(cart):
    return State(tuple(unit.price for unit in cart.units), cart.shipping, (), {}, {}, {})


def _allocate(amount, indices, prices):
    """Proportional integer allocation, distributing residual paise deterministically."""
    if amount == 0:
        return ()
    total = sum(prices[i] for i in indices)
    if not 0 < amount <= total:
        raise ValueError("invalid allocation amount")
    shares = {i: amount * prices[i] // total for i in indices}
    remainder = amount - sum(shares.values())
    order = sorted(indices, key=lambda i: (-(amount * prices[i] % total), i))
    for i in order[:remainder]:
        shares[i] += 1
    return tuple((i, shares[i]) for i in sorted(indices) if shares[i])


def _usage_cap(offer, limit):
    return min([offer.max_applications] + [
        v for v in (limit.applications, offer.max_per_customer, offer.max_total) if v is not None])


def _budget_cap(offer, limit):
    values = [v for v in (limit.budget, offer.budget) if v is not None]
    return min(values) if values else None


def _apply(candidate, state, cart, context, limits, by_id):
    o = candidate.offer
    count = state.counts.get(o.id, 0)
    limit = limits.get(o.id, Limit())
    permitted = _usage_cap(o, limit)
    if count >= permitted:
        return None
    if any(state.counts.get(dep, 0) == 0 for dep in o.requires):
        return None
    for other_id in state.counts:
        other = by_id[other_id]
        if other_id in o.incompatible_with or o.id in other.incompatible_with:
            return None
        if other_id != o.id and o.exclusive_group and o.exclusive_group == other.exclusive_group:
            return None

    mask = sum(1 << i for i in candidate.group)
    if o.scope == "items" and o.unit_group is not None:
        if mask & state.used.get(o.unit_group, 0):
            return None

    original = tuple(u.price for u in cart.units)
    threshold = original if o.threshold_basis == "original" else state.prices
    if sum(threshold[i] for i in candidate.eligible) < o.min_subtotal:
        return None

    prices = list(state.prices)
    shipping = state.shipping
    if o.scope == "shipping":
        base = cart.shipping if o.discount_basis == "original" else shipping
        amount = _reward(o, base, shipping)
        allocations = ()
        shipping_discount = amount
        shipping -= amount
    else:
        indices = candidate.group if o.scope == "items" else candidate.eligible
        if o.reward_target == "cheapest":
            indices = (min(indices, key=lambda i: (state.prices[i], i)),)
        base_prices = original if o.discount_basis == "original" else state.prices
        amount = _reward(o, sum(base_prices[i] for i in indices), sum(prices[i] for i in indices))
        allocations = _allocate(amount, indices, prices)
        for i, deduction in allocations:
            prices[i] -= deduction
        shipping_discount = 0

    # A zero-value application is not a redemption or a qualifying dependency.
    if amount == 0:
        return None
    spent = state.spent.get(o.id, 0) + amount
    if any(spent > b for b in (limit.budget, o.budget) if b is not None):
        return None
    if context.max_total_discount is not None:
        if cart.gross - state.payable + amount > context.max_total_discount:
            return None

    use = state.used.copy()
    if o.scope == "items" and o.unit_group is not None:
        use[o.unit_group] = use.get(o.unit_group, 0) | mask
    application = AppliedOffer(o.id, tuple(cart.units[i].id for i in candidate.group),
                               tuple((cart.units[i].id, d) for i, d in allocations),
                               shipping_discount)
    return State(tuple(prices), shipping, state.applied + (application,), use,
                 {**state.counts, o.id: count + 1}, {**state.spent, o.id: spent})


def _quote(cart, state):
    return Quote(cart.gross, state.payable,
                 tuple((u.id, p) for u, p in zip(cart.units, state.prices)),
                 state.shipping, state.applied)


def optimize(cart: Cart, offers, context: Context = Context(),
             limits: Mapping[str, Limit] | None = None, *,
             max_nodes: int = 500_000, max_candidates: int = 25_000,
             max_units: int = 100) -> OptimizationResult:
    """Find minimum payable, exactly, within the supported ordered policy model.

    Raises SearchLimitExceeded rather than claiming a partial result is optimal.
    Offers are optional, discounts nonnegative, caps are hard constraints.
    """
    if min(max_nodes, max_candidates, max_units) < 1:
        raise ValueError("search limits must be positive")
    offers = tuple(offers)
    by_id = {o.id: o for o in offers}
    limits = dict(limits or {})
    candidates = _candidates(cart, context, offers, max_candidates, max_units, limits)
    n = len(candidates)
    # Relax conflicts, quantities and future eligibility, but use campaign
    # application limits/budgets to tighten the optimistic savings bound.
    # Candidate applications of each campaign are contiguous.
    block_end = [n] * n
    group_sum = [0] * n
    group_max = [0] * n
    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        candidate = candidates[i]
        offer = candidate.offer
        limit = limits.get(offer.id, Limit())
        if i + 1 == n or candidates[i + 1].offer.id != offer.id:
            block_end[i] = i + 1
            group_sum[i] = group_max[i] = candidate.upper
        else:
            block_end[i] = block_end[i + 1]
            group_sum[i] = candidate.upper + group_sum[i + 1]
            group_max[i] = max(candidate.upper, group_max[i + 1])
        cap = min(group_sum[i], group_max[i] * _usage_cap(offer, limit))
        budget = _budget_cap(offer, limit)
        if budget is not None:
            cap = min(cap, budget)
        suffix[i] = cap + suffix[block_end[i]]

    def remaining_savings(i, state):
        if i == n:
            return 0
        offer = candidates[i].offer
        limit = limits.get(offer.id, Limit())
        uses = max(0, _usage_cap(offer, limit) - state.counts.get(offer.id, 0))
        cap = min(group_sum[i], group_max[i] * uses)
        budget = _budget_cap(offer, limit)
        if budget is not None:
            cap = min(cap, max(0, budget - state.spent.get(offer.id, 0)))
        return cap + suffix[block_end[i]]

    best = _initial(cart)
    stack = [(0, best)]
    nodes = pruned = 0
    while stack:
        if nodes >= max_nodes:
            raise SearchLimitExceeded("node limit reached; optimality unavailable")
        i, state = stack.pop()
        nodes += 1
        if state.payable < best.payable:
            best = state
        # Optimistic payable lower bound; all future discounts are bounded.
        lower = max(0, state.payable - remaining_savings(i, state))
        if context.max_total_discount is not None:
            lower = max(lower, cart.gross - context.max_total_discount)
        if i == n or lower >= best.payable:
            pruned += 1
            continue
        # Skip and apply are both explored; stack processes apply first.
        stack.append((i + 1, state))
        next_state = _apply(candidates[i], state, cart, context, limits, by_id)
        if next_state is not None:
            stack.append((i + 1, next_state))
        else:
            pruned += 1
    quote = _quote(cart, best)
    if not verify_quote(cart, offers, context, quote, limits,
                        max_candidates=max_candidates, max_units=max_units):
        raise RuntimeError("computed quote failed replay")
    return OptimizationResult(quote, n, nodes, pruned)


def verify_quote(cart, offers, context, quote, limits=None, *,
                 max_candidates=25_000, max_units=100):
    """Replay selected applications in canonical order from trusted inputs.

    Verifies feasibility/arithmetic, not optimality independently of the solver.
    """
    offers = tuple(offers)
    by_id = {o.id: o for o in offers}
    limits = dict(limits or {})
    candidates = _candidates(cart, context, offers, max_candidates, max_units, limits)
    lookup = {(c.offer.id, tuple(cart.units[j].id for j in c.group)): (i, c)
              for i, c in enumerate(candidates)}
    state = _initial(cart)
    last = -1
    for a in quote.applied:
        entry = lookup.get((a.offer_id, a.units))
        if entry is None or entry[0] <= last:
            return False
        last, candidate = entry
        next_state = _apply(candidate, state, cart, context, limits, by_id)
        if next_state is None or next_state.applied[-1] != a:
            return False
        state = next_state
    return _quote(cart, state) == quote
