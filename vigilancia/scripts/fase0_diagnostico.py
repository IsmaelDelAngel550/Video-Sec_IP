#!/usr/bin/env python3
"""Fase 0: descubre y mide los streams de una cámara IP (solo lectura).

Uso:       python3 fase0_diagnostico.py
Requiere:  sudo apt install ffmpeg     (no usa paquetes de pip)

- Pide la URL de Agent DVR o solo la IP. La contraseña no se muestra ni se guarda.
- Pregunta por ONVIF qué perfiles hay; si no hay ONVIF, prueba rutas RTSP comunes.
- Mide con ffprobe el códec, resolución, fps, bitrate y distancia entre keyframes.
- Prueba 60 s ambos streams a la vez (cortes, FPS mínimos, cuadros dañados) y
  guarda una muestra del principal para que compares la calidad.
- Resume el equipo: CPU, RAM, disco, red, batería y temperatura.
- No cambia ningún ajuste de la cámara. El informe sale SIN credenciales.

Nota: mientras mide, la URL con contraseña es visible para otros usuarios de esta
misma máquina (lista de procesos). La app final evitará esto.
"""
import base64
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

SEGUNDOS = 12
ESTABILIDAD = 60
PUERTOS_RTSP = [554, 8554, 10554, 5554]
PUERTOS_ONVIF = [80, 8899, 8000, 8080, 5000, 6688, 8800, 2020, 1984]
RUTAS = [
    "/live/ch00_0", "/live/ch00_1",                      # V380 y similares
    "/ch0_0.h264", "/ch0_1.h264",                        # Yi modificadas
    "/onvif1", "/onvif2",                                # Yoosee y similares
    "/11", "/12",                                        # Hisilicon genéricas
    "/stream1", "/stream2", "/live/main", "/live/sub",
    "/h264/ch1/main/av_stream", "/h264/ch1/sub/av_stream",
    "/cam/realmonitor?channel=1&subtype=0", "/cam/realmonitor?channel=1&subtype=1",
    "/0/av0", "/0/av1", "/live", "/",
]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ocultar(texto, *secretos):
    """Quita credenciales de cualquier texto antes de mostrarlo."""
    for s in secretos:
        if s:
            for v in {s, quote(s, safe="")}:
                if len(v) >= 3:
                    texto = texto.replace(v, "***")
    texto = re.sub(r"://[^/\s]*@", "://***@", texto)
    return re.sub(r"(?i)(?<![a-z])(user(?:name)?|usr|pass(?:word|wd)?|pwd|token)=[^&\s_]*",
                  r"\1=***", texto)


def abierto(ip, puerto):
    try:
        with socket.create_connection((ip, puerto), timeout=1.5):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- ONVIF
def local(el):
    return el.tag.rsplit("}", 1)[-1]


def buscar(el, nombre):
    return [x for x in el.iter() if local(x) == nombre]


def texto(el, nombre, defecto=""):
    r = buscar(el, nombre)
    return (r[0].text or "").strip() if r else defecto


def soap(url, cuerpo, usuario="", clave="", desfase=dt.timedelta()):
    cab = ""
    if usuario:
        nonce = os.urandom(16)
        creado = (dt.datetime.now(dt.timezone.utc) + desfase).strftime("%Y-%m-%dT%H:%M:%SZ")
        # PasswordDigest de WS-Security: Base64(SHA1(nonce + created + password))
        dig = base64.b64encode(hashlib.sha1(nonce + creado.encode() + clave.encode()).digest()).decode()
        usr = usuario.replace("&", "&amp;").replace("<", "&lt;")
        w = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
        cab = (f'<s:Header><Security xmlns="{w}wssecurity-secext-1.0.xsd" s:mustUnderstand="1">'
               f'<UsernameToken><Username>{usr}</Username>'
               f'<Password Type="{w}username-token-profile-1.0#PasswordDigest">{dig}</Password>'
               f'<Nonce EncodingType="{w}soap-message-security-1.0#Base64Binary">'
               f'{base64.b64encode(nonce).decode()}</Nonce>'
               f'<Created xmlns="{w}wssecurity-utility-1.0.xsd">{creado}</Created>'
               f'</UsernameToken></Security></s:Header>')
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
           f'{cab}<s:Body>{cuerpo}</s:Body></s:Envelope>')
    req = urllib.request.Request(url, xml.encode(),
                                 {"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with OPENER.open(req, timeout=5) as r:
            return ET.fromstring(r.read(1_000_000))
    except urllib.error.HTTPError as e:
        det = e.read(4000).decode("utf-8", "replace")
        if e.code == 401 or "NotAuthorized" in det:
            raise PermissionError("usuario o contraseña ONVIF rechazados") from None
        raise


def onvif(ip, puerto, usuario, clave):
    """Devuelve None si en ese puerto no hay ONVIF."""
    D = 'xmlns="http://www.onvif.org/ver10/device/wsdl"'
    M = 'xmlns="http://www.onvif.org/ver10/media/wsdl"'
    base = f"http://{ip}:{puerto}/onvif/device_service"
    try:
        r = soap(base, f"<GetSystemDateAndTime {D}/>")
    except PermissionError:
        r = None
    except Exception:
        return None
    if r is not None and not buscar(r, "GetSystemDateAndTimeResponse"):
        return None

    desfase = dt.timedelta()
    try:  # muchas cámaras rechazan la clave si su reloj no coincide
        u = buscar(r, "UTCDateTime")[0]
        cam = dt.datetime(*[int(texto(u, k)) for k in ("Year", "Month", "Day", "Hour", "Minute", "Second")],
                          tzinfo=dt.timezone.utc)
        desfase = cam - dt.datetime.now(dt.timezone.utc)
    except Exception:
        pass

    def llamar(url, cuerpo):
        return soap(url, cuerpo, usuario, clave, desfase)

    def misma_ip(xaddr):
        # Nunca enviamos credenciales a un host distinto del que indicó el usuario
        p = urlsplit(xaddr)
        return f"http://{ip}:{p.port or 80}{p.path}"

    info = {"puerto": puerto, "desfase_reloj_s": round(desfase.total_seconds()), "perfiles": []}
    caps = llamar(base, f"<GetCapabilities {D}><Category>All</Category></GetCapabilities>")
    media = next((misma_ip(texto(x, "XAddr")) for x in buscar(caps, "Media") if texto(x, "XAddr")), base)
    info["ptz"] = any(texto(x, "XAddr") for x in buscar(caps, "PTZ"))
    try:
        di = llamar(base, f"<GetDeviceInformation {D}/>")
        info["modelo"] = " ".join(filter(None, (texto(di, k) for k in ("Manufacturer", "Model", "FirmwareVersion"))))
    except Exception:
        pass
    for p in buscar(llamar(media, f"<GetProfiles {M}/>"), "Profiles"):
        token = p.get("token", "")
        t = token.replace("&", "&amp;").replace("<", "&lt;")
        try:
            uri = texto(llamar(media,
                f'<GetStreamUri {M}><StreamSetup>'
                '<Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
                '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol></Transport>'
                f'</StreamSetup><ProfileToken>{t}</ProfileToken></GetStreamUri>'), "Uri")
        except Exception:
            uri = ""
        if uri.startswith("rtsp://"):
            info["perfiles"].append({"token": token, "uri": uri})
    return info


# ---------------------------------------------------------------- medición
def con_credenciales(uri, ip, usuario, clave):
    p = urlsplit(uri)
    cred = f"{quote(usuario, safe='')}:{quote(clave, safe='')}@" if usuario else ""
    return f"rtsp://{cred}{ip}:{p.port or 554}{p.path or '/'}" + (f"?{p.query}" if p.query else "")


def medir(url):
    base = ["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "6000000"]
    try:
        r = subprocess.run(base + [
            "-read_intervals", f"%+{SEGUNDOS}", "-show_entries",
            "stream=index,codec_type,codec_name,profile,width,height:packet=stream_index,pts_time,size,flags",
            "-of", "json", url], capture_output=True, text=True, timeout=SEGUNDOS + 25)
        d = json.loads(r.stdout or "{}")
    except subprocess.TimeoutExpired:
        return {"error": "sin respuesta a tiempo"}
    except json.JSONDecodeError:
        return {"error": "respuesta no válida"}
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video" and s.get("width")), None)
    if not v:
        return {"error": (r.stderr.strip().splitlines() or ["sin video"])[-1]}
    a = next((s["codec_name"] for s in d["streams"] if s.get("codec_type") == "audio" and "codec_name" in s), None)
    pk = [p for p in d.get("packets", []) if p.get("stream_index") == v["index"] and "pts_time" in p]
    out = {"codec": v["codec_name"], "ancho": v["width"], "alto": v["height"], "audio": a}
    if len(pk) > 2:
        ts = [float(p["pts_time"]) for p in pk]
        dur = max(ts) - min(ts)
        if dur > 0:
            out["fps"] = round((len(pk) - 1) / dur, 1)
            out["kbps"] = round(sum(int(p["size"]) for p in pk) * 8 / dur / 1000)
        claves = [float(p["pts_time"]) for p in pk if "K" in p.get("flags", "")]
        if len(claves) > 1:
            out["keyframe_s"] = round((claves[-1] - claves[0]) / (len(claves) - 1), 1)
    return out


def recibir(url, segundos, archivo, res):
    """Copia el stream (sin recodificar) y anota cuándo llega cada cuadro."""
    cmd = ["ffmpeg", "-nostdin", "-v", "warning", "-rtsp_transport", "tcp", "-timeout", "8000000",
           "-i", url, "-map", "0:v:0", "-c", "copy", "-t", str(segundos),
           "-flush_packets", "1", "-f", "framecrc", "pipe:1"]
    if archivo:
        # El primer keyframe puede llegar sin marca de tiempo: se repara, porque
        # descartarlo dejaría el inicio del video gris o dañado
        cmd += ["-map", "0:v:0", "-c", "copy", "-bsf:v",
                "setts=pts='if(eq(PTS,NOPTS),0,PTS)':dts='if(eq(DTS,NOPTS),if(eq(PTS,NOPTS),0,PTS),DTS)'",
                "-t", str(segundos), "-y", str(archivo)]
    llegadas = []
    with tempfile.TemporaryFile("w+") as err:
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True)
        guarda = threading.Timer(segundos + 30, pr.kill)
        guarda.start()
        try:
            for linea in pr.stdout:
                if not linea.startswith("#"):
                    llegadas.append(time.monotonic())
            pr.wait()
        finally:
            guarda.cancel()
            if pr.poll() is None:
                pr.kill()
                pr.wait()
    if len(llegadas) < 10:
        res["error"] = "no llegó video suficiente"
        return
    # Se descartan 3 s: muchas cámaras mandan una ráfaga al conectar
    t0 = llegadas[0] + 3
    ll = [t for t in llegadas if t >= t0]
    if len(ll) < 10:
        res["error"] = "el stream se cortó al empezar"
        return
    dur = ll[-1] - t0
    ventanas = [sum(1 for t in ll if t0 + i * 5 <= t < t0 + i * 5 + 5) / 5 for i in range(int(dur // 5))]
    res.update(segundos=round(llegadas[-1] - llegadas[0]), fps_medio=round(len(ll) / dur, 1),
               fps_min_5s=min(ventanas) if ventanas else None,
               pausa_max_s=round(max(b - a for a, b in zip(ll, ll[1:])), 1),
               cortado=llegadas[-1] - llegadas[0] < segundos * 0.9)


def errores_decodificacion(archivo):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(archivo), "-f", "null", "-"],
                       capture_output=True, text=True, timeout=600)
    return len([x for x in r.stderr.splitlines() if x.strip()])


def equipo(ip):
    """Datos del equipo (solo Linux). Todo es lectura de /proc y /sys."""
    def leer(ruta):
        try:
            return Path(ruta).read_text().strip()
        except OSError:
            return ""
    d = {}
    m = re.search(r"model name\s*:\s*(.+)", leer("/proc/cpuinfo"))
    d["cpu"] = f"{m.group(1) if m else 'desconocida'} ({os.cpu_count()} hilos)"
    m = re.search(r"MemTotal:\s*(\d+)", leer("/proc/meminfo"))
    d["ram_gb"] = round(int(m.group(1)) / 1048576, 1) if m else None
    u = shutil.disk_usage("/")
    d["disco_raiz"] = f"{u.free / 1e9:.0f} GB libres de {u.total / 1e9:.0f} GB"
    try:
        dev = re.search(r"\bdev (\S+)", subprocess.run(["ip", "route", "get", ip], capture_output=True,
                                                      text=True, timeout=5).stdout).group(1)
        wifi = Path(f"/sys/class/net/{dev}/wireless").exists()
        vel = leer(f"/sys/class/net/{dev}/speed")
        d["red"] = f"{dev} ({'WiFi' if wifi else 'cable' + (f' {vel} Mb/s' if vel else '')})"
    except (AttributeError, OSError, subprocess.TimeoutExpired):
        d["red"] = "desconocida"
    for b in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        for k in ("energy", "charge"):
            lleno, dis = leer(b / f"{k}_full"), leer(b / f"{k}_full_design")
            if lleno.isdigit() and dis.isdigit() and int(dis):
                d["bateria"] = f"{b.name}: conserva {100 * int(lleno) // int(dis)}% de su capacidad, {leer(b / 'status')}"
                break
    temps = [int(t) / 1000 for z in Path("/sys/class/thermal").glob("thermal_zone*/temp")
             if (t := leer(z)).isdigit()]
    if temps:
        d["temp_max_c"] = round(max(temps))
    d["vaapi"] = "disponible" if Path("/dev/dri/renderD128").exists() else "no"
    return d


def elegir(streams):
    ok = sorted((s for s in streams if "error" not in s), key=lambda s: (s["ancho"] * s["alto"], s.get("kbps", 0)))
    return (ok[-1], ok[0]) if ok else (None, None)


def recomendar(streams):
    pr, sub = elegir(streams)
    if not pr:
        return ["Ningún stream respondió. Revisa usuario/clave y que RTSP u ONVIF estén activados en la app de la cámara."]
    n = [f"PRINCIPAL (grabar): {pr['url']}  {pr['ancho']}x{pr['alto']} {pr['codec']}"]
    if sub["ancho"] * sub["alto"] < pr["ancho"] * pr["alto"]:
        n.append(f"SUB (detección):    {sub['url']}  {sub['ancho']}x{sub['alto']} {sub['codec']}")
    else:
        n.append("No hay un sub-stream más pequeño: la detección tendría que decodificar el principal (más CPU).")
    if pr["codec"] == "hevc":
        n.append("El principal es H.265: se copia sin pérdida, pero algunos navegadores no lo reproducen. "
                 "Si la app de la cámara permite elegir H.264, compara ambos.")
    elif pr["codec"] != "h264":
        n.append(f"Códec {pr['codec']}: no es H.264; hay que revisar la compatibilidad con MP4 y navegador.")
    if pr["ancho"] * pr["alto"] < 2_500_000:
        n.append("El principal entrega menos de 3 MP: revisa en la app si hay opción HD/máxima.")
    # ~0.05 bits por píxel es un umbral orientativo, no una norma
    if pr.get("fps") and pr.get("kbps"):
        bpp = pr["kbps"] * 1000 / (pr["ancho"] * pr["alto"] * pr["fps"])
        if bpp < 0.05:
            n.append(f"Bitrate bajo para esa resolución ({bpp:.3f} bits/píxel): súbelo en la cámara si lo permite "
                     "(una escena quieta también da un valor bajo).")
    if pr.get("keyframe_s", 0) > 4:
        n.append(f"Un keyframe cada {pr['keyframe_s']} s: el pre-roll podrá ser algo más largo que 5 s.")
    return n


def main():
    if not shutil.which("ffprobe"):
        sys.exit("Falta ffprobe. Instálalo con: sudo apt install ffmpeg")
    ent = input("URL de Agent DVR (rtsp:// u http://) o solo la IP de la cámara: ").strip()
    ent = re.sub(r"^\d+x\d+:(?=\w+://)", "", ent)  # prefijo "640x360:" que añade Agent DVR
    p = urlsplit(ent if "://" in ent else "//" + ent)
    ip = p.hostname
    if not ip:
        sys.exit("No reconozco esa IP o URL.")
    usuario = unquote(p.username or "") or input("Usuario [admin, o '-' si no tiene]: ").strip() or "admin"
    if usuario == "-":
        usuario = clave = ""
    else:
        clave = unquote(p.password) if p.password else getpass.getpass("Contraseña (no se ve al escribir): ")

    def limpio(t):
        return ocultar(str(t), clave)

    print(f"\n== Puertos de {ip}")
    extra = [p.port] if p.port else []
    rtsp = [x for x in dict.fromkeys(PUERTOS_RTSP + (extra if p.scheme == "rtsp" else [])) if abierto(ip, x)]
    web = [x for x in dict.fromkeys((extra if p.scheme != "rtsp" else []) + PUERTOS_ONVIF) if abierto(ip, x)]
    print("   RTSP:", rtsp or "ninguno", "| posibles ONVIF:", web or "ninguno")

    informe = {"onvif": None, "streams": []}
    urls = [con_credenciales(ent, ip, usuario, clave)] if p.scheme == "rtsp" else []

    print("== ONVIF")
    rechazo = False
    for puerto in web:
        try:
            info = onvif(ip, puerto, usuario, clave)
        except PermissionError as e:
            print(f"   Puerto {puerto}: {e}")
            rechazo = True
            break  # no insistimos: algunas cámaras se bloquean
        except Exception as e:
            print(f"   Puerto {puerto}: {limpio(e)}")
            continue
        if info:
            print(f"   Puerto {puerto}: {info.get('modelo') or 'modelo no informado'} | "
                  f"{len(info['perfiles'])} perfiles | PTZ: {'sí' if info['ptz'] else 'no'}")
            urls += [con_credenciales(x["uri"], ip, usuario, clave) for x in info["perfiles"]]
            for x in info["perfiles"]:
                x["uri"] = limpio(x["uri"])
            informe["onvif"] = info
            break
    else:
        print("   No encontrado")

    urls = list(dict.fromkeys(urls))
    completo = bool(informe["onvif"] and len(informe["onvif"]["perfiles"]) > 1)
    if not completo and not rechazo:
        urls += [u for x in rtsp for r in RUTAS
                 if (u := con_credenciales(f"rtsp://{ip}:{x}{r}", ip, usuario, clave)) not in urls]

    print(f"== Midiendo streams (~{SEGUNDOS} s cada uno que responda)")
    real = {}  # URL enmascarada -> URL real, solo en memoria
    for u in urls:
        m = medir(u)
        m["url"] = limpio(u)
        if "error" in m:
            m["error"] = limpio(m["error"])
            print(f"   --  {m['url']}  {m['error']}")
        else:
            print(f"   OK  {m['url']}\n       {m['codec']} {m['ancho']}x{m['alto']}  {m.get('fps', '?')} fps  "
                  f"{m.get('kbps', '?')} kbps  keyframe cada {m.get('keyframe_s', '?')} s  audio: {m['audio'] or 'no'}")
        informe["streams"].append(m)
        real[m["url"]] = u
        if "401" in m.get("error", ""):
            print("   Credenciales RTSP rechazadas: me detengo para no bloquear la cámara.")
            break
        pr, sub = elegir(informe["streams"])
        if not completo and pr and pr["ancho"] * pr["alto"] > sub["ancho"] * sub["alto"]:
            break  # ya hay principal y sub: no hace falta probar más rutas

    base = re.sub(r"[^0-9A-Za-z.]", "_", ip)
    pr, sub = elegir(informe["streams"])
    notas = []
    if pr:
        print(f"== Estabilidad: ambos streams a la vez durante {ESTABILIDAD} s")
        muestra = Path(f"muestra_{base}.mkv") if shutil.disk_usage(".").free > 500_000_000 else None
        pruebas = [("principal", pr, muestra)] + ([("sub", sub, None)] if sub is not pr else [])
        informe["estabilidad"] = {n: {} for n, _, _ in pruebas}
        hilos = [threading.Thread(target=recibir, args=(real[s["url"]], ESTABILIDAD, a, informe["estabilidad"][n]))
                 for n, s, a in pruebas]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        if muestra and muestra.exists() and muestra.stat().st_size < 50_000:
            muestra.unlink()
            notas.append("No se pudo guardar la muestra del principal.")
        elif muestra and muestra.exists():
            try:
                informe["estabilidad"]["principal"]["errores_imagen"] = errores_decodificacion(muestra)
            except subprocess.TimeoutExpired:
                pass
            notas.append(f"Muestra del principal en {muestra}: ábrela y compárala con Agent DVR.")
        elif not muestra:
            notas.append("Menos de 500 MB libres: no se guardó muestra. Libera disco.")
        for n, e in informe["estabilidad"].items():
            if "error" in e:
                print(f"   {n}: {e['error']}")
                notas.append(f"Stream {n} inestable: {e['error']}.")
                continue
            print(f"   {n}: {e['fps_medio']} fps de media, mínimo {e['fps_min_5s']} en 5 s, "
                  f"pausa máxima {e['pausa_max_s']} s, errores de imagen: {e.get('errores_imagen', 'no medido')}")
            if e["cortado"]:
                notas.append(f"El stream {n} se cortó antes de {ESTABILIDAD} s.")
            if e["fps_medio"] < 19.5:
                notas.append(f"El stream {n} entrega {e['fps_medio']} fps: ninguna app puede llegar a 20 reales "
                             "si la cámara no los envía.")
            if e["pausa_max_s"] > 2:
                notas.append(f"El stream {n} se detuvo {e['pausa_max_s']} s: apunta a WiFi débil o cámara saturada.")
            if e.get("errores_imagen"):
                notas.append(f"{e['errores_imagen']} avisos de imagen dañada en el {n}: relacionados con la pantalla gris.")

    if sys.platform.startswith("linux"):
        print("== Equipo")
        informe["equipo"] = equipo(ip)
        for k, v in informe["equipo"].items():
            print(f"   {k}: {v}")

    informe["conclusion"] = recomendar(informe["streams"]) + notas
    print("\n== Conclusión")
    for linea in informe["conclusion"]:
        print("   -", linea)
    nombre = f"informe_{base}.json"
    with open(nombre, "w", encoding="utf-8") as f:
        json.dump(informe, f, ensure_ascii=False, indent=2)
    print(f"\nInforme sin credenciales guardado en {nombre}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelado.")
