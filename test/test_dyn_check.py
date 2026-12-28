# coding: latin-1
import io
import os
import struct
import sys
import time

import numpy as np
import pytest

from pssetools.programs.dinamico import (
    DynamicSimulationProgram, load_model_libraries, parse_timeout, run_basename, run_with_timeout)
from pssetools.programs.verifica_dinamico import DynamicCriteriaCheck
from pssetools.utils.dyn_check import evaluar, verificar_carpeta, escribir_tsv, COLUMNAS

V500 = "VOLT     10 [NPMADRYN    500.00]"
V132 = "VOLT    273 [PMADRYN2    132.00]"
V33 = "VOLT    999 [BAJA        33.000]"
A1 = "ANGL   102[FUTAHI01    13.800]1"
A2 = "ANGL   104[FUTAHI02    13.800]1"
A3 = "ANGL   106[FUTAHI03    13.800]1"


def _base(n=3001, dt=0.01):
    t = np.arange(n) * dt
    canales = {
        V500: np.ones(n),
        V132: np.ones(n),
        V33: np.full(n, 0.3),          # < 132 kV: no se evalua
        A1: 0.5 * np.sin(1.3 * t),     # angulo constante = maquina fuera de servicio
        A2: 10.0 + 0.5 * np.sin(0.7 * t),
        A3: np.full(n, 20.0) + 0.5 * np.sin(t),
    }
    return t, canales


def test_evaluar_ok():
    t, c = _base()
    r = evaluar(t, c, td=1.08)
    assert r["resultado"] == "OK"
    assert r["Vmin_post"] == 1.0
    assert r["n_islas"] == 1
    assert abs(r["fmin"] - 50.0) < 0.01


def test_evaluar_inestable_por_tension():
    t, c = _base()
    c[V132] = np.where((t > 2.0) & (t < 2.2), 0.65, 1.0)
    r = evaluar(t, c, td=1.08)
    assert r["resultado"] == "INESTABLE"
    assert r["Vmin_barra"].startswith("273 PMADRYN2")


def test_evaluar_tension_baja_sostenida():
    t, c = _base()
    c[V500] = np.where((t > 2.0) & (t < 3.5), 0.75, 1.0)
    r = evaluar(t, c, td=1.08)
    assert r["resultado"] == "INESTABLE"
    assert r["T_bajo_08"] > 1.0


def test_evaluar_sobretension_y_falla_excluida():
    t, c = _base()
    # pico durante la falla (antes del despeje): no cuenta
    c[V500] = np.where((t > 1.0) & (t < 1.08), 1.5, 1.0)
    assert evaluar(t, c, td=1.08)["resultado"] == "OK"
    c[V500] = np.where((t > 5.0) & (t < 5.5), 1.25, 1.0)
    r = evaluar(t, c, td=1.08)
    assert r["resultado"] == "NO CUMPLE"
    assert r["T_sobre_12"] > 0.4


def test_evaluar_apertura_angular():
    t, c = _base()
    c[A3] = 20.0 + 150.0 * np.exp(-((t - 1.8) / 0.3) ** 2)
    r = evaluar(t, c, td=1.08)
    assert r["dAng_max"] > 120
    assert r["resultado"] == "NO CUMPLE"


def test_evaluar_frecuencia_maquinas():
    t, c = _base()
    # todas las maquinas a 47 Hz desde el despeje: -3 Hz * 360 = -1080 grados/s
    rampa = np.where(t > 1.08, -1080.0 * (t - 1.08), 0.0)
    for k in (A1, A2, A3):
        c[k] = ((c[k] + rampa + 180.0) % 360.0) - 180.0
    r = evaluar(t, c, td=1.08)
    assert r["fmin"] < 48
    assert r["resultado"] == "NO CUMPLE"


def _write_outx(path, t, canales):
    labels = sorted(canales)
    with open(path, "wb") as f:
        f.write(b"FuP_pHySPCD%")
        f.write(struct.pack("<ff", float(len(labels)), 1.0))
        for lab in labels:
            f.write(lab.encode("latin-1").ljust(32, b"\x00"))
        f.write(b"test".ljust(120, b"\x00"))
        for i, ti in enumerate(t):
            f.write(struct.pack("<ff", float(len(labels)), ti))
            f.write(struct.pack("<%df" % len(labels), *[canales[l][i] for l in labels]))


def test_verificar_carpeta_y_tsv(tmp_path):
    t, c = _base()
    ok = tmp_path / "caso_snap_ok"
    ok.mkdir()
    _write_outx(str(ok / "caso_snap_ok.outx"), t, c)
    io.open(str(ok / "caso_snap_ok.pdv"), "w").write(
        u"Network not converged\nNetwork not converged\nFIN SIMULACION\n")

    corta = tmp_path / "caso_snap_corta"
    corta.mkdir()
    _write_outx(str(corta / "caso_snap_corta.outx"), t[:300], dict((k, v[:300]) for k, v in c.items()))
    io.open(str(corta / "caso_snap_corta.pdv"), "w").write(u"...\nTIMEOUT: simulacion detenida\n")

    (tmp_path / "vacia").mkdir()

    filas = dict((f["corrida"], f) for f in verificar_carpeta(str(tmp_path), td=1.08, log=lambda *a: None))
    assert filas["caso_snap_ok"]["resultado"] == "OK"
    assert filas["caso_snap_ok"]["no_converge"] == 2
    assert filas["caso_snap_ok"]["completa"] is True
    assert filas["caso_snap_corta"]["resultado"].startswith("TIMEOUT (OK hasta t=2.99")
    assert filas["vacia"]["resultado"] == "SIN DATOS"

    salida = str(tmp_path / "res" / "verif.tsv")
    escribir_tsv(list(filas.values()), salida)
    lineas = io.open(salida, encoding="utf-8-sig").read().splitlines()
    assert lineas[0].split("\t") == COLUMNAS
    assert len(lineas) == 4


def test_programa_verificador(tmp_path):
    t, c = _base()
    d = tmp_path / "out" / "a_b_c"
    d.mkdir(parents=True)
    _write_outx(str(d / "a_b_c.outx"), t, c)
    salida = str(tmp_path / "tabla.tsv")
    code = DynamicCriteriaCheck().main(results_dir=str(tmp_path / "out"), output_file=salida,
                                       clearing_time="1,08")
    assert code == 0
    assert os.path.exists(salida)


def test_parse_timeout():
    assert parse_timeout(None) is None
    assert parse_timeout("") is None
    assert parse_timeout("0") is None
    assert parse_timeout("90") == 90.0
    assert parse_timeout("1,5") == 1.5


def test_run_basename():
    assert run_basename("x/c#2.sav", "y/s-V1.snp", "z/F-3PH.py") == "c#2_s-V1_F-3PH"


def test_run_with_timeout_corta_proceso():
    t0 = time.time()
    code, timed_out = run_with_timeout([sys.executable, "-c", "import time; time.sleep(60)"], 1.0, poll=0.1)
    assert timed_out
    assert time.time() - t0 < 30


def test_run_with_timeout_termina_a_tiempo():
    code, timed_out = run_with_timeout([sys.executable, "-c", "pass"], 30.0, poll=0.1)
    assert not timed_out
    assert code == 0


class FakePsspy(object):
    def __init__(self, ierr):
        self.ierr = ierr
        self.loaded = []

    def addmodellibrary(self, library):
        self.loaded.append(library)
        return self.ierr


def test_load_model_libraries():
    psspy = FakePsspy(0)
    load_model_libraries(psspy, ["a.dll", "", "b.dll"])
    assert psspy.loaded == ["a.dll", "b.dll"]
    with pytest.raises(Exception, match="a.dll"):
        load_model_libraries(FakePsspy(2), ["a.dll"])


def test_dll_inexistente_no_simula(tmp_path, capsys):
    program = DynamicSimulationProgram.__new__(DynamicSimulationProgram)
    dll = str(tmp_path / "falta.dll")
    assert program.main(["a.sav"], "a.snp", [dll], "c.py", ["e.py"]) == 1
    assert dll in capsys.readouterr().out
