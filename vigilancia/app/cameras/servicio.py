"""Alta, edición y validación de cámaras. La contraseña nunca sale de aquí hacia la web."""
import ipaddress
import re
import sqlite3
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, Field, field_validator

from ..db import BD
from ..security.cifrado import Cifrador

# Sin '#', '$', '{', espacios ni comillas: tienen significado especial en go2rtc
_RUTA = re.compile(r"/[A-Za-z0-9._~/?=&%:@,+*!;-]*")


class ErrorCamara(Exception):
    pass


def normalizar_ruta(v: str) -> str:
    """Acepta '/live/ch00_0', la URL completa o '640x360:rtsp://...' y devuelve solo la ruta."""
    v = re.sub(r"^\d+x\d+:(?=\w+://)", "", v.strip())
    if not v:
        return ""
    if "://" in v:
        if not v.startswith("rtsp://"):
            raise ValueError("Solo se admiten direcciones rtsp://")
        p = urlsplit(v)
        v = (p.path or "/") + (f"?{p.query}" if p.query else "")
    if not v.startswith("/"):
        v = "/" + v
    if not _RUTA.fullmatch(v) or len(v) > 300:
        raise ValueError("La ruta contiene caracteres no permitidos.")
    return v


class DatosCamara(BaseModel):
    nombre: str = Field(min_length=1, max_length=60)
    ip: str
    puerto_rtsp: int = Field(554, ge=1, le=65535)
    ruta_principal: str
    ruta_sub: str = ""
    usuario: str = Field("", max_length=100)
    clave: str | None = Field(None, max_length=200)  # None o "" = conservar la guardada
    puerto_onvif: int | None = Field(None, ge=1, le=65535)
    activa: bool = True

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, v):
        if not (v := v.strip()):
            raise ValueError("Falta el nombre.")
        return v

    @field_validator("ip")
    @classmethod
    def _ip(cls, v):
        try:
            ip = ipaddress.IPv4Address(v.strip())
        except ValueError:
            raise ValueError("Escribe una IP válida, por ejemplo 192.168.1.69.") from None
        if not ip.is_private or ip.is_unspecified:
            raise ValueError("La cámara debe estar en tu red local.")
        return str(ip)

    @field_validator("ruta_principal", "ruta_sub")
    @classmethod
    def _ruta(cls, v):
        return normalizar_ruta(v)

    @field_validator("ruta_principal")
    @classmethod
    def _obligatoria(cls, v):
        if not v:
            raise ValueError("Falta la ruta del stream principal.")
        return v


def url_rtsp(ip: str, puerto: int, ruta: str, usuario: str, clave: str) -> str:
    # quote con safe="" codifica @, *, :, /, $ y #, que rompen las URL RTSP
    cred = f"{quote(usuario, safe='')}:{quote(clave, safe='')}@" if usuario else ""
    return f"rtsp://{cred}{ip}:{puerto}{ruta}"


class Camaras:
    PUBLICO = "id, nombre, ip, puerto_rtsp, ruta_principal, ruta_sub, usuario, puerto_onvif, activa, " \
              "clave_cifrada IS NOT NULL AS tiene_clave"

    def __init__(self, bd: BD, cifrador: Cifrador):
        self.bd, self.cifrador = bd, cifrador

    @staticmethod
    def _dict(f) -> dict:
        return dict(f) | {"activa": bool(f["activa"]), "tiene_clave": bool(f["tiene_clave"])}

    def listar(self) -> list[dict]:
        with self.bd() as c:
            return [self._dict(f) for f in c.execute(f"SELECT {self.PUBLICO} FROM cameras ORDER BY id")]

    def obtener(self, id_: int) -> dict | None:
        with self.bd() as c:
            f = c.execute(f"SELECT {self.PUBLICO} FROM cameras WHERE id=?", (id_,)).fetchone()
        return self._dict(f) if f else None

    def clave_efectiva(self, d: DatosCamara, id_: int | None) -> str:
        """La escrita o, si se dejó vacía al editar, la guardada."""
        if d.clave or id_ is None:
            return d.clave or ""
        with self.bd() as c:
            f = c.execute("SELECT ip, puerto_rtsp, clave_cifrada FROM cameras WHERE id=?", (id_,)).fetchone()
        if not f:
            raise ErrorCamara("Esa cámara ya no existe.")
        if f["clave_cifrada"] and d.usuario and (f["ip"], f["puerto_rtsp"]) != (d.ip, d.puerto_rtsp):
            # Evita enviar la clave guardada a otro equipo
            raise ErrorCamara("Cambiaste la IP o el puerto: vuelve a escribir la contraseña.")
        return self.cifrador.descifrar(f["clave_cifrada"])

    def guardar(self, d: DatosCamara, id_: int | None = None) -> int:
        clave = self.clave_efectiva(d, id_) if d.usuario else ""
        v = (d.nombre, d.ip, d.puerto_rtsp, d.ruta_principal, d.ruta_sub, d.usuario,
             self.cifrador.cifrar(clave) if clave else None, d.puerto_onvif, d.activa)
        try:
            with self.bd() as c:
                if id_ is None:
                    return c.execute(
                        "INSERT INTO cameras(nombre, ip, puerto_rtsp, ruta_principal, ruta_sub, usuario, "
                        "clave_cifrada, puerto_onvif, activa) VALUES(?,?,?,?,?,?,?,?,?)", v).lastrowid
                n = c.execute("UPDATE cameras SET nombre=?, ip=?, puerto_rtsp=?, ruta_principal=?, ruta_sub=?, "
                              "usuario=?, clave_cifrada=?, puerto_onvif=?, activa=? WHERE id=?", (*v, id_)).rowcount
        except sqlite3.IntegrityError:
            raise ErrorCamara("Ya hay una cámara con ese nombre.") from None
        if not n:
            raise ErrorCamara("Esa cámara ya no existe.")
        return id_

    def borrar(self, id_: int) -> bool:
        with self.bd() as c:
            return c.execute("DELETE FROM cameras WHERE id=?", (id_,)).rowcount > 0

    def streams(self) -> dict[str, str]:
        """Streams para go2rtc. Contiene credenciales: solo para su configuración en RAM."""
        r = {}
        with self.bd() as c:
            for f in c.execute("SELECT * FROM cameras WHERE activa=1 ORDER BY id"):
                clave = self.cifrador.descifrar(f["clave_cifrada"])
                for nombre, ruta in (("principal", f["ruta_principal"]), ("sub", f["ruta_sub"])):
                    if ruta:
                        s = f"cam{f['id']}_{nombre}"
                        r[s] = url_rtsp(f["ip"], f["puerto_rtsp"], ruta, f["usuario"], clave)
                        # Solo se convierte si alguien lo pide (navegador sin H.265)
                        r[f"{s}_h264"] = f"ffmpeg:{s}#video=h264"
        return r
