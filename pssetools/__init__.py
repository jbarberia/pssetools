from __future__ import absolute_import

# Parche para entornos embebidos de PSSE donde sys.argv no existe
import sys
if not hasattr(sys, 'argv'):
    sys.argv = ['']

try:
    import tkinter as tk    
except ImportError:
    import Tkinter as tk

from . import programs
from .main import PSSEAutomationApp

def gui(blocking=None):
    """Abre la ventana.

    Dentro de PSS/E corre en un proceso aparte y no bloquea la sesion. Con blocking=True
    (o fuera de PSS/E) usa la forma clasica, en este mismo proceso.
    """
    if blocking is None:
        blocking = True
        if sys.platform == "win32":
            from . import host
            blocking = not host.embedded()
    if not blocking:
        from . import host
        host.start()
        return
    root = tk.Tk()
    app = PSSEAutomationApp(root)
    root.mainloop()

if __name__ == "__main__":
    gui()
