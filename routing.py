"""Model choice and cost: the cheapest enabled model that is capable enough and fits the prompt.

The estimate per candidate is routing.cost() of an estimated usage, so ranking and billing share one price
function (O2 cost-routing correction): the long-prompt step (Haiku 5.5 above 100k, a Gemini Pro above its
threshold) and the cache multipliers apply to estimates exactly as they apply to logged calls.
Claude caches the seed and the conversation so far (top-level cache_control): if the conversation's last turn used
the same Claude model, everything before the new message is a cache read and the new message a cache write;
otherwise the whole prompt is a cache write (1.25x). That keeps a conversation on one model unless another is
really cheaper, which also keeps its thinking and cache hits. Gemini and Ollama prompts are priced as plain input
(Gemini's implicit-cache discount is not modelled: [CONFIRM] docs/OPEN_ITEMS.md).
"""
import datetime
import json

import config

CACHE_WRITE = 1.25  # Claude's 5-minute cache write premium
RETIREMENT_WARNING_DAYS = 90


def _unpaid_gemini(m):
    return m["provider"] == "gemini" and not config.GEMINI_PAID_TIER_CONFIRMED


def _usable(m):
    return m["enabled"] and not _unpaid_gemini(m)


def retirement_warnings(today=None, days=RETIREMENT_WARNING_DAYS):
    """One line per enabled model retiring within `days` (or already retired). `today` is injectable for tests."""
    today = today or datetime.date.today()
    warnings = []
    for mid, m in config.MODELS.items():
        if not m["enabled"] or not m.get("retire_after"):
            continue
        left = (datetime.date.fromisoformat(m["retire_after"]) - today).days
        if left <= days:
            when = f"retired on {m['retire_after']}" if left < 0 else f"retires on {m['retire_after']} ({left} days)"
            warnings.append(f"Model {mid} {when}. Replacement: {m.get('replacement') or config.CONFIRM}.")
    return warnings


IMAGE_TOKENS = 1600  # C08: about what a 1568px image costs (Anthropic: width x height / 750)


def _image_free(value):
    """The value with each image block's base64 left out: its length says nothing about its tokens."""
    if isinstance(value, list):
        return [_image_free(v) for v in value]
    if isinstance(value, dict):
        return {"type": "image"} if value.get("type") == "image" else {k: _image_free(v) for k, v in value.items()}
    return value


def estimate_tokens(value):
    # shortcut: ~4 characters per token (Greek is denser); use the providers' token counters if routing misjudges.
    text = json.dumps(_image_free(value), ensure_ascii=False, default=str)
    return len(text) // 4 + text.count('{"type": "image"}') * IMAGE_TOKENS


def max_tokens(model_id):
    """O3 per-request output cap: by the model's tier, else MAX_TOKENS."""
    tier = config.MODELS.get(model_id, {}).get("tier")
    return config.MAX_TOKENS_BY_TIER.get(tier, config.MAX_TOKENS)


def effort(model_id):
    """O3: the effort sent with every Claude call, by tier (EFFORT, if set, overrides). None = API default."""
    tier = config.MODELS.get(model_id, {}).get("tier")
    return config.EFFORT or config.EFFORT_BY_TIER.get(tier) or None


def estimated_usage(model_id, seed_tokens, tail_tokens, last_model=None, new_tokens=0):
    """The usage dict a call would log (see the module docstring). tail_tokens includes the new message,
    new_tokens is its share (0 = unknown: a warm cache then reads the whole prompt)."""
    m = config.MODELS[model_id]
    prompt = seed_tokens + tail_tokens
    usage = {"input_tokens": prompt, "output_tokens": config.EXPECTED_OUTPUT_TOKENS, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "cache_write_5m_tokens": 0}
    if m["provider"] == "anthropic":
        new = min(new_tokens, prompt) if model_id == last_model else prompt
        usage |= {"input_tokens": 0, "cache_read_tokens": prompt - new, "cache_write_tokens": new,
                  "cache_write_5m_tokens": new}
    return usage


def estimated_cost(model_id, seed_tokens, tail_tokens, last_model=None, new_tokens=0):
    return cost(model_id, estimated_usage(model_id, seed_tokens, tail_tokens, last_model, new_tokens))


def _fits(mid, m, seed_tokens, tail_tokens):
    return m["context"] >= seed_tokens + tail_tokens + max_tokens(mid)


def rank(tier, seed_tokens, tail_tokens, last_model=None, max_tier=None, new_tokens=0, vision=False):
    """Model ids, cheapest first: enabled, tier >= `tier` (and <= `max_tier`, the O3 conversation soft cap), a
    context that holds the prompt plus a reply, and (C08 `vision`: this turn carries an image) able to read images."""
    tier = min(tier, max_tier) if max_tier else tier
    fits = [mid for mid, m in config.MODELS.items()
            if _usable(m) and tier <= m["tier"] <= (max_tier or m["tier"]) and _fits(mid, m, seed_tokens, tail_tokens)
            and (m.get("vision") or not vision)]
    ranked = sorted(fits, key=lambda mid: (estimated_cost(mid, seed_tokens, tail_tokens, last_model, new_tokens),
                                           -config.MODELS[mid]["tier"]))
    return ranked or [config.MODEL]


def failover_order(primary, tier, seed_tokens, tail_tokens, last_model=None, max_tier=None, new_tokens=0, vision=False):
    """O2: who takes a turn the primary could not start, by tier equivalence rather than price alone: the primary's
    tier on another model (another provider first), then one tier up, then local models whatever their tier.
    Cheapest first within each step; only enabled models whose context fits and whose tier is <= max_tier."""
    base = config.MODELS.get(primary, {}).get("tier", tier)
    home = config.MODELS.get(primary, {}).get("provider")

    def step(test, same_provider_last=False):
        found = [mid for mid, m in config.MODELS.items()
                 if mid != primary and _usable(m) and _fits(mid, m, seed_tokens, tail_tokens) and test(m)
                 and m["tier"] <= (max_tier or m["tier"]) and (m.get("vision") or not vision)]
        return sorted(found, key=lambda mid: (same_provider_last and config.MODELS[mid]["provider"] == home,
                                              estimated_cost(mid, seed_tokens, tail_tokens, last_model, new_tokens)))

    remote = lambda m: m["provider"] != "ollama"  # noqa: E731
    return (step(lambda m: remote(m) and m["tier"] == base, same_provider_last=True)
            + step(lambda m: remote(m) and m["tier"] == base + 1)
            + step(lambda m: m["provider"] == "ollama"))


def explain(verdict, tier, seed_tokens, tail_tokens, last_model, ranked, max_tier=None, new_tokens=0, vision=False):
    """One line for staff: why ranked[0] answers. verdict: simple | complex | screen off | screen failed | retry."""
    def price(mid):
        warm = " warm cache" if mid == last_model and config.MODELS[mid]["provider"] == "anthropic" else ""
        return f"est. ${estimated_cost(mid, seed_tokens, tail_tokens, last_model, new_tokens):.4f}{warm}"

    head = f"Screen: {verdict} → tier {tier} needed."
    if max_tier and max_tier < tier:
        head += f" Conversation soft cap: tier {max_tier} at most."
    if ranked[0] not in config.MODELS:
        return f"{head} No eligible model; used the main model {ranked[0]}."
    text = f"{head} Chose {ranked[0]} ({price(ranked[0])})"
    others = [f"{mid} ({price(mid)})" for mid in ranked[1:]]
    text += (" over " + ", ".join(others) if others else ", the only eligible model") + "."
    excluded = []
    for mid, m in config.MODELS.items():
        if mid in ranked:
            continue
        if not m["enabled"]:
            excluded.append(f"{mid} (off)")
        elif _unpaid_gemini(m):
            excluded.append(f"{mid} (off: paid tier not confirmed)")
        elif vision and not m.get("vision"):
            excluded.append(f"{mid} (no vision: this turn has an image)")
        elif max_tier and m["tier"] > max_tier:
            excluded.append(f"{mid} (tier {m['tier']} over the conversation cap)")
        elif m["tier"] < min(tier, max_tier or tier):
            excluded.append(f"{mid} (tier {m['tier']})")
        else:
            needed = seed_tokens + tail_tokens + max_tokens(mid)
            excluded.append(f"{mid} (context {m['context'] // 1000}K < needed {needed // 1000}K)")
    return text + (" Not eligible: " + ", ".join(excluded) + "." if excluded else "")


def anthropic_usage(usage):
    """Anthropic SDK usage -> the usage dict we log (input_tokens excludes cache reads and writes).
    output_tokens already includes thinking tokens, which are billed as output."""
    writes = getattr(usage, "cache_creation_input_tokens", 0) or 0
    split = getattr(usage, "cache_creation", None)
    w1h = (getattr(split, "ephemeral_1h_input_tokens", 0) or 0) if split else 0
    w5m = (getattr(split, "ephemeral_5m_input_tokens", 0) or 0) if split else writes  # no split: all 5-minute
    return {"input_tokens": usage.input_tokens or 0, "output_tokens": usage.output_tokens or 0,
            "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_write_tokens": w5m + w1h, "cache_write_5m_tokens": w5m, "cache_write_1h_tokens": w1h,
            "estimated": False}


CACHE_WRITE_1H = 2.0  # Anthropic's 1-hour cache write: 2x base input (pricing page, checked 2026-12-06)
MODIFIERS = {"batch": 0.5}  # multiplies the whole call when usage[name] is true; nothing batches today


def cost(model_id, usage):
    """USD for one call from per-category tokens and today's unit prices (frozen into usage_log when logged).
    A prompt (input + cache reads + cache writes) above the model's long_above bills every category at the
    long rates; cache rates keep their ratio to the input price."""
    m = config.MODELS.get(model_id) or _fallback_prices()
    w1h = usage.get("cache_write_1h_tokens") or 0
    w5m = usage.get("cache_write_5m_tokens", usage["cache_write_tokens"] - w1h) or 0
    prompt = usage["input_tokens"] + usage["cache_read_tokens"] + w5m + w1h
    price_in, price_out = m["price_in"], m["price_out"]
    if m.get("long_above") is not None and prompt > m["long_above"]:
        price_in, price_out = m["price_in_long"], m["price_out_long"]
    read = m["price_cache_read"] * price_in / m["price_in"] if m["price_in"] else m["price_cache_read"]
    total = (usage["input_tokens"] * price_in + usage["output_tokens"] * price_out + usage["cache_read_tokens"] * read
             + w5m * price_in * CACHE_WRITE + w1h * price_in * CACHE_WRITE_1H) / 1e6
    for name, factor in MODIFIERS.items():
        if usage.get(name):
            total *= factor
    return total


def _fallback_prices():
    return config.MODELS[config.MODEL]
