from datetime import datetime

from pydantic import BaseModel, Field, field_validator

TIER_RATES = ("input", "output", "cache_read", "cache_write")


def _check_tiers(value: dict | None) -> dict | None:
    if value is None:
        return None
    if value.get("mode", "jump") != "jump":
        raise ValueError("tiers.mode only accepts 'jump'")
    bands = value.get("bands")
    if not isinstance(bands, list):
        raise ValueError("tiers.bands must be a list")
    seen: list[int] = []
    for band in bands:
        if not isinstance(band, dict):
            raise ValueError("Each tier band must be an object")
        above = band.get("above_tokens")
        if not isinstance(above, int) or isinstance(above, bool) or above <= 0:
            raise ValueError("above_tokens must be a positive integer")
        if seen and above <= seen[-1]:
            raise ValueError("above_tokens must be strictly increasing")
        seen.append(above)
        for key in TIER_RATES:
            rate = band.get(key)
            if rate is not None and rate < 0:
                raise ValueError(f"Tier rate '{key}' must be >= 0")
        unknown = set(band) - {"above_tokens", *TIER_RATES}
        if unknown:
            raise ValueError(f"Unknown tier fields: {sorted(unknown)}")
    return value


def _check_time_windows(value: list[dict] | None) -> list[dict] | None:
    if value is None:
        return None
    ranges = []
    for window in value:
        start, end, mult = window.get("start"), window.get("end"), window.get("multiplier")
        if not (isinstance(start, int) and isinstance(end, int)) or isinstance(start, bool) or isinstance(end, bool):
            raise ValueError("Window start and end must be integers")
        if not (0 <= start <= end <= 1439):
            raise ValueError("Window must satisfy 0 <= start <= end <= 1439")
        if mult is None or mult <= 0:
            raise ValueError("Window multiplier must be > 0")
        ranges.append((start, end))
    ranges.sort()
    for (_, prev_end), (next_start, _) in zip(ranges, ranges[1:]):
        if next_start <= prev_end:
            raise ValueError("Time windows must not overlap")
    return value


class ModelPriceCreate(BaseModel):
    model: str = Field(min_length=1, max_length=64)
    prompt_price: float = Field(0, ge=0, allow_inf_nan=False)
    completion_price: float = Field(0, ge=0, allow_inf_nan=False)
    cached_price: float = Field(0, ge=0, allow_inf_nan=False)
    cache_write_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    request_price: float = Field(0, ge=0, allow_inf_nan=False)
    tiers: dict | None = None
    time_windows: list[dict] | None = None
    currency: str = Field("USD", min_length=1, max_length=8)
    is_active: bool = True

    _validate_tiers = field_validator("tiers")(_check_tiers)
    _validate_windows = field_validator("time_windows")(_check_time_windows)


class ModelPriceBulk(BaseModel):
    items: list[ModelPriceCreate] = Field(min_length=1, max_length=1000)


class ModelPriceUpdate(BaseModel):
    prompt_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    completion_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    cached_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    cache_write_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    request_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    tiers: dict | None = None
    time_windows: list[dict] | None = None
    currency: str | None = Field(None, min_length=1, max_length=8)
    is_active: bool | None = None

    _validate_tiers = field_validator("tiers")(_check_tiers)
    _validate_windows = field_validator("time_windows")(_check_time_windows)


class ModelPriceResponse(BaseModel):
    id: int
    model: str
    prompt_price: float
    completion_price: float
    cached_price: float
    cache_write_price: float
    request_price: float = 0
    tiers: dict | None = None
    time_windows: list[dict] | None = None
    currency: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
