import ast
from pathlib import Path

from app.safety import ORDERS_ENABLED, assert_no_order_capability

ROOT = Path(__file__).resolve().parents[1] / "app"
FORBIDDEN_MODULES = {
    "easytrader",
    "vnpy",
    "xtquant",
    "tqsdk",
    "ctp",
    "qmt",
    "futu",
    "ib_insync",
}
FORBIDDEN_FUNCTIONS = {
    "place_order",
    "submit_order",
    "send_order",
    "insert_order",
    "create_order",
    "buy_order",
    "sell_order",
    "buy_stock",
    "sell_stock",
}
FORBIDDEN_SNIPPETS = (
    "place_order",
    "submit_order",
    "insert_order",
    "easytrader",
    "xtquant",
    "vnpy",
)


def test_orders_stay_disabled():
    assert ORDERS_ENABLED is False
    assert_no_order_capability()


def test_package_has_no_order_entrypoint():
    files = list(ROOT.rglob("*.py"))
    assert files
    for path in files:
        source = path.read_text(encoding="utf-8")
        lowered = source.lower()
        for snippet in FORBIDDEN_SNIPPETS:
            assert snippet not in lowered, f"{path} contains {snippet}"
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in FORBIDDEN_MODULES
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in FORBIDDEN_MODULES
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name not in FORBIDDEN_FUNCTIONS
