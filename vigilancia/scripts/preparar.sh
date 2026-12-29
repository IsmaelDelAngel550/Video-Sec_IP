#!/usr/bin/env bash
# Prepara la app para ejecutarla desde esta carpeta (no instala servicios; eso es la fase 5).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=1.11.0
case "$(uname -m)" in
  x86_64)  ARQ=amd64; SUMA=74935ae97526ed80380acb4e494f9f9799e7921f2bfd7393d0562df590f2b5ed ;;
  aarch64) ARQ=arm64; SUMA=c0d8a9398ec4e2b2ebf0c3de8b0e86545e2bc29bdd9344a41ecd05866ae063c1 ;;
  *) echo "Procesador no soportado: $(uname -m)" >&2; exit 1 ;;
esac
for c in ffmpeg ffprobe python3 curl; do
  command -v "$c" >/dev/null || { echo "Falta $c. Ejecuta: sudo apt install -y ffmpeg python3-venv curl" >&2; exit 1; }
done
LIBRE=$(df --output=avail -BM . | tail -1 | tr -dc 0-9)
[ "$LIBRE" -ge 500 ] || { echo "Quedan $LIBRE MB libres; se necesitan 500 MB. Libera disco primero." >&2; exit 1; }

echo "1/3 Dependencias de Python"
[ -x .venv/bin/pip ] || python3 -m venv .venv || { echo "Ejecuta: sudo apt install -y python3-venv" >&2; exit 1; }
.venv/bin/pip install --quiet --disable-pip-version-check -r requirements.txt

echo "2/3 go2rtc $VERSION"
if ! bin/go2rtc -version 2>/dev/null | grep -q "version $VERSION"; then
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  curl -fsSL -o "$TMP/g.tgz" "https://github.com/AlexxIT/go2rtc/releases/download/v$VERSION/go2rtc_linux_$ARQ.tar.gz"
  echo "$SUMA  $TMP/g.tgz" | sha256sum -c --quiet   # se detiene si el archivo no es el esperado
  tar xzf "$TMP/g.tgz" -C "$TMP" --no-same-owner
  mkdir -p bin && install -m 755 "$TMP/go2rtc_linux_$ARQ" bin/go2rtc
fi
echo "3/3 Listo. Ahora crea tu usuario:"
echo "    .venv/bin/python -m app.cli usuario TU_NOMBRE"
