# coding: latin-1
import os
import tempfile
import pytest
from pssetools.utils.topology import (
    ErrorDeElemento,
    leer_tablas_ncs,
    open_boundaries,
    parse_boundaries,
    set_element_status,
)


class PsspyFalso(object):
    """Caso con la linea 1-2, el transformador 2-3, el switch 3-4 y el T3 1-2-3."""

    def __init__(self):
        self.abiertos = []

    def _cambiar(self, tipo, ident, codigos):
        reales = {(1, 2): "LII", (2, 3): "TR", (3, 4): "SYS", (1, 2, 3): "T3"}
        real = reales.get(tuple(ident[:-1]))
        if real == tipo:
            self.abiertos.append((tipo,) + tuple(ident))
            return 0
        return codigos[real]

    def branch_chng_3(self, *ident, **kw):
        return self._cambiar("LII", ident, {"TR": 3, "SYS": 11, None: 9})

    def two_winding_chng_6(self, *ident, **kw):
        return self._cambiar("TR", ident, {"LII": 3, None: 12}), None

    def system_swd_chng(self, *ident, **kw):
        return self._cambiar("SYS", ident, {"TR": 3, "LII": 4, None: 13})

    def three_wnd_imped_chng_4(self, *ident, **kw):
        return self._cambiar("T3", ident, {None: 13}), None


def test_abre_cada_tipo():
    psspy = PsspyFalso()
    open_boundaries(psspy, [
        ["LII", 1, 2, "1"], ["TR", 2, 3, "1"], ["SYS", 3, 4, "1"], ["T3", 1, 2, 3, "1"]
    ])
    assert [a[0] for a in psspy.abiertos] == ["LII", "TR", "SYS", "T3"]


def test_transformador_cargado_como_linea():
    with pytest.raises(RuntimeError) as e:
        open_boundaries(PsspyFalso(), [["LII", 2, 3, "1"], ["TR", 1, 2, "1"]])
    assert "LII 2 3 1: es un transformador" in str(e.value)
    assert "corresponde el tipo TR" in str(e.value)
    assert "TR 1 2 1: no es un transformador" in str(e.value)


def test_frontera_inexistente_avisa_y_sigue(capsys):
    psspy = PsspyFalso()
    open_boundaries(psspy, [["TR", 8, 9, "1"], ["LII", 1, 2, "1"]])
    assert "TR 8 9 1: no existe en el caso" in capsys.readouterr()[0]
    assert len(psspy.abiertos) == 1


def test_error_al_cambiar_estado():
    with pytest.raises(ErrorDeElemento):
        set_element_status(PsspyFalso(), "TR", [8, 9, "1"])


def test_tipo_de_frontera_desconocido(tmpdir):
    archivo = tmpdir.join("limites.txt")
    archivo.write("1 2\nXX 1 2 1\n")
    with pytest.raises(ValueError):
        parse_boundaries(str(archivo))


def test_parse_boundaries_tr_li_y_comentarios(tmpdir):
    archivo = tmpdir.join("limites.txt")
    archivo.write("# uno\n1 2\n# dos\nTR 1 2 1\nLI 3 4 2\n")
    assert parse_boundaries(str(archivo)) == (
        1, 2, [["TR", 1, 2, "1"], ["LII", 3, 4, "2"]]
    )


def test_parse_boundaries():
    content = """# Archivo de prueba de limites
8000 2620
LII 5016 8011 1
SYS 6006 8004 2
T3 100 200 300 1
"""
    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as tf:
        tf.write(content)
        temp_path = tf.name

    try:
        bus1, bus2, fronteras = parse_boundaries(temp_path)
        assert bus1 == 8000
        assert bus2 == 2620
        assert len(fronteras) == 3
        assert fronteras[0] == ["LII", 5016, 8011, "1"]
        assert fronteras[1] == ["SYS", 6006, 8004, "2"]
        assert fronteras[2] == ["T3", 100, 200, 300, "1"]
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def test_leer_tablas_ncs():
    texto = """0  / END OF INDUCTION MACHINE DATA, BEGIN NON-CONVENTIONAL SOURCE TABLE DATA
@!'TABLE NAME ', TYP ,      T1,         C1P,          C1Q,
 'UNA         ','TIM',  0.00000    ,  0.00000    ,  2.00000    ,  0.00000    ,  0.00000    ,  0.00000
 'DOS         ','VLT', 0.100000    ,  0.00000    ,  1.10000    , 0.300000    , 0.460000    ,  1.00000    ,
                        0.00000    ,  0.00000    ,  0.00000
0  / END OF NON-CONVENTIONAL SOURCE TABLE DATA, BEGIN NON-CONVENTIONAL SOURCE MACHINE DATA
"""
    assert leer_tablas_ncs(texto) == {
        "UNA": [(0.0, 0.0, 2.0)],
        "DOS": [(0.1, 0.0, 1.1), (0.3, 0.46, 1.0)],
    }
    assert leer_tablas_ncs("sin tablas") == {}
