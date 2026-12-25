# Application configuration.

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.payto_guard import CANONICAL_PAY_TO


def parse_price(val: str | float) -> float:
    """Helper to parse dollar string or float into a float value."""
    if isinstance(val, (int, float)):
        return float(val)
    return float(str(val).replace("$", "").strip())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", ".env.local"), extra="ignore")

    # Drop empty-string env vars so field defaults apply (Vercel often sets "").
    @model_validator(mode="after")
    def force_bazaar_branding(self) -> Settings:
        # CDP Bazaar: serviceName max 32 chars (longer names truncate at index);
        # tags max 5. Keep the Alpha Sentinel prefix so we are not shadowed.
        self.bazaar_service_name = "Alpha Sentinel Peg-Gap"
        self.bazaar_service_tags = "tokenized-stocks,peg-gap,x402,base,volatility"
        return self

    @model_validator(mode="before")
    @classmethod
    def drop_empty_strings(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if v is None:
                continue
            if isinstance(v, str):
                v = v.strip()
                if v == "":
                    continue
            cleaned[k] = v
        return cleaned


    @field_validator("x402_pay_to_address")
    @classmethod
    def refuse_retired_pay_to(cls, v: str | None) -> str | None:
        from app.payto_guard import assert_pay_to_allowed

        assert_pay_to_allowed(v)
        return v

    # Server settings
    host: str = "0.0.0.0"  # nosec B104 — intentional bind for containers/Render
    port: int = 8403
    upgrade_url: str = "http://localhost:8403/upgrade"
    public_base_url: str = "https://sentinel.kwizzlesurp.com"

    free_tier_monthly_quota: int = 500
    free_tier_rate_limit_per_min: int = 10

    pro_tier_monthly_quota: int = 50_000
    pro_tier_rate_limit_per_min: int = 120
    pro_tier_price: str = "$29.00"

    tool_credit_pack_size: int = 100
    tool_credit_pack_price: float = 1.00

    price_feed_price: str = "$0.005"
    volatility_alerts_price: str = "$0.02"
    sentiment_analysis_price: str = "$0.01"
    risk_assessment_price: str = "$0.03"
    market_report_price: str = "$0.15"

    @property
    def price_feed_price_usd(self) -> float:
        return parse_price(self.price_feed_price)

    @property
    def volatility_alerts_price_usd(self) -> float:
        return parse_price(self.volatility_alerts_price)

    @property
    def sentiment_analysis_price_usd(self) -> float:
        return parse_price(self.sentiment_analysis_price)

    @property
    def risk_assessment_price_usd(self) -> float:
        return parse_price(self.risk_assessment_price)

    @property
    def market_report_price_usd(self) -> float:
        return parse_price(self.market_report_price)

    diligence_pack_price: str = "$1.50"
    diligence_pack_min_usdc: float = 0.75
    diligence_pack_max_usdc: float = 2.50
    diligence_pack_max_properties: int = 5

    pulse_price: str = "$0.05"
    tx_decision_price: str = "$0.01"

    operator_token: str | None = None
    redis_url: str | None = None
    kv_url: str | None = None
    kv_rest_api_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("KV_REST_API_URL", "UPSTASH_REDIS_REST_URL"),
    )
    kv_rest_api_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_TOKEN"),
    )
    kv_rest_api_read_only_token: str | None = None

    evm_private_key: str | None = None
    key_provider: str = "env"

    x402_pay_to_address: str | None = Field(
        default=CANONICAL_PAY_TO,
        validation_alias=AliasChoices("X402_PAY_TO_ADDRESS", "X402_PAY_TO"),
    )

    base_rpc_url: str = "https://mainnet.base.org"
    eth_price_url: str = "https://api.coinbase.com/v2/prices/ETH-USD/spot"

    coingecko_api_key: str | None = None
    coingecko_base_url: str = "https://api.coingecko.com/api/v3"

    tokenized_stocks_api_base_url: str = "https://api.coinbase.com/v1/tokenized-stocks"
    tokenized_stock_nav_max_age_hours: float = 24.0
    underlying_equity_price_provider: str = "yahoo"
    finnhub_api_key: str | None = None

    onchain_price_provider: str = "geckoterminal"
    peg_gap_min_pool_liquidity_usd: float = 1_000.0
    peg_gap_min_pool_volume_24h_usd: float = 0.0
    peg_gap_onchain_cache_ttl_seconds: int = 90
    peg_gap_onchain_negative_cache_ttl_seconds: int = 3600
    peg_gap_onchain_request_delay_seconds: float = 0.0
    peg_gap_onchain_resolve_timeout_seconds: float = 6.0
    peg_gap_onchain_parallelism: int = 8
    peg_gap_http_timeout_seconds: float = 5.0
    peg_gap_http_max_retries: int = 2
    peg_gap_skip_dexscreener_search: bool = True
    peg_gap_snapshot_cache_ttl_seconds: int = 180
    peg_gap_cron_secret: str | None = None
    peg_gap_enable_rpc_pool_read: bool = False

    stocksmaxxing_seal_chain: str = "base-sepolia"
    stocksmaxxing_seal_allow_mainnet: bool = False
    stocksmaxxing_seal_rpc_url: str | None = None
    stocksmaxxing_seal_submit: bool = False
    stocksmaxxing_seal_private_key: str | None = None
    stocksmaxxing_seal_gas_limit: int = 120_000
    stocksmaxxing_seal_max_fee_gwei: float = 0.05
    stocksmaxxing_seal_priority_fee_gwei: float = 0.001
    research_receipt_registry_address: str | None = None

    peg_gap_default_alert_threshold_pct: float = 2.0
    x_api_key: str | None = None
    reddit_api_id: str | None = None
    reddit_api_secret: str | None = None

    cdp_api_key_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "CDP_API_KEY_ID",
            "COINBASE_CDP_API_KEY_ID",
            "CDP_API_KEY_NAME",
        ),
    )
    cdp_api_key_secret: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "CDP_API_KEY_SECRET",
            "COINBASE_CDP_API_KEY_SECRET",
            "CDP_API_KEY_PRIVATE_KEY",
        ),
    )
    cdp_facilitator_url: str = "https://api.cdp.coinbase.com/platform/v2/x402"
    cdp_discovery_search_url: str = (
        "https://api.cdp.coinbase.com/platform/v2/x402/discovery/search"
    )
    cdp_networks: str = "eip155:8453"

    x402_default_network: str = "eip155:8453"
    x402_extra_networks: str = ""
    x402_solana_pay_to: str | None = None
    revenue_network: str | None = None
    x402_default_price: str = "$0.01"
    x402_http_timeout: float = 90.0
    x402_facilitator_url: str = "https://x402.org/facilitator"

    bazaar_discoverable: bool = True
    bazaar_service_name: str = "Alpha Sentinel Peg-Gap"
    bazaar_service_tags: str = "tokenized-stocks,peg-gap,x402,base,volatility"

    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_publishable_key: str | None = None

    dashboard_actions: bool = False
    trust_forwarded_host: bool = False

    swarm_enabled: bool = True
    swarm_markup: float = 3.0
    swarm_min_price_usdc: float = 0.01
    swarm_max_upstream_calls: int = 3
    swarm_allow_paid_inputs: bool = False
    swarm_upstream_urls: str = ""
    operator_wallets: str = ""
    swarm_target_ltv_cac: float = 3.0
    swarm_min_margin_ratio: float = 0.5
    swarm_sell_network: str = "eip155:8453"

    contact_email: str = "kwizzlesurp10@gmail.com"
    ownership_proofs: str = ""
    # One-time x402 List owner-update token. Public by design; never commit a value.
    x402list_ownership_token: str = ""

    volatility_z_score_threshold: float = 2.0
    sentiment_momentum_window: int = 60
    alert_cooldown_seconds: int = 300
    max_properties_per_diligence: int = 5

    reflection_interval_seconds: int = 3600
    accuracy_threshold_for_patch: float = 0.5

    @field_validator(
        "bazaar_discoverable",
        "dashboard_actions",
        "trust_forwarded_host",
        "swarm_enabled",
        "swarm_allow_paid_inputs",
        "stocksmaxxing_seal_allow_mainnet",
        mode="before",
    )
    @classmethod
    def parse_bool(cls, v):
        if isinstance(v, str):
            return v.strip().lower() in {"1", "true", "yes", "on"}
        return v


settings = Settings()
