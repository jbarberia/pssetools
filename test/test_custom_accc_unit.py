# coding: latin-1
from __future__ import unicode_literals

import sys

import pytest

from pssetools.programs.custom_accc import CustomACCCProgram, load_contingencies


def write(tmpdir, text):
    path = tmpdir.join("contingencias_prueba.py")
    path.write(text)
    return str(path)


def test_carga_archivos_con_import_de_otra_version(tmpdir):
    before = set(m for m in sys.modules if m.startswith("psse3"))
    found = load_contingencies(write(tmpdir, "import psse34\nimport psse35\ndef A():\n    pass\ndef _b():\n    pass\n"))
    assert list(found) == ["A"]
    assert set(m for m in sys.modules if m.startswith("psse3")) == before


def test_muestra_el_error_original(tmpdir):
    with pytest.raises(ImportError, match="modulo_inexistente"):
        load_contingencies(write(tmpdir, "import modulo_inexistente\n"))


class FakePsspy(object):
    """Las contingencias que ponen diverge=True dan ierr=0 y solved=1, como PSS/E."""
    def __init__(self):
        self.saved = []
        self.diverge = False

    def psseinit(self):
        pass

    def getdefaultreal(self):
        return 0.0

    def case(self, path):
        self.diverge = False
        return 1 if "roto" in path else 0

    def runlastsolution(self):
        return 0

    def solved(self):
        return 1 if self.diverge else 0

    def save(self, path):
        self.saved.append(path)
        return 0


def test_sigue_si_no_converge_y_no_pisa_archivos(tmpdir, monkeypatch, capsys):
    fake = FakePsspy()
    monkeypatch.setitem(sys.modules, "psspy", fake)
    con = write(tmpdir, """
import psspy
def A():
    "F/S BARRA"
def B():
    "F/S BARRA"
def C():
    "DIVERGE"
    psspy.diverge = True
def D():
    pass
""")
    program = CustomACCCProgram.__new__(CustomACCCProgram)
    program.psspy = fake
    program._run(["roto.sav", "caso.sav"], con, output_dir=str(tmpdir))
    folder = tmpdir.join("caso")
    assert sorted(fake.saved) == [str(folder.join("caso_" + n)) for n in ("D.sav", "F-S BARRA_A.sav", "F-S BARRA_B.sav")]
    out = capsys.readouterr()[0]
    assert "3 casos guardados" in out and "caso - C: no converge" in out and out.count("roto.sav") == 1
