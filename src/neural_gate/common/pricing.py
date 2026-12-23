"""Token cost in rupees, held as whole micro-rupees (millionths) to avoid rounding drift."""

from decimal import ROUND_CEILING, Decimal

from neural_gate.common.core.provider_config import PriceBook, get_price_book

MICRO_PER_INR = 1_000_000


def cost_micro_inr(
    model: str, prompt_tokens: int, completion_tokens: int, book: PriceBook | None = None
) -> int:
    """Cost of a call, rounded up to a whole micro-rupee.

    Prices are USD per million tokens and the result is in millionths of a rupee,
    so the two factors of a million cancel out.
    """
    book = book or get_price_book()
    price = book.models[model]
    usd_millionths = (
        Decimal(str(price.input)) * prompt_tokens + Decimal(str(price.output)) * completion_tokens
    )
    return int((usd_millionths * Decimal(str(book.inr_per_usd))).to_integral_value(ROUND_CEILING))
