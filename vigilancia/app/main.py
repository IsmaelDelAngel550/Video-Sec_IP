"""Servidor web. Arranque: python -m app.main"""
import ipaddress
import logging
import os
from asyncio import to_thread
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .cameras.prueba import probar
from .cameras.servicio import Camaras, DatosCamara, ErrorCamara, url_rtsp
from .config import Config
from .db import BD
from .security.auth import COOKIE, MAXIMA, Auth, Bloqueado
from .security.cifrado import Cifrador
from .security.ocultar import FiltroSecretos
from .streaming.go2rtc import Go2rtc
from .streaming.proxy import puente

WEB = Path(__file__).parent / "web"
CABECERAS = {
    "Content-Security-Policy": "default-src 'self'; media-src 'self' blob:; img-src 'self' data:; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class Entrada(BaseModel):
    usuario: str = Field(max_length=64)
    clave: str = Field(max_length=200)


class Prueba(DatosCamara):
    id: int | None = None


def es_local(ip: str | None) -> bool:
    try:
        d = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    d = getattr(d, "ipv4_mapped", None) or d
    return d.is_private or d.is_loopback or d.is_link_local


class SoloRedLocal:
    """Rechaza IP públicas y peticiones lanzadas desde otra web (CSRF)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        cab = {k.decode("latin1"): v.decode("latin1") for k, v in scope["headers"]}
        origen = cab.get("origin")
        ws = scope["type"] == "websocket"
        permitido = es_local((scope.get("client") or [None])[0])
        if ws or scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            permitido = permitido and origen is not None and urlsplit(origen).netloc == cab.get("host")
        if permitido:
            async def enviar(m):
                if m["type"] == "http.response.start":
                    m["headers"] = [*m["headers"], *((k.lower().encode(), v.encode()) for k, v in CABECERAS.items())]
                    if not scope["path"].startswith("/estatico/"):
                        m["headers"].append((b"cache-control", b"no-store"))
                    else:
                        m["headers"].append((b"cache-control", b"no-cache"))
                await send(m)
            return await self.app(scope, receive, enviar)
        if ws:
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await JSONResponse({"detail": "Acceso no permitido"}, 403)(scope, receive, send)


def crear_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config()
    cfg.preparar()
    bd = BD(cfg.bd)
    bd.migrar()
    auth = Auth(bd)
    camaras = Camaras(bd, Cifrador(cfg.datos / "camaras.key"))
    go2rtc = Go2rtc(cfg.go2rtc, cfg.runtime, cfg.puerto_rtsp)

    @asynccontextmanager
    async def vida(_):
        await go2rtc.iniciar(camaras.streams())
        yield
        await go2rtc.detener()

    app = FastAPI(title="Vigilancia", lifespan=vida, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth, app.state.go2rtc = auth, go2rtc
    app.add_middleware(SoloRedLocal)

    @app.exception_handler(RequestValidationError)
    async def _validacion(_, e: RequestValidationError):
        # Mensaje corto y SIN devolver lo recibido (podría incluir la contraseña)
        err = e.errors()[0]
        campo = str(err["loc"][-1])
        msg = err["msg"].removeprefix("Value error, ") if err["type"] == "value_error" else f"Revisa el campo «{campo}»."
        return JSONResponse({"detail": msg, "campo": campo}, 422)

    @app.exception_handler(ErrorCamara)
    async def _camara(_, e: ErrorCamara):
        return JSONResponse({"detail": str(e)}, 409)

    def sesion(request: Request) -> str:
        if u := auth.usuario_de(request.cookies.get(COOKIE)):
            return u
        raise HTTPException(401, "Inicia sesión.")

    protegido = [Depends(sesion)]

    # ---------------------------------------------------------- páginas
    @app.get("/")
    def inicio():
        return FileResponse(WEB / "index.html")

    app.mount("/estatico", StaticFiles(directory=WEB / "estatico"))

    # ---------------------------------------------------------- sesión
    @app.post("/api/entrar")
    def entrar(d: Entrada, request: Request, response: Response):
        try:
            token = auth.entrar(d.usuario, d.clave, request.client.host)
        except Bloqueado:
            raise HTTPException(429, "Demasiados intentos. Espera 15 minutos.") from None
        if not token:
            raise HTTPException(401, "Usuario o contraseña incorrectos.")
        response.set_cookie(COOKIE, token, max_age=MAXIMA, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")
        return {"ok": True}

    @app.post("/api/salir")
    def salir(request: Request, response: Response):
        auth.salir(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"ok": True}

    # ---------------------------------------------------------- cámaras
    @app.get("/api/camaras", dependencies=protegido)
    def listar():
        return camaras.listar()

    async def _guardar(d: DatosCamara, id_: int | None) -> dict:
        nuevo = await to_thread(camaras.guardar, d, id_)
        await go2rtc.aplicar(await to_thread(camaras.streams))
        return await to_thread(camaras.obtener, nuevo)

    @app.post("/api/camaras", dependencies=protegido, status_code=201)
    async def crear(d: DatosCamara):
        return await _guardar(d, None)

    @app.put("/api/camaras/{id_}", dependencies=protegido)
    async def editar(id_: int, d: DatosCamara):
        return await _guardar(d, id_)

    @app.delete("/api/camaras/{id_}", dependencies=protegido)
    async def borrar(id_: int):
        if not camaras.borrar(id_):
            raise HTTPException(404, "Esa cámara ya no existe.")
        await go2rtc.aplicar(camaras.streams())
        return {"ok": True}

    @app.post("/api/camaras/probar", dependencies=protegido)
    async def probar_camara(d: Prueba):
        clave = camaras.clave_efectiva(d, d.id) if d.usuario else ""
        urls = {n: url_rtsp(d.ip, d.puerto_rtsp, r, d.usuario, clave)
                for n, r in (("principal", d.ruta_principal), ("sub", d.ruta_sub)) if r}
        return await probar(cfg.go2rtc, cfg.runtime, d.ip, d.puerto_rtsp, urls)

    @app.websocket("/api/camaras/{id_}/vivo")
    async def vivo(ws: WebSocket, id_: int, calidad: str = "sub", compatible: bool = False):
        token = ws.cookies.get(COOKIE)
        cam = camaras.obtener(id_) if auth.usuario_de(token) else None
        if not cam or not cam["activa"] or calidad not in ("sub", "principal"):
            await ws.close(1008)
            return
        if calidad == "sub" and not cam["ruta_sub"]:
            calidad = "principal"
        nombre = f"cam{id_}_{calidad}" + ("_h264" if compatible else "")
        await puente(ws, str(go2rtc.socket), nombre, lambda: auth.usuario_de(token) is not None)

    return app


def configurar_logs() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for h in logging.getLogger().handlers:
        h.addFilter(FiltroSecretos())


def main() -> None:
    os.umask(0o077)
    configurar_logs()
    cfg = Config()
    app = crear_app(cfg)
    if not app.state.auth.hay_usuarios():
        raise SystemExit("Primero crea tu usuario:  .venv/bin/python -m app.cli usuario TU_NOMBRE")
    if not cfg.go2rtc.exists():
        raise SystemExit("Falta go2rtc. Ejecuta: ./scripts/preparar.sh")
    tls = {"ssl_certfile": cfg.tls_cert, "ssl_keyfile": cfg.tls_clave} if cfg.tls_cert else {}
    uvicorn.run(app, host=cfg.host, port=cfg.puerto, proxy_headers=False, server_header=False,
                log_config=None, access_log=False, timeout_graceful_shutdown=3, **tls)


if __name__ == "__main__":
    main()
