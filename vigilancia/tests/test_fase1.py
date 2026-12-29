import json
import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.cameras.servicio import normalizar_ruta, url_rtsp
from app.config import RAIZ, Config
from app.main import crear_app, es_local
from app.security.ocultar import ocultar

from .conftest import CLAVE, USUARIO

ORIGEN = {"origin": "http://testserver"}
CODECS = "avc1.640029,avc1.64002A,avc1.640033"


@pytest.fixture
def cfg(tmp_path):
    return Config(datos=tmp_path / "d", runtime=tmp_path / "r", go2rtc=RAIZ / "bin/go2rtc", puerto_rtsp=18700)


@pytest.fixture
def cli(cfg):
    app = crear_app(cfg)
    app.state.auth.guardar_usuario("ana", "clave-larga-1")
    with TestClient(app, client=("192.168.1.20", 5000), headers=ORIGEN) as c:
        yield c


def entrar(c):
    assert c.post("/api/entrar", json={"usuario": "ana", "clave": "clave-larga-1"}).status_code == 200


def datos(camara, **k):
    return {"nombre": "IZQ", **camara, "ruta_principal": "/live/ch00_0", "ruta_sub": "640x360:rtsp://x/live/ch00_1",
            "usuario": USUARIO, "clave": CLAVE} | k


def test_rutas_y_urls():
    assert normalizar_ruta("640x360:rtsp://192.168.1.69/live/ch00_1") == "/live/ch00_1"
    assert normalizar_ruta("rtsp://admin:a@b@192.168.1.69:554/live/ch00_0?x=1") == "/live/ch00_0?x=1"
    for mala in ("http://x/y", "/a#video=h264", "/a b", "/${HOME}", "exec:ls"):
        if mala == "exec:ls":
            assert normalizar_ruta(mala) == "/exec:ls"  # inofensiva: siempre va tras rtsp://ip
        else:
            with pytest.raises(ValueError):
                normalizar_ruta(mala)
    assert url_rtsp("1.2.3.4", 554, "/l", "admin", "a@*_#$") == "rtsp://admin:a%40%2A_%23%24@1.2.3.4:554/l"


def test_ocultar():
    t = ocultar("fallo rtsp://admin:x%40@1.2.3.4/a y /user=admin&password=zz&c=1")
    assert "x%40" not in t and "zz" not in t and "1.2.3.4" in t


def test_sin_sesion_no_hay_nada(cli):
    assert cli.get("/api/camaras").status_code == 401
    assert cli.post("/api/camaras", json={}).status_code in (401, 422)
    with pytest.raises(WebSocketDisconnect):
        with cli.websocket_connect("/api/camaras/1/vivo") as w:
            w.receive_text()


def test_origen_ajeno_y_red_publica(cli, cfg):
    entrar(cli)
    assert cli.post("/api/salir", headers={"origin": "http://malo.com"}).status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with cli.websocket_connect("/api/camaras/1/vivo", headers={"origin": "http://malo.com"}):
            pass
    fuera = TestClient(cli.app, client=("8.8.8.8", 1))
    assert fuera.get("/").status_code == 403
    assert es_local("192.168.1.5") and es_local("::ffff:10.0.0.1") and not es_local("1.1.1.1")


def test_fuerza_bruta(cli):
    for _ in range(5):
        assert cli.post("/api/entrar", json={"usuario": "ana", "clave": "mala"}).status_code == 401
    # Bloqueado incluso con la contraseña correcta
    assert cli.post("/api/entrar", json={"usuario": "ana", "clave": "clave-larga-1"}).status_code == 429


def test_salir_invalida_la_sesion(cli):
    entrar(cli)
    galleta = cli.cookies.get("sesion")
    cli.post("/api/salir")
    assert cli.get("/api/camaras", cookies={"sesion": galleta}).status_code == 401


def test_la_clave_no_se_filtra(cli, cfg, camara, caplog):
    entrar(cli)
    with caplog.at_level(logging.DEBUG):
        r = cli.post("/api/camaras", json=datos(camara))
    assert r.status_code == 201 and r.json()["tiene_clave"] is True and r.json()["ruta_sub"] == "/live/ch00_1"
    for texto in (r.text, cli.get("/api/camaras").text, caplog.text):
        assert CLAVE not in texto and "Ab%40" not in texto
    crudo = b"".join(p.read_bytes() for p in cfg.datos.glob("vigilancia.db*"))
    assert CLAVE.encode() not in crudo and b"Ab%40" not in crudo
    assert oct((cfg.runtime / "go2rtc.json").stat().st_mode)[-3:] == "600"
    assert oct((cfg.datos / "camaras.key").stat().st_mode)[-3:] == "600"
    # Un dato inválido no devuelve la contraseña en el error
    r = cli.post("/api/camaras", json=datos(camara, ip="8.8.8.8"))
    assert r.status_code == 422 and CLAVE not in r.text and "red local" in r.text


def test_editar_conserva_clave_pero_no_la_envia_a_otra_ip(cli, cfg, camara):
    entrar(cli)
    id_ = cli.post("/api/camaras", json=datos(camara)).json()["id"]
    r = cli.put(f"/api/camaras/{id_}", json=datos(camara, clave=None, nombre="Nueva"))
    assert r.status_code == 200 and r.json()["tiene_clave"]
    assert "Ab%401_cd%2A2E%23%24@" in (cfg.runtime / "go2rtc.json").read_text()
    for metodo, ruta, extra in (("PUT", f"/api/camaras/{id_}", {}), ("POST", "/api/camaras/probar", {"id": id_})):
        r = cli.request(metodo, ruta, json=datos(camara, clave=None, ip="192.168.1.200") | extra)
        assert r.status_code == 409
    assert cli.delete(f"/api/camaras/{id_}").status_code == 200
    assert cli.get("/api/camaras").json() == []


def test_probar(cli, camara):
    entrar(cli)
    r = cli.post("/api/camaras/probar", json=datos(camara)).json()
    assert r["ok"], r
    p, s = r["streams"]["principal"], r["streams"]["sub"]
    assert (p["codec"], p["ancho"], p["alto"]) == ("H.265", 2304, 1296) and 13 < p["fps"] < 17
    assert (s["codec"], s["ancho"]) == ("H.264", 640)
    r = cli.post("/api/camaras/probar", json=datos(camara, clave="incorrecta")).json()
    assert not r["ok"] and "rechazó" in r["mensaje"]
    r = cli.post("/api/camaras/probar", json=datos(camara, ruta_principal="/nada", ruta_sub="")).json()
    assert not r["ok"] and "ruta principal" in r["mensaje"]
    r = cli.post("/api/camaras/probar", json=datos(camara, puerto_rtsp=18601)).json()
    assert not r["ok"] and "No hay respuesta" in r["mensaje"]


def test_vivo(cli, camara):
    entrar(cli)
    id_ = cli.post("/api/camaras", json=datos(camara)).json()["id"]

    def abrir(q, codecs=CODECS):
        with cli.websocket_connect(f"/api/camaras/{id_}/vivo?{q}") as w:
            w.send_text(json.dumps({"codecs": codecs}))
            m = json.loads(w.receive_text())
            return m, (w.receive_bytes() if m["tipo"] == "mse" else b"")

    m, b = abrir("calidad=sub")
    assert "avc1" in m["valor"] and b[4:8] == b"ftyp"
    # El navegador no sabe H.265: avisa, y la versión convertida sí funciona
    m, _ = abrir("calidad=principal")
    assert m == {"tipo": "error", "valor": "codec"}
    m, b = abrir("calidad=principal&compatible=true")
    assert "avc1" in m["valor"] and b[4:8] == b"ftyp"
    m, b = abrir("calidad=principal", CODECS + ",hvc1.1.6.L153.B0")
    assert "hvc1" in m["valor"]


def test_base_de_datos_migrada_una_vez(cfg):
    crear_app(cfg)
    crear_app(cfg)
    with sqlite3.connect(cfg.bd) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 1
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
