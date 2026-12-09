"""Quoting the names and paths that go into SQL."""

import duckdb

from colombia_medicines_catalog.sql import quote_name, quote_text


def test_a_quote_inside_a_name_stays_in_the_name() -> None:
    name = 'odd "name'
    with duckdb.connect() as connection:
        row = connection.execute(f"SELECT 1 AS {quote_name(name)}")
        assert [column[0] for column in row.description] == [name]


def test_a_quote_inside_a_text_stays_in_the_text() -> None:
    text = "C:\\Users\\O'Brien\\data"
    with duckdb.connect() as connection:
        assert connection.execute(f"SELECT {quote_text(text)}").fetchone() == (text,)
