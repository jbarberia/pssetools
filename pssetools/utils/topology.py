# coding: latin-1
from __future__ import absolute_import, division, print_function, unicode_literals

import io
import os
import re
import shutil
import tempfile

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

def ramas_de(psspy, ibus):
    """Ramas y transformadores de una barra: conjunto de (barras ordenadas, circuito)."""
    ramas = set()
    ierr = psspy.inibrn(ibus, single=2)
    while ierr == 0:
        ierr, jbus, kbus, ckt = psspy.nxtbrn3(ibus)
        if ierr == 0:
            barras = tuple(sorted(b for b in (ibus, jbus, kbus) if b != 0))
            ramas.add((barras, ckt.strip()))
    return ramas


def en_servicio(psspy, barras, ckt):
    if len(barras) == 3:
        ierr, estado = psspy.tr3int(barras[0], barras[1], barras[2], ckt, "STATUS")
    else:
        ierr, estado = psspy.brnint(barras[0], barras[1], ckt, "STATUS")
    return ierr != 0 or estado != 0


def barras_vinculadas(psspy, barras):
    """Conjunto de barras unidas por ramas en servicio a alguna de las indicadas."""
    vinculadas = set(barras)
    pendientes = list(vinculadas)
    while pendientes:
        for extremos, ckt in ramas_de(psspy, pendientes.pop()):
            nuevas = set(extremos) - vinculadas
            if nuevas and en_servicio(psspy, extremos, ckt):
                vinculadas |= nuevas
                pendientes.extend(nuevas)
    return vinculadas


def leer_tablas_ncs(texto):
    """
    Lee las tablas de fuentes no convencionales (NCS) de un archivo .seq de PSS/E.
    Devuelve {nombre: [(x, ip, iq), ...]}.
    """
    seccion = re.search(
        "BEGIN NON-CONVENTIONAL SOURCE TABLE DATA(.*?)END OF NON-CONVENTIONAL SOURCE TABLE DATA",
        texto, re.DOTALL
    )
    if not seccion:
        return {}
    datos = "\n".join(l for l in seccion.group(1).splitlines() if not l.startswith("@!"))
    tablas = {}
    for nombre, valores in re.findall("'([^']*)' *,'[^']*' *,([^']*)", datos):
        # el ultimo renglon es el encabezado "0 / END OF ..."
        numeros = [float(x) for x in re.split(r"[\s,]+", re.sub("\n0 */.*|\n0 *$", "", valores)) if x]
        puntos = [tuple(numeros[k:k + 3]) for k in range(0, len(numeros) - 2, 3)]
        # 0,0,0 marca el final, y las x son crecientes
        while len(puntos) > 1 and puntos[-1] == (0.0, 0.0, 0.0):
            puntos.pop()
        tablas[nombre.strip()] = puntos
    return tablas


def leer_ncs(psspy, barras):
    """Datos NCS de las maquinas de las barras indicadas, para reponer_ncs."""
    if not hasattr(psspy, "seq_machine_ncs_data"):
        return []   # PSS/E 34 no los tiene
    ierr, enteros = psspy.amachint(-1, 4, ["NUMBER", "NCSTYP"])
    if ierr != 0:
        return []   # sin maquinas o sin datos de secuencia
    ierr, textos = psspy.amachchar(-1, 4, ["ID", "POSTBL", "NEGTBL"])
    ierr, reales = psspy.amachreal(-1, 4, ["IFMAX", "DBVMIN", "DBVMAX"])
    barras = set(barras)
    maquinas = [
        m for m in zip(*(enteros + textos + reales)) if m[1] != 0 and m[0] in barras
    ]
    if not maquinas:
        return []

    # PSS/E no tiene una API para leer los puntos de las tablas
    carpeta = tempfile.mkdtemp()
    try:
        archivo = os.path.join(carpeta, "ncs.seq")
        ierr = psspy.rwsq_2(0, 1, [1, 1, 1, 0, 1], 0, archivo)
        if ierr != 0:
            raise RuntimeError("No se pudieron leer las tablas NCS (ierr={})".format(ierr))
        with io.open(archivo, encoding="latin-1") as f:
            tablas = leer_tablas_ncs(f.read())
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)
    return [
        (ibus, ident, tipo, [ifmax, vmin, vmax],
         [(nombre, tablas.get(nombre.strip(), [])) for nombre in (tabla_1, tabla_2)])
        for ibus, tipo, ident, tabla_1, tabla_2, ifmax, vmin, vmax in maquinas
    ]


def quitar_ncs(psspy):
    """
    Quita los datos NCS de todas las maquinas y devuelve las barras que los tenian.
    Hay que hacerlo antes de eliminar barras: si queda alguno en el caso, PSS/E 36.6
    puede corromper la memoria y cerrarse.
    """
    if not hasattr(psspy, "seq_machine_ncs_data_purg"):
        return []
    ierr, (barras,) = psspy.amachint(-1, 4, "NUMBER")
    ierr, (ids,) = psspy.amachchar(-1, 4, "ID")
    return sorted(set(
        ibus for ibus, ident in zip(barras or [], ids or [])
        if psspy.seq_machine_ncs_data_purg(ibus, ident) == 0
    ))


def reponer_ncs(psspy, ncs):
    """Repone las tablas y los datos de maquina que devolvio leer_ncs."""
    for ibus, ident, tipo, limites, tablas in ncs:
        for nombre, puntos in tablas:
            if puntos and psspy.seq_ncs_table_type(nombre)[0] != 0:
                psspy.seq_ncs_table_data(
                    nombre, len(puntos), tipo,
                    [p[0] for p in puntos], [complex(p[1], p[2]) for p in puntos]
                )
        psspy.seq_machine_ncs_data(ibus, ident, tipo, limites, [nombre for nombre, _ in tablas])
        ierr, repuesto = psspy.macint(ibus, ident, "NCSTYP")
        if repuesto != tipo:
            raise RuntimeError(
                "No se pudo reponer el modelo NCS de la maquina {} en {}".format(ident, ibus)
            )


def get_island_buses(psspy, bus, fronteras):
    """
    Determina la lista de barras que pertenecen a la isla electrica que contiene a 'bus',
    tras abrir todos los elementos de frontera.
    """
    enable_all_buses(psspy)
    open_boundaries(psspy, fronteras)

    # No se usa treedat: PSS/E 36.6 se cierra con algunos casos
    if psspy.busexs(bus) != 0:
        return []
    return sorted(barras_vinculadas(psspy, [bus]))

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
