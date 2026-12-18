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
    """Exporta todas las tablas como JSON. Solo admin: contiene nominas."""
    tablas = {}
    for nombre, modelo in TABLAS:
        filas = db.query(modelo).order_by(modelo.id).all()
        tablas[nombre] = [_fila(f, fotos) for f in filas]

    data = {
        "_meta": {
            "app": "bru1-bru2",
            "generado": datetime.utcnow().isoformat() + "Z",
            "incluye_fotos": fotos,
            "orden_de_restauracion": [nombre for nombre, _ in TABLAS],
            "filas_por_tabla": {k: len(v) for k, v in tablas.items()},
        },
        **tablas,
    }

    cuerpo = json.dumps(data, ensure_ascii=False, indent=2)
    nombre = f"bru1bru2-backup-{datetime.utcnow():%Y-%m-%d}.json"
    return StreamingResponse(
        iter([cuerpo]),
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
