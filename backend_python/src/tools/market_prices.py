import logging

from pydantic import BaseModel, Field
from src.api.perplexity import fetch_market_prices
from src.utils.data_sanitizer import sanitize_input

logger = logging.getLogger(__name__)

class MarketPricesInput(BaseModel):
    """Input schema for get_market_prices tool."""
    model_config = {"extra": "forbid"}
    query: str = Field(
        ...,
        description="Search query for market prices (e.g., 'average cost per square meter for bathroom tiles in Rome')"
    )

async def get_market_prices_wrapper(query: str) -> str:
    """
    Fetch current market prices for renovation materials and services.
    Use this when the user asks about costs, pricing, or market rates.
    """
    try:
        result = await fetch_market_prices(query)

        if not result["success"]:
            return "Unable to fetch market prices at this time. Please try again later."

        # Format the response with citations (sanitize untrusted web text against prompt injection)
        response = sanitize_input(result["content"])
        if result.get("citations"):
            response += "\n\nSources:\n"
            for i, citation in enumerate(result["citations"][:3], 1):  # Limit to 3 sources
                response += f"{i}. {citation}\n"

        return response

    except Exception:
        # Never echo raw exception text to the agent/user (info disclosure).
        logger.error("get_market_prices failed", exc_info=True)
        return "Unable to fetch market prices at this time. Please try again later."

# Tool definition
MARKET_PRICES_TOOL_DEF = {
    "name": "get_market_prices",
    "description": "Fetch current market prices for renovation materials and services using real-time search.",
    "args_schema": MarketPricesInput
}
