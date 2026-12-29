"""Cifrado de credenciales de cámaras (Fernet: AES-128-CBC + HMAC-SHA256)."""
import os
from pathlib import Path

from cryptography.fernet import Fernet


class Cifrador:
    def __init__(self, ruta: Path):
        if not ruta.exists():
            fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
                f.flush()
                os.fsync(f.fileno())
        self._f = Fernet(ruta.read_bytes())

    def cifrar(self, texto: str) -> bytes:
        return self._f.encrypt(texto.encode())

    def descifrar(self, dato: bytes | None) -> str:
        return self._f.decrypt(dato).decode() if dato else ""
