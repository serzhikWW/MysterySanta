"""Однократный перенос данных старой версии MysterySanta в пустую PostgreSQL."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from psycopg import sql

from app import app, get_db


TABLES = ("users", "groups", "memberships", "exclusions", "assignments", "messages")


def migrate(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.execute("BEGIN")
        sequences = dict(source.execute("SELECT name, seq FROM sqlite_sequence"))
        db = get_db()
        with db.transaction(), db.cursor() as cursor:
            tables = sql.SQL(", ").join(map(sql.Identifier, TABLES))
            cursor.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(tables))
            for name in TABLES:
                table = sql.Identifier(name)
                cursor.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(table))
                if cursor.fetchone():
                    raise ValueError(f"Целевая таблица {name} уже содержит данные.")

                rows = source.execute(f'SELECT * FROM "{name}"')
                columns = sql.SQL(", ").join(sql.Identifier(col[0]) for col in rows.description)
                with cursor.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(table, columns)) as copy:
                    for row in rows:
                        copy.write_row(row)

                next_id = sequences.get(name, 0) + 1
                cursor.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN id RESTART WITH {}").format(
                    table, sql.Literal(next_id)
                ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite_file", type=Path)
    args = parser.parse_args()
    with app.app_context():
        migrate(args.sqlite_file)
    print("Перенос завершён.")
