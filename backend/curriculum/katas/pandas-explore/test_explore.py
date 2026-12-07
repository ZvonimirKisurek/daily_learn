import pandas as pd
from explore import add_price_per_m2, city_summary, load

CSV = """city,rooms,area_m2,price_eur
Zagreb,2,50,150000
Zagreb,,80,240000
Zagreb,3,70,
Split,1,30,120000
Split,2,45,180000
Osijek,3,90,135000
Osijek,4,120,
Osijek,2,60,90000
"""


def test_load_drops_rows_without_price():
    df = load(CSV)
    assert len(df) == 6
    assert df["price_eur"].notna().all()
    assert list(df.index) == list(range(6))


def test_load_fills_missing_rooms_with_the_median_as_int():
    df = load(CSV)
    assert pd.api.types.is_integer_dtype(df["rooms"])
    assert df.loc[1, "rooms"] == 2  # median of the known rooms 2, 1, 2, 3, 2 after dropping rows


def test_add_price_per_m2_returns_a_new_frame():
    df = load(CSV)
    out = add_price_per_m2(df)
    assert "price_per_m2" not in df.columns
    assert out["price_per_m2"].tolist() == [3000.0, 3000.0, 4000.0, 4000.0, 1500.0, 1500.0]


def test_city_summary_columns_and_order():
    s = city_summary(add_price_per_m2(load(CSV)))
    assert list(s.columns) == ["listings", "median_price", "mean_price_per_m2"]
    assert list(s.index) == ["Zagreb", "Split", "Osijek"]


def test_city_summary_values():
    s = city_summary(add_price_per_m2(load(CSV)))
    assert s.loc["Zagreb", "listings"] == 2
    assert s.loc["Split", "median_price"] == 150000
    assert s.loc["Osijek", "mean_price_per_m2"] == 1500.0
