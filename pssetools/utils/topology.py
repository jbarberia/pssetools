# coding: latin-1
from __future__ import absolute_import, division, print_function, unicode_literals

import os
import re

def parse_boundaries(filepath):
    """
    Lee el archivo de fronteras/limites de particion de red.
    Retorna: (bus_1, bus_2, fronteras)
    Donde fronteras es una lista con formato:
      [['LII', ibus, jbus, ckt], ['TR', ibus, jbus, ckt], ['SYS', ibus, jbus, ckt], ['T3', ibus, jbus, kbus, ckt]]
    """
    if not os.path.exists(filepath):
        raise IOError("El archivo de limites no existe: {}".format(filepath))

    with open(filepath, "r") as f:
        file_content = f.read()

    parsed_data = []
    for line in file_content.strip().splitlines():
        tokens = [tok for tok in re.split(r"[\t, ]+", line.strip()) if tok]
        if tokens and not tokens[0].startswith("#"):
            parsed_data.append(tokens)

    if not parsed_data:
        raise ValueError("El archivo de limites esta vacio o no tiene datos validos.")

    bus_1 = int(parsed_data[0][0])
    bus_2 = int(parsed_data[0][1])

    fronteras = []
    for ident in parsed_data[1:]:
        kind = ident[0].upper()
        if kind == "LI":    # PSS/E nombra las lineas LI o LII segun el diagrama
            kind = "LII"
        if kind in ("LII", "TR", "SYS"):
            fronteras.append([
                kind,           # ident
                int(ident[1]),  # ibus
                int(ident[2]),  # jbus
                str(ident[3]),  # ckt
            ])
        elif kind == "T3":
            fronteras.append([
                kind,           # ident
                int(ident[1]),  # ibus
                int(ident[2]),  # jbus
                int(ident[3]),  # kbus
                str(ident[4]),  # ckt
            ])
        else:
            raise ValueError(
                "Tipo de frontera desconocido: {}. Usar LII, TR, T3 o SYS.".format(" ".join(ident))
            )

    return bus_1, bus_2, fronteras

class ErrorDeElemento(RuntimeError):
    """PSS/E no pudo cambiar el estado de un elemento."""

    def __init__(self, tipo, ident, ierr):
        self.ierr = ierr
        self.no_existe = ierr in NO_EXISTE[tipo]
        self.tipo_real = TIPO_REAL.get((tipo, ierr))
        elemento = " ".join(str(x) for x in [tipo] + list(ident))
        if self.no_existe:
            detalle = "no existe en el caso"
        elif self.tipo_real:
            detalle = "es {}, corresponde el tipo {}".format(NOMBRES[self.tipo_real], self.tipo_real)
        elif (tipo, ierr) == ("TR", 3):
            detalle = "no es un transformador de dos arrollamientos, corresponde el tipo LII o SYS"
        else:
            detalle = "PSS/E no pudo cambiar su estado (ierr={})".format(ierr)
        super(ErrorDeElemento, self).__init__("{}: {}".format(elemento, detalle))


NOMBRES = {
    "LII": "una linea",
    "TR": "un transformador de dos arrollamientos",
    "SYS": "un switch de sistema",
}

# Codigos de error de PSS/E, por tipo de elemento
NO_EXISTE = {"LII": (1, 9), "TR": (1, 12), "SYS": (1, 13), "T3": (1, 13)}
TIPO_REAL = {
    ("LII", 3): "TR",
    ("LII", 11): "SYS",
    ("LII", 26): "SYS",     # PSS/E 34
    ("SYS", 3): "TR",
    ("SYS", 4): "LII",
}


def set_element_status(psspy, tipo, ident, status=0):
    """
    Abre (status=0) o cierra un elemento de red en PSS/E: lineas (LII),
    transformadores de dos (TR) y tres (T3) arrollamientos y switches de sistema (SYS).
    Lanza ErrorDeElemento si PSS/E no lo puede cambiar.
    """
    tipo = tipo.upper()
    if tipo == "T3":
        ierr, _ = psspy.three_wnd_imped_chng_4(*ident, intgar8=status)
    elif tipo == "TR":
        ierr, _ = psspy.two_winding_chng_6(*ident, intgar1=status)
    elif tipo == "LII":
        ierr = psspy.branch_chng_3(*ident, intgar1=status)
    elif tipo == "SYS":
        ierr = psspy.system_swd_chng(*ident, intgar1=status)
    else:
        raise ValueError("Tipo de elemento desconocido: {}".format(tipo))
    if ierr > 0:    # los negativos son avisos
        raise ErrorDeElemento(tipo, ident, ierr)


def open_boundaries(psspy, fronteras):
    """
    Abre las fronteras. Si alguna no existe en el caso avisa y sigue: la verificacion
    de la isla dice despues si hacia falta. Cualquier otro error detiene el programa.
    """
    errores = []
    for frontera in fronteras:
        try:
            set_element_status(psspy, frontera[0], frontera[1:], status=0)
        except ErrorDeElemento as e:
            if e.no_existe:
                print("ATENCION: frontera {}".format(e))
            else:
                errores.append(str(e))
    if errores:
        raise RuntimeError("No se pudieron abrir las fronteras:\n  " + "\n  ".join(errores))


def enable_all_buses(psspy):
    """
    Reconecta todas las barras desconectadas para garantizar
    que la exploracion topologica (tree/treedat) abarque la red completa.
    """
    psspy.progress_output(6)
    ierr, (buses,) = psspy.abusint(-1, flag=2, string="NUMBER")
    if ierr == 0 and buses:
        for bus in buses:
            psspy.recn(bus)
            ierr_type, ide = psspy.busint(bus, "TYPE")
            if ierr_type == 0 and ide == 3:
                psspy.bus_chng_4(bus, 0, intgar1=2)
    psspy.progress_output(1)

def get_island_buses(psspy, bus, fronteras):
    """
    Determina la lista de barras que pertenecen a la isla electrica que contiene a 'bus',
    tras abrir todos los elementos de frontera.
    """
    enable_all_buses(psspy)
    open_boundaries(psspy, fronteras)

    treeobj = psspy.treedat(100)
    for isla in treeobj.get("island_busnum", []):
        if bus in isla:
            return isla
    return []

def get_boundary_buses(psspy, fronteras):
    """
    Devuelve las barras terminales activas pertenecientes a los elementos de frontera.
    """
    barras_frontera = []
    for frontera in fronteras:
        tipo = frontera[0].upper()
        if tipo == "T3":
            ierr, _ = psspy.wndint(frontera[1], frontera[2], frontera[3], frontera[4], string="STATUS")
            barras = frontera[1:4] if ierr == 0 else []
        elif tipo in ("LII", "TR", "SYS"):
            ierr, _ = psspy.brnint(frontera[1], frontera[2], frontera[3], string="STATUS")
            barras = frontera[1:3] if ierr == 0 else []
        else:
            barras = []
        barras_frontera.extend(barras)
    return list(set(barras_frontera))

def verify_island_isolation(psspy, bus1, bus2):
    """
    Comprueba que no exista camino electrico cerrado entre bus1 y bus2.
    Retorna True si estan aisladas (correcto), o False si hay vinculo no seccionado.
    """
    ierr, camino, rxvalue = psspy.rxpath(1, bus1, bus2, 100)
    savfilnam, _ = psspy.sfiles()

    if len(camino) > 0:
        print("-" * 120)
        print("Limites en caso: {}".format(savfilnam))
        print("No se creo la isla de forma correcta. Verificar vinculo en el camino:")
        print("\nNumero\tNombre\t\t\tArea")
        area_prev = None
        for b in camino:
            ierr_name, name = psspy.notona(b)
            ierr_area, area = psspy.busint(b, "AREA")
            indicador = "<----" if (area_prev and area != area_prev) else ""
            area_prev = area
            print("{}\t{}\t{}\t{}".format(b, (name or "").strip(), area, indicador))
        print("-" * 120)
        return False
    return True
