# coding: latin-1
import csv
import os
import struct
import sys

import pytest

from pssetools.programs.dinamico import DynamicSimulationProgram
from pssetools.utils.outx import FastOutx, OutxFormatError, convert_outx_to_csv


def _write_outx(path):
    """Variante 'legacy': firma + [n][version] + etiquetas + titulo + registros."""
    with open(path, "wb") as stream:
        stream.write(b"FuP_pHySPCD%")
        stream.write(struct.pack("<ff", 1.0, 1.0))
        stream.write(b"Rotor speed".ljust(32, b"\x00"))
        stream.write(b"Test simulation".ljust(120, b"\x00"))
        stream.write(struct.pack("<fff", 1.0, 0.0, 10.0))
        stream.write(struct.pack("<fff", 1.0, 0.5, 12.5))


def _write_outx_sfl(path, with_label_block=True):
    """Variante 'sfl' (PTI_SFL_): cabecera con tablas, bloque [n][1.0] + etiquetas,
    tablas intermedias (con un marcador falso igual a n) y cierre (0.0, -9999.0)."""
    with open(path, "wb") as stream:
        stream.write(b"FuP_pHySPCD%")
        stream.write(b"PTI_SFL_")
        stream.write(struct.pack("<ii", 1, 0))
        # tablas de indices de la cabecera (enteros)
        stream.write(struct.pack("<8i", 346, 746, 43012, 5481, 6228, 6228, 4692, 1))
        if with_label_block:
            stream.write(struct.pack("<ff", 2.0, 1.0))
            stream.write(b"Rotor speed".ljust(32, b" "))
            stream.write(b"Bus voltage".ljust(32, b" "))
            stream.write(b"Test simulation".ljust(96, b" "))
        # tabla de nombres con una palabra == n que NO se repite cada registro
        stream.write(b"NPMADRYN    " + struct.pack("<ff", 2.0, 500.0))
        stream.write(struct.pack("<ffff", 2.0, 0.0, 10.0, 1.0))
        stream.write(struct.pack("<ffff", 2.0, 0.5, 12.5, 0.75))
        stream.write(struct.pack("<ff", 0.0, -9999.0))


def _read_csv(path):
    if sys.version_info[0] == 2:
        with open(path, "rb") as stream:
            return list(csv.reader(stream))
    with open(path, "r", newline="") as stream:
        return list(csv.reader(stream))


def test_convert_outx_to_csv_uses_matching_basename(tmpdir):
    outx_path = os.path.join(str(tmpdir), "simulation.outx")
    _write_outx(outx_path)

    csv_path = convert_outx_to_csv(outx_path)

    assert csv_path == os.path.join(str(tmpdir), "simulation.csv")
    assert os.path.isfile(outx_path)
    assert _read_csv(csv_path) == [
        ["time", "Rotor speed"],
        ["0", "10"],
        ["0.5", "12.5"],
    ]


def test_legacy_variant_is_detected(tmpdir):
    outx_path = os.path.join(str(tmpdir), "legacy.outx")
    _write_outx(outx_path)

    outx = FastOutx(outx_path)

    assert outx.variant == "legacy"
    assert outx.n_channels == 1
    assert outx.n_steps == 2
    assert outx.labels == ["Rotor speed"]
    assert outx.title == "Test simulation"


def test_sfl_variant_is_detected(tmpdir):
    outx_path = os.path.join(str(tmpdir), "sfl.outx")
    _write_outx_sfl(outx_path)

    outx = FastOutx(outx_path)

    assert outx.variant == "sfl"
    assert outx.n_channels == 2
    assert outx.n_steps == 2
    assert outx.trailer_bytes == 8
    assert outx.labels == ["Rotor speed", "Bus voltage"]
    assert outx.title == "Test simulation"
    assert list(outx.time) == [0.0, 0.5]
    assert [list(row) for row in outx.values] == [[10.0, 1.0], [12.5, 0.75]]


def test_convert_sfl_outx_to_csv(tmpdir):
    outx_path = os.path.join(str(tmpdir), "simulation_sfl.outx")
    _write_outx_sfl(outx_path)

    csv_path = convert_outx_to_csv(outx_path)

    assert csv_path == os.path.join(str(tmpdir), "simulation_sfl.csv")
    assert _read_csv(csv_path) == [
        ["time", "Rotor speed", "Bus voltage"],
        ["0", "10", "1"],
        ["0.5", "12.5", "0.75"],
    ]


def test_sfl_export_selected_channels(tmpdir):
    outx_path = os.path.join(str(tmpdir), "sfl.outx")
    csv_path = os.path.join(str(tmpdir), "subset.csv")
    _write_outx_sfl(outx_path)

    FastOutx(outx_path).export_csv(csv_path, channels=[2])

    assert _read_csv(csv_path) == [
        ["time", "Bus voltage"],
        ["0", "1"],
        ["0.5", "0.75"],
    ]


def test_sfl_without_label_block_is_rejected(tmpdir):
    outx_path = os.path.join(str(tmpdir), "broken.outx")
    _write_outx_sfl(outx_path, with_label_block=False)

    with pytest.raises(OutxFormatError):
        FastOutx(outx_path)


def test_unknown_signature_is_rejected(tmpdir):
    outx_path = os.path.join(str(tmpdir), "not_outx.outx")
    with open(outx_path, "wb") as stream:
        stream.write(b"NOT_AN_OUTX_FILE_AT_ALL" * 4)

    with pytest.raises(OutxFormatError):
        FastOutx(outx_path)


class _FakePsspy(object):
    def __init__(self, variant="legacy"):
        self.variant = variant

    def t_progress_output(self, *args):
        pass

    def case(self, path):
        return 0

    def rstr(self, path):
        return 0

    def getdefaultint(self):
        return 0

    def getdefaultreal(self):
        return 0.0

    def getdefaultchar(self):
        return ""

    def strt_2(self, options, out_file):
        if self.variant == "sfl":
            _write_outx_sfl(out_file)
        else:
            _write_outx(out_file)
        return 0

    def okstrt(self):
        return 0

    def save(self, path):
        pass

    def snap(self, sfile):
        pass

    def dsrval(self, name):
        return 0, 0.5

    def progress(self, message):
        pass


@pytest.mark.parametrize("variant, expected_header", [
    ("legacy", ["time", "Rotor speed"]),
    ("sfl", ["time", "Rotor speed", "Bus voltage"]),
])
def test_dynamic_simulation_option_keeps_outx_and_writes_csv(
        tmpdir, variant, expected_header):
    program = DynamicSimulationProgram.__new__(DynamicSimulationProgram)
    option = program.get_parameters()[-1]
    assert option["name"] == "convert_outx"
    assert option["type"] == "bool"
    assert option["default"] is False

    psspy = _FakePsspy(variant)
    convload = os.path.join(str(tmpdir), "convload.py")
    script = os.path.join(str(tmpdir), "events.py")
    with open(convload, "w") as stream:
        stream.write("")
    with open(script, "w") as stream:
        stream.write("")

    program._run_single_simulation(
        psspy,
        os.path.join(str(tmpdir), "case.sav"),
        os.path.join(str(tmpdir), "base.snp"),
        [],
        convload,
        script,
        str(tmpdir),
        False,
        True,
        True,
    )

    output_dir = os.path.join(str(tmpdir), "case_base_events")
    outx_path = os.path.join(output_dir, "case_base_events.outx")
    csv_path = os.path.join(output_dir, "case_base_events.csv")
    assert os.path.isfile(outx_path)
    assert os.path.isfile(csv_path)
    assert _read_csv(csv_path)[0] == expected_header
