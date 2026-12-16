# Draft: operator conversion routes for alpha-sentinel (NOT deployed)

## Problem
`CommerceLayer.upgrade_to_pro()` and `CommerceLayer.purchase_tool_credits()` have no callers.
`commerce_layer` is only used by `/health` (status), `/quota/{agent_id}` (get_quota) and `/stats` (get_stats).
`app/commerce.py` also has unused `stripe_secret_key` / `stripe_webhook_secret` config fields and no Stripe code.
Result: no buyer, agent, or operator can move an agent from free -> pro or buy the $1.00/100-credit pack.
`/api/stats` therefore shows `revenue_today_usd: 0.00` / `tool_credits_sold: 0` even though the pay-to wallet
(`0x0d25A44f74868eCE53B305C97139CF4B62963410`) holds $11.025 USDC.

## Where to add
In `app/application.py`, next to `/quota/{agent_id}` (which already uses `_operator_authorized` and `commerce_layer`).

## Code (insert after the `/quota/{agent_id}` handler)

```python
@api.post("/upgrade/{agent_id}")
async def upgrade_to_pro_route(agent_id: str, request: Request):
    if not _operator_authorized(request):
        raise HTTPException(status_code=401, detail="operator token required")
    quota = await commerce_layer.upgrade_to_pro(agent_id)  # returns QuotaState
    return {"agent_id": agent_id, "tier": quota.tier, "remaining": quota.remaining, "limit": quota.limit}


@api.post("/credits/{agent_id}")
async def purchase_credits_route(agent_id: str, request: Request, num_credits: int = 100):
    if not _operator_authorized(request):
        raise HTTPException(status_code=401, detail="operator token required")
    if num_credits <= 0 or num_credits > 100000:
        raise HTTPException(status_code=400, detail="num_credits must be 1..100000")
    remaining, cost = await commerce_layer.purchase_tool_credits(agent_id, num_credits)
    return {"agent_id": agent_id, "credits": num_credits, "cost_usd": cost, "remaining": remaining}
```

`commerce.py` signatures (verified): `upgrade_to_pro(self, agent_id, payment_verified=True) -> QuotaState`
(returns the quota object; do not unpack) and `purchase_tool_credits(self, agent_id, num_credits=100)
-> tuple[int, float]` (returns `(remaining, cost)`).

## Notes / caveats
- This is an **operator-only** action (no buyer-facing purchase flow). A buyer-facing flow would need a
  checkout (Stripe fields exist in `config.py` but are unused) or an x402 "buy credits" tool.
- `/quota/{agent_id}` currently allows any caller to read their own quota and auto-creates free agents for
  unknown ids; the new routes deliberately require the operator token.
- `revenue_today_usd` / `calls_today` are incremented in `consume_call`, which also has no callers; if you want
  per-call accounting, the paid-tool path should call `consume_call` after `finalize_pending_payment`.
- `/ledger/{spend,revenue}` reads `ledger/*.jsonl` from local disk (gitignored, ephemeral on Vercel), so it
  will stay empty in the serverless deploy; the real revenue signal is the pay-to wallet balance ($11.025 USDC).

## Deployment
`git apply`/commit this to `main`, then redeploy Vercel (production). Keep `OPERATOR_TOKEN` set (current value
is not the one in `DEPLOYMENT_FIXES.md`, which returns 401 — regenerate if needed).
