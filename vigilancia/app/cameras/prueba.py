"""Prueba de conexión: levanta un go2rtc temporal y mide con ffprobe.

ffprobe solo ve una dirección local sin contraseña, así que la clave de la cámara
no aparece en la lista de procesos.
"""
import asyncio
import json
import secrets
import socket
from pathlib import Path

from ..streaming.go2rtc import Go2rtc

_uno = asyncio.Semaphore(1)


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _medir(puerto: int, nombre: str, segundos: int = 5) -> dict | None:
    p = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "10000000",
        "-read_intervals", f"%+{segundos}", "-select_streams", "v:0", "-show_entries",
        "stream=codec_name,width,height:packet=pts_time,size", "-of", "json",
        f"rtsp://127.0.0.1:{puerto}/{nombre}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        salida, _ = await asyncio.wait_for(p.communicate(), segundos + 15)
    except asyncio.TimeoutError:
        return None
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()
    try:
        d = json.loads(salida or b"{}")
        v = next(s for s in d["streams"] if s.get("width"))
    except (ValueError, KeyError, StopIteration):
        return None
    r = {"codec": {"hevc": "H.265", "h264": "H.264"}.get(v["codec_name"], v["codec_name"]),
         "ancho": v["width"], "alto": v["height"], "fps": None, "kbps": None}
    pk = [(float(x["pts_time"]), int(x["size"])) for x in d.get("packets", []) if "pts_time" in x]
    if len(pk) > 5 and (dur := max(t for t, _ in pk) - min(t for t, _ in pk)) > 0:
        r["fps"] = round((len(pk) - 1) / dur, 1)
        r["kbps"] = round(sum(s for _, s in pk) * 8 / dur / 1000)
    return r


async def probar(binario: Path, runtime: Path, ip: str, puerto: int, urls: dict[str, str]) -> dict:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(ip, puerto), 4)
        w.close()
    except (OSError, asyncio.TimeoutError):
        return {"ok": False, "mensaje": f"No hay respuesta en {ip}:{puerto}. Revisa la IP, el puerto y "
                                        "que la cámara esté encendida.", "streams": {}}
    async with _uno:
        local = _puerto_libre()
        g = Go2rtc(binario, runtime, local, f"prueba-{secrets.token_hex(4)}")
        streams, rechazada = {}, False
        try:
            await g.iniciar(urls)
            for nombre in urls:  # de uno en uno: las cámaras baratas aguantan pocas conexiones
                streams[nombre] = await _medir(local, nombre)
                if any("wrong user/pass" in e or "401" in e for e in g.errores):
                    rechazada = True
                    break  # sin insistir: algunas cámaras se bloquean
        finally:
            await g.detener()
    if rechazada:
        m = "La cámara rechazó el usuario o la contraseña."
    elif not streams.get("principal"):
        m = "La cámara responde, pero no hay video en la ruta principal."
    elif "sub" in urls and not streams.get("sub"):
        m = "El stream principal funciona, pero el sub-stream no."
    else:
        m = "Conexión correcta."
    return {"ok": m == "Conexión correcta.", "mensaje": m, "streams": streams}
