import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from offer_optimizer import Cart, Context, Line, Offer, optimize
from offer_optimizer.ledger import RedemptionConflict, RedemptionLedger
from offer_optimizer.settlement import DeferredOrder, instant_return_adjustment


class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.cart = Cart.from_lines([Line("wanted", 29000), Line("extra", 1000)])
        self.offers = (Offer("spend300", "order", "percent", 1000, min_subtotal=30000),)

    def test_negative_refund_exposes_unrecoverable_discount(self):
        q = optimize(self.cart, self.offers).quote
        remaining = Cart.from_lines([Line("wanted", 29000)])
        adj = instant_return_adjustment(q.payable, remaining, self.offers)
        self.assertEqual((adj.new_payable, adj.refund, adj.amount_unrecovered), (29000, 0, 2000))

    def test_positive_refund_after_revaluation(self):
        cart = Cart.from_lines([Line("A", 25000), Line("B", 15000)])
        quote = optimize(cart, self.offers).quote
        adj = instant_return_adjustment(quote.payable, Cart.from_lines([Line("A", 25000)]), self.offers)
        self.assertEqual((adj.refund, adj.amount_unrecovered), (11000, 0))

    def test_deferred_reward_return_closes_loophole(self):
        order = DeferredOrder(self.cart, self.offers)
        self.assertEqual((order.net_paid, order.pending_reward), (30000, 3000))
        self.assertEqual(order.return_items("r1", [("extra", 1)]), 1000)
        self.assertEqual(order.return_items("r1", [("extra", 1)]), 1000)
        self.assertEqual((order.net_paid, order.pending_reward), (29000, 0))
        self.assertEqual(order.settle(return_window_closed=True), 0)
        self.assertEqual(order.net_paid, 29000)

    def test_deferred_reward_no_return_and_idempotent_settlement(self):
        order = DeferredOrder(self.cart, self.offers)
        with self.assertRaises(ValueError):
            order.settle()
        self.assertEqual(order.settle(return_window_closed=True), 3000)
        self.assertEqual(order.settle(return_window_closed=True), 3000)
        self.assertEqual(order.net_paid, 27000)

    def test_sequential_returns_and_full_return(self):
        order = DeferredOrder(self.cart, self.offers)
        order.return_items("r1", [("extra", 1)])
        with self.assertRaises(ValueError):
            order.return_items("r2", [("extra", 1)])
        with self.assertRaises(ValueError):
            order.return_items("r1", [("wanted", 1)])
        order.return_items("r3", [("wanted", 1)])
        self.assertEqual(order.settle(return_window_closed=True), 0)
        self.assertEqual(order.net_paid, 0)

    def test_per_customer_limit_and_idempotent_commit(self):
        offer = Offer("only_once", "order", "fixed", 3000, max_per_customer=1)
        ledger = RedemptionLedger([offer])
        ctx = Context(customer_id="alice")
        q = optimize(self.cart, [offer], ctx, ledger.limits_for(ctx.customer_id)).quote
        ledger.commit("o1", self.cart, ctx, q)
        ledger.commit("o1", self.cart, ctx, q)
        self.assertEqual(ledger.limits_for("alice")[offer.id].applications, 0)
        self.assertEqual(ledger.limits_for("bob")[offer.id].applications, 1)
        with self.assertRaises(RedemptionConflict):
            ledger.commit("o2", self.cart, ctx, q)

    def test_atomic_global_budget(self):
        offer = Offer("budget", "order", "fixed", 8000, budget=10000)
        ledger = RedemptionLedger([offer])
        barrier = Barrier(2)

        def purchase(i):
            ctx = Context(customer_id=str(i))
            q = optimize(self.cart, [offer], ctx, ledger.limits_for(ctx.customer_id)).quote
            barrier.wait(timeout=5)
            try:
                ledger.commit(str(i), self.cart, ctx, q)
            except RedemptionConflict:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(purchase, [1, 2]))
        self.assertEqual(sorted(outcomes), [False, True])
        remaining = ledger.limits_for("third")[offer.id]
        self.assertEqual(remaining.budget, 2000)


if __name__ == "__main__":
    unittest.main()
