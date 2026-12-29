"""Tareas de administración desde la terminal."""
import argparse
import getpass
import sys

from .config import Config
from .db import BD
from .security.auth import Auth


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    s = p.add_subparsers(dest="orden", required=True)
    u = s.add_parser("usuario", help="crea un usuario o cambia su contraseña")
    u.add_argument("nombre")
    a = p.parse_args()
    cfg = Config()
    cfg.preparar()
    bd = BD(cfg.bd)
    bd.migrar()
    clave = getpass.getpass("Contraseña nueva (mínimo 10 caracteres): ")
    if clave != getpass.getpass("Repítela: "):
        sys.exit("No coinciden.")
    try:
        Auth(bd).guardar_usuario(a.nombre, clave)
    except ValueError as e:
        sys.exit(str(e))
    print(f"Usuario «{a.nombre}» listo.")


if __name__ == "__main__":
    main()
