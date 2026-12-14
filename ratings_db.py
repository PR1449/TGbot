from sqlalchemy import create_engine, Column, Integer, String, CheckConstraint
from sqlalchemy.orm import declarative_base, sessionmaker

DB_PATH = "heatbot.db"
TABLES = ("utility_issues", "billing_questions", "emergency_situations")

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionFactory = sessionmaker(bind=engine)
Base = declarative_base()


class TicketRating(Base):
    # Оценка пользователя по конкретной заявке: таблица заявок + её id.

    __tablename__ = "ticket_ratings"
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_rating_stars"),
    )

    ticket_table = Column(String, primary_key=True)
    ticket_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, primary_key=True)
    rating = Column(Integer, nullable=False)


def init_ratings_db() -> None:
    Base.metadata.create_all(engine)


def already_rated(user_id: int, tickets: list[dict]) -> set[tuple[str, int]]:
    if not tickets:
        return set()
    with SessionFactory() as session:
        rows = session.query(TicketRating.ticket_table, TicketRating.ticket_id).filter(
            TicketRating.user_id == user_id
        ).all()
    return {(t, i) for t, i in rows}


def save_rating(table: str, ticket_id: int, user_id: int, rating: int) -> bool:
    # Одна оценка на заявку от пользователя. True — отзыв сохранён, False — уже был или данные некорректны.
    if table not in TABLES or not 1 <= rating <= 5:
        return False
    with SessionFactory() as session:
        if session.get(TicketRating, (table, ticket_id, user_id)) is not None:
            return False
        session.add(TicketRating(
            ticket_table=table, ticket_id=ticket_id, user_id=user_id, rating=rating,
        ))
        session.commit()
        return True
