"""Usuarios, sesiones y protección contra fuerza bruta."""
import hashlib
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from ..db import BD

COOKIE = "sesion"
INACTIVA = 7 * 86400     # caduca tras 7 días sin uso
MAXIMA = 30 * 86400      # y siempre a los 30 días
VENTANA = 15 * 60
MAX_POR_IP = 5
MAX_GLOBAL = 50
MIN_CLAVE = 10

_ph = PasswordHasher()  # argon2id con los parámetros recomendados de la librería
_SEÑUELO = _ph.hash(secrets.token_hex(16))


class Bloqueado(Exception):
    pass


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, bd: BD):
        self.bd = bd

    def guardar_usuario(self, usuario: str, clave: str) -> None:
        """Crea el usuario o cambia su contraseña (y cierra sus sesiones)."""
        if not 1 <= len(usuario) <= 64:
            raise ValueError("Nombre de usuario no válido.")
        if len(clave) < MIN_CLAVE:
            raise ValueError(f"La contraseña necesita al menos {MIN_CLAVE} caracteres.")
        h = _ph.hash(clave)
        with self.bd() as c:
            c.execute("INSERT INTO users(usuario, hash) VALUES(?,?) "
                      "ON CONFLICT(usuario) DO UPDATE SET hash=excluded.hash", (usuario, h))
            c.execute("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE usuario=?)", (usuario,))

    def hay_usuarios(self) -> bool:
        with self.bd() as c:
            return c.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def entrar(self, usuario: str, clave: str, ip: str) -> str | None:
        """Devuelve el token de sesión, None si falla, o lanza Bloqueado."""
        ahora = int(time.time())
        with self.bd() as c:
            # Se anota el intento ANTES de comprobar: así las peticiones en paralelo también cuentan
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM login_attempts WHERE fecha<?", (ahora - VENTANA,))
            total, de_ip = c.execute("SELECT count(*), coalesce(sum(ip=?),0) FROM login_attempts", (ip,)).fetchone()
            bloqueado = de_ip >= MAX_POR_IP or total >= MAX_GLOBAL
            if not bloqueado:
                intento = c.execute("INSERT INTO login_attempts(ip, fecha) VALUES(?,?)", (ip, ahora)).lastrowid
            u = c.execute("SELECT id, hash FROM users WHERE usuario=?", (usuario,)).fetchone()
        if bloqueado:
            raise Bloqueado
        try:
            # Con usuario inexistente también se calcula un hash: no se delata por el tiempo
            _ph.verify(u["hash"] if u else _SEÑUELO, clave)
        except (VerifyMismatchError, InvalidHashError):
            return None
        if not u:
            return None
        token = secrets.token_urlsafe(32)
        with self.bd() as c:
            c.execute("DELETE FROM login_attempts WHERE id=? OR ip=?", (intento, ip))
            c.execute("DELETE FROM sessions WHERE vista<? OR creada<?", (ahora - INACTIVA, ahora - MAXIMA))
            c.execute("INSERT INTO sessions VALUES(?,?,?,?)", (_h(token), u["id"], ahora, ahora))
        return token

    def usuario_de(self, token: str | None) -> str | None:
        if not token:
            return None
        ahora = int(time.time())
        with self.bd() as c:
            s = c.execute("SELECT u.usuario, s.vista FROM sessions s JOIN users u ON u.id=s.user_id "
                          "WHERE token_hash=? AND vista>=? AND creada>=?",
                          (_h(token), ahora - INACTIVA, ahora - MAXIMA)).fetchone()
            if s and ahora - s["vista"] > 300:
                c.execute("UPDATE sessions SET vista=? WHERE token_hash=?", (ahora, _h(token)))
        return s["usuario"] if s else None

    def salir(self, token: str | None) -> None:
        if token:
            with self.bd() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))
