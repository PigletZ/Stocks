from sqlmodel import SQLModel, create_engine, Session
from .config import settings

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
)


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)
    from .services.data_revisions import install_triggers
    install_triggers(engine)


def get_session():
    with Session(engine) as session:
        yield session
