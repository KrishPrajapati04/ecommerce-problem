"""In-memory inverted index over active offer definitions.

Build on a policy update; query the current cart without scanning the full catalog.
A production repository can implement the same selection with database indexes.
"""
from collections import defaultdict
from .optimizer import _ordered


class OfferCatalog:
    def __init__(self, offers):
        self._offers = {o.id: o for o in _ordered(offers)}
        self._sku = defaultdict(set)
        self._category = defaultdict(set)
        self._universal = set()
        for offer in self._offers.values():
            if offer.skus:
                for sku in offer.skus:
                    self._sku[sku].add(offer.id)
            elif offer.categories:
                for category in offer.categories:
                    self._category[category].add(offer.id)
            elif offer.required_skus:
                for sku, _ in offer.required_skus:
                    self._sku[sku].add(offer.id)
            else:
                self._universal.add(offer.id)

    def candidates_for(self, cart, context):
        ids = set(self._universal)
        for unit in cart.units:
            ids.update(self._sku.get(unit.sku, ()))
            ids.update(self._category.get(unit.category, ()))
        ids = {i for i in ids if self._offers[i].active_for(context)}
        # Keep referenced definitions so dependencies and exclusions are validated.
        # The optimizer still checks their real eligibility.
        pending = list(ids)
        while pending:
            offer = self._offers[pending.pop()]
            for related in (*offer.requires, *offer.incompatible_with):
                if related not in ids:
                    ids.add(related)
                    pending.append(related)
        return tuple(self._offers[i] for i in sorted(ids))
