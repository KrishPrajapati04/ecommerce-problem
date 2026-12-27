"""Run the important interview examples: python demo.py."""
from offer_optimizer import Cart, Context, Line, Offer, optimize
from offer_optimizer.ledger import RedemptionLedger, RedemptionConflict
from offer_optimizer.settlement import DeferredOrder, instant_return_adjustment


def rs(paise):
    return f"₹{paise / 100:,.2f}"  # formatting only; calculations use integers


def show(title, cart, offers, context=Context()):
    result = optimize(cart, offers, context)
    print(f"\n{title}")
    print(f"Original: {rs(cart.gross)}")
    for a in result.quote.applied:
        print(f"  {a.offer_id:15} {rs(a.discount):>10}  units={a.units}")
    print(f"Savings: {rs(result.quote.discount)} | Payable: {rs(result.quote.payable)}")
    print(f"{result.status} | {result.candidates} candidates | {result.nodes} nodes | {result.pruned} pruned")
    return result.quote


if __name__ == "__main__":
    cart = Cart.from_lines([Line("P1", 30000), Line("P2", 20000),
                            Line("P3", 25000), Line("P4", 25000)])
    offers = (
        Offer("A", "items", "fixed", 10000, required_skus=(("P1", 1), ("P2", 1))),
        Offer("B", "items", "fixed", 15000, required_skus=(("P3", 1), ("P4", 1))),
        Offer("C", "items", "fixed", 22000, required_skus=tuple((f"P{i}", 1) for i in range(1, 5))),
        Offer("D", "items", "fixed", 18000, required_skus=(("P2", 1), ("P3", 1))),
    )
    show("1. Overlapping bundle offers (A+B beats C)", cart, offers)

    cart2 = Cart.from_lines([Line("P1", 100000)])
    threshold_offers = (Offer("A250", "items", "fixed", 25000),
                        Offer("B100", "items", "fixed", 10000),
                        Offer("C20%", "order", "percent", 2000, min_subtotal=80000,
                              threshold_basis="current"))
    show("2. Smaller product discount enables better cart discount", cart2, threshold_offers)

    six = Cart.from_lines([Line("SKU", 10000, 6)])
    once = (Offer("BUY2", "items", "fixed", 10000, group_size=2, max_applications=1),)
    show("3. Six units qualify for three possible uses, but max uses is one", six, once)

    cart3 = Cart.from_lines([Line("wanted", 29000), Line("extra", 1000)])
    promo = (Offer("SPEND300", "order", "percent", 1000, min_subtotal=30000),)
    quote = show("4. Threshold offer before return", cart3, promo)
    retained = Cart.from_lines([Line("wanted", 29000)])
    adj = instant_return_adjustment(quote.payable, retained, promo)
    print(f"Instant return: refund={rs(adj.refund)}, unrecovered={rs(adj.amount_unrecovered)}")

    order = DeferredOrder(cart3, promo)
    print(f"Deferred initial: {rs(order.net_paid)}, pending reward: {rs(order.pending_reward)}")
    print(f"Return extra: refund={rs(order.return_items('return-1', [('extra', 1)]))}")
    print(f"Settle reward: {rs(order.settle(return_window_closed=True))}; final paid: {rs(order.net_paid)}")

    limited = (Offer("SINGLE_USE", "order", "fixed", 5000, max_total=1),)
    ledger = RedemptionLedger(limited)
    c1, c2 = Context(customer_id="customer-1"), Context(customer_id="customer-2")
    q1 = optimize(cart3, limited, c1, ledger.limits_for(c1.customer_id)).quote
    q2 = optimize(cart3, limited, c2, ledger.limits_for(c2.customer_id)).quote
    ledger.commit("order-1", cart3, c1, q1)
    try:
        ledger.commit("order-2", cart3, c2, q2)
    except RedemptionConflict as exc:
        print(f"\n5. Concurrent redemption protected: {exc}")
