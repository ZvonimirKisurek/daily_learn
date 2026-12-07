"""Kata: load, clean and summarise a table with pandas. Reference solution."""
from __future__ import annotations

import io

import pandas as pd


def load(csv_text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(csv_text)).dropna(subset=["price_eur"])
    df["rooms"] = df["rooms"].fillna(df["rooms"].median()).astype(int)
    return df.reset_index(drop=True)


def add_price_per_m2(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(price_per_m2=(df["price_eur"] / df["area_m2"]).round(1))


def city_summary(df: pd.DataFrame) -> pd.DataFrame:
    out = df.groupby("city").agg(listings=("price_eur", "size"), median_price=("price_eur", "median"),
                                 mean_price_per_m2=("price_per_m2", "mean"))
    out["mean_price_per_m2"] = out["mean_price_per_m2"].round(1)
    return out.sort_values("median_price", ascending=False)
