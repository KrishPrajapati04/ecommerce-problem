"""Illustrative benchmark, not a production latency commitment."""
from time import perf_counter
from offer_optimizer import Cart, Context, Line, Offer, OfferCatalog, optimize

if __name__ == "__main__":
    cart = Cart.from_lines([Line("SKU", 10000, 10)])
    relevant = [Offer("buy2", "items", "percent", 1000, group_size=2, max_applications=2),
                Offer("order", "order", "fixed", 500, min_subtotal=10000)]
    offers = relevant + [Offer(f"unrelated-{i}", "items", "fixed", 100,
                              skus=(f"X{i}",)) for i in range(50000)]
    start = perf_counter()
    catalog = OfferCatalog(offers)
    built = perf_counter()
    candidates = catalog.candidates_for(cart, Context())
    retrieved = perf_counter()
    result = optimize(cart, candidates)
    end = perf_counter()
    print(f"Catalog: {len(offers):,} offers; indexed retrieval: {len(candidates)} offer definitions")
    print(f"Applications: {result.candidates}; explored: {result.nodes}; pruned: {result.pruned}")
    print(f"Build index: {(built-start)*1000:.2f} ms")
    print(f"Retrieve: {(retrieved-built)*1000:.2f} ms")
    print(f"Solve + replay: {(end-retrieved)*1000:.2f} ms")
    print(f"Status: {result.status}; savings: {result.quote.discount} paise")
