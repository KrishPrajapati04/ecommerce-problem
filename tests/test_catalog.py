import unittest
from offer_optimizer import Cart, Context, Line, Offer, OfferCatalog, optimize


class CatalogTests(unittest.TestCase):
    def test_index_retains_all_possible_offers_and_references(self):
        cart = Cart.from_lines([Line("P", 10000, category="electronics"), Line("Q", 10000)])
        offers = [
            Offer("item", "items", "fixed", 1000, skus=("P",)),
            Offer("category", "items", "fixed", 500, categories=("electronics",)),
            Offer("bundle", "items", "fixed", 3000, required_skus=(("P", 1), ("Q", 1))),
            Offer("order", "order", "fixed", 1000, requires=("item",)),
            Offer("excluded", "order", "fixed", 2000, regions=("Surat",)),
            Offer("coupon", "order", "fixed", 1000, incompatible_with=("excluded",)),
        ] + [Offer(f"irrelevant-{i}", "items", "fixed", 100, skus=(f"X{i}",)) for i in range(1000)]
        context = Context(region="Ahmedabad")
        indexed = OfferCatalog(offers).candidates_for(cart, context)
        self.assertEqual({o.id for o in indexed}, {"item", "category", "bundle", "order", "coupon", "excluded"})
        self.assertEqual(optimize(cart, offers, context).quote, optimize(cart, indexed, context).quote)

    def test_impossible_required_bundle_is_removed_without_expansion(self):
        cart = Cart.from_lines([Line("A", 100, 50)])
        offer = Offer("impossible", "items", "fixed", 100,
                      required_skus=(("A", 25), ("Z", 1)))
        self.assertEqual(optimize(cart, [offer]).candidates, 0)


if __name__ == "__main__":
    unittest.main()
