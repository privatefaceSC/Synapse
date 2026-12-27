import datetime

import sqlalchemy
from sqlalchemy import orm

from .db_sessions import SqlAlchemyBase
from .crypto import EncryptedText


class Contact(SqlAlchemyBase):
    __tablename__ = 'contacts'

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)
    user_id = sqlalchemy.Column(sqlalchemy.Integer, sqlalchemy.ForeignKey("users.id"), nullable=False)
    display_name = sqlalchemy.Column(sqlalchemy.String, nullable=False)
    private_note = sqlalchemy.Column(EncryptedText(), nullable=True)
    created_at = sqlalchemy.Column(sqlalchemy.DateTime, default=datetime.datetime.now, nullable=False)
    last_read_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Ручная отметка чата не меняет сообщения и курсоры внешних сервисов.
    manually_unread = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True, default=False)
    # Относительный путь к зашифрованному фото профиля (из Telegram).
    avatar_path = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    # Закреплённый сверху списка: NULL = не закреплён, иначе момент закрепления
    # (по нему сортируем — более свежие pin'ы выше).
    pinned_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Беззвучный режим: True = не показывать браузерные уведомления и не пищать.
    # Бэйдж непрочитанного всё равно остаётся — это «выключить звук», не «не следить».
    muted = sqlalchemy.Column(sqlalchemy.Boolean, default=False, nullable=True)
    # Архив: чат скрыт из общего списка и показывается в отдельном режиме.
    archived = sqlalchemy.Column(sqlalchemy.Boolean, default=False, nullable=True)
    # Блокировка: NULL = не заблокирован. Иначе момент блокировки. Если стоит,
    # record_message() молча игнорирует новые входящие от этого контакта —
    # сообщение не сохраняется ни в БД, ни в Telegram оно само собой остаётся
    # (мы лишь не показываем). Старая переписка по-прежнему доступна.
    blocked_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)

    handles = orm.relationship("MessengerHandle", back_populates="contact",
                               foreign_keys="MessengerHandle.contact_id")


class MessengerHandle(SqlAlchemyBase):
    __tablename__ = 'messenger_handles'

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)
    contact_id = sqlalchemy.Column(sqlalchemy.Integer, sqlalchemy.ForeignKey("contacts.id"), nullable=False)
    user_id = sqlalchemy.Column(sqlalchemy.Integer, sqlalchemy.ForeignKey("users.id"), nullable=False)
    messenger_name = sqlalchemy.Column(sqlalchemy.String, nullable=False)
    sender_raw = sqlalchemy.Column(sqlalchemy.String, nullable=False)
    sender_normalized = sqlalchemy.Column(sqlalchemy.String, nullable=False)
    created_at = sqlalchemy.Column(sqlalchemy.DateTime, default=datetime.datetime.now, nullable=False)
    # Telegram chat_id (peer) — заполняется мостом, нужен для отправки
    # ответов из веб-панели. У не-Telegram личностей остаётся NULL.
    tg_chat_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Telegram read cursor from another client; kept per handle so reading
    # Telegram does not clear MAX/Synapse unread messages in a merged contact.
    tg_read_inbox_max_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Тип Telegram-чата: 'private' / 'group' / 'channel'.
    tg_chat_type = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    tg_can_post = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True)
    tg_subscribers = sqlalchemy.Column(sqlalchemy.Integer, nullable=True)
    # True — Telegram-форум (одна супергруппа с множеством «тем-разделов»).
    # В UI такие чаты показываются особо: при выборе контакта сначала
    # открывается список тем, и только после клика — лента темы.
    tg_is_forum = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True,
                                    default=False)
    # Когда мы уже проверяли этот Telegram-чат на наличие форум-тем.
    # Нужно, чтобы не ходить в MTProto на каждом polling обычной группы.
    tg_forum_checked_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Android-пакет мессенджера (ru.oneme.app, com.whatsapp и т.п.) — нужен,
    # чтобы Android-клиент мог найти соответствующее уведомление в шторке
    # и ответить через RemoteInput. У Telegram-личностей не используется.
    package_name = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    # Отпечаток shortcutId MAX в профиле Android. Только устройство, которое
    # прислало уведомление, может воспользоваться его PendingIntent.
    android_chat_id = sqlalchemy.Column(sqlalchemy.String(64), nullable=True)
    android_device_id = sqlalchemy.Column(sqlalchemy.Integer, nullable=True)
    # True — групповой чат, который пришёл из Android Notification Listener
    # (Max/VK/WhatsApp). Telegram по-прежнему хранит тип в tg_chat_type.
    is_group = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True, default=False)

    __table_args__ = (
        sqlalchemy.UniqueConstraint('user_id', 'messenger_name', 'sender_raw',
                                    name='uq_handle_user_messenger_sender'),
    )

    contact = orm.relationship("Contact", back_populates="handles", foreign_keys=[contact_id])


def _delete_empty_contacts(db, user_id, contact_ids):
    removed = 0
    for contact_id in sorted({cid for cid in contact_ids if cid}):
        has_handles = (db.query(MessengerHandle.id)
                       .filter(MessengerHandle.contact_id == contact_id)
                       .first() is not None)
        if has_handles:
            continue
        contact = (db.query(Contact)
                   .filter(Contact.id == contact_id,
                           Contact.user_id == user_id)
                   .first())
        if contact is None:
            continue
        db.delete(contact)
        removed += 1
    if removed:
        db.flush()
    return removed


def _consolidate_android_group_contact(db, user_id, messenger_name, group_name):
    from .matching import split_group_sender

    group_name = (group_name or '').strip()
    if not group_name:
        return None, {"groups_created": 0, "handles_moved": 0,
                      "contacts_removed": 0}

    handles = (db.query(MessengerHandle)
               .filter(MessengerHandle.user_id == user_id)
               .all())

    def matches_group(handle):
        if handle.tg_chat_id is not None:
            return False
        if messenger_name is not None and handle.messenger_name != messenger_name:
            return False
        if handle.android_chat_id:
            return bool(handle.is_group) and handle.sender_raw == group_name
        parsed = split_group_sender(handle.sender_raw)
        old_style_group = parsed is not None and parsed[0] == group_name
        exact_group_label = (
            handle.sender_raw == group_name
            and (messenger_name is None or handle.messenger_name == messenger_name)
        )
        return old_style_group or exact_group_label

    def is_old_style(handle):
        parsed = split_group_sender(handle.sender_raw)
        return parsed is not None and parsed[0] == group_name

    def has_foreign_group(contact_id):
        if messenger_name is None:
            return False
        for handle in handles:
            if handle.contact_id != contact_id:
                continue
            if handle.messenger_name == messenger_name:
                continue
            if handle.sender_raw != group_name:
                continue
            if (handle.tg_chat_type in ('group', 'channel')
                    or bool(handle.is_group)):
                return True
        return False

    matching = [h for h in handles if matches_group(h)]
    old_style_contact_ids = sorted({h.contact_id for h in matching
                                    if is_old_style(h)})
    exact_contact_ids = sorted({h.contact_id for h in matching
                                if h.sender_raw == group_name})
    target = None
    for contact_id in old_style_contact_ids + exact_contact_ids:
        if has_foreign_group(contact_id):
            continue
        target = db.query(Contact).filter(Contact.id == contact_id).first()
        if target is not None:
            break

    if target is None:
        target = Contact(user_id=user_id, display_name=group_name)
        db.add(target)
        db.flush()
        groups_created = 1
    else:
        groups_created = 0

    old_contact_ids = set()
    handles_moved = 0
    for handle in matching:
        exact_group_label = handle.sender_raw == group_name
        if exact_group_label and not bool(handle.is_group):
            handle.is_group = True
        if handle.contact_id != target.id:
            old_contact_ids.add(handle.contact_id)
            handle.contact_id = target.id
            handles_moved += 1
    if handles_moved:
        db.flush()

    contacts_removed = _delete_empty_contacts(db, user_id, old_contact_ids)
    return target.id, {"groups_created": groups_created,
                       "handles_moved": handles_moved,
                       "contacts_removed": contacts_removed}


def consolidate_android_group_contacts(db, user_id: int):
    from .matching import split_group_sender

    handles = (db.query(MessengerHandle)
               .filter(MessengerHandle.user_id == user_id)
               .all())
    group_keys = set()
    prefix_counts = {}
    exact_senders = set()
    for handle in handles:
        if (handle.messenger_name or '').strip().lower() in {'telegram', 'synapse'}:
            continue
        sender = (handle.sender_raw or '').strip()
        if not sender:
            continue
        exact_senders.add((handle.messenger_name, sender))
        if bool(handle.is_group):
            group_keys.add((handle.messenger_name, sender))
        if handle.android_chat_id:
            continue
        parsed = split_group_sender(sender)
        if parsed is not None:
            prefix, _member = parsed
            key = (handle.messenger_name, prefix)
            prefix_counts[key] = prefix_counts.get(key, 0) + 1

    for key, count in prefix_counts.items():
        if count > 1 or key in exact_senders:
            group_keys.add(key)

    stats = {"groups_created": 0, "handles_moved": 0, "contacts_removed": 0}
    for messenger_name, group_name in sorted(group_keys):
        _target_id, part = _consolidate_android_group_contact(
            db, user_id, messenger_name, group_name)
        for key in stats:
            stats[key] += part[key]
    if any(stats.values()):
        db.commit()
    return stats


def lock_android_routes(db, user_id):
    # Текст и фото одного уведомления могут прийти разным WSGI-процессам
    # одновременно. Блокировка живёт до конца транзакции конкретного владельца.
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(sqlalchemy.text('SELECT pg_advisory_xact_lock(58342, :uid)'),
                   {'uid': user_id})


def _android_chat_handle(db, user_id, messenger_name, sender_raw,
                         package_name, is_group, chat_id, device_id, receipt_key):
    """У MAX один shortcut на чат, даже при смене названия или автора."""
    from .matching import normalize
    from .users import Messages

    owned = db.query(MessengerHandle).filter_by(user_id=user_id)
    route = owned.filter_by(package_name=package_name, android_chat_id=chat_id)
    handle = route.first()
    if handle is None:
        lock_android_routes(db, user_id)
        handle = route.first()
    if handle is not None:
        handle.android_device_id = device_id
        return handle

    # При восстановлении /add и регистрация уведомлений могут прийти в
    # любом порядке. Точное совпадение квитанции важнее старого названия.
    if receipt_key:
        prior = (owned.join(Messages, Messages.handle_id == MessengerHandle.id)
                 .filter(MessengerHandle.package_name == package_name,
                         Messages.user_id == user_id, Messages.outgoing.is_(False),
                         Messages.notification_dedup_key == receipt_key)
                 .limit(2).all())
        if len(prior) == 1:
            handle = prior[0]
            if not handle.android_chat_id:
                handle.android_chat_id = chat_id
                handle.android_device_id = device_id
            return handle

    # Совместимость с переписками до появления shortcutId. Однажды
    # установленную привязку нельзя заменить совпадением имён.
    same_app = owned.filter_by(messenger_name=messenger_name)
    legacy = same_app.filter_by(sender_raw=sender_raw).first()
    if (legacy is not None and not legacy.android_chat_id
            and legacy.package_name in (None, package_name)
            and (legacy.is_group is None or bool(legacy.is_group) == bool(is_group))):
        legacy.package_name = package_name
        legacy.is_group = is_group
        legacy.android_chat_id = chat_id
        legacy.android_device_id = device_id
        return legacy

    # sender_raw имеет старое ограничение уникальности. Две одноимённые
    # беседы должны получить разные контакты, в том числе при наличии «:».
    label = sender_raw
    number = 1
    while legacy is not None:
        number += 1
        label = f'{sender_raw} ({number})'
        legacy = same_app.filter_by(sender_raw=label).first()
    contact = Contact(user_id=user_id, display_name=label)
    db.add(contact)
    db.flush()
    handle = MessengerHandle(
        user_id=user_id, contact_id=contact.id, messenger_name=messenger_name,
        sender_raw=label, sender_normalized=normalize(label),
        package_name=package_name, is_group=is_group,
        android_chat_id=chat_id, android_device_id=device_id)
    db.add(handle)
    db.flush()
    return handle


def find_or_create_handle(db, user_id: int, messenger_name: str, sender_raw: str,
                          tg_chat_id=None, tg_chat_type=None, package_name=None,
                          is_group=None, android_chat_id=None, android_device_id=None,
                          receipt_key=None):
    from .matching import normalize, split_group_sender

    if android_chat_id and android_device_id:
        return _android_chat_handle(db, user_id, messenger_name, sender_raw,
                                    package_name, is_group, android_chat_id,
                                    android_device_id, receipt_key)

    handles = db.query(MessengerHandle).filter_by(user_id=user_id, messenger_name=messenger_name)
    telegram = messenger_name == 'Telegram' and tg_chat_id is not None
    handle = handles.filter_by(tg_chat_id=tg_chat_id).first() if telegram else None
    if handle is None:
        handle = handles.filter_by(sender_raw=sender_raw).first()
        if telegram and handle and handle.tg_chat_id not in (None, tg_chat_id):
            # Two Telegram peers may share a display name. Keep the existing
            # conversation and its send destination intact.
            contact = Contact(user_id=user_id, display_name=sender_raw)
            db.add(contact)
            db.flush()
            label = f'{sender_raw} [{tg_chat_id}]'
            while handles.filter_by(sender_raw=label).first() is not None:
                label += '·'
            handle = MessengerHandle(user_id=user_id, contact_id=contact.id,
                                     messenger_name=messenger_name, sender_raw=label,
                                     sender_normalized=normalize(sender_raw),
                                     tg_chat_id=tg_chat_id, tg_chat_type=tg_chat_type)
            db.add(handle)
            db.flush()
    if handle:
        # Дозаполняем chat_id/тип/package_name, если личность была создана
        # раньше (до появления соответствующей функциональности).
        if tg_chat_id is not None and handle.tg_chat_id != tg_chat_id:
            handle.tg_chat_id = tg_chat_id
            db.flush()
        if tg_chat_type is not None and handle.tg_chat_type != tg_chat_type:
            handle.tg_chat_type = tg_chat_type
            db.flush()
        if package_name is not None and handle.package_name != package_name:
            handle.package_name = package_name
            db.flush()
        if is_group is True and not bool(handle.is_group):
            handle.is_group = True
            db.flush()
        if is_group is True and handle.tg_chat_id is None:
            group_contact_id, _stats = _consolidate_android_group_contact(
                db, user_id, messenger_name, sender_raw)
            if group_contact_id is not None and handle.contact_id != group_contact_id:
                handle.contact_id = group_contact_id
                db.flush()
        return handle

    if is_group is True and not telegram:
        group_contact_id, _stats = _consolidate_android_group_contact(
            db, user_id, messenger_name, sender_raw)
        handle = MessengerHandle(
            contact_id=group_contact_id,
            user_id=user_id,
            messenger_name=messenger_name,
            sender_raw=sender_raw,
            sender_normalized=normalize(sender_raw),
            tg_chat_id=tg_chat_id,
            tg_chat_type=tg_chat_type,
            package_name=package_name,
            is_group=True,
        )
        db.add(handle)
        db.flush()
        return handle

    # «Чат: автор» — формат старых уведомлений. В названии Telegram-чата
    # с известным peer двоеточие не указывает на общую переписку.
    parsed = None if telegram else split_group_sender(sender_raw)
    if parsed is not None:
        prefix, _member = parsed
        all_handles = (
            db.query(MessengerHandle)
            .filter(MessengerHandle.user_id == user_id)
            .all()
        )
        siblings = []
        for h in all_handles:
            if h.tg_chat_id is not None or h.sender_raw == sender_raw:
                continue
            sp = split_group_sender(h.sender_raw)
            if sp is not None and sp[0] == prefix:
                siblings.append(h)

        if siblings:
            existing_group = (db.query(Contact)
                              .filter(Contact.user_id == user_id,
                                      Contact.display_name == prefix,
                                      ~Contact.handles.any(
                                          MessengerHandle.tg_chat_id.isnot(None)))
                              .first())
            sibling_contact_ids = {h.contact_id for h in siblings}

            if existing_group is not None and sibling_contact_ids == {existing_group.id}:
                group_contact_id = existing_group.id
            else:
                if existing_group is None:
                    group_contact = Contact(user_id=user_id, display_name=prefix)
                    db.add(group_contact)
                    db.flush()
                    group_contact_id = group_contact.id
                else:
                    group_contact_id = existing_group.id

                old_contact_ids = set()
                for h in siblings:
                    if h.contact_id != group_contact_id:
                        old_contact_ids.add(h.contact_id)
                        h.contact_id = group_contact_id
                db.flush()

                for old_id in old_contact_ids:
                    remaining = (db.query(MessengerHandle)
                                 .filter(MessengerHandle.contact_id == old_id).count())
                    if remaining == 0:
                        db.query(Contact).filter(Contact.id == old_id).delete(
                            synchronize_session=False)
                db.flush()

            handle = MessengerHandle(
                contact_id=group_contact_id,
                user_id=user_id,
                messenger_name=messenger_name,
                sender_raw=sender_raw,
                sender_normalized=normalize(sender_raw),
                tg_chat_id=tg_chat_id,
                tg_chat_type=tg_chat_type,
                package_name=package_name,
                is_group=bool(is_group) if is_group is not None else None,
            )
            db.add(handle)
            db.flush()
            return handle

    contact = Contact(user_id=user_id, display_name=sender_raw)
    db.add(contact)
    db.flush()
    handle = MessengerHandle(
        contact_id=contact.id,
        user_id=user_id,
        messenger_name=messenger_name,
        sender_raw=sender_raw,
        sender_normalized=normalize(sender_raw),
        tg_chat_id=tg_chat_id,
        tg_chat_type=tg_chat_type,
        package_name=package_name,
        is_group=bool(is_group) if is_group is not None else None,
    )
    db.add(handle)
    db.flush()
    return handle


def record_message(db, user_id: int, messenger_name: str, sender_raw: str, text: str,
                    tg_chat_id=None, author=None, outgoing=False, tg_chat_type=None,
                    tg_message_id=None, tg_grouped_id=None,
                    reply_to_tg_id=None, package_name=None,
                    tg_ttl_seconds=None, fwd_from_name=None,
                    fwd_from_tg_chat_id=None, fwd_from_messenger=None,
                    fwd_from_synapse_user_id=None, author_tg_chat_id=None,
                    tg_topic_id=None,
                    tg_topic_title=None, tg_is_forum=None,
                    tg_comments_available=None, tg_reply_count=None,
                    text_html=None, is_group=None, contact_avatar_path=None,
                    author_avatar_path=None, notification_dedup_key=None,
                    archived=None, muted=None, created_at=None, commit=True,
                    android_chat_id=None, android_device_id=None, reply_excerpt=None):
    """Записывает сообщение.

    `sender_raw` — ключ личности (контакта): для лички это имя
    собеседника, для группы/канала — название чата.
    `author` — кто именно написал (для подписи над сообщением). Если
    не задан, совпадает с `sender_raw` — поведение для лички и Android.
    `outgoing` — True, если сообщение отправлено владельцем аккаунта.
    `tg_chat_type` — 'private'/'group'/'channel' для Telegram.
    `reply_to_tg_id` — telegram-id сообщения, на которое это ответ; по
    нему в том же чате ищется наша запись Messages для цитаты.
    `commit=False` позволяет сохранить сообщение и вложение атомарно.
    """
    import datetime as _dt

    from .users import Messages

    handle = find_or_create_handle(db, user_id, messenger_name, sender_raw,
                                   tg_chat_id=tg_chat_id,
                                   tg_chat_type=tg_chat_type,
                                   package_name=package_name,
                                   is_group=is_group,
                                   android_chat_id=android_chat_id,
                                   android_device_id=android_device_id,
                                   receipt_key=notification_dedup_key)
    contact = db.query(Contact).filter(Contact.id == handle.contact_id).first()
    if (contact is not None and contact_avatar_path
            and contact.avatar_path != contact_avatar_path):
        contact.avatar_path = contact_avatar_path
    if contact is not None and archived is not None:
        contact.archived = bool(archived)
    if contact is not None and muted is not None:
        contact.muted = bool(muted)
    # Контакт заблокирован — молча игнорируем новые входящие. Свои
    # исходящие пропускаем (вдруг разблокировка и сами что-то ответили).
    if not outgoing:
        if contact is not None and contact.blocked_at is not None:
            return None
    # Если мост только что узнал, что чат — форум-канал, отметим
    # это на handle. Делается лениво — при первом сообщении.
    if tg_is_forum is not None and bool(handle.tg_is_forum) != bool(tg_is_forum):
        handle.tg_is_forum = bool(tg_is_forum)
    if (tg_is_forum is not None
            and tg_chat_type in ('group', 'channel')):
        handle.tg_forum_checked_at = _dt.datetime.now()

    def apply_telegram_discussion_meta(message):
        if tg_comments_available is not None:
            message.tg_comments_available = bool(tg_comments_available)
        if tg_reply_count is not None:
            try:
                message.tg_reply_count = max(0, int(tg_reply_count or 0))
            except (TypeError, ValueError):
                message.tg_reply_count = 0

    # Telegram может доставить одно и то же NewMessage несколькими путями
    # (live update, catch-up, echo нашей фоновой отправки). Точный id внутри
    # одного handle надёжнее текста/подписи и не теряет нативные сообщения.
    if tg_message_id is not None:
        existing = (db.query(Messages)
                    .filter(Messages.user_id == user_id,
                            Messages.handle_id == handle.id,
                            Messages.tg_message_id == tg_message_id)
                    .order_by(Messages.id.asc()).first())
        if existing is not None:
            # После принятия отложенного файла Telegram мы сохраняем
            # невидимую запись с client_send_key, чтобы повтор HTTP-запроса
            # не поставил тот же файл в расписание второй раз. Когда в
            # назначенный момент приходит реальный NewMessage, превращаем
            # эту запись в обычное сообщение, сохраняя её стабильный id.
            if existing.delivery_status == 'scheduled':
                now = created_at or _dt.datetime.now()
                existing.sender = (author if author is not None
                                   else sender_raw)
                existing.text = text
                existing.text_html = text_html
                existing.time = now.strftime("%H:%M")
                existing.created_at = now
                existing.outgoing = outgoing
                existing.reply_to_message_id = None
                existing.reply_excerpt = reply_excerpt
                if reply_to_tg_id is not None:
                    prior = (db.query(Messages)
                             .filter(Messages.handle_id == handle.id,
                                     Messages.tg_message_id ==
                                     reply_to_tg_id)
                             .first())
                    if prior is not None:
                        existing.reply_to_message_id = prior.id
                existing.tg_ttl_seconds = tg_ttl_seconds
                existing.tg_grouped_id = tg_grouped_id
                existing.fwd_from_name = fwd_from_name
                existing.fwd_from_tg_chat_id = fwd_from_tg_chat_id
                existing.fwd_from_messenger = fwd_from_messenger
                existing.fwd_from_synapse_user_id = fwd_from_synapse_user_id
                existing.author_tg_chat_id = author_tg_chat_id
                existing.tg_topic_id = tg_topic_id
                existing.tg_topic_title = tg_topic_title
                apply_telegram_discussion_meta(existing)
                existing.delivery_status = 'sent'
                existing.delivery_error = None
                existing.delivery_started_at = None
            elif tg_grouped_id is not None and existing.tg_grouped_id is None:
                # Недавняя catch-up синхронизация может встретить запись,
                # созданную до поддержки альбомов. Дополняем её без дубля.
                existing.tg_grouped_id = tg_grouped_id
                apply_telegram_discussion_meta(existing)
            else:
                apply_telegram_discussion_meta(existing)
            db.commit() if commit else db.flush()
            return existing

    if notification_dedup_key is not None:
        existing = (db.query(Messages)
                    .filter(Messages.user_id == user_id,
                            Messages.notification_dedup_key ==
                            notification_dedup_key)
                    .order_by(Messages.id.desc())
                    .first())
        if existing is not None:
            if created_at is not None:
                existing.created_at = created_at
                existing.time = created_at.strftime("%H:%M")
            if author_avatar_path and not existing.author_avatar_path:
                existing.author_avatar_path = author_avatar_path
            if text:
                from .matching import is_media_placeholder
                if is_media_placeholder(existing.text):
                    existing.text = text
            db.commit() if commit else db.flush()
            return existing

    reply_to_message_id = None
    if reply_to_tg_id is not None:
        prior = (db.query(Messages)
                 .filter(Messages.handle_id == handle.id,
                         Messages.tg_message_id == reply_to_tg_id).first())
        if prior is not None:
            reply_to_message_id = prior.id

    now = created_at or _dt.datetime.now()
    msg = Messages(
        sender=author if author is not None else sender_raw,
        text=text,
        messenger_name=messenger_name,
        time=now.strftime("%H:%M"),
        user_id=user_id,
        handle_id=handle.id,
        created_at=now,
        outgoing=outgoing,
        tg_message_id=tg_message_id,
        tg_grouped_id=tg_grouped_id,
        reply_to_message_id=reply_to_message_id,
        reply_excerpt=reply_excerpt,
        tg_ttl_seconds=tg_ttl_seconds,
        fwd_from_name=fwd_from_name,
        fwd_from_tg_chat_id=fwd_from_tg_chat_id,
        fwd_from_messenger=fwd_from_messenger,
        fwd_from_synapse_user_id=fwd_from_synapse_user_id,
        author_tg_chat_id=author_tg_chat_id,
        tg_topic_id=tg_topic_id,
        tg_topic_title=tg_topic_title,
        tg_comments_available=(
            bool(tg_comments_available)
            if tg_comments_available is not None else None),
        tg_reply_count=(
            max(0, int(tg_reply_count or 0))
            if tg_reply_count is not None else None),
        text_html=text_html,
        notification_dedup_key=notification_dedup_key,
        author_avatar_path=author_avatar_path,
    )
    db.add(msg)
    db.commit() if commit else db.flush()
    return msg


def merge_contacts(db, user_id: int, source_id: int, target_id: int) -> None:
    if source_id == target_id:
        raise ValueError("same")
    src = db.query(Contact).filter(Contact.id == source_id, Contact.user_id == user_id).first()
    tgt = db.query(Contact).filter(Contact.id == target_id, Contact.user_id == user_id).first()
    if not src or not tgt:
        raise LookupError()

    db.query(MessengerHandle).filter(MessengerHandle.contact_id == source_id).update(
        {MessengerHandle.contact_id: target_id}, synchronize_session=False
    )

    db.delete(src)
    db.commit()
