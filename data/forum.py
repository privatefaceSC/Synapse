"""Telegram forum topics. All local lookups are scoped to one Telegram peer."""
from sqlalchemy import func, or_

from .matching import display_author
from .topic_reads import get_read_map
from .users import Messages


def topic_filter(topic_id):
    # Before Synapse stored General explicitly, Telegram messages without a
    # forum reply header were saved with a NULL topic.
    if topic_id == 1:
        return or_(Messages.tg_topic_id == 1, Messages.tg_topic_id.is_(None))
    return Messages.tg_topic_id == topic_id


def send_topic(handle, raw, target=None):
    """Reject missing / mismatched destinations before contacting Telegram."""
    if not handle or not handle.tg_is_forum:
        if raw:
            raise ValueError('У этого чата нет тем.')
        return None
    if not raw or not raw.isdecimal() or len(raw) > 10 or not 0 < int(raw) < 2**31:
        raise ValueError('Выберите тему для отправки.')
    topic = int(raw)
    if target and (target.handle_id != handle.id or (target.tg_topic_id or 1) != topic):
        raise ValueError('Сообщение для ответа находится в другой теме.')
    return topic


def topic_root(topic):
    # General (id 1) uses ordinary Telegram sends.
    return topic if topic and topic != 1 else None


def apply_pins(db, handle, topic_id, pins):
    from datetime import datetime
    rows = db.query(Messages).filter(
        Messages.handle_id == handle.id, Messages.tg_message_id.isnot(None),
        or_(Messages.pinned_at.isnot(None), Messages.tg_message_id.in_(pins)))
    if topic_id is not None:
        rows = rows.filter(topic_filter(topic_id))
    changed = False
    for row in rows:
        if row.tg_message_id in pins and not row.pinned_at:
            row.pinned_at = row.created_at or datetime.now()
            changed = True
        elif row.tg_message_id not in pins and row.pinned_at and len(pins) < 100:
            row.pinned_at = None
            changed = True
    if changed:
        db.commit()


def first_unread(db, handle, topic_id, messages, info):
    last_read = get_read_map(db, [handle.id]).get((handle.id, topic_id))
    through = info.get('read_inbox_max_id')
    if through is None:
        through = handle.tg_read_inbox_max_id or 0
    return next((m.id for m in messages if not m.outgoing and not m.deleted_at
                 and (not m.tg_message_id or m.tg_message_id > through)
                 and (not last_read or (m.created_at and m.created_at > last_read))), None)


def topic_list(db, handle, contact, live):
    """Aggregate locally without loading/decrypting the entire forum history."""
    tid = func.coalesce(Messages.tg_topic_id, 1)
    order = [Messages.created_at.desc().nullslast(), Messages.id.desc()]
    ranked = db.query(
        tid.label('topic'), Messages.id.label('mid'),
        func.row_number().over(partition_by=tid, order_by=order).label('rank'),
        func.count().over(partition_by=tid).label('total'),
    ).filter(
        Messages.handle_id == handle.id, Messages.deleted_at.is_(None),
        or_(Messages.delivery_status.is_(None), Messages.delivery_status != 'scheduled')
    ).subquery()
    latest = {topic: (msg, count) for topic, count, msg in
              db.query(ranked.c.topic, ranked.c.total, Messages)
              .join(Messages, Messages.id == ranked.c.mid).filter(ranked.c.rank == 1)}
    info = {int(item['id']): item for item in live}
    if not info:
        titles = dict(db.query(tid, Messages.tg_topic_title)
                      .filter(Messages.handle_id == handle.id,
                              Messages.tg_topic_title.isnot(None))
                      .order_by(Messages.id).all())
        info = {key: {'id': key, 'title': titles.get(key) or
                      ('Общая' if key == 1 else f'Тема #{key}')} for key in latest}
    read_map = get_read_map(db, [handle.id])
    # The per-topic Telegram cursor overrides the global dialog cursor.
    from sqlalchemy import case
    from .topic_reads import TopicReadState, after_read_cursor
    cursors = {k: v['read_inbox_max_id'] for k, v in info.items()
               if v.get('read_inbox_max_id') is not None}
    cursor = handle.tg_read_inbox_max_id or 0
    if cursors:
        cursor = case(cursors, value=tid, else_=cursor)
    unread = dict(db.query(tid, func.count(Messages.id))
                  .outerjoin(TopicReadState, (TopicReadState.handle_id == Messages.handle_id)
                             & (TopicReadState.topic_id == tid))
                  .filter(Messages.handle_id == handle.id, Messages.deleted_at.is_(None),
                          Messages.outgoing.isnot(True),
                          or_(Messages.tg_message_id.is_(None), Messages.tg_message_id > cursor),
                          or_(Messages.delivery_status.is_(None), Messages.delivery_status != 'scheduled'),
                          after_read_cursor())
                  .group_by(tid).all())
    out = []
    for key, meta in info.items():
        if meta.get('hidden'):
            continue
        last, total = latest.get(key, (None, 0))
        use_live = not last or ((meta.get('top_message_id') or 0) > (last.tg_message_id or 0)
                                and last.tg_message_id is not None)
        count = unread.get(key, 0)
        if (handle.id, key) not in read_map or use_live:
            count = max(count, meta.get('unread') or 0)
        row = dict(meta, unread=count, message_count=total)
        if row.get('muted') is None:
            row['muted'] = bool(contact.muted)
        if last and not use_live:
            row.update(last_preview=(last.text or '')[:100], last_time=last.time,
                       last_author='Вы' if last.outgoing else display_author(last.sender, contact.display_name),
                       last_at=last.created_at.isoformat() if last.created_at else None)
        out.append(row)
    if not live:
        out.sort(key=lambda t: t.get('last_at') or '', reverse=True)
    return sorted(out, key=lambda t: not t.get('pinned'))
