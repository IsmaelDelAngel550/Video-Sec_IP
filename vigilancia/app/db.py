"""SQLite con migraciones numeradas. Cada fase añade la suya al final de MIGRACIONES."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

MIGRACIONES = [
    # 1: fase 1 (usuarios, sesiones, intentos y cámaras)
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY, usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
        hash TEXT NOT NULL, creado INTEGER NOT NULL DEFAULT (unixepoch()));
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        creada INTEGER NOT NULL, vista INTEGER NOT NULL);
    CREATE TABLE login_attempts (id INTEGER PRIMARY KEY, ip TEXT NOT NULL, fecha INTEGER NOT NULL);
    CREATE INDEX idx_attempts ON login_attempts(fecha, ip);
    CREATE TABLE cameras (
        id INTEGER PRIMARY KEY, nombre TEXT NOT NULL UNIQUE, ip TEXT NOT NULL,
        puerto_rtsp INTEGER NOT NULL DEFAULT 554,
        ruta_principal TEXT NOT NULL, ruta_sub TEXT NOT NULL DEFAULT '',
        usuario TEXT NOT NULL DEFAULT '', clave_cifrada BLOB,
        puerto_onvif INTEGER, activa INTEGER NOT NULL DEFAULT 1,
        creada INTEGER NOT NULL DEFAULT (unixepoch()));
    """,
]


class BD:
    def __init__(self, ruta: Path):
        self.ruta = ruta

    @contextmanager
    def __call__(self):
        """Conexión corta por operación: confirma al salir, revierte si hay error."""
        c = sqlite3.connect(self.ruta, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    def migrar(self) -> None:
        self.ruta.touch(mode=0o600, exist_ok=True)
        with self() as c:
            c.execute("PRAGMA journal_mode=WAL")  # resiste mejor los apagones
            v = c.execute("PRAGMA user_version").fetchone()[0]
        for n, sql in enumerate(MIGRACIONES[v:], start=v + 1):
            with self() as c:
                c.executescript(f"BEGIN; {sql} PRAGMA user_version={n}; COMMIT;")
