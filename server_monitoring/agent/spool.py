"""On-disk buffer for samples that have not been delivered yet.

Sampling and delivery are decoupled: every sample goes into this SQLite queue first and
leaves it only after the central site acknowledges it. If the site is down, samples
accumulate (bounded) and are delivered in order once it is back.
"""

import os
import sqlite3


class Spool:
	def __init__(self, path: str, max_rows: int = 20000):
		os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
		self.max_rows = max_rows
		self.db = sqlite3.connect(path, timeout=10)
		self.db.execute("PRAGMA journal_mode=WAL")
		self.db.execute("CREATE TABLE IF NOT EXISTS samples (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL)")
		self.db.commit()
		os.chmod(path, 0o600)

	def add(self, payload: str) -> None:
		with self.db:
			self.db.execute("INSERT INTO samples (payload) VALUES (?)", (payload,))
			# Bounded: under a very long outage the oldest samples are dropped first.
			self.db.execute(
				"DELETE FROM samples WHERE id <= (SELECT MAX(id) FROM samples) - ?", (self.max_rows,)
			)

	def peek(self, limit: int) -> list[tuple[int, str]]:
		return self.db.execute("SELECT id, payload FROM samples ORDER BY id LIMIT ?", (limit,)).fetchall()

	def delete(self, ids: list[int]) -> None:
		with self.db:
			self.db.executemany("DELETE FROM samples WHERE id = ?", [(i,) for i in ids])

	def count(self) -> int:
		return self.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]

	def close(self) -> None:
		self.db.close()
