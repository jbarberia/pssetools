# coding: latin-1
"""
Equivalente de cortocircuito
----------------------------

Reemplaza la red externa por un equivalente que conserva las impedancias de
falla y el flujo de carga de la red interna.

Por ejemplo para seccionar el NOA usar como límite:

8000 2620
LII 5016 8011 1
LII 6006 8004 1

siendo 8000 una barra interna a la isla y 2620 una barra externa a la isla para 
poder verificar si se desmembra correctamente el sistema.

Los tipos son LII (linea), TR (transformador de dos arrollamientos), T3
(transformador de tres arrollamientos: T3 i j k ckt) y SYS (switch de sistema).

Al terminar compara las impedancias de falla de las barras de frontera contra
el caso original y avisa si alguna difiere en mas de 1 %.
"""
from pssetools.programs import BaseProgram
from pssetools.utils.topology import (
    ErrorDeElemento,
    parse_boundaries,
    get_island_buses,
    get_boundary_buses,
    set_element_status,
    verify_island_isolation,
)

# Diferencia admitida en las impedancias de falla del equivalente
TOLERANCIA = 0.01
# Impedancia (pu) desde la cual se considera que una secuencia esta abierta
Z_ABIERTO = 9999.0
# Las ramas equivalentes con impedancia (pu) mayor a esta se descartan
Z_UMBRAL = 1000.0


def _verificar(ierr, accion):
    if ierr != 0:
        raise RuntimeError("Error de PSS/E al {} (ierr={})".format(accion, ierr))


def _subsistema(psspy, sid, barras):
    psspy.bsys(sid, 0, [0.0, 0.0], 0, [], len(barras), barras, 0, [], 0, [])


def _eliminar_barras(psspy, barras):
    # De a una: en PSS/E 36.6 eliminar muchas juntas puede corromper el caso
    psspy.progress_output(6)
    try:
        for ibus in barras:
            _subsistema(psspy, 1, [ibus])
            _verificar(psspy.extr(1, 0, [0, 0]), "eliminar la barra {}".format(ibus))
    finally:
        psspy.progress_output(1)


def _todas_las_barras(psspy):
    ierr, (barras,) = psspy.abusint(-1, 2, "NUMBER")
    _verificar(ierr, "leer las barras")
    return barras


def _id_libre(usados):
    for ckt in ["99"] + ["E{}".format(i) for i in range(10)]:
        if ckt not in usados:
            return ckt
    raise RuntimeError("No hay identificadores libres para el equivalente")


def _ramas_de(psspy, ibus):
    """Ramas y transformadores de una barra: conjunto de (barras ordenadas, circuito)."""
    ramas = set()
    ierr = psspy.inibrn(ibus, single=2)
    while ierr == 0:
        ierr, jbus, kbus, ckt = psspy.nxtbrn3(ibus)
        if ierr == 0:
            barras = tuple(sorted(b for b in (ibus, jbus, kbus) if b != 0))
            ramas.add((barras, ckt.strip()))
    return ramas


def _en_servicio(psspy, barras, ckt):
    if len(barras) == 3:
        ierr, estado = psspy.tr3int(barras[0], barras[1], barras[2], ckt, "STATUS")
    else:
        ierr, estado = psspy.brnint(barras[0], barras[1], ckt, "STATUS")
    return ierr != 0 or estado != 0


def _acoplamientos(psspy):
    """Pares de lineas con impedancia mutua de secuencia cero, como pares de barras."""
    ierr, datos = psspy.azmutint(-1, 1, 1, 1, 1, [
        "BR1_FROMNUMBER", "BR1_TONUMBER", "BR2_FROMNUMBER", "BR2_TONUMBER"
    ])
    if ierr != 0 or not datos or not datos[0]:
        return []
    return [((a, b), (c, d)) for a, b, c, d in zip(*datos)]


def ampliar_isla(isla, acoplamientos):
    """
    Agrega a la isla el extremo externo de las fronteras que tienen un acoplamiento
    mutuo con una linea interna: el acoplamiento solo se conserva con la linea real.
    """
    isla = set(isla)
    cambio = True
    while cambio:
        cambio = False
        for par in acoplamientos:
            for linea, otra in (par, par[::-1]):
                interna = isla.issuperset(linea)
                cruza = len(isla.intersection(otra)) == 1
                if interna and cruza:
                    isla.update(otra)
                    cambio = True
    return isla


def _maquinas(psspy):
    ierr, (barras,) = psspy.amachint(-1, 4, "NUMBER")
    ierr, (ids,) = psspy.amachchar(-1, 4, "ID")
    return list(zip(barras or [], ids or []))


def _linealizar(psspy):
    """
    Saca del caso en memoria los modelos no lineales: la proteccion MOV de los
    capacitores serie y las fuentes no convencionales (NCS), que pasan a aportar
    como maquinas convencionales. Con ellos PSS/E 36 no informa las impedancias de
    falla. Devuelve las barras que tenian NCS.
    """
    ierr, (ids,) = psspy.abrnchar(string=["ID"])
    ierr, (desde, hasta, mov) = psspy.abrnint(string=["FROMNUMBER", "TONUMBER", "MOVTYPE"])
    for i, j, ckt, m in zip(desde or [], hasta or [], ids or [], mov or []):
        if m != 0:
            psspy.seq_branch_data_3(i, j, ckt, intgar1=0, realar8=0.0)

    if not hasattr(psspy, "seq_machine_ncs_data_purg"):
        return []  # PSS/E 34 no tiene NCS
    return sorted(set(
        ibus for ibus, ident in _maquinas(psspy)
        if psspy.seq_machine_ncs_data_purg(ibus, ident) == 0
    ))


def impedancias_de_falla(psspy, barras):
    """
    Devuelve {barra: (z1, z2, z0)} en pu, vistas desde cada barra. Modifica
    el caso en memoria (ver _linealizar).
    """
    import pssarrays  # type: ignore

    _linealizar(psspy)
    psspy.short_circuit_warning(0)
    psspy.short_circuit_units(0)
    psspy.short_circuit_z_units(0)
    psspy.short_circuit_coordinates(0)
    psspy.short_circuit_z_coordinates(0)

    impedancias = {}
    for ibus in barras:
        _subsistema(psspy, 0, [ibus])
        rlst = pssarrays.ascc_currents(
            0, 0,
            flt3ph=1, fltlg=1, fltllg=0, fltll=0,
            linout=0, linend=0, voltop=0, genxop=0,
            tpunty=0, dcload=0, zcorec=1, lnchrg=0,
            shntop=0, loadop=0, machpq=0, volts=1.0,
            relfile="", fcdfile="", scfile="nooutput",
            rptop=-1, rptlvl=0
        )
        if rlst.ierr != 0 or not rlst["thevzpu"]:
            raise RuntimeError(
                "No se pudo calcular el cortocircuito en la barra {} (ierr={})".format(ibus, rlst.ierr)
            )
        z = rlst["thevzpu"][0]
        if z["z1"] == 0:
            raise RuntimeError("PSS/E no informo la impedancia de falla de la barra {}".format(ibus))
        impedancias[ibus] = (z["z1"], z["z2"], z["z0"])
    return impedancias


def comparar_impedancias(original, equivalente):
    """
    Imprime la diferencia de impedancias de falla barra por barra.
    Devuelve las barras que superan la tolerancia.
    """
    malas = []
    print("\nImpedancias de falla: diferencia del equivalente contra el original")
    print("{:>8} {:>10} {:>10} {:>10}".format("Barra", "Z1 [%]", "Z2 [%]", "Z0 [%]"))
    for ibus in sorted(original):
        difs = []
        for z_ori, z_eq in zip(original[ibus], equivalente[ibus]):
            abierto = [z == 0 or abs(z) >= 1000.0 for z in (z_ori, z_eq)]
            if all(abierto):
                difs.append(0.0)
            elif any(abierto):
                difs.append(float("inf"))
            else:
                difs.append(abs(z_eq - z_ori) / abs(z_ori))
        print("{:>8} {:>10.2f} {:>10.2f} {:>10.2f}".format(ibus, *[100 * d for d in difs]))
        if not max(difs) <= TOLERANCIA:
            malas.append(ibus)
    return malas


class Equivalente(BaseProgram):
    order = 61
    
    def get_parameters(self):
        """Returns the parameter definitions and characteristics for ACCC."""
        return [
            {
                "name": "infile",
                "label": "Input File (.sav):",
                "type": "file",
                "default": "",
            },            
            {
                "name": "ofile",
                "label": "Output File (.sav):",
                "type": "file",
                "default": "",
            },
            {
                "name": "limit_file",
                "label": "Limites (.txt):",
                "type": "file",
                "default": "",
            },            
        ]
    def run(self, parsed_params):        
        self.main(**parsed_params)

            
    def main(self, infile, ofile, limit_file, output_dir=".", temp_dir=".", **kwargs):        
        psspy = self.psspy
        psspy.psseinit()

        # 1. Leer fronteras
        _verificar(psspy.case(infile), "abrir {}".format(infile))
        bus_1, bus_2, fronteras = parse_boundaries(limit_file)
        barras_frontera = get_boundary_buses(psspy, fronteras)

        # 2. Validar que las fronteras aislan la red interna
        isla = get_island_buses(psspy, bus_1, fronteras)
        if not isla:
            raise ValueError("No se encontro la barra interna {} en el caso".format(bus_1))
        if not verify_island_isolation(psspy, bus_1, bus_2):
            return
        if not set(isla).intersection(barras_frontera):
            raise ValueError("Ninguna frontera toca la red interna")

        _verificar(psspy.case(infile), "abrir {}".format(infile))
        ierr, _ = psspy.amachcplx(-1, 4, "ZPOS")
        if ierr == 7:
            raise ValueError("El caso no tiene datos de secuencia")
        pedida = set(isla)
        isla = ampliar_isla(pedida, _acoplamientos(psspy))
        if isla != pedida:
            print(
                "Se conservan tambien las barras externas {}: su linea de frontera tiene "
                "acoplamiento mutuo con una linea interna.".format(sorted(isla - pedida))
            )
        barras_dentro = sorted(
            ibus for ibus in isla
            if any(not isla.issuperset(barras) for barras, _ in _ramas_de(psspy, ibus))
        )
        if not barras_dentro:
            raise ValueError(
                "No queda red externa para reducir: los acoplamientos mutuos obligan a conservarla toda"
            )
        original = impedancias_de_falla(psspy, barras_dentro)

        # 3. Reducir la red externa y ponerla en el caso original
        equivalente = self._reducir_red_externa(infile, isla, barras_dentro)
        self._armar_caso(infile, isla, barras_dentro, equivalente)

        # 4. Resolver, comparar contra el original y guardar
        psspy.fnsl()
        converge = psspy.solved() == 0
        _verificar(psspy.save(ofile), "guardar {}".format(ofile))
        if not converge:
            # Sin solucion el calculo de cortocircuito puede cerrar PSS/E
            print(
                "ATENCION: el flujo de carga del equivalente no converge y no se pudo "
                "verificar. No usar para estudios. Guardado en: {}".format(ofile)
            )
            return
        _verificar(psspy.case(ofile), "abrir {}".format(ofile))
        malas = comparar_impedancias(original, impedancias_de_falla(psspy, barras_dentro))
        psspy.case(ofile)
        if malas:
            print(
                "ATENCION: el equivalente NO reproduce las impedancias de falla en: {}. "
                "No usar para estudios.".format(", ".join(str(b) for b in malas))
            )
        print("Equivalente de cortocircuito guardado en: {}".format(ofile))

    def _aislar_red_externa(self, isla, barras_dentro):
        """Deja solo la red externa, las fronteras y las barras de frontera vacias."""
        psspy = self.psspy
        _eliminar_barras(psspy, [
            b for b in _todas_las_barras(psspy) if b in isla and b not in barras_dentro
        ])

        a_abrir = set()
        for ibus in barras_dentro:
            a_abrir.update(r for r in _ramas_de(psspy, ibus) if isla.issuperset(r[0]))
        for barras, ckt in a_abrir:
            ident = list(barras) + [ckt]
            try:
                set_element_status(psspy, "T3" if len(barras) == 3 else "LII", ident)
            except ErrorDeElemento as e:
                if not e.tipo_real:
                    raise
                set_element_status(psspy, e.tipo_real, ident)

        _subsistema(psspy, 1, barras_dentro)
        for enteros, textos, eliminar in [
            (psspy.amachint, psspy.amachchar, psspy.purgmac),
            (psspy.aloadint, psspy.aloadchar, psspy.purgload),
            (psspy.afxshuntint, psspy.afxshuntchar, psspy.purgshunt),
            (psspy.aindmacint, psspy.aindmacchar, psspy.purgindmac),
        ]:
            ierr, (barras,) = enteros(1, 4, "NUMBER")
            ierr, (ids,) = textos(1, 4, "ID")
            for ibus, ident in zip(barras or [], ids or []):
                eliminar(ibus, ident)
        for ibus in barras_dentro:
            psspy.purgsws(ibus)

        # Lo que quedo sin vinculo de alterna con la frontera no aporta a la falla, y
        # puede cerrar PSS/E 36 al reducir
        vinculadas = set(barras_dentro)
        pendientes = list(barras_dentro)
        while pendientes:
            for barras, ckt in _ramas_de(psspy, pendientes.pop()):
                nuevas = set(barras) - vinculadas
                if not nuevas or not _en_servicio(psspy, barras, ckt):
                    continue
                vinculadas |= nuevas
                pendientes.extend(nuevas)
        _eliminar_barras(psspy, [b for b in _todas_las_barras(psspy) if b not in vinculadas])

    def _reducir_red_externa(self, infile, isla, barras_dentro):
        """
        Reduce la red externa a las barras de frontera con la actividad SCEQ, que
        conserva el acoplamiento entre ellas. Devuelve maquinas, ramas y shunts.
        """
        psspy = self.psspy
        _verificar(psspy.case(infile), "abrir {}".format(infile))
        self._aislar_red_externa(isla, barras_dentro)

        # SCEQ no admite cargas: se pasan a shunt con su admitancia actual, que
        # es como las representa el calculo de cortocircuito
        ierr, (barras, estados) = psspy.abusint(-1, 1, ["NUMBER", "TYPE"])
        ierr, (tensiones,) = psspy.abusreal(-1, 1, "PU")
        tension = dict(zip(barras, tensiones))
        ierr, (barras,) = psspy.aloadint(-1, 1, "NUMBER")
        ierr, (potencias, homopolares) = psspy.aloadcplx(-1, 1, ["TOTALACT", "YZERO"])
        cargas = {}
        for ibus, s, y0 in zip(barras or [], potencias or [], homopolares or []):
            previo = cargas.get(ibus, (0, 0))
            cargas[ibus] = (previo[0] + s.conjugate() / tension[ibus] ** 2, previo[1] + y0)
        for ibus, (y1, y0) in cargas.items():
            carga = "convertir la carga de la barra {}".format(ibus)
            ierr = psspy.shunt_data(ibus, "ZQ", 1, [y1.real, y1.imag])
            _verificar(max(ierr, 0), carga)
            ierr = psspy.seq_fixed_shunt_data(ibus, "ZQ", [y0.real, y0.imag])
            _verificar(max(ierr, 0), carga)

        ncs = _linealizar(psspy)
        if ncs:
            print(
                "ATENCION: las maquinas externas con modelo NCS se reducen como convencionales, "
                "con su impedancia de secuencia. Barras: {}".format(", ".join(str(b) for b in ncs))
            )
        # Condiciones clasicas, sin tocar taps, capacidades ni shunts
        _verificar(psspy.flat_2([1, 0, 0, 0, 0, 0, 0, 3], [0.0, 0.0]), "preparar la reduccion")
        _verificar(psspy.cong(1), "convertir los generadores externos")

        externas = [b for b in _todas_las_barras(psspy) if b not in isla]
        _subsistema(psspy, 1, externas)
        ierr = psspy.sceq(1, 0, 1, Z_UMBRAL, "", "")
        if ierr == 11:
            raise RuntimeError(
                "La red externa tiene subestaciones con detalle de nodos, que PSS/E no puede reducir"
            )
        _verificar(ierr, "reducir la red externa")
        return self._leer_equivalente()

    def _leer_equivalente(self):
        psspy = self.psspy
        eq = {"maquinas": {}, "ramas": [], "shunts": {}}

        ierr, (barras,) = psspy.amachint(-1, 3, "NUMBER")
        ierr, (z1, z2, z0) = psspy.amachcplx(-1, 3, ["ZPOS", "ZNEG", "ZZERO"])
        for ibus, a, b, c in zip(barras or [], z1 or [], z2 or [], z0 or []):
            eq["maquinas"][ibus] = (a, b, c)

        ierr, (desde, hasta) = psspy.abrnint(-1, 1, 1, 1, 1, ["FROMNUMBER", "TONUMBER"])
        ierr, (z1, z0) = psspy.abrncplx(-1, 1, 1, 1, 1, ["RX", "RXZERO"])
        eq["ramas"] = list(zip(desde or [], hasta or [], z1 or [], z0 or []))

        ierr, (barras,) = psspy.afxshuntint(-1, 3, "NUMBER")
        ierr, (y1, y0) = psspy.afxshuntcplx(-1, 3, ["SHUNTNOM", "GBZERO"])
        for ibus, a, b in zip(barras or [], y1 or [], y0 or []):
            previo = eq["shunts"].get(ibus, (0, 0))
            eq["shunts"][ibus] = (previo[0] + a, previo[1] + b)
        return eq

    def _armar_caso(self, infile, isla, barras_dentro, eq):
        """Cambia la red externa del caso original por el equivalente."""
        psspy = self.psspy
        _verificar(psspy.case(infile), "abrir {}".format(infile))
        previos = dict((b, psspy.busmsm(b)[1]) for b in isla)
        enlaces = self._enlaces_dc()
        _eliminar_barras(psspy, [b for b in _todas_las_barras(psspy) if b not in isla])
        if self._enlaces_dc() < enlaces:
            print(
                "ATENCION: la red externa tiene enlaces de continua, que el equivalente reemplaza "
                "por inyecciones fijas. Aunque las impedancias coincidan, las corrientes de falla "
                "pueden diferir de las del caso original."
            )

        ids_ramas = {}
        ierr, (desde, hasta) = psspy.abrnint(-1, 1, 1, 4, 1, ["FROMNUMBER", "TONUMBER"])
        ierr, (ids,) = psspy.abrnchar(-1, 1, 1, 4, 1, ["ID"])
        for i, j, ckt in zip(desde or [], hasta or [], ids or []):
            ids_ramas.setdefault(frozenset((i, j)), set()).add(ckt.strip())
        for i, j, z1, z0 in eq["ramas"]:
            ckt = _id_libre(ids_ramas.get(frozenset((i, j)), ()))
            rama = "agregar la rama equivalente {}-{}".format(i, j)
            ierr = psspy.branch_data_3(i, j, ckt, realar1=z1.real, realar2=z1.imag)
            _verificar(max(ierr, 0), rama)
            ierr = psspy.seq_branch_data_3(i, j, ckt, realar1=z0.real, realar2=z0.imag)
            _verificar(max(ierr, 0), rama)

        for ibus, (y1, y0) in eq["shunts"].items():
            ident = _id_libre(self._ids_en_barra(ibus, psspy.afxshuntint, psspy.afxshuntchar))
            shunt = "agregar el shunt equivalente en {}".format(ibus)
            ierr = psspy.shunt_data(ibus, ident, 1, [y1.real, y1.imag])
            _verificar(max(ierr, 0), shunt)
            ierr = psspy.seq_fixed_shunt_data(ibus, ident, [y0.real, y0.imag])
            _verificar(max(ierr, 0), shunt)

        # Las maquinas equivalentes inyectan lo que falta para mantener el flujo
        # previo. Se miran todas las barras porque un enlace de continua hacia la red
        # externa puede terminar en una barra que no es frontera
        faltantes = dict((b, psspy.busmsm(b)[1] - previos[b]) for b in isla)
        for ibus, falta in sorted(faltantes.items()):
            if ibus in eq["maquinas"] or abs(falta) > 0.1:
                self._agregar_maquina(ibus, -falta, eq["maquinas"].get(ibus, (0, 0, 0)))

        # Si el slack quedo afuera usa el generador mas grande
        ierr, (tipos,) = psspy.abusint(-1, 1, "TYPE")
        if 3 not in tipos:
            ierr, (potencias,) = psspy.agenbusreal(-1, 1, "PGEN")
            ierr, (barras,) = psspy.agenbusint(-1, 1, "NUMBER")
            if barras:
                psspy.bus_chng_4(max(zip(potencias, barras))[1], 0, intgar1=3)

    def _enlaces_dc(self):
        psspy = self.psspy
        return sum(
            contar(-1, 1, 1)[1] or 0
            for contar in (psspy.a2trmdccount, psspy.avscdccount, psspy.amultitrmdccount)
        )

    def _ids_en_barra(self, ibus, enteros, textos):
        ierr, (barras,) = enteros(-1, 4, "NUMBER")
        ierr, (ids,) = textos(-1, 4, "ID")
        return set(i.strip() for b, i in zip(barras or [], ids or []) if b == ibus)

    def _agregar_maquina(self, ibus, potencia, impedancias):
        psspy = self.psspy
        accion = "agregar la maquina equivalente en {}".format(ibus)
        z1, z2, z0 = [z if z != 0 else complex(0, Z_ABIERTO) for z in impedancias]
        ident = _id_libre(self._ids_en_barra(ibus, psspy.amachint, psspy.amachchar))
        p, q = potencia.real, potencia.imag

        ierr, tipo = psspy.busint(ibus, "TYPE")
        if tipo == 1:
            ierr, tension = psspy.busdat(ibus, "PU")
            psspy.bus_chng_4(ibus, 0, intgar1=2)
            _verificar(max(psspy.plant_data(ibus, 0, [tension, 100.0]), 0), accion)
        ierr = psspy.machine_data_2(
            ibus, ident,
            realar1=p, realar2=q, realar3=q, realar4=q, realar5=p, realar6=p,
            realar7=psspy.sysmva(), realar8=z1.real, realar9=z1.imag
        )
        _verificar(max(ierr, 0), accion)
        ierr = psspy.seq_machine_data_4(
            ibus, ident,
            realar1=z1.real, realar2=z1.imag, realar3=z2.real, realar4=z2.imag,
            realar5=z0.real, realar6=z0.imag, realar7=z1.imag, realar8=z1.imag
        )
        _verificar(max(ierr, 0), accion)

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Equivalente de cortocircuito\n"
            "----------------------------\n"
            "Realiza un equivalente de cortocircuito.\n\n"
            "El archivo de limites define las fronteras del sistema. Ejemplo:\n\n"
            "  8000 2620\n"
            "  LII 5016 8011 1\n"
            "  LII 6006 8004 1\n\n"
            "Tipos: LII linea, TR transformador, T3 transformador de tres\n"
            "arrollamientos (T3 i j k ckt), SYS switch de sistema.\n\n"
            "siendo 8000 una barra interna a la isla y 2620 una barra externa."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "-i", "--infile",
        required=True,
        help="Ruta al caso de entrada (.sav)."
    )

    parser.add_argument(
        "-f", "--ofile",
        required=True,
        help="Ruta del caso de salida (.sav)."
    )

    parser.add_argument(
        "-l", "--limit-file",
        required=True,
        dest="limit_file",
        help="Ruta al archivo de limites (.txt)."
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

    program = Equivalente()
    program.main(
        infile=args.infile,
        ofile=args.ofile,
        limit_file=args.limit_file,
        output_dir=args.output_dir,
        temp_dir=args.temp_dir,
    )
