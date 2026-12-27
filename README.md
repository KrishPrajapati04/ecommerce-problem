# E-commerce Optimal Offer Selection

An exact, deterministic promotion optimizer: find the lowest authorized total
for a fixed customer cart, even when offers overlap or affect one another.
No AI, ML, external API, or third-party runtime dependency is required.

## Problem

Selecting the largest advertised discount is not always optimal. Two compatible
smaller offers can beat a larger exclusive offer, and a large item discount
can remove eligibility for a more valuable order or shipping discount.

This project models offer selection as constrained combinatorial optimization.
The fixed-value disjoint-bundle special case is **Weighted Set Packing**.
The general implementation uses **Branch and Bound**, with constraint checks,
indexed offer retrieval, and an admissible bound on achievable savings.

The implementation is an interview-ready reference engine, not an entire
production checkout/payment system.

## Run locally

Requirements: Python 3.10 or later. Standard library only.

```bash
python demo.py
python -m unittest discover -v
python benchmark.py
```

The demo includes five examples: overlapping bundles, dependent price thresholds,
repeated redemption protection, partial return reconciliation, and competing
redemptions. Tests run automatically in GitHub Actions.

## Repository structure

```text
offer_optimizer/
  models.py       immutable cart, policy, context, quote and usage-limit models
  catalog.py      inverted index of offer definitions
  optimizer.py    exact candidate search, constraints, bounds, quote replay
  ledger.py       thread-safe in-memory redemption/budget demonstration
  settlement.py   return recalculation and deferred reward demonstration
demo.py           worked interview scenarios
benchmark.py      illustrative indexed retrieval and search benchmark
tests/            automated examples, independent exhaustive-search oracles
INTERVIEW_GUIDE.md
```

## Example

All monetary inputs are integer paise. A percentage is an integer number of
basis points: 1000 = 10%; 10000 = 100%.

```python
from offer_optimizer import Cart, Context, Line, Offer, OfferCatalog, optimize

cart = Cart.from_lines([
    Line("P1", 30000), Line("P2", 20000),
    Line("P3", 25000), Line("P4", 25000),
])

offers = [
    Offer("A", "items", "fixed", 10000, required_skus=(("P1", 1), ("P2", 1))),
    Offer("B", "items", "fixed", 15000, required_skus=(("P3", 1), ("P4", 1))),
    Offer("C", "items", "fixed", 22000,
          required_skus=(("P1", 1), ("P2", 1), ("P3", 1), ("P4", 1))),
    Offer("D", "items", "fixed", 18000, required_skus=(("P2", 1), ("P3", 1))),
]

context = Context()
catalog = OfferCatalog(offers)
result = optimize(cart, catalog.candidates_for(cart, context), context)

assert result.status == "OPTIMAL"
assert result.quote.discount == 25000  # ₹250
assert result.quote.payable == 75000   # ₹750
print([offer.offer_id for offer in result.quote.applied])
```

Largest individual offer C saves ₹220; the globally optimal selection A + B
saves ₹250 instead. The cart itself is fixed; the optimizer never adds items.

## Business policy model

`Offer` definitions are data, not hardcoded per-product combinations.

| Field | Meaning |
|---|---|
| `scope` | items, order, shipping |
| `kind`, `value` | fixed paise or percent in basis points |
| `required_skus` | exact bundle requirements (SKU, quantity); overrides group_size |
| `group_size` | number of eligible units per item application |
| `reward_target` | all qualifying units, or cheapest one (BOGO-style) |
| `skus`, `categories` | eligible selectors; populated selectors are ANDed |
| `regions`, `segments`, `coupon` | customer/location/coupon eligibility |
| `min_quantity`, `min_subtotal` | eligibility on all eligible cart units |
| `threshold_basis` | original or current eligible subtotal |
| `discount_basis` | original or current reward base |
| `max_applications` | per-order cap across all allocations of the same campaign |
| `unit_group` | item applications in same non-null group cannot reuse purchased units |
| `exclusive_group` | at most one distinct campaign in same group |
| `incompatible_with` | explicit pair conflicts, enforced in both directions |
| `requires` | earlier campaign must already have applied |
| `max_discount` | per-application monetary cap |
| `max_per_customer`, `max_total`, `budget` | application limits and global discount budget |
| `priority` | ascending order within stage |

Scope semantics:
- Item offers apply to one eligible group at a time. Each application is
  represented by its **specific qualifying cart unit IDs**.
- Order offers apply to all eligible units once, and shipping offers apply
  to the shipping charge once. They can use eligible cart thresholds.
- Business-defined order is item → order → shipping, then ascending priority,
  then offer ID, then canonical qualifying unit combinations. The optimizer
  chooses selections/allocations, not arbitrary order permutations.
- Percentage calculation rounds down to the nearest paise; multi-line discounts
  are allocated proportionally, with remaining paise distributed deterministically.
- Rewards cannot exceed the affected current balances. A fixed amount therefore
  means up to that amount, capped at the eligible balance.
- Repeated item promotions cannot select the same candidate twice. Different
  allocations can be used only up to the campaign's usage cap and unit-group rules.
- Zero-value applications do not count as redemptions or satisfy dependencies.
- Offers are optional; a no-discount quote is always feasible. Mandatory offers,
  retroactive dependencies, arbitrary reorderings, exchanges, cashback valuation
  and arbitrary tax/fee rules are outside the implemented policy language.
- The caller supplies an authoritative cart, active campaign definitions, and
  customer context. Unit prices are the actual regional prices (tax-inclusive if
  applicable); shipping is supplied explicitly. Dates and catalog pricing are
  determined outside this engine. A global financial cap can be passed in
  `Context(max_total_discount=...)` from the merchant's verified cost/budget data.

### Same offer once vs. repeatable

```python
cart = Cart.from_lines([Line("P", 10000, quantity=6)])
offer = Offer("BUY2", "items", "fixed", 10000, group_size=2, max_applications=1)
assert optimize(cart, [offer]).quote.discount == 10000
```

The cart has 15 distinct possible two-unit assignments but a single campaign
application is permitted. Change the maximum to 3 to authorize ₹300 instead.
The cap is not applied separately to each pair.

### Threshold and sequencing matter

Cart ₹1000. Mutually competing product rewards A = ₹250, B = ₹100; order
reward C = 20% if current subtotal ≥ ₹800.

- A → ₹750, C is ineligible.
- B → ₹900, then C → ₹720.
- C alone → ₹800.

The correct optimum is B + C. The threshold is evaluated against the actual
state when the campaign is reached, not guessed from its advertised amount.

## Optimization algorithm

For the fixed-discount special case, let x_j ∈ {0,1} select a candidate
application, d_j its discount, a_ij its consumed quantity of product i,
q_i the purchased quantity, and L_o the maximum uses of campaign o.

```text
maximize   sum(d_j * x_j)
subject to sum(a_ij * x_j) <= q_i   (each exclusive resource group)
           sum(x_j for j in campaign o) <= L_o
           x_j + x_k <= 1           (incompatible applications)
```

For the complete supported model, a search state holds current per-unit prices,
shipping, applied promotions, used-unit masks, usage counts and spent budgets.
The objective is to **minimize current merchandise total + shipping** after
all selected actions, with exact state-dependent rewards.

1. Retrieve matching definitions using SKU/category indexes plus global
   promotions. Preserve referenced campaigns and enforce actual eligibility.
2. Generate each potential application on the current cart (not the catalog).
   Exact-bundle assignments or combinations of eligible units are generated.
3. Order candidates by configured application stage and priority.
4. Start with the undiscounted cart as a feasible incumbent.
5. For each candidate, explore both SKIP and APPLY. APPLY is possible only
   when all current business constraints hold.
6. Update the incumbent whenever a lower valid payable amount is found.
7. Prune a subtree if its optimistic payable lower bound cannot beat the incumbent.
8. Once all remaining branches are explored or safely pruned, replay the
   winning allocation from the original input and return OPTIMAL.
9. If an explicit search-size cap is exceeded, raise SearchLimitExceeded;
   do not claim an unproven result is optimal.

```text
SEARCH(i, state):
    incumbent = min(incumbent, payable(state))
    if i == number_of_candidates: return
    if lower_bound(i, state) >= incumbent: return
    if apply(i, state) satisfies constraints:
        SEARCH(i+1, updated_state)
    SEARCH(i+1, state)
```

There is no greedy commitment. APPLY is explored first for a good incumbent,
but SKIP is also explored unless pruned by a proven bound.

### Why the bound is safe

A candidate's maximum reward is bounded by its original affected unit
balances (or original shipping charge). Current balances cannot increase.
For percentage rewards this original balance bounds the percentage base;
for a cheapest-item reward the whole original group is an upper bound.

For each remaining campaign, the optimistic savings are at most the smaller of:
its sum of remaining candidate upper bounds; its largest remaining candidate
bound times its remaining allowed application count; and its remaining monetary
budget, if any. Sum these per-campaign bounds, ignoring conflicts and future
eligibility. Ignoring restrictions can only overestimate possible savings.

```text
optimistic minimum payable = max(0, current payable - remaining savings upper bound)
```

If a global discount cap exists, the final payable also cannot be lower than
original total minus that cap. Taking the maximum of these safe lower bounds
remains safe.

Every legal selection has one canonical path through the decision tree.
Every APPLY transition enforces the supported business rules. A branch is
discarded only if impossible or unable to improve the incumbent. Consequently
a completed search returns an optimum **within the represented policy domain**.
The deterministic first encountered optimal combination breaks monetary ties.
Quote replay checks the selected result's feasibility and arithmetic using
the same policy evaluator; it is not a separate formal proof of the evaluator.

### Complexity and scale

For m materialized candidate applications, at most 2^m subsets exist.
General weighted set packing is NP-hard. There is no guaranteed fast exact
solution for arbitrary overlapping promotions.

The implementation performs indexed retrieval, early infeasibility rejection,
integer bitmask unit checks, campaign-aware upper bounds, and iterative DFS.
The default safety limits are 100 cart units, 25,000 examined applications
and 500,000 search nodes; these can be adjusted. Search limits never truncate
the candidates silently. Candidate generation itself can be combinatorial;
for very broad multibuy offers, a production CP-SAT model should use symbolic
allocation variables and tighter bounds rather than enumerating every group.

Run `python benchmark.py` for an illustrative synthetic catalog of 50,002
offer definitions. It distinguishes index-building, candidate retrieval,
and exact solving. This benchmark is not a production SLA.

### Why not CP-SAT in this repository?

The earlier system-design recommendation was a general CP-SAT optimization
engine. That remains a sensible production choice for dense, large-scale rule
models. This submission uses a transparent exact branch-and-bound
implementation so the interviewer can inspect the actual search logic, run it
with only Python, and reproduce tests without proprietary services or
third-party solver installation. It implements a defined subset of the
production policy semantics, not OR-Tools itself.

## Redemption and return safeguards

### Redemption ledger

`RedemptionLedger` computes remaining customer/global uses and campaign budget,
then replays a trusted quote under a lock at commit time. If another order has
consumed the budget, it rejects the stale quote and the caller must re-optimize.
Repeated commits with the same order ID and payload are idempotent; reusing an
order ID for different data is rejected.

```python
from offer_optimizer.ledger import RedemptionLedger

ledger = RedemptionLedger(offers)
limits = ledger.limits_for(context.customer_id)
quote = optimize(cart, offers, context, limits).quote
ledger.commit("order-123", cart, context, quote)
```

This is a thread-safe **in-memory** demonstration (not a durable distributed
ledger). Production must enforce reservations using a transactional database,
trusted versioned quotes, idempotent payment APIs and expiry handling. The
server, not the customer, supplies prices, context, policies and optimizer output.
Feasibility replay alone does not establish optimality of arbitrary supplied quotes.

### Partial returns and threshold offers

Promotion terms must define whether eligibility is recalculated on retained
items, allowing the best combination under the original policies and prices.
The return module demonstrates such a policy, not retroactive application of
unrelated current offers.

Cart: ₹290 + ₹10, 10% off orders ≥ ₹300. Instant payment = ₹270.
If the ₹10 product is returned, the remaining value is ₹290. Merely canceling
the refund still leaves a ₹20 shortfall. `instant_return_adjustment` reports
that amount and never automatically charges a customer.

For a disclosed conditional reward alternative, `DeferredOrder` charges gross
upfront, refunds returned unit values, recalculates the remaining reward, and
settles it only after the applicable return window is resolved.

- Keep both: pay ₹300, later get ₹30 reward, effective pay ₹270.
- Return cheap item: receive ₹10 refund, reward becomes ₹0, final pay ₹290.

Return requests and reward settlement are idempotent in the demonstration
ledger. Shipping is retained on partial returns and returned on full returns.
Real payment refunds must use the same idempotency keys. No automatic
post-window exceptions or external payment actions are implemented.
Deferred campaigns with global/customer usage or monetary budgets are rejected
in this demo: a production deployment needs durable reward reservations to
guarantee those promises. Legitimate returns must not be denied to avoid a
discount adjustment; promotion terms and settlement must be disclosed.

## Verification

```bash
python -m unittest discover -v
```

Coverage includes fixed and percentage rewards, overlapping offers, return
thresholds, repeated redemption, BOGO assignment, six-unit/five-unit reward
scope, dynamic regional prices, eligibility, mutually exclusive coupons,
dependencies, rounding, shipping thresholds, caps, invalid quotes and
concurrent budget commitments. Independent exhaustive enumerators compare the
optimizer against 300 randomized fixed-bundle cases, 200 randomized
sequential threshold cases and 100 randomized repeatable-allocation cases.

Passing tests does not prove all possible business policies or real-world data
are correct. The pruning argument establishes optimality for the supported rule
domain when computation completes. No model of arbitrary policies can prevent
violations of requirements the merchant has never specified.

## Industry references

- Microsoft Dynamics 365 Commerce, [Optimal combination of overlapping discounts](https://learn.microsoft.com/en-gb/dynamics365/commerce/optimal-combination-overlapping-discounts) — documented marginal value ranking to handle overlapping promotions efficiently.
- Shopify, [Combining discounts](https://help.shopify.com/en/manual/discounts/discount-combinations) — configurable combination, eligibility and application order.
- commercetools, [How Cart Discounts work](https://docs.commercetools.com/learning-price-and-discount-your-products/cart-discounts/how-cart-discounts-work) — stacking and best-deal modes.
- Google OR-Tools, [CP-SAT solver](https://developers.google.com/optimization/cp/cp_solver) — alternative production integer constraint solver.
- Huang et al., [Conflicts and optimization of multiple promotions combinations for merchants](https://doi.org/10.1016/j.eswa.2025.128455), *Expert Systems with Applications*, 2025 — related merchant-side risk and promotional optimization.
- CashKaro, [Pending cashback or rewards](https://cashkaro.com/gethelp/questions-about-my-cashback-or-rewards/what-are-pending-cashback-rewards) — a commercial example of deferred reward confirmation.

These references support the design principles, not a claim that the companies
use this repository's implementation.
