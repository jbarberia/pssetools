# coding: latin-1
"""Parte que corre DENTRO de la GUI de PSS/E y atiende a la ventana de pssetools.

psspy y sliderPy solo son seguros en el hilo principal, asi que no hay hilos: un timer
de Windows (WM_TIMER) revisa un socket local desde el lazo de mensajes de PSS/E.
Entre pedidos PSS/E queda libre para el usuario.
"""
from __future__ import absolute_import, print_function
import atexit
import binascii
import ctypes
import hmac
import json
import os
import select
import socket
import subprocess
import sys
import time
import traceback
from ctypes import wintypes

from . import session

TICK_MS = 50
BURST = 0.2          # por tick: seguir atendiendo pedidos encadenados hasta este tiempo (s)
LINGER = 0.01        # espera del proximo pedido encadenado (s)
MAX_REQUEST = 4 * 1024 * 1024
DIALOG_OPEN = "PSS/E tiene un dialogo abierto. Cierrelo y vuelva a intentar."

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_TIMERPROC = ctypes.WINFUNCTYPE(None, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, wintypes.DWORD)
_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, _TIMERPROC]
_user32.SetTimer.restype = ctypes.c_size_t
_user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
_user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowEnabled.argtypes = [wintypes.HWND]
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

_host = None


def embedded():
    """True si el proceso es PSS/E y no un python.exe suelto (que no tiene lazo de mensajes)."""
    name = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetModuleFileNameW(None, name, 1024)
    return not os.path.basename(name.value).lower().startswith(("python", "ipython"))


def main_window():
    """Ventana principal de este proceso: la visible, sin duenio, de mayor area."""
    found = []

    def visit(hwnd, _):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid() and _user32.IsWindowVisible(hwnd) and not _user32.GetWindow(hwnd, 4):
            r = wintypes.RECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(r))
            found.append(((r.right - r.left) * (r.bottom - r.top), hwnd))
        return True

    _user32.EnumWindows(_ENUMPROC(visit), 0)
    return max(found)[1] if found else 0


class Host(object):
    def __init__(self):
        self.token = binascii.hexlify(os.urandom(24)).decode("ascii")
        self.window = None         # proceso de la ventana
        self.show = False          # pedirle a la ventana que pase al frente
        self.instances = {}
        self.busy = False
        self.conns = {}            # socket -> bytearray
        self.hwnd = 0
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.server.setblocking(False)
        self._proc = _TIMERPROC(self._tick)      # la referencia evita que lo libere el GC
        self.timer = _user32.SetTimer(None, 0, TICK_MS, self._proc)
        if not self.timer:
            raise ctypes.WinError(ctypes.get_last_error())

    # ---- lazo -----------------------------------------------------------
    def _tick(self, *_):
        if self.busy:              # psspy puede bombear mensajes y reentrar
            return
        self.busy = True
        try:
            end = time.time() + BURST
            wait = 0
            while self._poll(wait) and time.time() < end:
                wait = LINGER
        except Exception:
            traceback.print_exc()
        finally:
            self.busy = False

    def _poll(self, wait):
        ready, _, _ = select.select([self.server] + list(self.conns), [], [], wait)
        for s in ready:
            if s is self.server:
                conn, _ = s.accept()
                conn.setblocking(False)
                self.conns[conn] = bytearray()
                continue
            try:
                data = s.recv(65536)
            except socket.error:
                data = b""
            buf = self.conns[s]
            buf += data
            if not data or len(buf) > MAX_REQUEST:
                self._drop(s)
            elif buf.endswith(b"\n"):
                if not self._abandoned(s):
                    reply = session.encode(self._handle(bytes(buf)))
                    try:
                        s.settimeout(5)
                        s.sendall(reply)
                    except socket.error:
                        pass
                self._drop(s)
        return bool(ready)

    @staticmethod
    def _abandoned(s):
        """La ventana se cerro antes de que PSS/E pudiera atender el pedido."""
        if not select.select([s], [], [], 0)[0]:
            return False
        try:
            return not s.recv(1, socket.MSG_PEEK)
        except socket.error:
            return True

    def _drop(self, s):
        self.conns.pop(s, None)
        s.close()

    def _dialog_open(self):
        if not (self.hwnd and _user32.IsWindow(self.hwnd)):
            self.hwnd = main_window()
        return bool(self.hwnd) and not _user32.IsWindowEnabled(self.hwnd)

    def _handle(self, raw):
        try:
            req = session.native(json.loads(raw.decode("ascii")), "mbcs")   # psspy 34 no acepta unicode
            token = str(req.get("token", "")).encode("ascii", "replace")
            if not hmac.compare_digest(token, self.token.encode("ascii")):
                return {"error": "token invalido"}
            op = req["op"]
            if op not in ("status", "programs") and self._dialog_open():
                return {"error": DIALOG_OPEN}
            return {"result": getattr(self, "op_" + op)(**req.get("args", {}))}
        except Exception as e:
            return {"error": "{}: {}".format(type(e).__name__, e)}

    # ---- operaciones ----------------------------------------------------
    def op_status(self):
        show, self.show = self.show, False
        return {"cwd": os.getcwd(), "show": show}

    def op_programs(self):
        from .programs import discover_programs
        data, self.instances, errors = discover_programs()
        return {"programs": list(data.items()), "errors": errors}   # lista: conserva el orden en Python 2

    def op_workspace(self, workspace):
        from .state import WorkspaceState
        state = WorkspaceState()
        state.from_dict(workspace)
        state.ensure_workspace_exists()

    def op_run(self, program, params, workspace):
        """Igual que la GUI clasica: corre en esta sesion y escribe en la consola de PSS/E."""
        try:
            self.op_workspace(workspace)
            print("\nStarting Execution: " + program)
            self.instances[program].run(params)
            print("Finished Execution: " + program + "\n")
        except (Exception, SystemExit) as e:
            print("Execution Error: {}".format(e))
            raise RuntimeError("{}: {}".format(type(e).__name__, e))

    def op_psspy(self, name, args, kwargs):
        import psspy
        return getattr(psspy, name)(*args, **kwargs)

    def op_selection(self):
        from .utils.sld import get_selected_map_strings
        return list(get_selected_map_strings())

    def op_dfx_files(self, path):
        from .tools.sensibilidad import SensitivityAnalysisApp
        return SensitivityAnalysisApp.read_dfx_input_files(path)

    # ---- ventana --------------------------------------------------------
    def open_window(self):
        if self.window is not None and self.window.poll() is None:
            self.show = True
            return
        prefix = getattr(sys, "base_prefix", sys.prefix)
        exe = os.path.join(prefix, "pythonw.exe")
        if not os.path.exists(exe):
            raise RuntimeError("No encuentro pythonw.exe en {}. Use pssetools.gui(blocking=True).".format(prefix))
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        env["PYTHONPATH"] = str(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env[session.ENV] = str(json.dumps({"port": self.server.getsockname()[1], "token": self.token}))
        if sys.version_info[0] == 2:         # psse34 deja valores unicode y Popen solo admite str
            env = dict((k.encode("mbcs") if isinstance(k, unicode) else k,          # noqa: F821
                        v.encode("mbcs") if isinstance(v, unicode) else v)          # noqa: F821
                       for k, v in env.items())
        self.window = subprocess.Popen([exe, "-m", "pssetools.remote_gui"], env=env)

    def close(self):
        _user32.KillTimer(None, self.timer)
        for s in list(self.conns):
            self._drop(s)
        self.server.close()


def start():
    """Abre la ventana sin bloquear PSS/E. Si ya esta abierta, la trae al frente."""
    global _host
    if _host is None:
        _host = Host()
    _host.open_window()


def stop():
    global _host
    if _host is not None:
        _host.close()
        _host = None


atexit.register(stop)
