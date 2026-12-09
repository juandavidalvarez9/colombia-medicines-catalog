"""Quoting for the SQL that the pipeline writes for DuckDB.

The pipeline builds SQL with file paths and column names in it. These two
functions quote them, so a quote inside a name or a path cannot end the
SQL string early.
"""


def quote_name(name: str) -> str:
    """Quote a column or table name for use in SQL."""
    return '"' + name.replace('"', '""') + '"'


def quote_text(text: str) -> str:
    """Quote a text value, such as a file path, for use in SQL."""
    return "'" + text.replace("'", "''") + "'"
