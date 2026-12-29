#!/usr/bin/env bash
# Inicia la app en esta terminal. Ctrl+C para detenerla.
cd "$(dirname "$0")/.." && exec .venv/bin/python -m app.main
