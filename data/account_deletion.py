"""Обезличивание аккаунта с сохранением доставленной Synapse-переписки."""

import os
from datetime import datetime

from sqlalchemy import or_, select
from werkzeug.security import generate_password_hash

from .attachments import Attachment
from .chat_folders import ChatFolder, ChatFolderMember
from .chat_topics import ChatTopic
from .contacts import Contact, MessengerHandle
from .devices import Device
from .edits import MessageEdit
from .pending_replies import PendingReply
from .reactions import MessageReaction
from .stickers import SavedSticker
from .topic_reads import TopicReadState
from .users import Messages, User
from .webpush_subscriptions import WebPushSubscription


DELETED_USER_LABEL = "Удалённый пользователь"


def anonymize_account(db, user, replacement_password):
    """В одной транзакции стирает личные данные и закрывает доступ.

    Строка User и DirectMessage остаются для истории у собеседников. Все
    остальные данные владельца, включая его копии сообщений, удаляются.
    Вызывающий отвечает за commit и за очистку файлов после него.
    """
    if user.deleted_at is not None:
        return False
    user_id = int(user.id)
    # PostgreSQL: исключаем параллельную запись нового DirectMessage в момент
    # удаления. Отправка берёт те же строки пользователей в порядке id.
    user = db.query(User).filter(User.id == user_id).with_for_update().one()
    own_messages = select(Messages.id).where(Messages.user_id == user_id)
    own_attachments = select(Attachment.id).where(
        Attachment.user_id == user_id)
    own_handles = select(MessengerHandle.id).where(
        MessengerHandle.user_id == user_id)
    own_contacts = select(Contact.id).where(Contact.user_id == user_id)
    own_folders = select(ChatFolder.id).where(
        ChatFolder.user_id == user_id)

    # У собеседников остаются только обезличенные зеркала сообщений Synapse.
    peer_handles = (db.query(MessengerHandle)
                    .filter(MessengerHandle.messenger_name == "Synapse",
                            MessengerHandle.sender_raw == f"synapse:{user_id}",
                            MessengerHandle.user_id != user_id)
                    .all())
    for handle in peer_handles:
        contact = db.get(Contact, handle.contact_id)
        if contact is not None:
            other_handle = db.query(MessengerHandle.id).filter(
                MessengerHandle.contact_id == contact.id,
                MessengerHandle.id != handle.id).first()
            if other_handle:
                # Объединённый контакт может содержать Telegram/MAX. Их имя
                # сохраняем, а историю Synapse выделяем в отдельный контакт.
                replacement = Contact(
                    user_id=handle.user_id,
                    display_name=DELETED_USER_LABEL,
                    archived=contact.archived)
                db.add(replacement)
                db.flush()
                handle.contact_id = replacement.id
            else:
                contact.display_name = DELETED_USER_LABEL
                contact.avatar_path = None
        db.query(Messages).filter(
            Messages.user_id == handle.user_id,
            Messages.handle_id == handle.id,
            Messages.outgoing.is_(False)).update({
                Messages.sender: DELETED_USER_LABEL,
                Messages.author_avatar_path: None,
            }, synchronize_session=False)
    db.query(Messages).filter(
        Messages.fwd_from_synapse_user_id == user_id).update({
            Messages.fwd_from_synapse_user_id: None,
            Messages.fwd_from_name: DELETED_USER_LABEL,
        }, synchronize_session=False)
    db.flush()

    # Ссылки других пользователей на удаляемые строки обнуляем до DELETE.
    db.query(Messages).filter(
        Messages.user_id != user_id,
        Messages.reply_to_message_id.in_(own_messages)).update(
            {Messages.reply_to_message_id: None},
            synchronize_session=False)
    db.query(PendingReply).filter(
        PendingReply.user_id != user_id,
        PendingReply.reply_to_message_id.in_(own_messages)).update(
            {PendingReply.reply_to_message_id: None},
            synchronize_session=False)
    db.query(SavedSticker).filter(
        SavedSticker.user_id != user_id,
        SavedSticker.source_attachment_id.in_(own_attachments)).update(
            {SavedSticker.source_attachment_id: None},
            synchronize_session=False)

    db.query(PendingReply).filter(
        PendingReply.user_id == user_id).delete(synchronize_session=False)
    db.query(MessageReaction).filter(
        MessageReaction.message_id.in_(own_messages)).delete(
            synchronize_session=False)
    db.query(MessageEdit).filter(
        MessageEdit.message_id.in_(own_messages)).delete(
            synchronize_session=False)
    db.query(SavedSticker).filter(
        SavedSticker.user_id == user_id).delete(synchronize_session=False)
    db.query(Attachment).filter(
        Attachment.user_id == user_id).delete(synchronize_session=False)
    db.query(Messages).filter(
        Messages.user_id == user_id).delete(synchronize_session=False)

    db.query(ChatFolderMember).filter(or_(
        ChatFolderMember.folder_id.in_(own_folders),
        ChatFolderMember.handle_id.in_(own_handles),
    )).delete(synchronize_session=False)
    db.query(TopicReadState).filter(
        TopicReadState.handle_id.in_(own_handles)).delete(
            synchronize_session=False)
    db.query(ChatTopic).filter(
        ChatTopic.contact_id.in_(own_contacts)).delete(
            synchronize_session=False)
    db.query(MessengerHandle).filter(
        MessengerHandle.user_id == user_id).delete(
            synchronize_session=False)
    db.query(ChatFolder).filter(
        ChatFolder.user_id == user_id).delete(synchronize_session=False)
    db.query(Contact).filter(
        Contact.user_id == user_id).delete(synchronize_session=False)
    db.query(Device).filter(
        Device.user_id == user_id).delete(synchronize_session=False)
    db.query(WebPushSubscription).filter(
        WebPushSubscription.user_id == user_id).delete(
            synchronize_session=False)

    user.name = DELETED_USER_LABEL
    user.surname = None
    user.email = None
    user.username = None
    user.sex = "unknown"
    user.hashed_password = generate_password_hash(replacement_password)
    user.connect_code = None
    user.preferred_lang = None
    user.about_seen_at = None
    user.last_seen_at = None
    user.notifications_enabled = False
    user.is_creator = False
    user.created_at = None
    user.modified_date = datetime.now()
    user.deleted_at = datetime.now()
    return True


def purge_unreferenced_media(db, user_id, media_root):
    """Удаляет файлы владельца, сохраняя уже доставленные другим вложения."""
    user_id = int(user_id)
    root = os.path.realpath(os.path.abspath(media_root))
    folder = os.path.realpath(os.path.join(root, str(user_id)))
    if os.path.dirname(folder) != root or not os.path.isdir(folder):
        return 0
    prefix = f"{user_id}/%"
    referenced = {
        path for model in (Attachment, SavedSticker)
        for (path,) in db.query(model.stored_path).filter(
            model.stored_path.like(prefix)).all()
    }
    from .direct import DirectAttachment
    referenced.update(path for (path,) in db.query(
        DirectAttachment.stored_path).filter(
            DirectAttachment.stored_path.like(prefix)).all())
    removed = 0
    for current, dirs, files in os.walk(folder, topdown=False):
        for name in files:
            full = os.path.join(current, name)
            if os.path.islink(full) or not os.path.realpath(full).startswith(
                    folder + os.sep):
                continue
            relative = os.path.relpath(full, root).replace(os.sep, "/")
            if relative in referenced:
                continue
            try:
                os.remove(full)
                removed += 1
            except OSError:
                pass
        for name in dirs:
            try:
                os.rmdir(os.path.join(current, name))
            except OSError:
                pass
    try:
        os.rmdir(folder)
    except OSError:
        pass
    return removed
