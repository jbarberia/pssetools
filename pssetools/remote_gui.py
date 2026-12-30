# coding: latin-1
"""Ventana de pssetools en un proceso propio, conectada a la sesion de PSS/E que la abrio."""
from __future__ import absolute_import
import os
import sys
import threading
from collections import OrderedDict

try:
    import queue
except ImportError:
    import Queue as queue

from . import session
from .main import PSSEAutomationApp, TkMessageBox, tk

STATUS_MS = 1000


class RemoteApp(PSSEAutomationApp):
    def __init__(self, root):
        self.session = session.current
        self.replies = queue.Queue()
        self.cwd = ""
        self.message = ""
        self.closed = False
        super(RemoteApp, self).__init__(root)
        self._drain()

    # ---- pedidos sin congelar la ventana --------------------------------
    def _request(self, done, op, **args):
        """Pide op a PSS/E desde un hilo; done(resultado, error) corre luego en el hilo de Tk."""
        def work():
            try:
                self.replies.put((done, self.session.call(op, **args), None))
            except Exception as e:
                self.replies.put((done, None, e))
        t = threading.Thread(target=work)
        t.daemon = True
        t.start()

    def _drain(self):
        try:
            while True:
                done, result, error = self.replies.get_nowait()
                if isinstance(error, session.Disconnected):
                    self._disconnected()
                done(result, error)
        except queue.Empty:
            pass
        finally:
            self.root.after(50, self._drain)

    def _disconnected(self):
        """No se cierra la ventana: el usuario todavia puede guardar su configuracion."""
        self.closed = True
        self.run_btn.config(state=tk.DISABLED)

    # ---- barra de estado ------------------------------------------------
    def _show_status(self):
        text = "Sin conexion: se cerro la sesion de PSS/E" if self.closed else self.message
        self.cwd_var.set(self.cwd + ("   |   " + text if text else ""))

    def _monitor_cwd(self):
        self._request(self._on_status, "status")

    def _on_status(self, result, error):
        if result:
            if result["cwd"] != self.cwd:
                self.cwd = result["cwd"]
                try:
                    os.chdir(self.cwd)       # las rutas relativas se resuelven igual que en PSS/E
                except OSError:
                    pass
            if result["show"]:
                self.root.deiconify()
                self.root.attributes("-topmost", True)
                self.root.attributes("-topmost", False)
                self.root.focus_force()
        self._show_status()
        if not self.closed:
            self.root.after(STATUS_MS, self._monitor_cwd)

    # ---- lo que la GUI clasica hace en el mismo proceso -------------------
    def _discover_programs(self, test_dir):
        reply = self.session.call("programs")
        return OrderedDict(reply["programs"]), {}, reply["errors"]

    def _enter_workspace(self):
        def done(result, error):
            if error:
                TkMessageBox.showerror("Error", str(error))
        self._request(done, "workspace", workspace=self.state.workspace.to_dict())

    def _execute(self, program_name, parsed_params):
        if self.session.running or self.closed:
            return

        def done(result, error):
            self.session.running = None
            if not self.closed:
                self.run_btn.config(state=tk.NORMAL)
            self.message = "{}: {}".format(program_name, "ERROR - {}".format(error) if error else "terminado")
            self._show_status()

        self.session.running = program_name
        self.message = "Ejecutando {} en PSS/E...".format(program_name)
        self.run_btn.config(state=tk.DISABLED)
        self._show_status()
        self._request(done, "run", program=program_name, params=parsed_params,
                      workspace=self.state.workspace.to_dict())


def _log_output():
    """pythonw no tiene consola: sin esto los errores se perderian."""
    folder = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "pssetools")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    sys.stdout = sys.stderr = open(os.path.join(folder, "gui.log"), "w", 1)


def main():
    _log_output()
    session.connect()
    root = tk.Tk()
    RemoteApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
