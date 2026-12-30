# coding: latin-1
import pytest

from pssetools.utils import results

HEADER = "ELEMENTO\tID1\tID2\tID3\tID4\tDESCRIPCION\n"
ROWS = "BU\t1\t\t\t\tUNO\nBU\t2\t\t\t\tDOS\n"


@pytest.fixture(autouse=True)
def bus_data(monkeypatch):
    monkeypatch.setattr(results, "get_bus_data", lambda bus: {"PU": 1.0 + bus})


@pytest.mark.parametrize("text", [
    ROWS,
    HEADER + ROWS,
    "TIPO\tA\tB\tC\tD\tE\n" + ROWS,
    ROWS.replace("\n", "\tEXTRA\n"),
])
def test_no_pierde_elementos(tmpdir, text):
    path = tmpdir.join("mon.tsv")
    path.write(text)
    df = results.get_results_from_case(str(path))
    assert df[["ELEMENTO", "ID1", "VALOR", "DESCRIPCION"]].values.tolist() == [
        ["BU", "1", 2.0, "UNO"], ["BU", "2", 3.0, "DOS"]]


def test_menos_columnas(tmpdir):
    path = tmpdir.join("mon.tsv")
    path.write("BU\t1\nBU\t2\n")
    assert results.get_results_from_case(str(path))["ID1"].tolist() == ["1", "2"]
