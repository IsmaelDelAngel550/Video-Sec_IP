"""Rutas y opciones. Todo se puede cambiar con variables de entorno VIGILANCIA_*."""
import os
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _datos() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(os.environ.get("VIGILANCIA_DATOS") or Path(base) / "vigilancia")


def _runtime() -> Path:
    if r := os.environ.get("VIGILANCIA_RUNTIME"):
        return Path(r)
    if (x := os.environ.get("XDG_RUNTIME_DIR")) and os.access(x, os.W_OK):
        return Path(x) / "vigilancia"  # vive en RAM
    return _datos() / "run"


@dataclass
class Config:
    host: str = field(default_factory=lambda: os.environ.get("VIGILANCIA_HOST", "0.0.0.0"))
    puerto: int = field(default_factory=lambda: int(os.environ.get("VIGILANCIA_PUERTO", "8088")))
    datos: Path = field(default_factory=_datos)
    runtime: Path = field(default_factory=_runtime)
    go2rtc: Path = field(default_factory=lambda: Path(os.environ.get("VIGILANCIA_GO2RTC", RAIZ / "bin/go2rtc")))
    puerto_rtsp: int = field(default_factory=lambda: int(os.environ.get("VIGILANCIA_PUERTO_RTSP", "18554")))
    tls_cert: str = field(default_factory=lambda: os.environ.get("VIGILANCIA_TLS_CERT", ""))
    tls_clave: str = field(default_factory=lambda: os.environ.get("VIGILANCIA_TLS_CLAVE", ""))

    @property
    def bd(self) -> Path:
        return self.datos / "vigilancia.db"

    def preparar(self) -> None:
        for d in (self.datos, self.runtime):
            d.mkdir(parents=True, exist_ok=True)
            d.chmod(0o700)
