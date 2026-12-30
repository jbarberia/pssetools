# coding: latin-1
"""Asistentes con una seleccion simulada del SLD."""
import sys
import types

import pytest

from pssetools.tools.config_wizard import ConfigWizardApp
from pssetools.tools.list_elements import CustomACCCFileGenerator


class Text(object):
    """Lo minimo de tk.Text que usan los asistentes."""
    def __init__(self, text=""):
        self.text = text

    def get(self, *_):
        return self.text + "\n"

    def delete(self, *_):
        self.text = ""

    def insert(self, _, text):
        self.text += text

    def see(self, _):
        pass


class Component(object):
    def __init__(self, map_string):
        self.map_string = map_string

    def IsSelected(self):
        return True

    def GetMapString(self):
        return self.map_string


@pytest.fixture(params=["LI", "LII"])
def line(request, monkeypatch):
    diagram = types.ModuleType("diagram")
    diagram.GetComponents = lambda: [Component(request.param + "    151    152 1")]
    document = types.ModuleType("document")
    document.GetDiagram = lambda: diagram
    slider = types.ModuleType("sliderPy")
    slider.GetActiveDocument = lambda: document
    psspy = types.ModuleType("psspy")
    psspy.brnnam = lambda i, j, c: (0, "")
    psspy.notona = lambda bus: (0, "B{}".format(bus))
    psspy.busdat = lambda bus, what: (0, 500.0)
    monkeypatch.setitem(sys.modules, "sliderPy", slider)
    monkeypatch.setitem(sys.modules, "psspy", psspy)


def generate(cls, method, text=""):
    app = cls.__new__(cls)
    app.sub_number = 0
    widget = Text(text)
    getattr(app, method)(widget)
    return widget.text


@pytest.mark.parametrize("cls, method, expected", [
    (ConfigWizardApp, "create_sub", "BUS 152"),
    (ConfigWizardApp, "create_mon", "MONITOR BRANCH FROM BUS 151 TO BUS 152 CKT 1"),
    (ConfigWizardApp, "create_con", "OPEN BRANCH FROM BUS 151 TO BUS 152 CKT 1"),
    (ConfigWizardApp, "create_chan", "BAT_BRANCH_MVA_CHANNEL -1 -1 -1 151 152 '1'"),
    (CustomACCCFileGenerator, "create_mon", "LII\t152\t151\t1"),
    (CustomACCCFileGenerator, "create_con", "psspy.branch_chng_3(151,152,'1', intgar1=0)"),
])
def test_lineas(line, cls, method, expected):
    assert expected in generate(cls, method)


def test_encabezado_sin_version_de_psse(line):
    new = generate(CustomACCCFileGenerator, "create_con")
    assert "psse34" not in new
    again = generate(CustomACCCFileGenerator, "create_con", "import psse34\n" + new)
    assert "psse34" not in again and again.count("def base()") == 1
