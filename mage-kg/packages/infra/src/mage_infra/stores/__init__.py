"""SQLite adapters for the core stores.

Writes go through `SqliteDatabase.writer` (`BEGIN IMMEDIATE`); reads through `reader`.
"""
