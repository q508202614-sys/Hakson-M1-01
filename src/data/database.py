"""SQLite connection and transaction management for the data layer."""
import argparse
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def _connect(path):
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with closing(_connect(path)) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")


@contextmanager
def _write(path):
    with closing(_connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        yield connection


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database")
    initialize(parser.parse_args().database)

