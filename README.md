# pssetools

[![Python Version](https://img.shields.io/badge/python-3.7%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![GitHub issues](https://img.shields.io/github/issues/jbarberia/pssetools)](https://github.com/jbarberia/pssetools/issues)

**pssetools** es una colección de módulos, scripts y utilidades en Python para automatizar, analizar y extender las capacidades de Siemens PSS®E. Este proyecto busca simplificar tareas repetitivas como la ejecución de flujos de carga, simulaciones dinámicas y la extracción/procesamiento de resultados.

## 🚀 Características principales

* **Automatización:** Scripts listos para ejecutar simulaciones masivas.
* **Extracción de datos:** Convierte los resultados de PSS®E (.sav, .out) a formatos manejables (Pandas DataFrames, CSV, Excel).
* **Gestión de la API:** Funciones envolventes (*wrappers*) que facilitan la inicialización de `psspy` y la configuración del entorno.

## 📋 Requisitos previos

Para utilizar esta librería, es **estrictamente necesario** contar con:

1. Una instalación válida y con licencia de **Siemens PSS®E** (v34 o v36 recomendadas).
2. **Python** compatible con tu versión de PSS®E (por ejemplo, Python 2.7 para versiones antiguas, o Python 3.14 para PSS®E 36).
3. Dependencias de Python (listadas en `requirements.txt`).

## 🛠️ Instalación

```bash
C:\python27\python.exe -m pip install pandas openpyxl
C:\python27\python.exe -m pip install git+https://github.com/jbarberia/pssetools

C:\python314\python.exe -m pip install pandas openpyxl PyMuPDF
C:\python314\python.exe -m pip install git+https://github.com/jbarberia/pssetools
```

## 📋 Requisitos

* **Siemens PSS®E** con licencia válida (v33, v34 o v35).
* **Python**: Debe coincidir con el intérprete de tu versión de PSS®E (Python 2.7 o Python 3.x).
* **Librerías externas:** (Instalar vía `pip`)
  * `pandas` (para exportación de resultados a Excel).
  * `openpyxl` (motor de Excel para pandas).
  * `PyMuPDF` (para corrección y recorte de SLDs a PDF).


## ¿Como se usa?

En la termina interactiva del PSSE poner:

```
import pssetools
pssetools.gui()
```

![assets/gui.png](assets/gui.png)

### Sin bloquear PSS/E

Dentro de PSS/E, `pssetools.gui()` abre la ventana en un proceso aparte y devuelve el control
enseguida: se puede seguir usando PSS/E con la ventana abierta. Volver a llamarla la trae al frente.

* Los programas, los asistentes y *Sensitivity Analysis* trabajan sobre la sesion abierta, como
  antes. Mientras un programa corre, PSS/E queda ocupado, porque `psspy` solo admite su hilo
  principal; la ventana sigue respondiendo.
* La salida de los programas sale en la consola de PSS/E. El resultado queda en la barra inferior.
* Con un dialogo de PSS/E abierto no se ejecuta nada: la ventana avisa.
* Los errores de la ventana quedan en `%LOCALAPPDATA%\pssetools\gui.log`.

`pssetools.gui(blocking=True)` usa la forma anterior, en el mismo proceso. Es tambien la que se usa
fuera de PSS/E.

## Analisis de sensibilidad

La herramienta se abre desde `Tools > Sensitivity Analysis...` dentro de la
interfaz principal. Debe ejecutarse en el interprete de Python asociado a la
instalacion activa de PSS/E, con un caso cargado cuando se seleccionan ramas,
barras o interfaces.

### Archivo DFX

El boton `DFAX...` permite generar o regenerar el archivo de factores de
distribucion. El dialogo recibe:

* archivo de subsistemas (`.sub`);
* archivo de elementos monitoreados (`.mon`);
* archivo de contingencias (`.con`);
* archivo de salida (`.dfx`).

Al seleccionar un DFX existente, la herramienta intenta recuperar desde su
metadata los archivos `.sub`, `.mon` y `.con` asociados. Las casillas de
ordenamiento y monitoreo de lineas fuera de servicio aparecen activadas por
defecto.

### Calculo y resultados

`Solve` utiliza las APIs nativas de PSS/E según el dispositivo elegido:

* `sensitivity_flow` para una rama o transformador;
* `sensitivity_flows` para ramas de un subsistema;
* `sensitivity_voltage` para una barra;
* `sensitivity_voltages` para barras de un subsistema;
* `sensitivity_interface` para una interfaz.

El reporte textual se escribe en el directorio temporal configurado en
`Paths > Configure Paths...` como `sensitivity_report.txt`. Luego se procesa
como tabla Excel en `sensitivity_report.xlsx`.

Las primeras columnas identifican el elemento estudiado:

| Columna | Descripcion |
| --- | --- |
| `FROM_BUS` | Numero de la barra de origen |
| `FROM_BUS_NAME` | Nombre de la barra de origen |
| `FROM_BUS_KV` | Nivel de tension de la barra de origen |
| `TO_ELEMENT` | Rama, transformador o interfaz estudiada |
| `BUS`, `BUS_NAME` | Barra que aporta el factor de sensibilidad |
| `SENSITIVITY` | Factor calculado por PSS/E |

Para exportar a Excel se requiere `pandas` y `openpyxl`. El parser tambien
reconoce reportes con secciones `GENERATOR BUS`, `LOAD BUS` y `BUS NAME`.

## Simulacion dinamica y verificacion de criterios

**Simulacion Dinamica** (`programs/dinamico.py`) acepta un timeout por corrida
(`--timeout` en segundos; vacio = sin limite). Con timeout, cada corrida se ejecuta
en un proceso aparte que se termina si lo supera, aunque PSS/E haya quedado colgado
(por ejemplo, en el dialogo de "Floating-Point Exception"). La corrida cortada queda
anotada en su `.pdv` y el programa termina con codigo 2.

**Verificacion de Criterios Dinamicos** (`programs/verifica_dinamico.py`) toma la
carpeta de resultados (una subcarpeta por corrida con su `.outx` o `.csv` y su `.pdv`)
y escribe una tabla `.tsv` con una fila por corrida: tension minima y maxima despues
del despeje, tiempo bajo 0,8 pu y sobre 1,2 pu, frecuencia de las maquinas por isla,
apertura angular, deslizamiento de polos, si la corrida termino y la cantidad de
"Network not converged". No necesita PSS/E: corre con Python 2.7 o 3.

```
C:\Python27\python.exe pssetools\programs\verifica_dinamico.py --results-dir y:\dinamico\output --output-file y:\dinamico\verificacion.tsv --clearing-time 1.08
```

## Estructura del proyecto

* `pssetools/main.py`: ventana principal y descubrimiento dinamico de programas.
* `pssetools/host.py`, `session.py`, `remote_gui.py`: ventana en proceso aparte (servidor en PSS/E, cliente y ventana).
* `pssetools/programs/`: programas ejecutables que heredan de `BaseProgram`.
* `pssetools/tools/`: asistentes graficos para tareas interactivas de PSS/E.
* `pssetools/utils/`: funciones de procesamiento, exportacion y parsing.
