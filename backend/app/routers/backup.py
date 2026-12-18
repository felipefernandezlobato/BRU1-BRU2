"""Copia de seguridad completa en JSON.

Esta app no tenia ninguna forma de sacar sus datos, y es la que guarda los
movement_lines (cuyos importes congelados son irreproducibles) y
personnel_costs. Neon free solo retiene 6 horas de historial, asi que un
error detectado al dia siguiente ya no se puede deshacer: hace falta una
copia que viva fuera de la base.

A diferencia del backup de Escandallos, que enumera cada campo a mano, este
recorre las columnas declaradas en el modelo. Una columna nueva entra sola en
la copia; con la lista a mano se quedaria fuera en silencio, que es el peor
fallo posible en un backup.
"""

import base64
import json
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import (
    Category,
    CostHistory,
    Item,
    Movement,
    MovementLine,
    PersonnelCost,
    Setting,
    User,
)

router = APIRouter(prefix="/api", tags=["backup"])

# El orden importa: para restaurar hay que insertar los padres antes que los
# hijos, asi que la copia se escribe en orden de dependencia.
TABLAS = [
    ("users", User),
    ("categories", Category),
    ("items", Item),
    ("movements", Movement),
    ("movement_lines", MovementLine),
    ("settings", Setting),
    ("cost_history", CostHistory),
    ("personnel_costs", PersonnelCost),
]

# Las fotos son bytea y en base64 abultan un tercio mas. Van aparte, bajo
# peticion, para que la copia de uso diario siga siendo manejable.
COLUMNAS_PESADAS = {"photo_data"}


def _serializar(valor):
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, bytes):
        return base64.b64encode(valor).decode("ascii")
    return valor


def _fila(obj, incluir_fotos: bool) -> dict:
    datos = {}
    for col in obj.__table__.columns:
        if col.key in COLUMNAS_PESADAS and not incluir_fotos:
            continue
        datos[col.key] = _serializar(getattr(obj, col.key))
    return datos


# Filas que se traen de la base de una vez. La instancia de Render tiene 512 MB
# y las fotos son binarios de varios cientos de kB: materializar la copia entera
# en memoria tumba el proceso. Con lotes, la memoria no depende del tamano de la
# base. Paso en Checklists el 18/12/2026, con la misma version de este fichero.
LOTE = 500
LOTE_PESADO = 10  # cuando la tabla arrastra binarios


def _vuelca_tabla(db: Session, modelo, incluir_fotos: bool):
    """Va soltando las filas de una tabla de LOTE en LOTE, ya serializadas."""
    pesada = incluir_fotos and bool(
        COLUMNAS_PESADAS & {c.key for c in modelo.__table__.columns}
    )
    tam = LOTE_PESADO if pesada else LOTE
    desplazamiento = 0
    primera = True
    while True:
        filas = (
            db.query(modelo)
            .order_by(modelo.id)
            .offset(desplazamiento)
            .limit(tam)
            .all()
        )
        if not filas:
            return
        for f in filas:
            yield ("" if primera else ",") + json.dumps(
                _fila(f, incluir_fotos), ensure_ascii=False
            )
            primera = False
        # Sin esto la sesion se queda con todas las filas vistas y el lote no
        # sirve de nada: la memoria sigue creciendo hasta el final.
        db.expunge_all()
        desplazamiento += tam


def _vuelca_copia(db: Session, incluir_fotos: bool, cuantas: dict):
    meta = {
        "app": "bru1-bru2",
        "generado": datetime.utcnow().isoformat() + "Z",
        "incluye_fotos": incluir_fotos,
        "orden_de_restauracion": [nombre for nombre, _ in TABLAS],
        "filas_por_tabla": cuantas,
    }
    yield '{"_meta":' + json.dumps(meta, ensure_ascii=False)
    for nombre, modelo in TABLAS:
        yield ',"%s":[' % nombre
        yield from _vuelca_tabla(db, modelo, incluir_fotos)
        yield "]"
    yield "}"


@router.get("/backup/descargar")
def descargar_backup(
    fotos: bool = Query(
        False,
        description="Incluir las fotos de los movimientos en base64. Hace la "
        "copia mucho mas pesada; sin esto la copia NO contiene las imagenes.",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Exporta todas las tablas como JSON, por trozos. Solo admin: hay nominas.

    El conteo de filas va en la cabecera del fichero y se hace con COUNT(*)
    antes de empezar, porque el cliente lo necesita para comprobar que la copia
    esta completa y a esas alturas ya se ha enviado.
    """
    cuantas = {nombre: db.query(modelo).count() for nombre, modelo in TABLAS}
    nombre = f"bru1bru2-backup-{datetime.utcnow():%Y-%m-%d}.json"
    return StreamingResponse(
        _vuelca_copia(db, fotos, cuantas),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@router.get("/backup/resumen")
def resumen_backup(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Cuantas filas hay en cada tabla, sin descargar nada.

    Sirve para comprobar de un vistazo que una copia esta completa, y como
    checksum antes y despues de una migracion.
    """
    return {
        "filas_por_tabla": {
            nombre: db.query(modelo).count() for nombre, modelo in TABLAS
        },
        "movimientos_con_foto": db.query(Movement)
        .filter(Movement.photo_data.isnot(None))
        .count(),
    }
