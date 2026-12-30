# coding: latin-1
"""
ACCC Custom
-----------
Corre un AC Contingency Calculation modificado, bypaseando PSS/E
y generando los casos .sav resultantes post-contingencia.
"""
import os
import inspect
import re
import sys
import types
from pssetools.programs import BaseProgram


def load_contingencies(path):
    """Carga el .py de contingencias y devuelve {nombre: funcion}."""
    name = os.path.splitext(os.path.basename(path))[0]

    # Los archivos suelen empezar con 'import psse34'. PSS/E ya esta inicializado, asi que se ignora:
    # ese modulo puede no existir en esta version de Python o apuntar a otro PSS/E.
    ignored = [m for m in ("psse33", "psse34", "psse35", "psse36") if m not in sys.modules]
    for m in ignored:
        sys.modules[m] = types.ModuleType(m)
    try:
        if sys.version_info[0] == 2:
            import imp
            module = imp.load_source(name, path)
        else:
            import importlib.util
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
    finally:
        for m in ignored:
            sys.modules.pop(m, None)

    return {
        nombre: func
        for nombre, func in inspect.getmembers(module, inspect.isfunction)
        if getattr(func, '__module__', '') == name and not nombre.startswith('_')
    }


def output_names(contingencies):
    """Nombre de salida de cada contingencia: su docstring, apto para archivo y sin repetir."""
    names = {}
    for nombre, func in contingencies.items():
        desc = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", (func.__doc__ or "").strip()).rstrip(". ")
        names[nombre] = desc or nombre
    used = [n.lower() for n in names.values()]
    return {
        nombre: desc if used.count(desc.lower()) == 1 else "{}_{}".format(desc, nombre)
        for nombre, desc in names.items()
    }


class CustomACCCProgram(BaseProgram):
    order = 21

    def get_parameters(self):
        return [
            {
                "name": "cases",
                "label": "Working Case (.sav):",
                "type": "multi_file",
                "default": "",
            },
            {
                "name": "con_file",
                "label": "Contingency (.con/.py):",
                "type": "file",
                "default": "contingencias.py",
            },
        ]

    def run(self, parsed_params):
        self._run(**parsed_params)

    def _run(self, cases, con_file, output_dir=".", temp_dir="."):
        psspy = self.psspy
        psspy.psseinit()
        _f = psspy.getdefaultreal()

        LISTA_CONTINGENCIAS = load_contingencies(os.path.abspath(con_file))

        nombres = output_names(LISTA_CONTINGENCIAS)
        guardados = 0
        fallas = []

        for case in cases:
            name = os.path.splitext(os.path.basename(case))[0]
            for nombre_ctg, funcion_ctg in LISTA_CONTINGENCIAS.items():
                ierr = psspy.case(case)
                if ierr != 0:
                    fallas.append("{}: no se pudo abrir (ierr={})".format(case, ierr))
                    break

                funcion_ctg()
                ierr = psspy.runlastsolution()
                if ierr >= 1:
                    self._disconnect_island()
                    ierr = psspy.runlastsolution()
                # ierr puede ser 0 aunque el flujo no haya convergido
                solved = psspy.solved()
                if ierr != 0 or solved != 0:
                    fallas.append("{} - {}: no converge (ierr={}, solved={})".format(
                        name, nombre_ctg, ierr, solved))
                    print("NO CONVERGE: {} - {}".format(name, nombre_ctg))
                    continue

                ofile = os.path.join(output_dir, name, "{}_{}.sav".format(name, nombres[nombre_ctg]))
                
                folder_path = os.path.dirname(ofile)
                if not os.path.exists(folder_path):
                    os.makedirs(folder_path)
                
                ierr = psspy.save(ofile)
                if ierr != 0:
                    fallas.append("{} - {}: no se pudo guardar (ierr={})".format(name, nombre_ctg, ierr))
                    continue
                guardados += 1

        print("ACCC Custom finalizado. {} casos guardados en subcarpetas de: {}".format(guardados, output_dir))
        if fallas:
            print("Sin resultado ({}):\n  {}".format(len(fallas), "\n  ".join(fallas)))

    def _disconnect_island(self):
        psspy = self.psspy
        ierr, buses = psspy.tree(1, 0)
        while buses != 0:
            ierr, buses = psspy.tree(2, 1)
        return ierr







if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "ACCC Custom\n"
            "-----------\n"
            "Aplica rutinas de contingencia en Python sobre casos .sav y guarda los resultados."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "-c", "--cases",
        nargs="+",
        required=True,
        help="Rutas a los casos de trabajo (.sav)."
    )

    parser.add_argument(
        "-n", "--con-file",
        required=True,
        dest="con_file",
        default="estudio.con",
        help="Ruta al archivo de contingencias (.con)."
    )

    parser.add_argument(
        "-o", "--output-dir",
        dest="output_dir",
        default=".",
        help="Carpeta de destino de los resultados (por defecto: directorio actual)."
    )

    parser.add_argument(
        "-t", "--temp-dir",
        dest="temp_dir",
        default=".",
        help="Carpeta de archivos temporales (por defecto: directorio actual)."
    )

    args = parser.parse_args()

    program = CustomACCCProgram()
    program._run(
        cases=args.cases,
        con_file=args.con_file,        
        output_dir=args.output_dir,
        temp_dir=args.temp_dir,
    )
