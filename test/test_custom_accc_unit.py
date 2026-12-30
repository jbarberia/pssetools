# coding: latin-1
from __future__ import unicode_literals

import sys

import pytest

from pssetools.programs import custom_accc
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
