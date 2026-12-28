# coding: latin-1
"""
Simulación Dinámica
-------------------
Ejecuta simulaciones dinámicas secuencialmente.

"""

import os
import shutil
import subprocess
import sys
import re
import time
from pssetools.programs import BaseProgram
from pssetools.utils.outx import convert_outx_to_csv


def run_basename(sav, snp, script):
    """Nombre de la corrida: <caso>_<snapshot>_<evento>."""
    parts = [os.path.splitext(os.path.basename(p))[0] for p in (sav, snp, script)]
    return "{}_{}_{}".format(*parts)


def parse_timeout(value):
    """Convierte el timeout a segundos (float). Vacío, None o 0 = sin límite."""
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    seconds = float(text)
    if seconds < 0:
        raise ValueError("El timeout debe ser positivo: {}".format(value))
    return seconds or None


def missing_libraries(dlls):
    """Lista de DLL indicadas que no existen en disco."""
    return [d for d in (dlls or []) if d and not os.path.isfile(d)]


def load_model_libraries(psspy, dlls):
    """Carga las DLL de modelos de usuario; lanza una excepcion si alguna falla."""
    reasons = {
        1: "no se encontro la libreria",
        2: "fallo la carga (arquitectura, version de PSS/E o dependencias)",
        3: "no se cumplen los requisitos previos de la API",
    }
    for library in dlls or []:
        if not library:
            continue
        ierr = psspy.addmodellibrary(library)
        if ierr != 0:
            raise Exception("No se pudo cargar la DLL {}: {} (ierr={})".format(
                library, reasons.get(ierr, "error desconocido"), ierr))


def _python_executable():
    """Intérprete para el proceso hijo (sys.executable puede no ser python.exe si se embebe)."""
    exe = sys.executable or ""
    if os.path.basename(exe).lower().startswith("python"):
        return exe
    candidate = os.path.join(sys.prefix, "python.exe")
    return candidate if os.path.exists(candidate) else "python"


def run_with_timeout(cmd, timeout, poll=0.5):
    """Ejecuta cmd y lo mata (con todo su árbol de procesos) si supera timeout segundos.

    Devuelve (returncode, timed_out).
    """
    proc = subprocess.Popen(cmd)
    t0 = time.time()
    while proc.poll() is None:
        if time.time() - t0 > timeout:
            if os.name == "nt":
                with open(os.devnull, "w") as devnull:
                    subprocess.call(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                    stdout=devnull, stderr=devnull)
            else:
                proc.kill()
            proc.wait()
            return proc.returncode, True
        time.sleep(poll)
    return proc.returncode, False


class DynamicSimulationProgram(BaseProgram):
    order = 43
    
    def get_parameters(self):
        return [
            {
                "name": "cases",
                "label": "Cases (.sav):",
                "type": "multi_file",
                "default": "",
            },
            {
                "name": "convload",
                "label": "Convertidor de caso (.py):",
                "type": "file",
                "default": "",
            },
            {
                "name": "snapshot",
                "label": "Snapshot Base (.snp):",
                "type": "file",
                "default": "",
            },
            {
                "name": "dlls",
                "label": "User Models (.dll):",
                "type": "multi_file",
                "default": "",
            },
            {
                "name": "scripts",
                "label": "Scripts (.py):",
                "type": "multi_file",
                "default": "",
            },
            {
                "name": "debug",
                "label": "Stop on Suspect Initial Conditions:",
                "type": "bool",
                "default": False,
            },
            {
                "name": "overwrite",
                "label": "Overwrite simulation:",
                "type": "bool",
                "default": True,
            },
            {
                "name": "convert_outx",
                "label": "Convertir .outx a .csv:",
                "type": "bool",
                "default": False,
            },
            {
                "name": "timeout",
                "label": "Timeout por corrida [s] (vacio = sin limite):",
                "type": "text",
                "default": "",
                "editable": False,
            },
        ]

    def run(self, parsed_params):
        self.main(**parsed_params)


    def main(self, cases, snapshot, dlls, convload, scripts, debug=False, overwrite=True, output_dir=".", temp_dir=".", convert_outx=False, timeout=None):
        """Devuelve 0 si todas las corridas terminaron a tiempo, 1 si falta alguna DLL
        y 2 si alguna corrida supero el timeout."""
        if not cases or not snapshot:
            print("ERROR: Debe proveer al menos un caso (.sav) y un snapshot (.snp).")
            return 0

        # Sin sus DLL, PSS/E simula igual pero ignora los modelos de usuario
        missing = missing_libraries(dlls)
        if missing:
            print("ERROR: No existen las siguientes DLL, no se simula:\n  {}".format("\n  ".join(missing)))
            return 1

        timeout = parse_timeout(timeout)
        if timeout:
            return self._main_with_timeout(
                cases, snapshot, dlls, convload, scripts, debug, overwrite,
                output_dir, temp_dir, convert_outx, timeout
            )

        psspy = self.psspy
        psspy.psseinit()

        for idx, sav_file in enumerate(cases, 1):
            if not os.path.exists(sav_file):
                print("Advertencia: El caso no existe, omitiendo -> {}".format(sav_file))
                continue
            
            for script in scripts:
                try:                
                    self._run_single_simulation(
                        psspy, sav_file, snapshot, dlls, convload, script,
                        output_dir, debug, overwrite, convert_outx
                    )
                except Exception as e:
                    print("Error durante la simulación de {}: {}".format(os.path.basename(sav_file), e))
        return 0

    def _main_with_timeout(self, cases, snapshot, dlls, convload, scripts, debug, overwrite,
                           output_dir, temp_dir, convert_outx, timeout):
        """Corre cada simulación en un proceso hijo y lo termina si supera el timeout.

        Un proceso aparte es la única forma confiable de cortar PSS/E cuando queda
        trabado (por ejemplo, en el diálogo modal de "Floating-Point Exception").
        """
        script_path = os.path.splitext(os.path.abspath(__file__))[0] + ".py"
        timed_out_runs = []
        for sav_file in cases:
            if not os.path.exists(sav_file):
                print("Advertencia: El caso no existe, omitiendo -> {}".format(sav_file))
                continue
            for script in scripts:
                cmd = [_python_executable(), script_path,
                       "--cases", sav_file,
                       "--convload", convload,
                       "--snapshot", snapshot,
                       "--scripts", script,
                       "--output-dir", output_dir,
                       "--temp-dir", temp_dir]
                dll_list = [d for d in (dlls or []) if d]
                if dll_list:
                    cmd += ["--dlls"] + dll_list
                if debug:
                    cmd.append("--debug")
                if not overwrite:
                    cmd.append("--no-overwrite")
                if convert_outx:
                    cmd.append("--convert-outx")

                basename = run_basename(sav_file, snapshot, script)
                _, timed_out = run_with_timeout(cmd, timeout)
                if timed_out:
                    timed_out_runs.append(basename)
                    msg = "\nTIMEOUT: simulacion detenida tras {:.0f} s\n".format(timeout)
                    sys.stdout.write("{}: {}".format(basename, msg.strip()) + "\n")
                    pdv_file = os.path.join(output_dir, basename, basename + ".pdv")
                    try:
                        with open(pdv_file, "a") as f:
                            f.write(msg)
                    except (IOError, OSError):
                        pass

        if timed_out_runs:
            sys.stdout.write("Corridas detenidas por timeout ({}):\n  {}\n".format(
                len(timed_out_runs), "\n  ".join(timed_out_runs)))
            return 2
        return 0

    def _run_single_simulation(self, psspy, sav, snp, dlls, convload, script, output_dir, debug, overwrite, convert_outx=False):
        """Lógica central de simulación dinámica para un único caso."""

        t0 = time.time()

        basename = run_basename(sav, snp, script)

        output_dir = os.path.join(output_dir, basename)
        if overwrite and os.path.isdir(output_dir):
            for item in os.listdir(output_dir):
                item_path = os.path.join(output_dir, item)
                if os.path.isfile(item_path) or os.path.islink(item_path):
                    os.unlink(item_path)
                elif os.path.isdir(item_path):
                    shutil.rmtree(item_path)
        
        if not os.path.isdir(output_dir):
            os.makedirs(output_dir)
        out_file = os.path.join(output_dir, basename + ".outx")

        # Redirigir progreso a archivo .pdv temporal/permanente
        pdv_file = os.path.join(output_dir, basename + ".pdv")
        psspy.t_progress_output(2, pdv_file, [2, 0])
        
        # Cargar Caso Convertido y Snapshot
        ierr = psspy.case(sav)
        if ierr != 0:
            raise Exception("Fallo al cargar el caso convertido: {}".format(sav))
            
        ierr = psspy.rstr(snp)
        if ierr != 0:
            raise Exception("Fallo al cargar el snapshot: {}".format(snp))

        # Convertir caso
        locals_vars = {
            "psspy": psspy,
            "_i" : psspy.getdefaultint(),
            "_f" : psspy.getdefaultreal(),
            "_s" : psspy.getdefaultchar(),
        }        
        with open(convload) as f:
            code = f.read()
            exec(code, locals_vars)
        
        # Cargar librerías DLL de usuario
        try:
            load_model_libraries(psspy, dlls)
        except Exception:
            psspy.t_progress_output(6) # Liberar archivo output
            raise
          
        # 4. Inicializar Condiciones
        ierr = psspy.strt_2([1, 1], out_file) 
        
        if psspy.okstrt() != 0 and debug:
            psspy.t_progress_output(6) # Liberar archivo output
            initial_conditions = self._get_initial_conditions_suspect(pdv_file)
            psspy.beginreport()
            psspy.report(sav + "\n\n")
            psspy.report(initial_conditions)
            raise Exception("Falla en la inicialización (OKSTRT != 0)")
            
        # Guardar estado base T=0
        psspy.save(os.path.join(output_dir, basename + "_T0.cnv"))
        psspy.snap(sfile=os.path.join(output_dir, basename + "_T0.snp"))
        sys.stdout.write("{} inicializado en T=0\n".format(basename))

        # Ejecutar rutinas/eventos de usuario mediante exec()
        locals_vars = {
            "psspy": psspy,
            "_i" : psspy.getdefaultint(),
            "_f" : psspy.getdefaultreal(),
            "_s" : psspy.getdefaultchar(),
        }
        with open(script) as f:
            code = f.read()
            exec(code, locals_vars)
               
        # Obtener tiempo final y guardar estados post-falla
        ierr, final_time = psspy.dsrval("TIME")
        psspy.save(os.path.join(output_dir, basename + "_T{:.0f}.cnv".format(final_time)))
        psspy.snap(sfile=os.path.join(output_dir, basename + "_T{:.0f}.snp".format(final_time)))

        t1 = time.time()
        
        psspy.progress("\nFIN SIMULACION\n")
        psspy.progress("{} finalizado en T={:.0f}\n".format(basename, final_time))
        psspy.progress("Elapsed time {:.3f} s\n".format(t1 - t0))

        # Liberar salida y procesar condiciones sospechosas
        psspy.t_progress_output(6)

        if convert_outx:
            csv_file = convert_outx_to_csv(out_file)
            sys.stdout.write("CSV generado: {}\n".format(csv_file))

    @staticmethod
    def _get_initial_conditions_suspect(filename):
        """Filtra y guarda únicamente los 'INITIAL CONDITIONS SUSPECT' del reporte."""
        if not os.path.exists(filename):
            return

        with open(filename, "r") as f:
            content = f.read()        
        
        pattern = r"INITIAL CONDITIONS SUSPECT:\n(.*)\n^"
        match = re.search(pattern, content, re.DOTALL | re.MULTILINE)
        
        if match:
            initial_conditions = match.group(1)        
            return initial_conditions


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Simulacion Dinamica\n"
            "-------------------\n"
            "Ejecuta simulaciones dinamicas secuencialmente."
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
        "--convload",
        required=True,
        help="Ruta al script de conversion de caso (.py)."
    )

    parser.add_argument(
        "-s", "--snapshot",
        required=True,
        help="Ruta al snapshot base (.snp)."
    )

    parser.add_argument(
        "-d", "--dlls",
        nargs="+",
        required=False,
        default=[],
        help="Rutas a las librerias de usuario (.dll)."
    )

    parser.add_argument(
        "--scripts",
        nargs="+",
        required=True,
        help="Rutas a los scripts de eventos (.py)."
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        default=False,
        help="Si se especifica, detiene la simulacion ante condiciones iniciales sospechosas."
    )

    parser.add_argument(
        "--no-overwrite",
        action="store_false",
        dest="overwrite",
        default=True,
        help="Si se especifica, no sobreescribe simulaciones existentes."
    )

    parser.add_argument(
        "--convert-outx",
        action="store_true",
        default=False,
        help="Convierte cada archivo .outx a .csv y conserva ambos."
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

    parser.add_argument(
        "--timeout",
        default=None,
        help=("Tiempo maximo por corrida en segundos. Cada corrida se ejecuta en un proceso "
              "aparte que se termina al superarlo (codigo de salida 2).")
    )

    args = parser.parse_args()

    program = DynamicSimulationProgram()
    code = program.main(
        cases=args.cases,
        snapshot=args.snapshot,
        dlls=args.dlls,
        convload=args.convload,
        scripts=args.scripts,
        debug=args.debug,
        overwrite=args.overwrite,
        output_dir=args.output_dir,
        temp_dir=args.temp_dir,
        convert_outx=args.convert_outx,
        timeout=args.timeout,
    )
    sys.exit(code or 0)
