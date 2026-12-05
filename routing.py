"""Model choice and cost: the cheapest enabled model that is capable enough and fits the prompt.

Cost estimate per candidate = input tokens x input price + EXPECTED_OUTPUT_TOKENS x output price.
Claude caches the seed (knowledge + manual): if the conversation's last turn used the same Claude model
the seed is priced as a cache read, otherwise as a cache write (1.25x). That keeps a conversation on one
model unless another is really cheaper, which also keeps its thinking and cache hits.
"""
import json

import config

CACHE_WRITE = 1.25  # Claude's 5-minute cache write premium


def estimate_tokens(value):
    # shortcut: ~4 characters per token (Greek is denser); use the providers' token counters if routing misjudges.
    return len(json.dumps(value, ensure_ascii=False, default=str)) // 4


def estimated_cost(model_id, seed_tokens, tail_tokens, last_model=None):
    m = config.MODELS[model_id]
    seed_price = m["price_in"]
    if m["provider"] == "anthropic":
        seed_price = m["price_cache_read"] if model_id == last_model else m["price_in"] * CACHE_WRITE
    return (seed_tokens * seed_price + tail_tokens * m["price_in"]
            + config.EXPECTED_OUTPUT_TOKENS * m["price_out"]) / 1e6


def rank(tier, seed_tokens, tail_tokens, last_model=None):
    """Model ids, cheapest first: enabled, tier >= `tier`, and a context that holds the prompt plus a reply."""
    needed = seed_tokens + tail_tokens + config.MAX_TOKENS
    fits = [mid for mid, m in config.MODELS.items()
            if m["enabled"] and m["tier"] >= tier and m["context"] >= needed]
    ranked = sorted(fits, key=lambda mid: (estimated_cost(mid, seed_tokens, tail_tokens, last_model),
                                           -config.MODELS[mid]["tier"]))
    return ranked or [config.MODEL]


def anthropic_usage(usage):
    """Anthropic SDK usage -> the usage dict we log (input_tokens excludes cache reads and writes)."""
    return {"input_tokens": usage.input_tokens or 0, "output_tokens": usage.output_tokens or 0,
            "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_write_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0, "estimated": False}


def cost(model_id, usage):
    """USD for one call, at today's prices (frozen into usage_log when logged)."""
    m = config.MODELS.get(model_id) or _fallback_prices()
    return (usage["input_tokens"] * m["price_in"] + usage["output_tokens"] * m["price_out"]
            + usage["cache_read_tokens"] * m["price_cache_read"]
            + usage["cache_write_tokens"] * m["price_in"] * CACHE_WRITE) / 1e6


def _fallback_prices():
    return config.MODELS[config.MODEL]
