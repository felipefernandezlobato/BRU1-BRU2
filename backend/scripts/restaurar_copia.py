"""Restaura una copia JSON de BRU1-BRU2 en una base vacia.

    DATABASE_URL=sqlite:///ensayo.db python scripts/restaurar_copia.py copia.json

Es la otra mitad de `/api/backup/descargar`. Tener el fichero no es tener una
copia: hasta el 2026-12-18 nadie habia restaurado nunca ninguna de las tres
apps, y al intentarlo en Escandallos salieron dos tablas y diez columnas que
ninguna migracion creaba. Aqui el esquema si se reconstruye solo, pero eso solo
se sabe porque se ha probado.

Esta es la app que mas duele perder: guarda los **1 235 traspasos** entre
tiendas, con los importes congelados fila a fila en `movement_lines` (no se
pueden recalcular: son el precio que tenia el articulo ese dia), y la tabla de
**nominas**.

Qué hace, por orden:

1. Exige que la base de destino este **vacia**. Restaurar encima de datos
   existentes mezcla dos realidades y no hay forma de deshacerlo
2. Crea el esquema con `alembic upgrade head`
3. Inserta tabla por tabla en el orden de `_meta.orden_de_restauracion`, que
   es el de dependencia, con las claves ajenas apagadas durante la carga
4. Reajusta las secuencias en Postgres. Sin esto el primer INSERT nuevo choca
   con una id que ya existe
5. Comprueba los conteos contra el `_meta` de la copia

Las fotos de los movimientos viajan en base64 y vuelven a bytes aqui.
"""

import base64
import json
import os
import subprocess
import sys
from datetime import date, datetime, time

import sqlalchemy as sa
from dotenv import load_dotenv

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
load_dotenv(os.path.join(BACKEND, ".env"))

VERDADEROS = {"t", "true", "True", "1", 1, True}


def _convierte(valor, tipo):
    if valor is None:
        return None
    # El orden importa: Boolean es subclase de Integer, y DateTime de Date.
    if isinstance(tipo, sa.LargeBinary):
        return valor if isinstance(valor, bytes) else base64.b64decode(valor)
    if isinstance(tipo, sa.Boolean):
        return valor in VERDADEROS
    if isinstance(tipo, sa.DateTime):
        return valor if isinstance(valor, datetime) else datetime.fromisoformat(
            str(valor).replace("Z", "+00:00")
        )
    if isinstance(tipo, sa.Date):
        return valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])
    if isinstance(tipo, sa.Time):
        return valor if isinstance(valor, time) else time.fromisoformat(str(valor))
    if isinstance(tipo, sa.Integer):
        return int(valor)
    if isinstance(tipo, (sa.Float, sa.Numeric)):
        return float(valor)
    return valor


def _alembic(url: str) -> None:
    # No se puede usar `python -m alembic`: el directorio alembic/ del repo
    # tapa al paquete instalado. Se llama al script del venv con el
    # interprete explicito, porque su shebang apunta a una ruta vieja.
    script = os.path.join(os.path.dirname(sys.executable), "alembic")
    orden = [sys.executable, script] if os.path.exists(script) else [
        sys.executable, "-m", "alembic"
    ]
    r = subprocess.run(
        orden + ["upgrade", "head"],
        cwd=BACKEND,
        env=dict(os.environ, DATABASE_URL=url),
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise SystemExit("alembic fallo:\n" + r.stderr[-3000:])


def restaurar(ruta_json: str, url: str) -> dict:
    copia = json.load(open(ruta_json))
    orden = copia["_meta"]["orden_de_restauracion"]

    motor = sa.create_engine(url)
    existentes = set(sa.inspect(motor).get_table_names()) - {"alembic_version"}
    if existentes:
        raise SystemExit(
            "La base de destino NO esta vacia (%d tablas). Usa una base nueva."
            % len(existentes)
        )

    print("1. creando el esquema")
    _alembic(url)

    meta = sa.MetaData()
    meta.reflect(bind=motor)
    es_sqlite = motor.dialect.name == "sqlite"

    puestas = {}
    with motor.begin() as cx:
        if es_sqlite:
            cx.exec_driver_sql("PRAGMA foreign_keys=OFF")
        else:
            cx.exec_driver_sql("SET session_replication_role = replica")

        print("2. insertando")
        for nombre in orden:
            tabla = meta.tables[nombre]
            tipos = {c.name: c.type for c in tabla.columns}
            filas = [
                {k: _convierte(v, tipos[k]) for k, v in f.items() if k in tipos}
                for f in copia[nombre]
            ]
            for i in range(0, len(filas), 500):
                cx.execute(tabla.insert(), filas[i : i + 500])
            puestas[nombre] = len(filas)
            print("   %-24s %6d" % (nombre, len(filas)))

        if not es_sqlite:
            cx.exec_driver_sql("SET session_replication_role = DEFAULT")
            print("3. reajustando las secuencias")
            for nombre in orden:
                if "id" in meta.tables[nombre].c:
                    cx.exec_driver_sql(
                        "SELECT setval(pg_get_serial_sequence('%s','id'), "
                        "COALESCE((SELECT MAX(id) FROM %s), 1))" % (nombre, nombre)
                    )

    print("4. comprobando")
    esperadas = copia["_meta"]["filas_por_tabla"]
    fallos = []
    with motor.connect() as cx:
        for nombre, cuantas in puestas.items():
            real = cx.execute(
                sa.select(sa.func.count()).select_from(meta.tables[nombre])
            ).scalar()
            if real != esperadas.get(nombre, cuantas):
                fallos.append("%s: %d en la base, %d en la copia" % (
                    nombre, real, esperadas.get(nombre)))
    if fallos:
        raise SystemExit("NO CUADRA:\n  " + "\n  ".join(fallos))
    print("   cuadra: %d filas en %d tablas" % (sum(puestas.values()), len(puestas)))
    return puestas


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    destino = os.environ.get("DATABASE_URL")
    if not destino:
        raise SystemExit("Pon DATABASE_URL al destino (sqlite:///... para un ensayo)")
    restaurar(sys.argv[1], destino)
