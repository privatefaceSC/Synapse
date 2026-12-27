import datetime

import sqlalchemy

from .crypto import EncryptedText
from .db_sessions import SqlAlchemyBase


class User(SqlAlchemyBase):
    __tablename__ = 'users'

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)
    surname = sqlalchemy.Column(sqlalchemy.String)
    name = sqlalchemy.Column(sqlalchemy.String)
    sex = sqlalchemy.Column(sqlalchemy.String, nullable=False)
    email = sqlalchemy.Column(sqlalchemy.String, unique=True)
    hashed_password = sqlalchemy.Column(sqlalchemy.String)
    created_at = sqlalchemy.Column(sqlalchemy.DateTime,
                                   default=datetime.datetime.now, nullable=True)
    modified_date = sqlalchemy.Column(sqlalchemy.DateTime, default=datetime.datetime.now)
    connect_code = sqlalchemy.Column(sqlalchemy.String, nullable=True, unique=True)
    # Публичный User ID (как @username в Telegram) — по нему пользователя
    # находят во внутреннем мессенджере. Уникальный, латиница/цифры/«_».
    username = sqlalchemy.Column(sqlalchemy.String, nullable=True, unique=True)
    # ISO-код языка пользователя (ru, en, es, …) — на него серверный адаптер
    # переводит сообщения по правому клику. Если NULL — считаем русский.
    preferred_lang = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    # Когда пользователь открывал страницу «Что вообще это за сайт?».
    about_seen_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Последняя активность в веб-интерфейсе Synapse. Обновляется редким
    # heartbeat-запросом, чтобы показывать реальный онлайн и время входа.
    last_seen_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Общий выключатель браузерных уведомлений для всех устройств аккаунта.
    notifications_enabled = sqlalchemy.Column(
        sqlalchemy.Boolean, nullable=False, default=True,
        server_default=sqlalchemy.true())
    # Постоянная отметка создателя. Не зависит от username: username можно
    # менять, а статус должен оставаться привязанным к конкретному аккаунту.
    is_creator = sqlalchemy.Column(sqlalchemy.Boolean, default=False,
                                   nullable=True)
    # Обезличенная запись остаётся только для истории сообщений у собеседников.
    # Такой аккаунт больше не может войти или принимать новые сообщения.
    deleted_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)


class Messages(SqlAlchemyBase):
    __tablename__ = 'messages'

    id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)
    sender = sqlalchemy.Column(sqlalchemy.String)
    text = sqlalchemy.Column(EncryptedText())
    messenger_name = sqlalchemy.Column(sqlalchemy.String)
    time = sqlalchemy.Column(sqlalchemy.String)
    user_id = sqlalchemy.Column(sqlalchemy.Integer, sqlalchemy.ForeignKey("users.id"), nullable=True)
    handle_id = sqlalchemy.Column(sqlalchemy.Integer,
                                  sqlalchemy.ForeignKey("messenger_handles.id"), nullable=True)
    created_at = sqlalchemy.Column(sqlalchemy.DateTime, default=datetime.datetime.now, nullable=True)
    # True — сообщение отправлено владельцем из веб-панели (исходящее).
    outgoing = sqlalchemy.Column(sqlalchemy.Boolean, default=False, nullable=True)
    # id сообщения в Telegram — нужен для удаления/редактирования.
    tg_message_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Все элементы нативного Telegram-альбома получают один grouped_id.
    # По нему веб собирает фото/видео в компактную мозаику.
    tg_grouped_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Telegram channel post discussion metadata. Message.replies.comments
    # говорит, есть ли у поста привязанное обсуждение, replies — счётчик.
    tg_comments_available = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True)
    tg_reply_count = sqlalchemy.Column(sqlalchemy.Integer, nullable=True)
    tg_views = sqlalchemy.Column(sqlalchemy.Integer, nullable=True)
    # Когда собеседник в Telegram прочитал это исходящее сообщение (приходит
    # из UpdateReadHistoryOutbox). NULL = ещё не прочитано (одна галочка
    # в UI). Не NULL = прочитано (двойная галочка).
    tg_read_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # Когда автор удалил это сообщение в самом мессенджере (Telegram присылает
    # UpdateDeleteMessages/UpdateDeleteChannelMessages). У нас сообщение
    # остаётся в БД, но в ленте показывается как «🗑 Сообщение удалено».
    deleted_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    # У Telegram-сообщений с автоудалением (one-shot photo/video, ttl_seconds)
    # запоминаем — для пометки «🔥 одноразовое» в UI. Само медиа мы уже
    # успели скачать в _handle_message, файл остаётся даже после ttl.
    tg_ttl_seconds = sqlalchemy.Column(sqlalchemy.Integer, nullable=True)
    # id сообщения (в этой же таблице), на которое это — ответ (reply).
    reply_to_message_id = sqlalchemy.Column(
        sqlalchemy.Integer, sqlalchemy.ForeignKey("messages.id"), nullable=True)
    reply_excerpt = sqlalchemy.Column(EncryptedText(), nullable=True)
    # Для пересланных (forward) сообщений из Telegram: имя оригинального
    # автора (как Telegram отдаёт в `Message.fwd_from`) и его telegram-chat_id.
    # chat_id используем чтобы при клике на «Переслано от …» в UI перейти к
    # нашему Contact, у которого есть MessengerHandle с таким tg_chat_id.
    # У «скрытых» пересылок (приватные настройки автора) chat_id=NULL,
    # тогда ник остаётся некликабельным.
    fwd_from_name = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    fwd_from_tg_chat_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Для пересылок, которые мы имитируем сами (например Synapse -> Telegram
    # обычным текстом), сохраняем источник отдельно от текста, чтобы UI мог
    # рисовать кликабельную шапку, а не показывать сырой префикс.
    fwd_from_messenger = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    fwd_from_synapse_user_id = sqlalchemy.Column(sqlalchemy.Integer,
                                                nullable=True)
    # Telegram-id автора сообщения внутри группы. У handle.tg_chat_id в группе
    # хранится id самой группы, поэтому для аватарки/перехода нужен отдельный id.
    author_tg_chat_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Для forum-чатов Telegram (одна группа → много тем): id «головного»
    # сообщения темы. Telegram кладёт его в `Message.reply_to.reply_to_top_id`
    # для всех сообщений темы; само головное сообщение имеет
    # `tg_message_id == tg_topic_id`. Сообщения из обычных групп — NULL.
    tg_topic_id = sqlalchemy.Column(sqlalchemy.BigInteger, nullable=True)
    # Название темы (только для «головного» сообщения темы) — Telegram
    # кладёт его в `MessageActionTopicCreate.title`. У остальных
    # сообщений темы поле остаётся NULL — мы достаём название из головы.
    tg_topic_title = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    # HTML-версия текста с разметкой Telegram (bold/italic/spoiler/code/
    # ссылки) — приходит из `msg.entities`, конвертируется через
    # `telethon.extensions.html.unparse`. NULL — нет разметки или сообщение
    # не из Telegram; UI рендерит обычный `text` через escapeHtml+linkify.
    text_html = sqlalchemy.Column(EncryptedText(), nullable=True)
    # Закрепление в чате (Telegram pin). NULL — не закреплено; иначе —
    # момент закрепления. Telegram возвращает закрепы в любом порядке,
    # мы храним время чтобы пин-бар показывал сверху последние закрепы.
    pinned_at = sqlalchemy.Column(sqlalchemy.DateTime, nullable=True)
    favorite = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True)
    # Android Notification Listener: стабильный ключ конкретного уведомления,
    # чтобы обновления одного и того же push'а не создавали дубликаты.
    notification_dedup_key = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    # Состояние исходящего медиа, которое веб уже принял, а Telethon ещё
    # отправляет в фоне: sending / sent / failed. Для обычных и старых
    # сообщений остаётся NULL.
    delivery_status = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    delivery_error = sqlalchemy.Column(EncryptedText(), nullable=True)
    # Исходная подпись нужна для безопасной повторной отправки. В `text`
    # у медиа без подписи лежит человекочитаемый placeholder («📷 Фото»).
    delivery_caption = sqlalchemy.Column(EncryptedText(), nullable=True)
    delivery_silent = sqlalchemy.Column(sqlalchemy.Boolean, nullable=True)
    delivery_reply_to_tg_id = sqlalchemy.Column(
        sqlalchemy.BigInteger, nullable=True)
    delivery_schedule_at = sqlalchemy.Column(sqlalchemy.DateTime,
                                             nullable=True)
    # Lease текущей фоновой попытки. `created_at` менять нельзя: это время
    # самого сообщения, а повторная отправка может начаться намного позже.
    delivery_started_at = sqlalchemy.Column(sqlalchemy.DateTime,
                                            nullable=True)
    # Аватар автора внутри группового Android-чата (Max/VK/WhatsApp).
    author_avatar_path = sqlalchemy.Column(sqlalchemy.String, nullable=True)
