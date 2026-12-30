# coding: latin-1
"""Ventana en proceso aparte: el lazo de mensajes de Windows es real; psspy y sliderPy, falsos."""
import ctypes
import os
import sys
import threading
import time
import types
from ctypes import wintypes

import pytest

if sys.platform != "win32":
    pytest.skip("solo Windows", allow_module_level=True)

from pssetools import host, session


def pump(until, timeout=30):
    """Hace de lazo de mensajes de PSS/E hasta que until() sea verdadero."""
    user32 = ctypes.WinDLL("user32")
    msg = wintypes.MSG()
    end = time.time() + timeout
    while not until():
        assert time.time() < end, "tiempo agotado"
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.001)


def in_window(fn):
    """Corre fn como si fuera la ventana (otro hilo) mientras 'PSS/E' atiende mensajes."""
    out = {}

    def work():
        try:
            out["result"] = fn()
        except Exception as e:
            out["error"] = e
    t = threading.Thread(target=work)
    t.start()
    pump(lambda: not t.is_alive())
    if "error" in out:
        raise out["error"]
    return out["result"]


@pytest.fixture
def psse(monkeypatch):
    psspy = types.ModuleType("psspy")
    psspy.main_thread = threading.current_thread()
    psspy.threads = []

    def notona(bus):
        psspy.threads.append(threading.current_thread())
        return 0, "BARRA {}".format(bus)

    def boom():
        raise ValueError("fallo")
    psspy.notona, psspy.boom = notona, boom
    monkeypatch.setitem(sys.modules, "psspy", psspy)
    h = host.Host()
    monkeypatch.setattr(h, "_dialog_open", lambda: False)
    yield h, session.Session(h.server.getsockname()[1], h.token), psspy
    h.close()


def test_psspy_remoto_corre_en_el_hilo_principal(psse):
    _, client, psspy = psse
    remote = session.RemotePsspy(client)
    assert in_window(lambda: remote.notona(151)) == [0, "BARRA 151"]
    assert psspy.threads == [psspy.main_thread]


def test_llamadas_encadenadas_no_esperan_un_tick_cada_una(psse):
    _, client, _ = psse
    remote = session.RemotePsspy(client)
    t0 = time.time()
    in_window(lambda: [remote.notona(i) for i in range(100)])
    assert time.time() - t0 < 100 * host.TICK_MS / 1000.0 / 2


def test_errores_y_token(psse):
    _, client, _ = psse
    with pytest.raises(session.SessionError, match="fallo"):
        in_window(session.RemotePsspy(client).boom)
    client.token = "otro"
    with pytest.raises(session.SessionError, match="token"):
        in_window(lambda: client.call("status"))


def test_dialogo_abierto_no_ejecuta(psse, monkeypatch):
    h, client, psspy = psse
    monkeypatch.setattr(h, "_dialog_open", lambda: True)
    with pytest.raises(session.SessionError, match="dialogo"):
        in_window(lambda: session.RemotePsspy(client).notona(1))
    assert psspy.threads == []
    assert in_window(lambda: client.call("status"))["cwd"] == os.getcwd()


def test_run(psse, tmpdir, monkeypatch):
    monkeypatch.chdir(tmpdir)
    h, client, _ = psse
    seen = []

    class Program(object):
        def run(self, params):
            seen.append(params)
            if params["fail"]:
                raise ValueError("caso invalido")
    h.instances = {"x.py": Program()}
    workspace = {"working_dir": ".", "output_dir": str(tmpdir.join("o")), "temp_dir": str(tmpdir.join("t"))}
    in_window(lambda: client.call("run", program="x.py", params={"fail": False}, workspace=workspace))
    assert seen == [{"fail": False}] and tmpdir.join("o").check(dir=True)
    with pytest.raises(session.SessionError, match="caso invalido"):
        in_window(lambda: client.call("run", program="x.py", params={"fail": True}, workspace=workspace))


def test_no_congela_la_ventana_mientras_corre_un_programa(psse):
    _, client, _ = psse
    client.running = "x.py"
    with pytest.raises(session.SessionError, match="x.py"):
        session.RemotePsspy(client).notona(1)


def test_psse_cerrado(psse):
    h, client, _ = psse
    h.server.close()
    with pytest.raises(session.Disconnected):
        client.call("status")


def test_seleccion_remota(psse, monkeypatch):
    from pssetools.utils import sld
    monkeypatch.setattr(sld, "get_selected_map_strings", lambda: iter([["BU", "151"]]))
    assert in_window(lambda: psse[1].call("selection")) == [["BU", "151"]]


def test_acentos(psse):
    """psspy recibe str nativo (en Python 2, bytes) y la ventana recibe texto."""
    _, client, psspy = psse
    got = []
    psspy.case = lambda path: got.append(path) or 0
    in_window(lambda: session.RemotePsspy(client).case(u"C:/a\xf1o/x.sav"))
    assert type(got[0]) is str
    assert (got[0].decode("mbcs") if sys.version_info[0] == 2 else got[0]) == u"C:/a\xf1o/x.sav"

    psspy.notona = lambda bus: (0, u"opci\xf3n".encode("utf-8") if sys.version_info[0] == 2 else u"opci\xf3n")
    assert in_window(lambda: session.RemotePsspy(client).notona(1)) == [0, u"opci\xf3n"]


def test_abre_la_ventana_con_entorno_unicode(psse, monkeypatch):
    """psse34 deja valores unicode en os.environ, que Popen de Python 2 rechaza."""
    h, _, _ = psse
    seen = []
    real = host.subprocess.Popen
    monkeypatch.setattr(host.os, "environ", dict(os.environ, PSSE_X=u"C:/a\xf1o"))
    monkeypatch.setattr(host.subprocess, "Popen",
                        lambda cmd, env: seen.append(env) or real([sys.executable, "-c", ""], env=env))
    h.open_window()
    assert h.window.wait() == 0 and session.ENV in seen[0]
