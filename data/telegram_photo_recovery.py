"""Preserve surviving Telegram previews when the source photo is gone."""

import os
import re
import stat

from cryptography.fernet import InvalidToken
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased

from . import db_sessions
from .attachments import Attachment
from .contacts import Contact, MessengerHandle
from .crypto import decrypt_bytes
from .direct import DirectAttachment
from .stickers import SavedSticker
from .users import Messages, User


_PREVIEW = re.compile(
    r'[0-9]+/tg_previews/(?:display-)?([1-9][0-9]{0,9})--?[0-9]+-[0-9]+\.enc')


def _deleted_photos(message_ids):
    other = aliased(Attachment)
    with db_sessions.create_session() as db:
        return (db.query(Messages.id, Messages.user_id, MessengerHandle.tg_chat_id,
                         Messages.tg_message_id, Attachment.stored_path)
                .join(Attachment, Attachment.message_id == Messages.id)
                .join(MessengerHandle, MessengerHandle.id == Messages.handle_id)
                .join(User, User.id == Messages.user_id)
                .filter(
                    Messages.id.in_(message_ids),
                    User.deleted_at.is_(None),
                    Messages.deleted_at.isnot(None),
                    Messages.messenger_name == 'Telegram',
                    Messages.tg_ttl_seconds.is_(None),
                    Messages.tg_message_id > 0,
                    or_(Messages.delivery_status.is_(None), Messages.delivery_status == 'sent'),
                    MessengerHandle.user_id == Messages.user_id,
                    MessengerHandle.messenger_name == 'Telegram',
                    MessengerHandle.tg_chat_id.isnot(None),
                    Attachment.user_id == Messages.user_id,
                    Attachment.kind == 'image',
                    ~exists().where(and_(
                        other.id != Attachment.id,
                        or_(other.message_id == Messages.id,
                            other.stored_path == Attachment.stored_path))),
                ).all())


def _promote_preview(root, source, target):
    """Link exclusively before unlinking, so a concurrent original always wins."""
    src, dst = (os.path.join(root, *name.split('/')) for name in (source, target))
    try:
        if (os.path.realpath(src) != src or os.path.realpath(dst) != dst
                or os.path.lexists(dst)):
            return False
        before = os.stat(src, follow_symlinks=False)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or not 0 < before.st_size <= 2 * 1024 * 1024):
            return False
        with open(src, 'rb') as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                return False
            if not decrypt_bytes(stream.read(before.st_size)).startswith(b'\xff\xd8\xff'):
                return False
        if os.name == 'nt':
            # Windows rename fails when dst already exists, unlike POSIX.
            os.rename(src, dst)
        else:
            os.link(src, dst, follow_symlinks=False)
            if os.path.samestat(before, os.stat(src, follow_symlinks=False)):
                os.unlink(src)
        return True
    except (OSError, InvalidToken, ValueError):
        return False


def recover_deleted_photo_previews(existing_files, *, message_ids=None):
    """Use a trim snapshot or explicit local message IDs after a deletion event.

    Only move encrypted bytes to an existing, unshared attachment's empty path.
    No Telegram requests, DB writes or additional media directory walks.
    """
    from .telegram_bridge import _media_root

    if message_ids is None:
        # Skip truncated entries before DB work. Even the shortest valid
        # encrypted preview occupies at least 100 bytes.
        message_ids = {int(match[1]) for path, (_, _, size) in existing_files.items()
                       if 100 <= size <= 2 * 1024 * 1024
                       and (match := _PREVIEW.fullmatch(path))
                       and int(match[1]) <= 2147483647}
    ids = list(message_ids)
    root = os.path.realpath(_media_root())
    recovered = 0
    for start in range(0, len(ids), 400):
        candidates = []
        for mid, owner, chat, tg_id, target in _deleted_photos(ids[start:start + 400]):
            if not re.fullmatch(rf'{owner}/[a-f0-9]{{32}}\.enc', target):
                continue
            if existing_files is not None and target in existing_files:
                continue
            for prefix in ('display-', ''):
                source = f'{owner}/tg_previews/{prefix}{mid}-{chat}-{tg_id}.enc'
                if (source in existing_files if existing_files is not None
                        else os.path.isfile(os.path.join(root, source))):
                    candidates.append((source, target))
        if not candidates:
            continue
        # Check shared paths in batches, never scan message history per preview.
        paths = {target for _, target in candidates}
        with db_sessions.create_session() as db:
            shared = {path for column in (DirectAttachment.stored_path,
                                          SavedSticker.stored_path, Contact.avatar_path,
                                          Messages.author_avatar_path)
                      for (path,) in db.query(column).filter(column.in_(paths)).distinct()}
        for source, target in candidates:
            if target not in shared and _promote_preview(root, source, target):
                if existing_files is not None:
                    existing_files.pop(source, None)
                recovered += 1
    return recovered
