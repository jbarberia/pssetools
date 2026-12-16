# coding: latin-1
"""
Verificacion de Criterios Dinamicos
-----------------------------------
Evalua cada corrida de una carpeta de resultados del programa "Simulacion
Dinamica" (una subcarpeta por corrida, con su .outx o .csv y su .pdv) contra
los criterios de estabilidad del Anexo 1 (PT CAMMESA) y escribe una tabla .tsv
con una fila por corrida.

Criterios, evaluados despues del despeje (t_despeje + ventana de exclusion):
  - V < 0,70 pu en barras >= 132 kV, o V < 0,80 pu mas de 1 s  -> INESTABLE
  - V > 1,20 pu                                                -> NO CUMPLE
  - Frecuencia fuera de 48-53 Hz (mediana de las maquinas
    sincronicas de cada isla, no el canal FREQ de barra)       -> NO CUMPLE
  - Apertura angular > 120 grados dentro de cada isla          -> NO CUMPLE
  - Deslizamiento de polos (> 300 grados de la mediana)        -> NO CUMPLE

Ademas informa del .pdv si la corrida termino (INCOMPLETA / TIMEOUT) y la
cantidad de "Network not converged". Revisar siempre las curvas: el veredicto
automatico no reemplaza mirarlas.
"""
from __future__ import print_function

import os
import sys

from pssetools.programs import BaseProgram
from pssetools.utils.dyn_check import verificar_carpeta, escribir_tsv


def _float(value, default):
    text = str(value if value is not None else "").strip().replace(",", ".")
    return float(text) if text else default


class DynamicCriteriaCheck(BaseProgram):
    order = 44

    def __init__(self, test_dir=None):
        # Solo post-proceso: no necesita PSS/E (corre tambien con Python 3).
        self.psspy = None

    def get_parameters(self):
        return [
            {
                "name": "results_dir",
                "label": "Carpeta de resultados:",
                "type": "dir",
                "default": "",
                "editable": False,
            },
            {
                "name": "output_file",
                "label": "Tabla de salida (.tsv):",
                "type": "save",
                "default": "",
                "editable": False,
            },
            {
                "name": "clearing_time",
                "label": "Tiempo de despeje de la falla [s]:",
                "type": "text",
                "default": "1.08",
                "editable": False,
            },
            {
                "name": "exclusion",
                "label": "Ventana excluida tras el despeje [s]:",
                "type": "text",
                "default": "0.03",
                "editable": False,
            },
            {
                "name": "kv_min",
                "label": "Tension minima de barras evaluadas [kV]:",
                "type": "text",
                "default": "132",
                "editable": False,
            },
            {
                "name": "pattern",
                "label": "Filtro de corridas (texto, opcional):",
                "type": "text",
                "default": "",
                "editable": False,
            },
        ]

    def run(self, parsed_params):
        self.main(**parsed_params)

    def main(self, results_dir, output_file, clearing_time=1.08, exclusion=0.03,
             kv_min=132, pattern="", **kwargs):
        if not results_dir or not os.path.isdir(results_dir):
            print("ERROR: la carpeta de resultados no existe: {}".format(results_dir))
            return 1
        if not output_file:
            print("ERROR: indique la ruta de la tabla de salida (.tsv).")
            return 1

        filas = verificar_carpeta(
            results_dir,
            td=_float(clearing_time, 1.08),
            excl=_float(exclusion, 0.03),
            kv_min=_float(kv_min, 132.0),
            patron=(pattern or "").strip(),
        )
        if not filas:
            print("No se encontraron corridas en {}".format(results_dir))
            return 1
        escribir_tsv(filas, output_file)
        print("Tabla generada ({} corridas): {}".format(len(filas), output_file))
        return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--results-dir", required=True,
                        help="Carpeta con una subcarpeta por corrida.")
    parser.add_argument("--output-file", required=True,
                        help="Ruta de la tabla de salida (.tsv).")
    parser.add_argument("--clearing-time", default="1.08",
                        help="Tiempo de despeje de la falla en segundos (por defecto 1.08).")
    parser.add_argument("--exclusion", default="0.03",
                        help="Segundos excluidos despues del despeje (por defecto 0.03).")
    parser.add_argument("--kv-min", default="132",
                        help="Tension nominal minima de las barras evaluadas (por defecto 132).")
    parser.add_argument("--pattern", default="",
                        help="Evalua solo las corridas cuyo nombre contiene este texto.")
    parser.add_argument("-o", "--output-dir", default=".", help=argparse.SUPPRESS)
    parser.add_argument("-t", "--temp-dir", default=".", help=argparse.SUPPRESS)
    args = parser.parse_args()

    code = DynamicCriteriaCheck().main(
        results_dir=args.results_dir,
        output_file=args.output_file,
        clearing_time=args.clearing_time,
        exclusion=args.exclusion,
        kv_min=args.kv_min,
        pattern=args.pattern,
    )
    sys.exit(code or 0)
