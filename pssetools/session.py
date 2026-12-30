# coding: latin-1
"""Conexion de la ventana (proceso aparte) con la sesion de PSS/E que la abrio."""
from __future__ import absolute_import
import json
import os
import socket
import sys

ENV = "PSSETOOLS_SESSION"

# Session activa. Es None dentro de PSS/E y cuando la GUI corre de la forma clasica.
current = None


class SessionError(Exception):
    """PSS/E contesto con un error."""


class Disconnected(SessionError):
    """PSS/E se cerro o corto la conexion."""


def native(value, encoding=None):
    """En Python 2 pasa unicode a str. Lo que no es ASCII solo se convierte si se da encoding."""
    if sys.version_info[0] > 2:
        return value
    if isinstance(value, dict):
        return dict((native(k, encoding), native(v, encoding)) for k, v in value.items())
    if isinstance(value, list):
        return [native(v, encoding) for v in value]
    if isinstance(value, unicode):  # noqa: F821
        try:
            return value.encode("ascii")
        except UnicodeEncodeError:
            return value.encode(encoding) if encoding else value
    return value


def _to_unicode(value):
    """Python 2: los fuentes estan en utf-8 y los nombres que devuelve psspy, en latin-1."""
    if isinstance(value, dict):
        return dict((_to_unicode(k), _to_unicode(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return [_to_unicode(v) for v in value]
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.decode("latin-1")
    return value


def encode(data):
    if sys.version_info[0] > 2:
        return json.dumps(data, default=str).encode("ascii")
    return json.dumps(_to_unicode(data), default=str)


class Session(object):
    def __init__(self, port, token):
        self.port = port
        self.token = token
        self.running = None      # programa en ejecucion; PSS/E no contesta hasta que termine

    def call(self, op, **args):
        """Ejecuta una operacion en PSS/E y espera el resultado, sin limite de tiempo."""
        payload = encode({"token": self.token, "op": op, "args": args}) + b"\n"
        chunks = []
        try:
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            try:
                s.settimeout(None)
                s.sendall(payload)
                while True:
                    data = s.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
            finally:
                s.close()
        except socket.error as e:
            raise Disconnected("Se perdio la conexion con PSS/E: {}".format(e))
        if not chunks:
            raise Disconnected("PSS/E cerro la conexion sin responder.")
        reply = native(json.loads(b"".join(chunks).decode("ascii")))
        if "error" in reply:
            raise SessionError(reply["error"])
        return reply["result"]

    def call_now(self, op, **args):
        """Para llamadas desde el hilo de la ventana: falla en vez de congelarla mientras corre un programa."""
        if self.running:
            raise SessionError("PSS/E esta ejecutando {}. Espere a que termine.".format(self.running))
        return self.call(op, **args)


class RemotePsspy(object):
    """Ocupa el lugar de psspy en el proceso de la ventana: cada llamada se ejecuta en PSS/E."""
    __name__ = "psspy"

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        session = self._session

        def remote(*args, **kwargs):
            return session.call_now("psspy", name=name, args=args, kwargs=kwargs)
        return remote


def connect():
    """Toma los datos de conexion que dejo PSS/E en el entorno e instala el psspy remoto."""
    global current
    data = json.loads(os.environ.pop(ENV))
    current = Session(data["port"], data["token"])
    sys.modules["psspy"] = RemotePsspy(current)
    return current
