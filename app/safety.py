"""Hard safety invariant: this process cannot submit an order.

There is no broker client, no exchange trading adapter, and no order route.
`ORDERS_ENABLED` is a constant so reviewers and tests can assert the stance.
"""

ORDERS_ENABLED: bool = False

OBSERVE_RULE_ID = "observe.v1.entry"
BUY_RULE_ID = "buy.v1.ma_golden_cross_15m"
SELL_RULE_ID = "sell.v1.next_day_floating_profit"


def assert_no_order_capability() -> None:
    if ORDERS_ENABLED:
        raise RuntimeError("Order placement must stay disabled in this service.")
