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
    from .services.verification_history import install
    install(engine)
    from .services.strategy_rules import install_history
    install_history(engine)


def get_session():
    from .access import guest_read_only
    if guest_read_only.get():
        with engine.connect() as connection:
            connection.exec_driver_sql('PRAGMA query_only=ON')
            try:
                with Session(bind=connection) as session:yield session
            finally:
                connection.rollback()
                connection.exec_driver_sql('PRAGMA query_only=OFF')
                connection.rollback()
        return
    with Session(engine) as session:
        yield session
