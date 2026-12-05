# coding: latin-1
import csv
import os
import struct
import sys

from pssetools.programs.dinamico import DynamicSimulationProgram
from pssetools.utils.outx import convert_outx_to_csv


def _write_outx(path):
    with open(path, "wb") as stream:
        stream.write(b"FuP_pHySPCD%")
        stream.write(struct.pack("<ff", 1.0, 1.0))
        stream.write(b"Rotor speed".ljust(32, b"\x00"))
        stream.write(b"Test simulation".ljust(120, b"\x00"))
        stream.write(struct.pack("<fff", 1.0, 0.0, 10.0))
        stream.write(struct.pack("<fff", 1.0, 0.5, 12.5))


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


class _FakePsspy(object):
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


def test_dynamic_simulation_option_keeps_outx_and_writes_csv(tmpdir):
    program = DynamicSimulationProgram.__new__(DynamicSimulationProgram)
    option = program.get_parameters()[-1]
    assert option["name"] == "convert_outx"
    assert option["type"] == "bool"
    assert option["default"] is False

    psspy = _FakePsspy()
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
    assert _read_csv(csv_path)[0] == ["time", "Rotor speed"]
