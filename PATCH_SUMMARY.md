# alpha-sentinel (a): conversion wiring — proposed diff (NOT applied to prod)

## Bugs found in app/commerce.py
1. `upgrade_to_pro()` unconditionally does `HINCRBY free_active -1` and `HINCRBY pro_active +1`
   with no tier check -> double upgrade or upgrading an already-pro agent drives free_active negative
   and inflates pro_active. No idempotency.
2. `purchase_tool_credits()` is the ONLY place `revenue_today_usd` and `tool_credits_sold` are ever
   incremented; `consume_call()` (the per-call path) does not. So even with routes wired, per-call
   revenue would be 0.
3. `consume_call()` has zero callers, so paid tools never decrement quota at all.
4. No buyer/operator-facing route exists (92-path OpenAPI has none).

## Proposed routes (app/application.py, next to /quota/{agent_id})
- POST /upgrade/{agent_id}          (operator token) -> commerce_layer.upgrade_to_pro(agent_id)
- POST /credits/{agent_id}?n=100    (operator token) -> commerce_layer.purchase_tool_credits(agent_id, n)
  -> returns (remaining, cost)

Both use the same guard as /quota: `_operator_authorized(request)` (401) / ownership (403).

## Required fix in commerce.py before these routes are safe
```python
async def upgrade_to_pro(self, agent_id: str, payment_verified: bool = True):
    if not payment_verified:
        raise ValueError("Payment verification required for upgrade")
    quota = await self.get_quota(agent_id)
    if quota.tier == "pro":
        return quota  # idempotent: no double count
    quota.tier = "pro"
    quota.remaining = self.config.pro_tier_monthly_quota
    quota.limit = self.config.pro_tier_monthly_quota
    quota.rate_limit_per_min = self.config.pro_tier_rate_limit_per_min
    await self._save_quota(quota)
    await redis_cmd("HINCRBY", self.stats_key, "pro_active", 1)
    await redis_cmd("HINCRBY", self.stats_key, "free_active", -1)
    return quota
```
Also add to `consume_call()` a revenue/credit accounting hook (or call it from the paid-tool path
after `finalize_pending_payment`) so `revenue_today_usd` reflects actual usage, not just credit packs.

## Deploy steps
1. Apply commerce.py guard + add the two routes to application.py.
2. Commit/push, redeploy Vercel (production).
3. Set OPERATOR_TOKEN in Vercel env (currently absent; the token in DEPLOYMENT_FIXES.md returns 401).
4. Verify: POST /upgrade/<id> -> tier pro, /api/stats pro_tier_active +1, revenue_today_usd unchanged
   until a call is consumed; POST /credits/<id>?n=100 -> +100 remaining and revenue +$1.00.
