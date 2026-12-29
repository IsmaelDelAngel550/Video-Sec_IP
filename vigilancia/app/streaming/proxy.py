"""Puente WebSocket navegador <-> go2rtc. Solo deja pasar la negociación de MSE."""
import asyncio
import json
import logging

import aiohttp
from fastapi import WebSocket, WebSocketDisconnect

log = logging.getLogger("vigilancia.vivo")


async def puente(ws: WebSocket, socket: str, stream: str, sesion_valida) -> None:
    await ws.accept()
    try:
        pedido = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        codecs = pedido["codecs"]
        if not isinstance(codecs, str) or len(codecs) > 500:
            raise ValueError
    except (ValueError, KeyError, TypeError, asyncio.TimeoutError, WebSocketDisconnect):
        await _cerrar(ws, 1008)
        return
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as http:
            async with http.ws_connect("http://go2rtc/api/ws", params={"src": stream},
                                       max_msg_size=16 << 20, heartbeat=20) as origen:
                await origen.send_json({"type": "mse", "value": codecs})

                async def bajar():
                    async for m in origen:
                        if m.type == aiohttp.WSMsgType.BINARY:
                            await ws.send_bytes(m.data)
                        elif m.type == aiohttp.WSMsgType.TEXT:
                            d = json.loads(m.data)
                            if d.get("type") == "mse":
                                await ws.send_json({"tipo": "mse", "valor": d["value"]})
                            elif d.get("type") == "error":
                                # El texto de go2rtc puede incluir la URL: se resume
                                motivo = "codec" if "codecs not matched" in d["value"] else "conexion"
                                await ws.send_json({"tipo": "error", "valor": motivo})
                                return

                async def escuchar():
                    while True:  # el navegador ya no tiene nada que decir; detecta el cierre
                        await ws.receive()
                        if ws.client_state.name == "DISCONNECTED":
                            return

                async def vigilar_sesion():
                    while await asyncio.to_thread(sesion_valida):
                        await asyncio.sleep(15)

                tareas = [asyncio.create_task(f()) for f in (bajar, escuchar, vigilar_sesion)]
                _, resto = await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
                for t in resto:
                    t.cancel()
                await asyncio.gather(*tareas, return_exceptions=True)
    except (aiohttp.ClientError, OSError) as e:
        log.warning("Vivo %s: %s", stream, type(e).__name__)
    finally:
        await _cerrar(ws, 1000)


async def _cerrar(ws: WebSocket, codigo: int) -> None:
    try:
        await ws.close(codigo)
    except (RuntimeError, WebSocketDisconnect):
        pass  # ya estaba cerrado
