"""Tests de la copia de seguridad.

El punto no es que el endpoint devuelva 200: es que la copia sirva para
RESTAURAR. Por eso el test central comprueba que ninguna columna del modelo
se queda fuera, que es como se estropea un backup sin que nadie lo note.
"""

import json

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
from app.routers.backup import COLUMNAS_PESADAS, TABLAS


class TestPermisos:
    def test_sin_token_no_se_descarga(self, client):
        assert client.get("/api/backup/descargar").status_code in (401, 403)

    def test_el_personal_no_puede_descargar(self, staff_client):
        """Contiene personnel_costs: nominas. Solo admin."""
        assert staff_client.get("/api/backup/descargar").status_code == 403

    def test_el_personal_tampoco_ve_el_resumen(self, staff_client):
        assert staff_client.get("/api/backup/resumen").status_code == 403


class TestCoberturaDeColumnas:
    """La razon de ser de este fichero.

    El backup de Escandallos enumera los campos a mano, asi que una columna
    nueva se queda fuera de la copia en silencio y solo se descubre el dia que
    hay que restaurar. Este recorre `__table__.columns`, y estos tests fallan
    si alguien rompe esa propiedad.
    """

    def test_todas_las_tablas_del_modelo_estan_en_la_copia(self):
        declaradas = {t.__tablename__ for t in (
            User, Category, Item, Movement, MovementLine,
            Setting, CostHistory, PersonnelCost,
        )}
        en_backup = {nombre for nombre, _ in TABLAS}
        assert declaradas == en_backup, (
            "Hay una tabla del modelo que no se copia. Anadela a TABLAS en "
            "routers/backup.py, en orden de dependencia."
        )

    def test_no_falta_ninguna_columna(self, admin_client, movement_with_lines):
        datos = admin_client.get("/api/backup/descargar").json()
        for nombre, modelo in TABLAS:
            esperadas = {
                c.key for c in modelo.__table__.columns
                if c.key not in COLUMNAS_PESADAS
            }
            for fila in datos[nombre]:
                assert set(fila) == esperadas, f"columnas mal en {nombre}"

    def test_el_orden_de_restauracion_pone_los_padres_primero(self):
        """Restaurar en orden alfabetico fallaria: movement_lines apunta a
        movements y a items."""
        orden = [nombre for nombre, _ in TABLAS]
        assert orden.index("categories") < orden.index("items")
        assert orden.index("items") < orden.index("movement_lines")
        assert orden.index("movements") < orden.index("movement_lines")
        assert orden.index("users") < orden.index("movements")


class TestContenido:
    def test_los_importes_congelados_viajan_en_la_copia(
        self, admin_client, movement_with_lines
    ):
        """Los tres snapshots son irreproducibles: si se pierden, el historico
        de traspasos pierde su valor. Es el anti-objetivo numero 2."""
        datos = admin_client.get("/api/backup/descargar").json()
        linea = datos["movement_lines"][0]
        assert "cost_per_unit_snapshot" in linea
        assert "markup_pct_snapshot" in linea
        assert "transfer_price_snapshot" in linea
        assert linea["cost_per_unit_snapshot"] is not None

    def test_las_fechas_salen_en_iso(self, admin_client, movement_with_lines):
        datos = admin_client.get("/api/backup/descargar").json()
        creado = datos["movements"][0]["created_at"]
        assert isinstance(creado, str) and "T" in creado

    def test_la_copia_es_json_valido_y_descargable(
        self, admin_client, movement_with_lines
    ):
        r = admin_client.get("/api/backup/descargar")
        assert r.status_code == 200
        assert "attachment" in r.headers["content-disposition"]
        assert ".json" in r.headers["content-disposition"]
        json.loads(r.content)  # revienta si no es JSON valido

    def test_el_meta_dice_cuantas_filas_lleva(
        self, admin_client, movement_with_lines
    ):
        """Sin esto no hay forma de saber si una copia esta truncada."""
        datos = admin_client.get("/api/backup/descargar").json()
        meta = datos["_meta"]
        assert meta["app"] == "bru1-bru2"
        for nombre, _ in TABLAS:
            assert meta["filas_por_tabla"][nombre] == len(datos[nombre])

    def test_el_meta_avisa_de_si_lleva_fotos(self, admin_client):
        sin = admin_client.get("/api/backup/descargar").json()
        con = admin_client.get("/api/backup/descargar?fotos=true").json()
        assert sin["_meta"]["incluye_fotos"] is False
        assert con["_meta"]["incluye_fotos"] is True


class TestFotos:
    def test_por_defecto_la_copia_no_lleva_las_fotos(
        self, admin_client, movement_with_photo
    ):
        datos = admin_client.get("/api/backup/descargar").json()
        assert "photo_data" not in datos["movements"][0]
        # El nombre y el tipo si viajan: dicen que habia una foto.
        assert datos["movements"][0]["photo_filename"] is not None

    def test_con_fotos_true_la_foto_viaja_en_base64(
        self, admin_client, movement_with_photo
    ):
        import base64

        datos = admin_client.get("/api/backup/descargar?fotos=true").json()
        crudo = datos["movements"][0]["photo_data"]
        assert isinstance(crudo, str)
        assert base64.b64decode(crudo) == b"fake-jpeg-bytes"


class TestResumen:
    def test_cuenta_las_filas_sin_descargar_nada(
        self, admin_client, movement_with_lines
    ):
        r = admin_client.get("/api/backup/resumen")
        assert r.status_code == 200
        datos = r.json()
        assert datos["filas_por_tabla"]["movements"] == 1
        assert datos["filas_por_tabla"]["movement_lines"] >= 1

    def test_el_resumen_cuadra_con_la_copia(
        self, admin_client, movement_with_lines
    ):
        """Es el checksum de antes y despues de una migracion: si estos dos no
        coinciden, la copia esta incompleta."""
        resumen = admin_client.get("/api/backup/resumen").json()
        copia = admin_client.get("/api/backup/descargar").json()
        assert resumen["filas_por_tabla"] == copia["_meta"]["filas_por_tabla"]

    def test_cuenta_los_movimientos_con_foto(
        self, admin_client, movement_with_photo
    ):
        datos = admin_client.get("/api/backup/resumen").json()
        assert datos["movimientos_con_foto"] == 1


# --- que la copia salga por trozos, no de golpe ------------------------------
#
# El 18/12/2026 la version de este mismo fichero en Checklists construia el
# JSON entero en memoria y la instancia de Render (512 MB) se cayo al
# descargarlo. Estos tests bajan el lote a proposito para recorrer el camino
# por trozos con pocos datos.


def test_la_copia_se_arma_en_varios_lotes(admin_client, movement_with_lines, monkeypatch):
    from app.routers import backup as mod

    monkeypatch.setattr(mod, "LOTE", 1)
    data = admin_client.get("/api/backup/descargar").json()
    ids = [m["id"] for m in data["movements"]]
    assert ids == sorted(ids)
    assert len(data["movement_lines"]) == data["_meta"]["filas_por_tabla"]["movement_lines"]


def test_las_fotos_tambien_se_trocean(admin_client, movement_with_photo, monkeypatch):
    from app.routers import backup as mod

    monkeypatch.setattr(mod, "LOTE_PESADO", 1)
    data = admin_client.get("/api/backup/descargar?fotos=true").json()
    con_foto = [m for m in data["movements"] if m.get("photo_data")]
    assert con_foto


def test_una_tabla_vacia_sigue_dando_json_valido(admin_client):
    """El troceado se come las comas con facilidad; una tabla sin filas es el
    caso que mas lo rompe."""
    data = admin_client.get("/api/backup/descargar").json()
    assert data["personnel_costs"] == []
    assert data["_meta"]["filas_por_tabla"]["personnel_costs"] == 0
