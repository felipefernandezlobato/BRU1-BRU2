import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.auth import hash_pin, create_token
from app.models import Category, Item, Movement, MovementLine, User

SQLALCHEMY_DATABASE_URL = "sqlite://"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

# Enable foreign keys for SQLite in tests
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()

TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def db():
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client(db):
    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def admin_user(db):
    user = User(name="Admin", pin_hash=hash_pin("1234"), role="admin")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def staff_user(db):
    user = User(name="Staff", pin_hash=hash_pin("5678"), role="staff")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def admin_token(admin_user):
    return create_token(admin_user.id, admin_user.role)


@pytest.fixture
def staff_token(staff_user):
    return create_token(staff_user.id, staff_user.role)


@pytest.fixture
def admin_client(client, admin_token):
    client.headers.update({"Authorization": f"Bearer {admin_token}"})
    return client


@pytest.fixture
def staff_client(client, staff_token):
    client.headers.update({"Authorization": f"Bearer {staff_token}"})
    return client


@pytest.fixture
def category_cafe(db):
    cat = Category(name="Cafe", position=0)
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return cat


@pytest.fixture
def category_panaderia(db):
    cat = Category(name="Panadería", position=1)
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return cat


@pytest.fixture
def item_coffee(db, category_cafe):
    item = Item(
        name="Ethiopia Yirgacheffe 1kg",
        category_id=category_cafe.id,
        unit="unidad",
        cost_per_unit=18.50,
        is_produced=False,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@pytest.fixture
def item_croissant(db, category_panaderia):
    item = Item(
        name="Croissant mantequilla",
        category_id=category_panaderia.id,
        unit="unidad",
        cost_per_unit=0.85,
        is_produced=True,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@pytest.fixture
def movement_with_lines(db, admin_user, item_coffee):
    """Un traspaso BRU1->BRU2 con una linea, y sus importes congelados.

    Los tres *_snapshot son el motivo de que el historico sobreviva a un
    cambio de precio, asi que van puestos a valores distintos del coste
    actual del item: un test que los confunda falla.
    """
    mov = Movement(
        direction="bru1_to_bru2",
        created_by=admin_user.id,
        notes="Traspaso de prueba",
        movement_date="2026-12-18",
    )
    db.add(mov)
    db.flush()
    db.add(MovementLine(
        movement_id=mov.id,
        item_id=item_coffee.id,
        quantity=3,
        unit="unidad",
        cost_per_unit_snapshot=17.00,   # distinto del 18.50 actual
        markup_pct_snapshot=10.0,
        transfer_price_snapshot=18.70,
    ))
    db.commit()
    db.refresh(mov)
    return mov


@pytest.fixture
def movement_with_photo(db, admin_user):
    mov = Movement(
        direction="bru2_to_bru1",
        created_by=admin_user.id,
        movement_date="2026-12-18",
        photo_filename="albaran.jpg",
        photo_data=b"fake-jpeg-bytes",
        photo_content_type="image/jpeg",
    )
    db.add(mov)
    db.commit()
    db.refresh(mov)
    return mov
