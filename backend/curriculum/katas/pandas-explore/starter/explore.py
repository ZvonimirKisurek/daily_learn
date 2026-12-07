"""Kata: load, clean and summarise a table with pandas. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import io  # noqa: F401  (you will need it)

import pandas as pd


def load(csv_text: str) -> pd.DataFrame:
    """Read the CSV, drop rows without price_eur, fill missing rooms with the median, rooms as int, fresh index."""
    raise NotImplementedError


def add_price_per_m2(df: pd.DataFrame) -> pd.DataFrame:
    """A new DataFrame with price_per_m2 = price_eur / area_m2, rounded to 1 decimal."""
    raise NotImplementedError


def city_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Indexed by city: listings, median_price, mean_price_per_m2 (1 decimal); highest median_price first."""
    raise NotImplementedError
