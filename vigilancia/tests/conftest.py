import subprocess
import time

import pytest

from app.config import RAIZ

USUARIO, CLAVE = "admin", "Ab@1_cd*2E#$"  # caracteres que suelen romper URL RTSP


def _video(ruta, tam, codec):
    x = ["-c:v", codec, "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-bf", "0"]
    x += ["-x265-params", "keyint=30:bframes=0:log-level=error"] if codec == "libx265" else ["-g", "30"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={tam}:r=15", "-t", "20",
                    *x, str(ruta)], check=True)


@pytest.fixture(scope="session")
def camara(tmp_path_factory):
    """Cámara simulada con contraseña: principal H.265 2304x1296 y sub H.264 640x360."""
    import json
    import socket
    d = tmp_path_factory.mktemp("camara")
    _video(d / "p.mp4", "2304x1296", "libx265")
    _video(d / "s.mp4", "640x360", "libx264")
    # go2rtc no pide clave a localhost: la cámara simulada escucha en la IP de la red
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    orden = "exec:ffmpeg -re -stream_loop -1 -i {} -c copy -rtsp_transport tcp -f rtsp {{output}}"
    (d / "c.json").write_text(json.dumps({
        "app": {"modules": ["api", "rtsp", "exec"]}, "api": {"listen": ""},
        "rtsp": {"listen": ":18600", "username": USUARIO, "password": CLAVE},
        "streams": {"live/ch00_0": orden.format(d / "p.mp4"), "live/ch00_1": orden.format(d / "s.mp4")}}))
    p = subprocess.Popen([RAIZ / "bin/go2rtc", "-config", d / "c.json"], stdout=subprocess.DEVNULL)
    time.sleep(1)
    yield {"ip": ip, "puerto_rtsp": 18600}
    p.terminate()
    p.wait()
