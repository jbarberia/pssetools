# -*- coding: utf-8 -*-
"""Verificación de corridas dinámicas contra los criterios de estabilidad (Anexo 1, PT CAMMESA).

Criterios evaluados desde el despeje de la falla (td + excl):
  - Tensión en barras de transporte (>= kv_min):
      V < 0,70 pu en algún instante               -> INESTABLE
      V < 0,80 pu durante más de 1 s continuo      -> INESTABLE
      V > 1,20 pu                                  -> NO CUMPLE
  - Frecuencia fuera de 48-53 Hz                   -> NO CUMPLE
      Se usa la frecuencia de las máquinas sincrónicas (derivada de ANGL), tomando la mediana
      de cada isla. El canal FREQ de barra pasa por un filtro de medición que da valores sin
      sentido físico (~37 Hz) durante ~1 s después de la falla: se informa sólo como dato.
  - Apertura angular en primera oscilación (td a td+2 s) > 120°, calculada dentro de cada isla
      (las máquinas se agrupan por velocidad final)                       -> NO CUMPLE
  - Deslizamiento de polos: máquina que se aparta > 300° de la mediana de su isla -> NO CUMPLE
Se excluyen las barras desconectadas por el evento (V ~ 0 al final) y las máquinas fuera de
servicio (ángulo constante). Ningún veredicto reemplaza mirar las curvas.
"""
from __future__ import absolute_import, division, print_function, unicode_literals

import io
import os
import re

import numpy as np
import pandas as pd

from pssetools.utils.outx import FastOutx

RE_V = re.compile(r"VOLT\s+(\d+)\s*\[(.*?)\s+([\d.]+)\]")
RE_A = re.compile(r"ANGL\s+(\d+)\s*\[(.*?)\s+[\d.]+\](\S+)")
RE_WPCM = re.compile(r"WPCM\s+(\d+)\s*\[")

V_INESTABLE = 0.7
V_BAJA = 0.8
T_V_BAJA = 1.0
V_ALTA = 1.2
F_MIN, F_MAX = 48.0, 53.0
ANG_MAX = 120.0
DESLIZ = 300.0

COLUMNAS = [
    "corrida", "resultado", "t_fin", "completa", "no_converge",
    "Vmin_post", "Vmin_barra", "t_Vmin", "T_bajo_08", "T08_barra",
    "Vmax_post", "Vmax_barra", "T_sobre_12", "V_final_min",
    "fmin", "fmax", "t_fmin", "fmin_maq", "fmax_maq", "fmin_barras", "fmax_barras",
    "dAng_max", "dAng_par", "dAng_global", "n_islas", "desliza_polos", "excluidas",
]


def _duracion_max(t, cond):
    """Mayor duración continua en la que cond es verdadera."""
    mejor, ini = 0.0, None
    for ti, c in zip(t, cond):
        if c and ini is None:
            ini = ti
        elif not c and ini is not None:
            mejor = max(mejor, ti - ini)
            ini = None
    if ini is not None:
        mejor = max(mejor, t[-1] - ini)
    return float(mejor)


def _seleccionar(labels):
    """Índices de los canales que usa la verificación."""
    return [i for i, c in enumerate(labels)
            if c.startswith(("VOLT", "FREQ", "ANGL", "WPCM"))]


def leer_corrida(path):
    """Lee los canales necesarios de un .outx (o .csv). Devuelve (t, {etiqueta: serie})."""
    if path.lower().endswith(".outx"):
        o = FastOutx(path)
        idx = _seleccionar(o.csv_labels)
        t = np.asarray(o.time, dtype=float)
        vals = np.asarray(o.values[:, idx], dtype=float)
        canales = dict((o.csv_labels[i], vals[:, k]) for k, i in enumerate(idx))
        return t, canales
    d = pd.read_csv(path)
    t = d["time"].values.astype(float)
    canales = dict((c, d[c].values.astype(float)) for c in d.columns
                   if c.startswith(("VOLT", "FREQ", "ANGL", "WPCM")))
    return t, canales


def leer_log(pdv):
    """Estado de la corrida según el .pdv: (completa, n_no_convergencias, timeout)."""
    if not pdv or not os.path.exists(pdv):
        return None, None, False
    with io.open(pdv, "r", encoding="latin-1") as f:
        texto = f.read()
    # dinamico.py escribe "\nFIN SIMULACION"; PSS/E suele comerse el primer carácter tras el salto
    return ("IN SIMULACION" in texto,
            texto.count("Network not converged"),
            "TIMEOUT" in texto)


def evaluar(t, canales, td, excl=0.03, kv_min=132.0):
    """Evalúa una corrida. t: tiempos; canales: {etiqueta: serie}. Devuelve un dict."""
    t = np.asarray(t, dtype=float)
    r = {"t_fin": round(float(t[-1]), 3)}
    post = t >= td + excl
    if not post.any():
        raise ValueError("no hay muestras despues del despeje (td={})".format(td))
    tp = t[post]

    # --- tensiones
    vmin, vmin_b, tvmin = 9.0, "", None
    vmax, vmax_b = 0.0, ""
    t08, t08_b, t12 = 0.0, "", 0.0
    excluidas, vfinal = [], []
    fin2 = t >= t[-1] - 2.0
    for c in sorted(canales):
        m = RE_V.match(c)
        if not m or float(m.group(3)) < kv_min:
            continue
        x = canales[c]
        if x[-1] < 0.05:
            excluidas.append(m.group(2).strip())
            continue
        barra = "{} {} {:.0f}kV".format(m.group(1), m.group(2).strip(), float(m.group(3)))
        xp = x[post]
        if xp.min() < vmin:
            vmin, vmin_b, tvmin = float(xp.min()), barra, float(tp[xp.argmin()])
        if xp.max() > vmax:
            vmax, vmax_b = float(xp.max()), barra
        t12 = max(t12, _duracion_max(tp, xp > V_ALTA))
        dur = _duracion_max(tp, xp < V_BAJA)
        if dur > t08:
            t08, t08_b = dur, barra
        vfinal.append(float(x[fin2].mean()))
    hay_v = vmin < 9.0
    r.update(
        Vmin_post=round(vmin, 3) if hay_v else None, Vmin_barra=vmin_b,
        t_Vmin=round(tvmin, 3) if tvmin is not None else None,
        T_bajo_08=round(t08, 3), T08_barra=t08_b,
        Vmax_post=round(vmax, 3) if hay_v else None, Vmax_barra=vmax_b,
        T_sobre_12=round(t12, 3),
        V_final_min=round(min(vfinal), 3) if vfinal else None,
        excluidas=",".join(excluidas),
    )

    # --- frecuencia de barra (sólo informativa)
    paso = max(float(np.median(np.diff(t))), 1e-4)
    fcs = [c for c in canales if c.startswith("FREQ") and canales[c][-1] > -0.5]
    if fcs:
        vent = max(int(round(0.3 / paso)), 1)
        fb = pd.DataFrame(np.column_stack([canales[c] for c in fcs]))
        fb = 50 * (1 + fb.rolling(vent, center=True, min_periods=1).median().values)
        postf = t >= td + 0.1
        if postf.any():
            r["fmin_barras"] = round(float(fb[postf].min()), 3)
            r["fmax_barras"] = round(float(fb[postf].max()), 3)

    # --- máquinas sincrónicas (ANGL sin modelo eólico asociado)
    eolicas = set(m.group(1) for m in (RE_WPCM.match(c) for c in canales) if m)
    ang = {}
    for c in sorted(canales):
        m = RE_A.match(c)
        if not m or m.group(1) in eolicas or "EO" in m.group(2):
            continue
        a = np.degrees(np.unwrap(np.radians(canales[c])))
        if np.ptp(a) > 1e-3:
            ang[m.group(2).strip() + ":" + m.group(3)] = a

    r["fmin"], r["fmax"] = 50.0, 50.0
    if ang:
        nombres = list(ang.keys())
        A = np.vstack([ang[n] for n in nombres])
        # frecuencia de máquina: f = 50 + (dθ/dt)/360 con promedio móvil de 50 ms
        tu, iu = np.unique(t, return_index=True)
        W = 50 + np.gradient(A[:, iu], tu, axis=1) / 360.0
        nv = max(int(round(0.05 / paso)), 1)
        W = pd.DataFrame(W.T).rolling(nv, center=True, min_periods=1).mean().values.T
        pm = tu >= td + excl
        Wp = W[:, pm]
        r["fmin_maq"] = "{} {:.2f}".format(nombres[int(Wp.min(axis=1).argmin())], Wp.min())
        r["fmax_maq"] = "{} {:.2f}".format(nombres[int(Wp.max(axis=1).argmax())], Wp.max())

        A = A - A[:, :1]
        # islas: las máquinas de una misma isla terminan con la misma velocidad (pendiente de
        # los últimos 3 s); se separa donde la pendiente salta más de 5 °/s
        fin3 = t >= t[-1] - 3.0
        if fin3.sum() > 5:
            pend = np.array([np.polyfit(t[fin3], a[fin3], 1)[0] for a in A])
        else:
            pend = np.zeros(len(A))
        orden = np.argsort(pend)
        grupos, actual = [], [orden[0]]
        for i, j in zip(orden[:-1], orden[1:]):
            if pend[j] - pend[i] > 5.0:
                grupos.append(actual)
                actual = []
            actual.append(j)
        grupos.append(actual)
        validos = [g for g in grupos if len(g) >= 2]
        r["n_islas"] = len(grupos)

        fmin_i, fmax_i, tmin_i = 99.0, 0.0, None
        for g in grupos:
            fi = np.median(Wp[g], axis=0)
            if fi.min() < fmin_i:
                fmin_i, tmin_i = float(fi.min()), float(tu[pm][fi.argmin()])
            fmax_i = max(fmax_i, float(fi.max()))
        r["fmin"], r["fmax"], r["t_fmin"] = round(fmin_i, 3), round(fmax_i, 3), round(tmin_i, 3)

        # apertura angular en primera oscilación, dentro de cada isla
        v1 = (t >= td) & (t <= td + 2.0)
        mejor = (0.0, "")
        if v1.any():
            for g in validos or [list(range(len(A)))]:
                Ag = A[g][:, v1]
                spread = Ag.max(axis=0) - Ag.min(axis=0)
                k = int(spread.argmax())
                if spread[k] > mejor[0]:
                    col = Ag[:, k]
                    mejor = (float(spread[k]), "{} / {}".format(
                        nombres[g[int(col.argmax())]], nombres[g[int(col.argmin())]]))
            sp_all = A[:, v1].max(axis=0) - A[:, v1].min(axis=0)
            r["dAng_global"] = round(float(sp_all.max()), 1)
        r["dAng_max"] = round(mejor[0], 1)
        r["dAng_par"] = mejor[1]

        # deslizamiento de polos (sin máquinas disparadas: ángulo congelado al final)
        vt = t >= td
        desliz = []
        for g in validos:
            g = [i for i in g if np.ptp(A[i, fin3]) > 1e-4]
            if len(g) < 3:
                continue
            Ag = A[g][:, vt]
            dev = Ag - np.median(Ag, axis=0)
            for j, i in enumerate(g):
                if np.abs(dev[j]).max() > DESLIZ:
                    desliz.append(nombres[i])
        r["desliza_polos"] = ",".join(desliz)

    # --- veredicto (tolerancia de 1 µs en las duraciones)
    inestable = hay_v and (vmin < V_INESTABLE or t08 > T_V_BAJA + 1e-6)
    no_cumple = ((hay_v and vmax > V_ALTA) or r["fmin"] < F_MIN or r["fmax"] > F_MAX
                 or r.get("dAng_max", 0) > ANG_MAX or bool(r.get("desliza_polos")))
    r["resultado"] = "INESTABLE" if inestable else ("NO CUMPLE" if no_cumple else "OK")
    return r


def buscar_corridas(carpeta, patron=""):
    """Lista (nombre, archivo de datos, .pdv) de cada subcarpeta de resultados."""
    corridas = []
    for nombre in sorted(os.listdir(carpeta)):
        sub = os.path.join(carpeta, nombre)
        if not os.path.isdir(sub) or (patron and patron not in nombre):
            continue
        archivos = os.listdir(sub)
        datos = None
        for ext in (".outx", ".csv"):
            if nombre + ext in archivos:
                datos = os.path.join(sub, nombre + ext)
                break
            otros = sorted(a for a in archivos if a.lower().endswith(ext))
            if otros:
                datos = os.path.join(sub, otros[0])
                break
        pdvs = sorted(a for a in archivos if a.lower().endswith(".pdv"))
        pdv = os.path.join(sub, pdvs[0]) if pdvs else None
        corridas.append((nombre, datos, pdv))
    return corridas


def verificar_carpeta(carpeta, td, excl=0.03, kv_min=132.0, patron="", log=print):
    """Evalúa todas las corridas de la carpeta. Devuelve una lista de dicts (una fila por corrida)."""
    filas = []
    for nombre, datos, pdv in buscar_corridas(carpeta, patron):
        completa, no_conv, timeout = leer_log(pdv)
        fila = {"corrida": nombre, "completa": completa, "no_converge": no_conv}
        if datos is None:
            fila["resultado"] = "SIN DATOS"
        else:
            try:
                t, canales = leer_corrida(datos)
                fila.update(evaluar(t, canales, td, excl, kv_min))
            except Exception as e:
                fila["resultado"] = "ERROR: {}".format(e)
        # una corrida cortada nunca se informa como OK: el estado va primero
        if timeout or completa is False:
            estado = "TIMEOUT" if timeout else "INCOMPLETA"
            if fila.get("t_fin") is not None:
                fila["resultado"] = "{} ({} hasta t={} s)".format(estado, fila["resultado"], fila["t_fin"])
            else:
                fila["resultado"] = "{} ({})".format(estado, fila["resultado"])
        log("{:<60} {}".format(nombre, fila["resultado"]))
        filas.append(fila)
    return filas


def _texto(v):
    if v is None:
        return u""
    if isinstance(v, bool):
        return u"SI" if v else u"NO"
    if isinstance(v, bytes):
        return v.decode("latin-1")
    return u"{}".format(v)


def escribir_tsv(filas, salida):
    """Escribe la tabla en TSV (UTF-8 con BOM, para abrir directo en Excel)."""
    carpeta = os.path.dirname(os.path.abspath(salida))
    if not os.path.isdir(carpeta):
        os.makedirs(carpeta)
    with io.open(salida, "w", encoding="utf-8-sig", newline=u"") as f:
        f.write(u"\t".join(COLUMNAS) + u"\n")
        for fila in filas:
            celdas = [_texto(fila.get(c)).replace(u"\t", u" ") for c in COLUMNAS]
            f.write(u"\t".join(celdas) + u"\n")
    return salida
