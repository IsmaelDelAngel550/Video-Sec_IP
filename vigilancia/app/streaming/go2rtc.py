"""Arranca y vigila go2rtc. Su API solo existe en un socket Unix privado."""
import asyncio
import ctypes
import json
import logging
import os
import signal
from pathlib import Path

from ..security.ocultar import ocultar

log = logging.getLogger("vigilancia.go2rtc")
_libc = ctypes.CDLL(None)


def _morir_con_el_padre():
    _libc.prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


class Go2rtc:
    def __init__(self, binario: Path, runtime: Path, puerto_rtsp: int, nombre: str = "go2rtc"):
        self.binario, self.puerto_rtsp = binario, puerto_rtsp
        self.config = runtime / f"{nombre}.json"
        self.socket = runtime / f"{nombre}.sock"
        self.errores: list[str] = []  # últimas líneas, ya sin credenciales
        self._proc: asyncio.subprocess.Process | None = None
        self._tarea: asyncio.Task | None = None
        self._streams: dict[str, str] = {}

    def _escribir(self) -> None:
        cfg = {
            # Sin webrtc, hls, homekit, etc.: menos superficie de ataque
            "app": {"modules": ["api", "ws", "rtsp", "mp4", "exec", "ffmpeg"]},
            "api": {"listen": "", "unix_listen": str(self.socket)},
            "rtsp": {"listen": f"127.0.0.1:{self.puerto_rtsp}"},
            "log": {"format": "text", "level": "info"},
            "streams": self._streams,
        }
        tmp = self.config.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump(cfg, f)
        tmp.replace(self.config)

    async def iniciar(self, streams: dict[str, str]) -> None:
        self._streams = streams
        self._escribir()
        self._tarea = asyncio.create_task(self._vigilar())
        await self._esperar_listo()

    async def _esperar_listo(self) -> bool:
        for _ in range(50):
            try:
                _, w = await asyncio.open_unix_connection(str(self.socket))
                w.close()
                return True
            except OSError:
                await asyncio.sleep(0.1)
        log.error("go2rtc no respondió a tiempo")
        return False

    async def _vigilar(self) -> None:
        espera = 1
        while True:
            self.socket.unlink(missing_ok=True)
            inicio = asyncio.get_running_loop().time()
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    str(self.binario), "-config", str(self.config),
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, preexec_fn=_morir_con_el_padre)
                while linea := await self._proc.stdout.readline():
                    t = ocultar(linea.decode("utf-8", "replace").strip())
                    self.errores = (self.errores + [t])[-30:]
                    log.info("%s", t)
                await self._proc.wait()
            except OSError as e:
                log.error("No se pudo ejecutar go2rtc: %s", e)
            if asyncio.get_running_loop().time() - inicio > 60:
                espera = 1
            log.warning("go2rtc terminó; reinicio en %s s", espera)
            await asyncio.sleep(espera)
            espera = min(espera * 2, 30)

    async def detener(self) -> None:
        if self._tarea:
            self._tarea.cancel()
            await asyncio.gather(self._tarea, return_exceptions=True)
            self._tarea = None
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 5)
            except asyncio.TimeoutError:
                self._proc.kill()
                await self._proc.wait()
        self.config.unlink(missing_ok=True)
        self.socket.unlink(missing_ok=True)

    async def aplicar(self, streams: dict[str, str]) -> None:
        """Aplica cambios de cámaras; el vivo se corta ~1 s y el navegador reconecta solo."""
        if streams != self._streams or not self._tarea:
            await self.detener()
            await self.iniciar(streams)
