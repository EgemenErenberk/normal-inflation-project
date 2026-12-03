from datetime import date

from pydantic import BaseModel, ConfigDict, field_validator

PRICE_FIELDS = (
    "product_key", "product_name", "coicop_code", "price",
    "obs_date", "source", "unit",
)


class PriceRecord(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    product_key: str
    product_name: str
    coicop_code: str
    price: str | float | None
    obs_date: date
    source: str
    unit: str
    currency: str = "TRY"

    @field_validator("product_key", "product_name", "coicop_code", "source")
    @classmethod
    def required_text(cls, value: str) -> str:
        if not value:
            raise ValueError("must not be blank")
        return value
