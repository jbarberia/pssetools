# coding: latin-1
"""
Imprime SLD
-----------

Imprime el SLD que esta actualmente abierto en la GUI del PSSE.
Tras la impresión, utiliza un subproceso de Python 3 para recortar 
los bordes y eliminar errores de paginación del PDF.
"""
import os
import shutil
import time
import subprocess
from pssetools.programs import BaseProgram

class SLDPrinter(BaseProgram):
    order = 50
    
    def get_parameters(self):    
        return [
            {
                "name": "python_3_path",
                "label": "Python 3 EXE (Para PyMuPDF):",
                "type": "file",
                "default": "C:/Python314/python.exe", # Ajustar a donde tengas instalado PyMuPDF
                "editable": True,
            },
            {
                "name": "inkscape_path",
                "label": "Inkscape (para generar EMF):",
                "type": "file",
                "default": "C:/Program Files/Inkscape/bin/inkscape.exe", # Ajustar a donde tengas instalado inkscape
                "editable": True,
            },
            {
                "name": "to_emf",
                "label": "Generar EMF:",
                "type": "bool",
                "default": True
            },
            {
                "name": "cases",
                "label": "Saved cases (.sav):",
                 "type": "multi_file",
                 "default": ""
            },
        ]

    def run(self, parsed_params):        
        self.main(**parsed_params)
            

    def main(self, cases, python_3_path, inkscape_path, to_emf, **kwargs):        
        psspy = self.psspy
        psspy.psseinit()

        # impresion       
        print_output = "C:/Users/User/Documents/ms_print.pdf"
        output_dir = os.path.dirname(print_output)

        if os.path.isfile(print_output):
            os.remove(print_output)

        pdfs_generados = []
        for case in cases:
            ierr = psspy.case(case)
            if ierr != 0:
                continue
            sav_base, _ = os.path.splitext(os.path.basename(case))

            psspy.refreshdiagfile()
            psspy.printdiagfile(r"""Microsoft Print to PDF""", 1, 1)

            while self.is_file_in_use(print_output):
                time.sleep(0.1)

            output = os.path.join(output_dir, sav_base + ".pdf")
            shutil.move(print_output, output)

            pdfs_generados.append(output)

        # ajuste pdf
        base_dir = os.path.dirname(os.path.abspath(__file__))
        script_path = os.path.abspath(os.path.join(base_dir, "..", "utils", "pdf_fixer.py"))
                    
        # 1. Run PDF Fixer
        try:
            cmd_pdffixer = [python_3_path, script_path, "--pdfs"] + pdfs_generados
            fixer_proc = subprocess.Popen(cmd_pdffixer, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out_fix, err_fix = fixer_proc.communicate()
            if out_fix:
                print(out_fix.decode("utf-8", errors="replace"))
            if fixer_proc.returncode != 0 and err_fix:
                print("Error en pdf_fixer: {}".format(err_fix.decode("utf-8", errors="replace")))
        except Exception as e:
            print("Error al ejecutar pdf_fixer: {}".format(e))

        # 2. Run Inkscape sequentially after fixer finishes
        if to_emf:           
            try:
                cmd_inkscape = [inkscape_path, "--export-type=emf"] + pdfs_generados
                ink_proc = subprocess.Popen(cmd_inkscape, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                out_ink, err_ink = ink_proc.communicate()
                if out_ink:
                    print(out_ink.decode("utf-8", errors="replace"))
                if ink_proc.returncode != 0 and err_ink:
                    print("Error en Inkscape: {}".format(err_ink.decode("utf-8", errors="replace")))
            except Exception as e:
                print("Error al ejecutar Inkscape: {}".format(e))



    @staticmethod
    def is_file_in_use(filename):
        try:
            shutil.move(filename, filename)
        except:
            return True
        else:
            return False


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Imprime SLD\n"
            "-----------\n"
            "Imprime el SLD que esta actualmente abierto en la GUI del PSSE.\n"
            "Tras la impresion, utiliza un subproceso de Python 3 para recortar\n"
            "los bordes y eliminar errores de paginacion del PDF."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "-c", "--cases",
        nargs="+",
        required=True,
        help="Rutas a los casos (.sav) cuyos SLD se imprimiran."
    )

    parser.add_argument(
        "--python-3-path",
        dest="python_3_path",
        default="C:/Python314/python.exe",
        help="Ruta al ejecutable de Python 3 con PyMuPDF instalado (por defecto: C:/Python314/python.exe)."
    )

    args = parser.parse_args()

    program = SLDPrinter()
    program.main(
        cases=args.cases,
        python_3_path=args.python_3_path,
    )
