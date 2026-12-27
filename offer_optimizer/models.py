"""Immutable inputs and outputs. Monetary values are integer paise."""
from dataclasses import dataclass, field

UnitId = tuple[str, int]


def nonnegative(value: int, name: str) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True)
class Line:
    sku: str
    price: int
    quantity: int = 1
    category: str = ""

    def __post_init__(self):
        if not self.sku:
            raise ValueError("SKU is required")
        nonnegative(self.price, "price")
        if type(self.quantity) is not int or self.quantity < 1:
            raise ValueError("quantity must be positive")


@dataclass(frozen=True)
class Unit:
    id: UnitId
    price: int
    category: str = ""

    @property
    def sku(self):
        return self.id[0]


@dataclass(frozen=True)
class Cart:
    units: tuple[Unit, ...]
    shipping: int = 0

    def __post_init__(self):
        nonnegative(self.shipping, "shipping")
        if len({u.id for u in self.units}) != len(self.units):
            raise ValueError("duplicate unit IDs")
        for unit in self.units:
            nonnegative(unit.price, "unit price")

    @classmethod
    def from_lines(cls, lines, shipping=0):
        units = []
        seen = set()
        for line in lines:
            if line.sku in seen:
                raise ValueError("combine identical SKU lines before optimization")
            seen.add(line.sku)
            units.extend(Unit((line.sku, i), line.price, line.category)
                         for i in range(1, line.quantity + 1))
        return cls(tuple(sorted(units, key=lambda u: u.id)), shipping)

    @property
    def subtotal(self):
        return sum(u.price for u in self.units)

    @property
    def gross(self):
        return self.subtotal + self.shipping


@dataclass(frozen=True)
class Context:
    customer_id: str = "guest"
    region: str = ""
    segment: str = ""
    coupons: frozenset[str] = field(default_factory=frozenset)
    max_total_discount: int | None = None

    def __post_init__(self):
        if self.max_total_discount is not None:
            nonnegative(self.max_total_discount, "max total discount")


@dataclass(frozen=True)
class Offer:
    id: str
    scope: str                  # items, order, shipping
    kind: str                   # fixed (paise), percent (basis points)
    value: int
    priority: int = 0           # ascending, within scope
    skus: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    regions: tuple[str, ...] = ()
    segments: tuple[str, ...] = ()
    coupon: str | None = None
    required_skus: tuple[tuple[str, int], ...] = ()
    group_size: int = 1         # number of eligible units in one item application
    reward_target: str = "all"  # all or cheapest (one unit)
    min_quantity: int = 0      # eligible units in cart
    min_subtotal: int = 0      # eligible subtotal in paise
    threshold_basis: str = "original"
    discount_basis: str = "current"
    max_applications: int = 1
    unit_group: str | None = "product"  # same group cannot reuse qualifying units
    exclusive_group: str | None = None  # one campaign in a group
    incompatible_with: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    max_discount: int | None = None      # cap per application
    max_per_customer: int | None = None  # lifetime application count
    max_total: int | None = None         # global application count
    budget: int | None = None            # global discount budget in paise

    def __post_init__(self):
        if not self.id or self.scope not in ("items", "order", "shipping"):
            raise ValueError("offer ID and supported scope required")
        if self.kind not in ("fixed", "percent"):
            raise ValueError("unsupported reward type")
        nonnegative(self.value, "offer value")
        if self.kind == "percent" and self.value > 10000:
            raise ValueError("percentage must be between 0 and 10000 basis points")
        for name in ("min_quantity", "min_subtotal", "max_applications"):
            nonnegative(getattr(self, name), name)
        for name in ("max_discount", "max_per_customer", "max_total", "budget"):
            value = getattr(self, name)
            if value is not None:
                nonnegative(value, name)
        if self.threshold_basis not in ("original", "current") or self.discount_basis not in ("original", "current"):
            raise ValueError("unknown price basis")
        if type(self.group_size) is not int or self.group_size < 1:
            raise ValueError("group_size must be positive")
        if self.reward_target not in ("all", "cheapest"):
            raise ValueError("unknown reward target")
        if self.scope != "items" and (self.required_skus or self.group_size != 1 or
                                     self.reward_target != "all" or self.max_applications > 1):
            raise ValueError("order/shipping rewards can apply once; item grouping is item-only")
        if len({sku for sku, _ in self.required_skus}) != len(self.required_skus):
            raise ValueError("duplicate required SKU")
        for sku, qty in self.required_skus:
            if not sku or type(qty) is not int or qty < 1:
                raise ValueError("required SKU quantities must be positive")

    def matches(self, unit: Unit):
        return (not self.skus or unit.sku in self.skus) and (
            not self.categories or unit.category in self.categories)

    def active_for(self, context: Context):
        return ((not self.regions or context.region in self.regions)
                and (not self.segments or context.segment in self.segments)
                and (self.coupon is None or self.coupon in context.coupons))


@dataclass(frozen=True)
class Limit:
    """Remaining applications and discount budget at quote time."""
    applications: int | None = None
    budget: int | None = None

    def __post_init__(self):
        if self.applications is not None:
            nonnegative(self.applications, "remaining applications")
        if self.budget is not None:
            nonnegative(self.budget, "remaining budget")


@dataclass(frozen=True)
class AppliedOffer:
    offer_id: str
    units: tuple[UnitId, ...]             # qualifying (not necessarily rewarded) units
    allocations: tuple[tuple[UnitId, int], ...]
    shipping_discount: int = 0

    @property
    def discount(self):
        return sum(amount for _, amount in self.allocations) + self.shipping_discount


@dataclass(frozen=True)
class Quote:
    original_total: int
    payable: int
    line_amounts: tuple[tuple[UnitId, int], ...]
    shipping: int
    applied: tuple[AppliedOffer, ...]

    @property
    def discount(self):
        return self.original_total - self.payable


@dataclass(frozen=True)
class OptimizationResult:
    quote: Quote
    candidates: int
    nodes: int
    pruned: int
    status: str = "OPTIMAL"
