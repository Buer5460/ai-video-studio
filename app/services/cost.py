from decimal import Decimal, ROUND_HALF_UP

from app.config import Settings
from app.schemas import VideoTaskCreate


MODEL_FACTORS = {
    "doubao-seedance-2-0-260128": Decimal("1.0"),
    "doubao-seedance-2-0-fast-260128": Decimal("0.6"),
    "doubao-seedance-2-0-mini-260615": Decimal("0.4"),
    "doubao-seedance-2-5-260628": Decimal("1.5"),
}
RESOLUTION_FACTORS = {
    "480p": Decimal("0.5"),
    "720p": Decimal("1.0"),
    "1080p": Decimal("2.0"),
    "4k": Decimal("4.0"),
}


def estimate_cost(request: VideoTaskCreate, settings: Settings) -> Decimal:
    model_factor = MODEL_FACTORS.get(request.model, Decimal("1.0"))
    resolution_factor = RESOLUTION_FACTORS[request.resolution]
    amount = (
        settings.base_cost_per_second_cny
        * Decimal(request.duration)
        * model_factor
        * resolution_factor
    )
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
