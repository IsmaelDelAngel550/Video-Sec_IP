# Vigilancia (fase 1: vista en vivo)

Debian 12/13. Todo se ejecuta en tu red; nada se envía a internet.

## Preparar

    sudo apt install -y ffmpeg python3-venv curl
    ./scripts/preparar.sh
    .venv/bin/python -m app.cli usuario TU_NOMBRE
    ./scripts/iniciar.sh

Abre http://localhost:8088. Desde otro dispositivo: http://IP-DE-LA-LAPTOP:8088
(la IP sale con `hostname -I`). Si usas UFW, permite solo tu red:

    sudo ufw allow from 192.168.1.0/24 to any port 8088 proto tcp

No abras este puerto en el router.

## Opciones (variables de entorno)

| Variable | Por defecto | Para qué |
|---|---|---|
| VIGILANCIA_PUERTO | 8088 | Puerto web |
| VIGILANCIA_HOST | 0.0.0.0 | `127.0.0.1` = solo esta laptop |
| VIGILANCIA_DATOS | ~/.local/share/vigilancia | Base de datos y clave de cifrado |
| VIGILANCIA_TLS_CERT / _CLAVE | vacío | Activar HTTPS con tu certificado |

## Seguridad: qué protege y qué no

- Las contraseñas de cámaras se cifran en la base. La clave está en `camaras.key` (solo la lee tu
  usuario): no la incluyas en respaldos junto con la base.
- go2rtc necesita las contraseñas en claro; su configuración se guarda en `$XDG_RUNTIME_DIR` (RAM).
- Mientras la app corre, otros usuarios de esta misma laptop podrían abrir el video en
  127.0.0.1:18554. No es accesible desde la red.
- Sin HTTPS, tu contraseña viaja sin cifrar por la red local. HTTPS se automatiza en la fase 5.

## Pruebas

    .venv/bin/pip install pytest httpx && .venv/bin/python -m pytest -q
