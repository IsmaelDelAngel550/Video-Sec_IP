"""Quita credenciales de cualquier texto antes de registrarlo o mostrarlo."""
import logging
import re

_URL = re.compile(r"://[^/\s\"']*@")
_PARAM = re.compile(r"(?i)(?<![a-z])(user(?:name)?|usr|pass(?:word|wd)?|pwd|token)=[^&\s_\"']*")


def ocultar(texto: str) -> str:
    return _PARAM.sub(r"\1=***", _URL.sub("://***@", texto))


class FiltroSecretos(logging.Filter):
    def filter(self, r: logging.LogRecord) -> bool:
        r.msg, r.args = ocultar(r.getMessage()), ()
        return True
