"""Payments: USDC on Base, verified against the chain, priced at cost.

The model costs almost nothing to run; the render costs real time. So the price is
the render, and the Surp libretto is charged at what Surp charges us, which is
under a cent. No card processor, no subscription: one transfer per musical.

A USDC transfer carries no memo, so an order gets a unique amount (the price plus
a few thousandths) and the verifier matches recipient, contract and amount inside
a time window. A transaction can pay for exactly one order.
"""
from __future__ import annotations

import os
import secrets
import time

import httpx

USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
RPC = os.environ.get("BASE_RPC", "https://mainnet.base.org")
# public endpoints rate-limit; a payment check that fails must read as "not yet",
# never as an error the user sees
RPCS = [RPC, "https://base-rpc.publicnode.com", "https://base.llamarpc.com", "https://1rpc.io/base"]
PAY_TO = os.environ.get("PAY_TO", "").strip()
# what a musical costs: the render is the cost, the libretto is rounding error
PRICE_USD = float(os.environ.get("PRICE_USD", "0.25"))
SURP_COST_USD = float(os.environ.get("SURP_COST_USD", "0.01"))
WINDOW = 3600  # an order is payable for an hour

ORDERS: dict[str, dict] = {}


def enabled() -> bool:
    return bool(PAY_TO)


def new_order() -> dict:
    """A unique amount so a transfer can only belong to one order."""
    oid = secrets.token_hex(6)
    cents = round(PRICE_USD + secrets.randbelow(9) / 1000, 3)
    order = {
        "id": oid,
        "price_usd": cents,
        "libretto_usd": SURP_COST_USD,
        "pay_to": PAY_TO,
        "usdc": USDC_BASE,
        "chain": "base",
        "created": time.time(),
        "status": "pending",
        "tx": None,
    }
    ORDERS[oid] = order
    return order


def _rpc(method: str, params: list) -> dict:
    last: Exception | None = None
    for url in RPCS:
        try:
            with httpx.Client(timeout=20) as c:
                r = c.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                r.raise_for_status()
                d = r.json()
            if "error" in d:
                raise RuntimeError(d["error"].get("message", "rpc error"))
            return d.get("result")
        except Exception as e:
            last = e
    raise RuntimeError(f"no base rpc answered: {last}")


def verify(order: dict) -> dict:
    """Look for a USDC transfer to PAY_TO for this order's exact amount."""
    if order["status"] == "paid":
        return order
    if time.time() - order["created"] > WINDOW:
        order["status"] = "expired"
        return order
    try:
        return _look(order)
    except Exception:
        return order  # unreachable chain reads as "not yet", never as a failure


def _look(order: dict) -> dict:
    head = int(_rpc("eth_blockNumber", []), 16)
    frm = hex(max(0, head - 900))  # about 30 minutes of Base blocks
    to_topic = "0x" + "0" * 24 + order["pay_to"].lower().replace("0x", "")
    logs = _rpc("eth_getLogs", [{
        "address": USDC_BASE,
        "fromBlock": frm,
        "toBlock": "latest",
        "topics": [TRANSFER_TOPIC, None, to_topic],
    }]) or []

    want = int(round(order["price_usd"] * 1_000_000))  # USDC has 6 decimals
    for log in logs:
        if len(log.get("topics", [])) < 3:
            continue
        amount = int(log["data"], 16)
        if amount != want:
            continue
        tx = log["transactionHash"]
        if any(o.get("tx") == tx for o in ORDERS.values()):
            continue  # that transfer already paid for another order
        order["status"] = "paid"
        order["tx"] = tx
        order["payer"] = "0x" + log["topics"][1][-40:]
        return order
    return order
