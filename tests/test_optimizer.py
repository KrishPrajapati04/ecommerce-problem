import random
import unittest
from dataclasses import replace
from itertools import product

from offer_optimizer import Cart, Context, Line, Offer, Limit, optimize, verify_quote, SearchLimitExceeded


def applied_ids(result):
    return [a.offer_id for a in result.quote.applied]


class OptimizationTests(unittest.TestCase):
    def test_global_optimum_beats_greedy(self):
        cart = Cart.from_lines([Line("P1", 30000), Line("P2", 20000),
                                Line("P3", 25000), Line("P4", 25000)])
        offers = (
            Offer("A", "items", "fixed", 10000, required_skus=(("P1", 1), ("P2", 1))),
            Offer("B", "items", "fixed", 15000, required_skus=(("P3", 1), ("P4", 1))),
            Offer("C", "items", "fixed", 22000, required_skus=tuple((f"P{i}", 1) for i in range(1, 5))),
            Offer("D", "items", "fixed", 18000, required_skus=(("P2", 1), ("P3", 1))),
        )
        result = optimize(cart, offers)
        self.assertEqual(result.quote.payable, 75000)
        self.assertEqual(set(applied_ids(result)), {"A", "B"})
        self.assertEqual(result.status, "OPTIMAL")

    def test_order_threshold_depends_on_product_discount(self):
        cart = Cart.from_lines([Line("P", 100000)])
        offers = (Offer("big", "items", "fixed", 25000),
                  Offer("small", "items", "fixed", 10000),
                  Offer("order", "order", "percent", 2000, min_subtotal=80000,
                        threshold_basis="current"))
        result = optimize(cart, offers)
        self.assertEqual(result.quote.payable, 72000)
        self.assertEqual(applied_ids(result), ["small", "order"])

    def test_fixed_offer_once_or_repeat(self):
        cart = Cart.from_lines([Line("P", 10000, 6)])
        offer = Offer("buy2", "items", "fixed", 10000, group_size=2)
        once = optimize(cart, (offer,))
        repeat = optimize(cart, (replace(offer, max_applications=3),))
        self.assertEqual(once.quote.discount, 10000)
        self.assertEqual(len(once.quote.applied), 1)
        self.assertEqual(repeat.quote.discount, 30000)
        self.assertEqual(len({u for a in repeat.quote.applied for u in a.units}), 6)

    def test_buy_five_reward_scope(self):
        cart = Cart.from_lines([Line("P", 10000, 6)])
        group_only = Offer("buy5", "items", "percent", 1000, group_size=5)
        all_cart = Offer("buy5", "order", "percent", 1000, min_quantity=5)
        self.assertEqual(optimize(cart, [group_only]).quote.discount, 5000)
        self.assertEqual(optimize(cart, [all_cart]).quote.discount, 6000)

    def test_bogo_cheapest_product_pairing(self):
        cart = Cart.from_lines([Line("A", 10000), Line("B", 20000),
                                Line("C", 25000), Line("D", 50000)])
        offer = Offer("bogo", "items", "percent", 5000, group_size=2,
                      reward_target="cheapest", max_applications=2)
        result = optimize(cart, [offer])
        self.assertEqual(result.quote.discount, 17500)
        self.assertEqual(len(result.quote.applied), 2)

    def test_distinct_offers_share_units_only_if_policy_allows(self):
        cart = Cart.from_lines([Line("P", 10000)])
        a = Offer("a", "items", "fixed", 2000)
        b = Offer("b", "items", "fixed", 3000)
        self.assertEqual(optimize(cart, [a, b]).quote.discount, 3000)
        self.assertEqual(optimize(cart, [a, replace(b, unit_group="loyalty")]).quote.discount, 5000)

    def test_incompatibility_is_symmetric_and_exclusive_group(self):
        cart = Cart.from_lines([Line("P", 10000), Line("Q", 10000)])
        a = Offer("a", "items", "fixed", 3000, skus=("P",), incompatible_with=("b",))
        b = Offer("b", "order", "fixed", 4000)
        self.assertEqual(optimize(cart, [a, b]).quote.discount, 4000)
        group_a = replace(a, incompatible_with=(), exclusive_group="coupon")
        group_b = replace(b, exclusive_group="coupon")
        self.assertEqual(optimize(cart, [group_a, group_b]).quote.discount, 4000)

    def test_dependency_must_be_selected(self):
        cart = Cart.from_lines([Line("P", 10000)])
        a = Offer("a", "items", "fixed", 1000, coupon="VIP")
        b = Offer("b", "order", "fixed", 5000, requires=("a",))
        self.assertEqual(optimize(cart, [a, b]).quote.discount, 0)
        context = Context(coupons=frozenset({"VIP"}))
        self.assertEqual(optimize(cart, [a, b], context).quote.discount, 6000)

    def test_region_category_coupon_dynamic_eligibility(self):
        cart = Cart.from_lines([Line("phone", 10000, category="electronics"),
                                Line("book", 10000, category="books")])
        o = Offer("regional", "order", "percent", 1000, categories=("electronics",),
                  regions=("Surat",), segments=("member",), coupon="SAVE")
        allowed = Context(region="Surat", segment="member", coupons=frozenset({"SAVE"}))
        self.assertEqual(optimize(cart, [o], allowed).quote.discount, 1000)
        self.assertEqual(optimize(cart, [o], replace(allowed, region="Ahmedabad")).quote.discount, 0)
        pricier = Cart.from_lines([Line("phone", 12000, category="electronics")])
        self.assertEqual(optimize(pricier, [o], allowed).quote.discount, 1200)

    def test_price_basis_and_exact_allocation(self):
        cart = Cart.from_lines([Line("P", 101), Line("Q", 100)])
        p = Offer("p", "items", "fixed", 1, skus=("P",))
        order = Offer("o", "order", "percent", 3333)
        current = optimize(cart, [p, order]).quote
        original = optimize(cart, [p, replace(order, discount_basis="original")]).quote
        self.assertEqual(current.discount, 67)
        self.assertEqual(original.discount, 67)  # floor(201*0.3333) = floor(200*0.3333)
        order = replace(order, value=10000)
        full = optimize(cart, [p, order]).quote
        self.assertEqual(full.payable, 0)
        self.assertEqual(sum(amount for _, amount in full.line_amounts), 0)
        tiny = Cart.from_lines([Line("A", 1), Line("B", 1), Line("C", 1)])
        fixed = optimize(tiny, [Offer("f", "order", "fixed", 2)]).quote
        self.assertEqual(fixed.discount, 2)
        self.assertEqual(fixed.line_amounts, ((("A", 1), 0), (("B", 1), 0), (("C", 1), 1)))

    def test_original_vs_current_percentage(self):
        cart = Cart.from_lines([Line("P", 10000)])
        item = Offer("item", "items", "fixed", 2000)
        order = Offer("order", "order", "percent", 1000)
        self.assertEqual(optimize(cart, [item, order]).quote.discount, 2800)
        self.assertEqual(optimize(cart, [item, replace(order, discount_basis="original")]).quote.discount, 3000)

    def test_shipping_threshold_can_change_global_optimum(self):
        cart = Cart.from_lines([Line("P", 100000)], shipping=10000)
        offers = (Offer("big", "items", "fixed", 25000),
                  Offer("small", "items", "fixed", 20000),
                  Offer("ship", "shipping", "percent", 10000, min_subtotal=80000,
                        threshold_basis="current"))
        self.assertEqual(optimize(cart, offers).quote.payable, 80000)
        self.assertEqual(applied_ids(optimize(cart, offers)), ["small", "ship"])

    def test_limits_and_caps(self):
        cart = Cart.from_lines([Line("P", 10000, 4)])
        a = Offer("a", "items", "fixed", 3000, max_applications=4)
        res = optimize(cart, [a], limits={"a": Limit(applications=2, budget=5000)})
        self.assertEqual(res.quote.discount, 3000)
        b = Offer("b", "order", "fixed", 4000)
        res = optimize(cart, [a, b], Context(max_total_discount=5000))
        self.assertEqual(res.quote.discount, 4000)

    def test_invalid_tampered_quotes_and_duplicate_applications(self):
        cart = Cart.from_lines([Line("P", 10000)])
        offers = [Offer("a", "items", "fixed", 2000)]
        q = optimize(cart, offers).quote
        self.assertTrue(verify_quote(cart, offers, Context(), q))
        self.assertFalse(verify_quote(cart, offers, Context(), replace(q, payable=1)))
        self.assertFalse(verify_quote(cart, offers, Context(), replace(q, applied=q.applied * 2)))
        self.assertFalse(verify_quote(cart, offers, Context(), replace(q, applied=())))

    def test_search_limits_fail_closed(self):
        cart = Cart.from_lines([Line("P", 10000, 6)])
        offers = [Offer("a", "items", "fixed", 2000, group_size=2)]
        with self.assertRaises(SearchLimitExceeded):
            optimize(cart, offers, max_candidates=1)
        with self.assertRaises(SearchLimitExceeded):
            optimize(cart, offers, max_nodes=1)
        with self.assertRaises(SearchLimitExceeded):
            optimize(cart, offers, max_units=1)

    def test_empty_cart_and_invalid_inputs(self):
        self.assertEqual(optimize(Cart(()), [Offer("a", "order", "fixed", 3000)]).quote.payable, 0)
        with self.assertRaises(ValueError):
            Line("P", 10.5)
        with self.assertRaises(ValueError):
            Offer("a", "order", "percent", 10001)
        with self.assertRaises(ValueError):
            optimize(Cart.from_lines([Line("P", 100)]), [Offer("a", "items", "fixed", 1, requires=("missing",))])

    def test_random_fixed_bundles_against_independent_brute_force(self):
        rng = random.Random(20261227)
        for case in range(300):
            skus = [f"P{i}" for i in range(5)]
            cart = Cart.from_lines([Line(s, 10000) for s in skus])
            cap = rng.randrange(0, 40001)
            records = [(f"O{j}", tuple(rng.sample(skus, rng.randint(1, 3))),
                        rng.randrange(1, 10001)) for j in range(rng.randint(0, 10))]
            offers = [Offer(oid, "items", "fixed", d,
                            required_skus=tuple((s, 1) for s in group))
                      for oid, group, d in records]
            expected = 0
            for mask in product((0, 1), repeat=len(records)):
                used = set()
                saved = 0
                valid = True
                for take, (_, group, d) in zip(mask, records):
                    if take:
                        if used.intersection(group):
                            valid = False
                            break
                        used.update(group)
                        saved += d
                if valid and saved <= cap:
                    expected = max(expected, saved)
            actual = optimize(cart, offers, Context(max_total_discount=cap)).quote.discount
            self.assertEqual(actual, expected, f"random case {case}")

    def test_random_repeatable_allocations_against_independent_brute_force(self):
        from itertools import combinations
        rng = random.Random(9843)
        cart = Cart.from_lines([Line("P", 10000, 4)])
        for case in range(100):
            rewards = [rng.randint(1, 5000), rng.randint(1, 5000)]
            uses = [rng.randint(1, 2), rng.randint(1, 2)]
            budgets = [rng.randint(0, 10000), rng.randint(0, 10000)]
            offers = [Offer(str(i), "items", "fixed", rewards[i], group_size=2,
                            max_applications=uses[i], budget=budgets[i])
                      for i in range(2)]
            candidates = [(i, pair) for i in range(2) for pair in combinations(range(4), 2)]
            expected = 0
            for bits in product((0, 1), repeat=len(candidates)):
                taken, count, total = set(), [0, 0], 0
                valid = True
                for bit, (i, pair) in zip(bits, candidates):
                    if bit:
                        if taken.intersection(pair):
                            valid = False
                            break
                        count[i] += 1
                        if count[i] > uses[i] or count[i] * rewards[i] > budgets[i]:
                            valid = False
                            break
                        taken.update(pair)
                        total += rewards[i]
                if valid:
                    expected = max(expected, total)
            self.assertEqual(optimize(cart, offers).quote.discount, expected, f"case {case}")

    def test_random_sequential_thresholds_against_independent_brute_force(self):
        rng = random.Random(547)
        for case in range(200):
            gross = rng.randint(10000, 100000)
            ship = rng.randint(0, 15000)
            a, b = rng.randint(0, gross), rng.randint(0, gross)
            rate = rng.randint(0, 10000)
            threshold = rng.randint(0, gross)
            ship_threshold = rng.randint(0, gross)
            cart = Cart.from_lines([Line("P", gross)], shipping=ship)
            offers = [Offer("a", "items", "fixed", a), Offer("b", "items", "fixed", b),
                      Offer("c", "order", "percent", rate, min_subtotal=threshold,
                            threshold_basis="current"),
                      Offer("s", "shipping", "percent", 10000, min_subtotal=ship_threshold,
                            threshold_basis="current")]
            expected = gross + ship
            for item_discount in (0, a, b):
                subtotal = gross - item_discount
                possible = [subtotal]
                if subtotal >= threshold:
                    possible.append(subtotal - subtotal * rate // 10000)
                for s in possible:
                    expected = min(expected, s + (0 if s >= ship_threshold else ship))
            self.assertEqual(optimize(cart, offers).quote.payable, expected, f"case {case}")


if __name__ == "__main__":
    unittest.main()
