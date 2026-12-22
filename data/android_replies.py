"""Привязка ответов MAX к беседе из уведомления Android."""
import re
from collections import defaultdict

from .contacts import MessengerHandle, lock_android_routes
from .users import Messages

MAX_PACKAGE = 'ru.oneme.app'


def max_chat_id(package, value):
    # Клиент присылает SHA-256 от профиля Android, пакета и shortcutId.
    if (package == MAX_PACKAGE and isinstance(value, str)
            and re.fullmatch('[0-9a-f]{64}', value)):
        return value
    return None


def bind_active_chats(db, owner, device_id, routes):
    """Привязать старые чаты только по точным ключам уже принятых сообщений.

    После обновления Android восстанавливает активные уведомления. Повторно
    загружать сообщения, имена и вложения для этого не нужно.
    """
    if not isinstance(routes, list) or not 1 <= len(routes) <= 128:
        return 0
    receipts = defaultdict(set)
    for row in routes:
        if not isinstance(row, dict):
            continue
        chat_id = max_chat_id(MAX_PACKAGE, row.get('chat_id'))
        key = row.get('message_key')
        if chat_id and isinstance(key, str) and 1 <= len(key) <= 512 and '\x00' not in key:
            receipts[key].add(chat_id)
    if not receipts:
        return 0

    lock_android_routes(db, owner)
    matches = (db.query(Messages.handle_id, Messages.notification_dedup_key)
               .join(MessengerHandle, Messages.handle_id == MessengerHandle.id)
               .filter(Messages.user_id == owner, MessengerHandle.user_id == owner,
                       MessengerHandle.package_name == MAX_PACKAGE,
                       Messages.outgoing.is_(False),
                       Messages.notification_dedup_key.in_(receipts))
               .all())
    by_chat, by_handle = defaultdict(set), defaultdict(set)
    for handle_id, key in matches:
        for chat_id in receipts[key]:
            by_chat[chat_id].add(handle_id)
            by_handle[handle_id].add(chat_id)
    if not by_handle:
        return 0

    owned = db.query(MessengerHandle).filter_by(user_id=owner, package_name=MAX_PACKAGE)
    existing = {r.android_chat_id for r in owned.with_entities(
        MessengerHandle.android_chat_id).filter(
            MessengerHandle.android_chat_id.in_(by_chat))}
    changed = 0
    for handle_id, chats in by_handle.items():
        if len(chats) != 1:
            continue
        chat_id = next(iter(chats))
        if len(by_chat[chat_id]) != 1 or chat_id in existing:
            continue
        changed += (owned.filter_by(id=handle_id, android_chat_id=None)
                    .update({'android_chat_id': chat_id, 'android_device_id': device_id},
                            synchronize_session=False))
    return changed
