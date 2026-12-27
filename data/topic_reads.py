"""Метка «прочитано до» для каждой темы форум-чата.

В обычном чате `Contact.last_read_at` отвечает за «бэйдж непрочитанного»
напротив контакта. У форум-чата каждая тема — фактически отдельный
суб-чат: открыл одну → она прочитана, остальные темы не должны разом
обнуляться. Поэтому ведём отдельный last_read_at на пару (handle, topic).

Ноль вместо topic_id хранит позицию обычного чата конкретного сервиса.
Уникальность по `(handle_id, topic_id)`. Если записи ещё нет — все
сообщения темы считаются непрочитанными (как при первом открытии).
"""
import datetime

import sqlalchemy

from .db_sessions import SqlAlchemyBase


class TopicReadState(SqlAlchemyBase):
    __tablename__ = "topic_read_state"

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True,
                           autoincrement=True)
    handle_id = sqlalchemy.Column(sqlalchemy.Integer,
                                  sqlalchemy.ForeignKey("messenger_handles.id"),
                                  nullable=False, index=True)
    topic_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=False)
    last_read_id = sqlalchemy.Column(sqlalchemy.Integer)
    last_read_at = sqlalchemy.Column(sqlalchemy.DateTime,
                                     default=datetime.datetime.now,
                                     nullable=False)

    __table_args__ = (
        sqlalchemy.UniqueConstraint("handle_id", "topic_id",
                                    name="uq_topic_read_handle_topic"),
    )


def after_read_cursor():
    """Include later messages within the same timestamp, e.g. Telegram albums."""
    from .users import Messages
    return sqlalchemy.or_(
        TopicReadState.last_read_at.is_(None),
        Messages.created_at > TopicReadState.last_read_at,
        (Messages.created_at == TopicReadState.last_read_at)
        & TopicReadState.last_read_id.isnot(None)
        & (Messages.id > TopicReadState.last_read_id))


def advance_cursor(db, handles, topic_id, message):
    """Atomic and monotonic even if a delayed POST arrives after a newer one."""
    if db.get_bind().dialect.name == 'postgresql':
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    table = TopicReadState.__table__
    cursor = dict(last_read_at=message.created_at, last_read_id=message.id)
    stmt = insert(table).values([
        dict(handle_id=h.id, topic_id=topic_id or 0, **cursor) for h in handles])
    db.execute(stmt.on_conflict_do_update(
        index_elements=['handle_id', 'topic_id'], set_=cursor,
        where=(table.c.last_read_at < message.created_at)
        | ((table.c.last_read_at == message.created_at)
           & (table.c.last_read_id < message.id))))


def mark_topic_read(db, handle_id: int, topic_id: int, read_through=None):
    """Пометить тему прочитанной, но не писать в SQLite на
    каждом polling. ``read_through`` — время самого свежего входящего
    сообщения, которое видит клиент. Возвращает True при изменении."""
    state = db.query(TopicReadState).filter(
        TopicReadState.handle_id == handle_id,
        TopicReadState.topic_id == topic_id).first()
    if read_through is None:
        return False
    if state is not None and state.last_read_at is not None:
        if read_through <= state.last_read_at:
            return False
    if state is None:
        db.add(TopicReadState(handle_id=handle_id, topic_id=topic_id,
                              last_read_at=read_through))
    else:
        state.last_read_at = read_through
        state.last_read_id = None
    # Не flush здесь: вызывающий маршрут сначала выставляет короткий
    # busy_timeout и только затем делает best-effort commit. Иначе flush
    # мог ждать SQLite пять секунд прямо в polling-запросе чата.
    return True


def get_read_map(db, handle_ids: list) -> dict:
    """Вернуть {(handle_id, topic_id) -> last_read_at} для пачки handles.
    Используется в forum-topics.json для подсчёта unread per topic."""
    out = {}
    if not handle_ids:
        return out
    for s in (db.query(TopicReadState)
              .filter(TopicReadState.handle_id.in_(handle_ids)).all()):
        out[(s.handle_id, s.topic_id)] = s.last_read_at
    return out
