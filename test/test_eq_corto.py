# coding: latin-1
import pytest

from pssetools.programs.eq_corto import (
    ampliar_isla,
    comparar_impedancias,
    compensar_reactancia,
)


def test_ampliar_isla_conserva_la_linea_de_frontera_acoplada():
    # 2-3 cruza la frontera y esta acoplada con la linea interna 1-2
    assert ampliar_isla([1, 2], [((1, 2), (2, 3))]) == {1, 2, 3}
    assert ampliar_isla([1, 2], [((2, 3), (1, 2))]) == {1, 2, 3}


def test_ampliar_isla_se_propaga():
    # al sumar la barra 3, la linea 2-3 pasa a ser interna y arrastra a la 4
    acoplamientos = [((2, 3), (3, 4)), ((1, 2), (2, 3))]
    assert ampliar_isla([1, 2], acoplamientos) == {1, 2, 3, 4}


def test_ampliar_isla_ignora_acoplamientos_sin_linea_interna():
    # dos fronteras acopladas entre si, y dos lineas externas
    acoplamientos = [((1, 3), (2, 4)), ((3, 4), (4, 5))]
    assert ampliar_isla([1, 2], acoplamientos) == {1, 2}


def test_comparar_impedancias():
    original = {1: (0.1j, 0.1j, 0.2j), 2: (0.1j, 0.1j, 0), 3: (0.1j, 0.1j, 0.2j)}
    equivalente = {1: (0.1005j, 0.1j, 0.2j), 2: (0.1j, 0.1j, 5000j), 3: (0.1j, 0.1j, 0.21j)}
    assert comparar_impedancias(original, equivalente) == [3]


def test_comparar_impedancias_secuencia_abierta_en_un_solo_caso():
    assert comparar_impedancias({1: (0.1j, 0.1j, 0.2j)}, {1: (0.1j, 0.1j, 0)}) == [1]


def test_compensar_reactancia_negativa():
    # valores de T. Lauquen 2 en el equivalente de La Pampa
    z1, z2 = -0.0792 - 0.2706j, -0.0791 - 0.2712j
    n1, n2, y = compensar_reactancia(z1, z2)
    assert n1.imag > 0 and n2.imag > 0
    assert abs(1 / (1 / n1 + y) - z1) < 1e-9
    assert abs(1 / (1 / n2 + y) - z2) < 1e-9


def test_compensar_reactancia_no_toca_las_normales():
    assert compensar_reactancia(0.01 + 0.1j, 0.02 + 0.1j) == (0.01 + 0.1j, 0.02 + 0.1j, 0)
    assert compensar_reactancia(0, 0) == (0, 0, 0)


# ---------------------------------------------------------------- con PSS/E

@pytest.fixture
def psspy_y_savnw():
    import os
    import sys
    if sys.version_info[0] == 2:
        pytest.importorskip("psse34")
        ejemplos = r"C:\Program Files (x86)\PTI\PSSE34\EXAMPLE"
    else:
        psse = pytest.importorskip("psse36")
        ejemplos = psse.EXAM_PATH
    caso = os.path.join(ejemplos, "savnw.sav")
    if not os.path.exists(caso):
        pytest.skip("No esta el caso de ejemplo savnw.sav")
    import psspy
    psspy.psseinit()
    return psspy, caso


AREA_1 = """151 201
LII 151 201 1
LII 152 202 1
LII 152 3004 1
LII 153 3006 1
LII 154 203 1
LII 154 205 1
LII 154 3008 1
"""
AREA_2 = """201 151
LII 151 201 1
LII 152 202 1
LII 154 203 1
LII 154 205 1
"""


@pytest.mark.parametrize("limites, barras", [
    (AREA_1, [101, 102, 151, 152, 153, 154]),
    # la 154 se conserva por el acoplamiento mutuo entre 154-203 y 203-205
    (AREA_2, [154, 201, 202, 203, 204, 205, 206, 211]),
])
def test_equivalente_conserva_impedancias_y_flujo(tmpdir, psspy_y_savnw, limites, barras):
    from pssetools.programs.eq_corto import Equivalente, impedancias_de_falla
    psspy, caso = psspy_y_savnw
    archivo = tmpdir.join("limites.txt")
    archivo.write(limites)
    salida = str(tmpdir.join("equivalente.sav"))

    programa = Equivalente()
    programa.psspy = psspy
    programa.main(caso, salida, str(archivo))

    def leer(nombre):
        assert psspy.case(nombre) == 0
        tension = dict(zip(
            psspy.abusint(-1, 1, "NUMBER")[1][0], psspy.abusreal(-1, 1, "PU")[1][0]
        ))
        return tension, impedancias_de_falla(psspy, barras)

    v_eq, z_eq = leer(salida)
    assert psspy.solved() == 0
    assert sorted(v_eq) == barras
    v_ori, z_ori = leer(caso)
    for ibus in barras:
        assert abs(v_eq[ibus] - v_ori[ibus]) < 0.001
        for a, b in zip(z_ori[ibus], z_eq[ibus]):
            if 0 < abs(a) < 1000:
                assert abs(a - b) / abs(a) < 0.001
