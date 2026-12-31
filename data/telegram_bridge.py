"""PoC-мост Telegram через Telethon.

Работает как полноценный Telegram-клиент на стороне сервера: принимает
входящие сообщения напрямую из Telegram (без Android-клиента) и пишет их
в обычную модель через record_message.

Опционально: без переменных окружения TELEGRAM_API_ID / TELEGRAM_API_HASH
или без установленного telethon мост молчит, остальное приложение
работает как раньше.

Сессия Telethon = полный доступ к аккаунту. Файл сессии лежит в db/
(в .gitignore). Это PoC для локального запуска с личным аккаунтом.
"""

import asyncio
import base64
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
import hashlib
import inspect
import json
import logging
import math
import os
import re
import stat
import threading
import time
import uuid

from data import storage_budget


logger = logging.getLogger(__name__)

_loop = None
_thread = None
_client = None
_clients = {}
_settings_lock = threading.RLock()
_read_ack_lock = threading.RLock()
_read_ack_pending = {}
_ghost_generations = {}
_handler_registered = False
_handler_registered_users = set()
_refresh_task = None  # legacy alias for the owner account
_refresh_tasks = {}
_startup_tasks = {}
_auth_locks = {}
_client_locks = {}
_handler_locks = {}
_sync_locks = {}
_maintenance_lock = None
_maintenance_lock_loop = None
_startup_lock = None
_startup_lock_loop = None
_dialog_folder_locks = {}
_dialog_folder_refresh_at = {}
_dialog_folder_refresh_futures = {}
_dialog_folder_refresh_errors = {}
_recent_sync_futures = {}
_lifecycle_generation = {}
_auth_retry_after = {}
_qr_logins = {}
_file_send_semaphore = None
_file_send_semaphore_loop = None
_pending_file_sends = 0
_pending_file_sends_lock = threading.Lock()
# chat_id диалогов, сообщения из которых мост игнорирует. Сейчас muted-чаты
# не попадают сюда: они синхронизируются с Contact.muted, но не теряются.
_skip_chat_ids = set()
# chat_id диалогов, где в Telegram выключены уведомления. Обновляется
# периодически и точечно через UpdateNotifySettings.
_muted_chat_ids_by_user = {}
_MUTE_CACHE_TTL = 120
# chat_id диалогов, которые в самом Telegram лежат в архиве. Их не
# отбрасываем: сохраняем сообщение и помечаем локальный Contact архивным.
_archived_chat_ids_by_user = {}
_ARCHIVE_CACHE_TTL = 120
# Недавние отправки из веб-панели (user_id, chat_id, text, monotonic-время) —
# чтобы не записать их повторно, когда Telegram пришлёт их обратно
# как исходящее событие.
_recent_self_sent = []
# Точные Telegram-id отправленных web-медиа. В отличие от подписи (часто
# пустой) такой ключ не может случайно поглотить нативную отправку пользователя.
_recent_self_sent_ids = []
# (owner_id, chat_id) -> live activity. Старые ключи chat_id и формат float
# ещё поддерживаются ниже для плавного обновления запущенных процессов.
# {expires: monotonic, authors: {user_id_or_name: {name, kind, expires}}}.
_typing = {}
# Онлайн/последнее посещение Telegram. Ключ включает владельца Telegram-
# сессии, иначе одинаковые chat_id разных аккаунтов пересекались бы.
_presence_by_user = {}
_presence_refresh_at = {}
_presence_refreshing = set()
_presence_lock = threading.Lock()
_PRESENCE_REFRESH_INTERVAL = 45
_recent_sync_at_by_user = {}
_recent_ui_activity_at_by_user = {}
_recent_sync_inflight_users = set()
_recent_sync_backlog_users = set()
# Live-события приходят сразу. Catch-up ходит в Telegram и сетевую SQLite,
# поэтому он лишь страхует редкие пропуски и не должен работать непрерывно.
_RECENT_SYNC_INTERVAL = 60
_RECENT_SYNC_DIALOG_LIMIT = 12
_RECENT_SYNC_MESSAGE_LIMIT = 8
_RECENT_SYNC_BACKLOG_MESSAGE_LIMIT = 24
_RECENT_SYNC_BACKLOG_TOTAL_LIMIT = 48
_LIVE_SYNC_PROBE_INTERVAL = 5 * 60
_RECENTLY_ACTIVE_WINDOW = 15 * 60
_FILTER_REFRESH_INTERVAL = 15 * 60
_DEFAULT_MEDIA_MAX_MB = 20
_DEFAULT_AUTOMATIC_VIDEO_MAX_SECONDS = 3 * 60
_DEFAULT_MEDIA_STORE_MAX_MB = 450
_DEFAULT_MEDIA_CACHE_TARGET_MB = 350
_DEFAULT_MEDIA_CLEANUP_INTERVAL_SECONDS = 30 * 60
_MEDIA_TRIM_POLICY_VERSION = 6
_DEFAULT_CATCHUP_IMAGE_MAX_MB = 8
_CATCHUP_MEDIA_MAX_AGE_SECONDS = 15 * 60
_MEDIA_EVICTION_GRACE_SECONDS = 15 * 60
_OLD_MEDIA_MIN_AGE_SECONDS = 7 * 24 * 60 * 60
_REMOTE_ATTACHMENT_KINDS = frozenset({
    "image", "video", "video_note", "voice", "audio", "file",
})
# Все эти Telegram-вложения можно вернуть по сохранённому message id.
# Ограничение только фото/видео оставляло в кэше крупные голосовые и файлы,
# из-за чего общий лимит media/ мог так и не достигнуть целевого размера.
_EVICTABLE_MEDIA_KINDS = _REMOTE_ATTACHMENT_KINDS
# [последний расчёт monotonic, bytes, поколение записей]
_media_usage_cache = [0.0, 0, 0]
_media_usage_lock = threading.Lock()
_media_reservation_lock = threading.Lock()
_media_eviction_lock = threading.Lock()
_media_reserved_bytes = 0
_media_trim_lock = threading.Lock()
_media_trimmed_at = 0.0
_media_cleanup_thread = None
_media_cleanup_guard = threading.Lock()
_media_pressure_at = 0.0
_photo_pressure_at = 0.0
_photo_download_slots = None
_photo_download_loop = None
_photos_in_flight = {}  # (owner, local message id) -> deleted during download
_photo_tasks = set()
_pending_photo_events = {}
ALBUM_STAGE_MAX_AGE_SECONDS = 6 * 60 * 60
# Результат проверки «является ли megagroup группой комментариев канала».
# Отрицательный ответ кэшируем ненадолго: связь группы с каналом может
# появиться позже, но делать GetFullChannel на каждое входящее слишком дорого.
_discussion_check_cache = {}
_DISCUSSION_CHECK_TTL = 300
_STATE_TEMPLATE = {
    "phone": None,
    "phone_code_hash": None,
    "code_hint": None,
    "resend_available_at": None,
    "resend_supported": False,
    "resend_method": None,
    "authorized": False,
    "needs_password": False,
    "error": None,
    "last_media_skip": None,
}
_state = dict(_STATE_TEMPLATE)
_states = {}


def _env_api():
    aid = os.environ.get("TELEGRAM_API_ID")
    ah = os.environ.get("TELEGRAM_API_HASH")
    try:
        aid = int(aid) if aid else None
    except ValueError:
        aid = None
    return aid, ah


def _owner_user_id():
    try:
        return int(os.environ.get("TELEGRAM_OWNER_USER_ID", "1"))
    except ValueError:
        return 1


def _env_flag(name, default=True):
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ("0", "false", "no", "off", "")


def _settings_path():
    """Файл с настройками фильтрации, меняемыми из веб-панели."""
    return os.path.join(os.getcwd(), "db", "tg_settings.json")


def _load_settings() -> dict:
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(data: dict):
    path = _settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _skip_muted():
    """Muted-чаты всегда синхронизируются с Contact.muted.

    Раньше это было настройкой из UI/env, но теперь это базовое поведение:
    пользователь выключает звук в Telegram или на сайте, а состояние просто
    догоняет вторую сторону.
    """
    return True


def _skip_archived():
    """Складывать ли архивированные Telegram-чаты в локальный архив."""
    s = _load_settings()
    if "skip_archived" in s:
        return bool(s["skip_archived"])
    return _env_flag("TELEGRAM_SKIP_ARCHIVED", True)


def update_filters(skip_muted=None, skip_archived=None, user_id=None):
    """Меняет настройки фильтрации (из веб-панели) и сразу пересобирает
    кэш, чтобы изменение применилось без перезапуска сервера."""
    with _settings_lock:
        s = _load_settings()
        if skip_muted is not None:
            s["sync_muted"] = True
            s["skip_muted"] = True
        if skip_archived is not None:
            s["skip_archived"] = bool(skip_archived)
        _save_settings(s)
    if _state_for(user_id)["authorized"]:
        try:
            _call(_refresh_filter_cache(user_id), timeout=30)
        except Exception as exc:  # noqa: BLE001
            _state_for(user_id)["error"] = f"filter: {exc}"


def ghost_mode_enabled(user_id=None) -> bool:
    """Read receipts are opt-in per account; legacy owner setting is kept."""
    owner = _normalize_user_id(user_id)
    with _settings_lock:
        s = _load_settings()
        per_user = s.get("ghost_mode_by_user")
        if isinstance(per_user, dict) and str(owner) in per_user:
            return bool(per_user[str(owner)])
        if owner == _owner_user_id():
            if "ghost_mode" in s:
                return bool(s["ghost_mode"])
            return _env_flag("TELEGRAM_GHOST_MODE", True)
        return True


def set_ghost_mode(enabled: bool, user_id=None):
    owner = _normalize_user_id(user_id)
    # Serialise with the queue check; queued work is cancelled when ghost is
    # enabled and rechecks the setting again before any Telegram read call.
    with _read_ack_lock:
        with _settings_lock:
            s = _load_settings()
            per_user = s.get("ghost_mode_by_user")
            if not isinstance(per_user, dict):
                per_user = {}
            per_user[str(owner)] = bool(enabled)
            s["ghost_mode_by_user"] = per_user
            _save_settings(s)
        _ghost_generations[owner] = _ghost_generations.get(owner, 0) + 1
        pending = [entry.get("future") for key, entry in _read_ack_pending.items()
                   if key[0] == owner] if enabled else []
    for future in pending:
        if future:
            future.cancel()


def _state_for(user_id=None):
    user_id = _normalize_user_id(user_id)
    if user_id not in _states:
        _states[user_id] = dict(_STATE_TEMPLATE)
    return _states[user_id]


def _normalize_user_id(user_id=None):
    try:
        return int(user_id if user_id is not None else _owner_user_id())
    except (TypeError, ValueError):
        return _owner_user_id()


def _session_path(user_id=None):
    legacy = os.environ.get("TELEGRAM_SESSION")
    if legacy and user_id is None:
        return legacy
    user_id = _normalize_user_id(user_id)
    session_dir = os.path.join(os.getcwd(), "db", "tg_sessions")
    os.makedirs(session_dir, exist_ok=True)
    return os.path.join(session_dir, f"user_{user_id}")


def _connected_marker_path(user_id=None):
    return _session_path(user_id) + ".connected"


def connected_session(user_id=None) -> bool:
    """Общая для WSGI workers отметка успешной авторизации Telegram."""
    return is_configured() and os.path.isfile(_connected_marker_path(user_id))


def _mark_connected(user_id):
    marker = _connected_marker_path(user_id)
    if os.path.isfile(marker):
        return
    try:
        with open(marker, "xb"):
            pass
    except FileExistsError:
        pass
    except OSError:
        logger.exception("Cannot mark Telegram connection for user_id=%s", user_id)


def _clear_connected_marker(user_id):
    try:
        os.remove(_connected_marker_path(user_id))
    except FileNotFoundError:
        pass
    except OSError:
        logger.exception("Cannot clear Telegram connection for user_id=%s", user_id)


def _sent_code_hint(sent) -> str:
    code_type = getattr(getattr(sent, "type", None), "__class__", type(None)).__name__
    next_type = getattr(getattr(sent, "next_type", None), "__class__", type(None)).__name__
    length = getattr(getattr(sent, "type", None), "length", None)
    length_text = f", {length} цифр" if length else ""
    if "App" in code_type:
        place = "приложение Telegram на одном из ваших устройств"
    elif "Sms" in code_type:
        place = "SMS"
    elif "Call" in code_type:
        place = "телефонный звонок"
    elif "FlashCall" in code_type:
        place = "flash-call"
    else:
        place = "Telegram"
    hint = f"Код отправлен: {place}{length_text}."
    if "Sms" in next_type:
        hint += " Если код не пришёл, Telegram позже разрешит запросить SMS."
    elif "Call" in next_type:
        hint += " Если код не пришёл, Telegram позже разрешит звонок."
    return hint


def _media_root():
    """То же хранилище медиа, что у Android-клиента (см. main._media_root)."""
    return os.environ.get("SKILLWOOD_MEDIA_ROOT") or os.path.join(
        os.getcwd(), "media")


@contextmanager
def _media_process_trim_lock():
    """Не дать нескольким uWSGI workers одновременно обходить media/.

    На AlwaysData media и SQLite лежат на сетевом home-диске. Параллельный
    os.walk из каждого worker создаёт большой IO-всплеск как раз во время
    прогрева приложения. На Windows тестам достаточно process-local lock.
    """
    if os.name == "nt":
        yield True
        return
    try:
        import fcntl
    except ImportError:
        yield True
        return
    root = _media_root()
    os.makedirs(root, exist_ok=True)
    lock_file = open(os.path.join(root, ".cache-trim.lock"), "a+b")
    acquired = False
    try:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            # Другой worker уже выполняет чистку. Ждать его в web-процессе
            # нельзя: достаточно результата единственного владельца lock.
            yield False
            return
        yield True
    finally:
        if acquired:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        lock_file.close()


def _shared_media_trim_is_recent(interval):
    """Общий для всех workers интервал между полными обходами media/."""
    try:
        age = time.time() - os.path.getmtime(
            os.path.join(
                _media_root(),
                f".cache-trim-v{_MEDIA_TRIM_POLICY_VERSION}.stamp"))
    except OSError:
        return False
    return 0 <= age < interval


def _mark_shared_media_trim():
    try:
        stamp = os.path.join(
            _media_root(),
            f".cache-trim-v{_MEDIA_TRIM_POLICY_VERSION}.stamp")
        with open(stamp, "a+b"):
            pass
        os.utime(stamp, None)
    except OSError:
        # Маркер — только оптимизация. Ошибка его записи не должна ломать
        # приём сообщений или успешную чистку.
        pass


def _media_max_bytes():
    """Лимит на размер скачиваемого медиа. Крупнее — не качаем, оставляем
    в ленте текстовый плейсхолдер. Настраивается TELEGRAM_MEDIA_MAX_MB."""
    try:
        mb = int(os.environ.get("TELEGRAM_MEDIA_MAX_MB",
                                str(_DEFAULT_MEDIA_MAX_MB)))
    except ValueError:
        mb = _DEFAULT_MEDIA_MAX_MB
    return max(1, mb) * 1024 * 1024


def _media_store_max_bytes():
    """Общий предел media/, чтобы вложения не заполняли квоту хостинга.

    SKILLWOOD_MEDIA_STORE_MAX_MB — новое имя; Telegram-prefixed вариант
    оставлен как совместимый fallback. Ноль отключает общий предел.
    """
    try:
        raw = os.environ.get(
            "SKILLWOOD_MEDIA_STORE_MAX_MB",
            os.environ.get("TELEGRAM_MEDIA_STORE_MAX_MB",
                           "0" if storage_budget.account_quota()
                           else str(_DEFAULT_MEDIA_STORE_MAX_MB)))
        mb = int(raw)
    except ValueError:
        mb = _DEFAULT_MEDIA_STORE_MAX_MB
    return storage_budget.media_limit(max(0, mb) * 1024 * 1024)


def _media_cache_target_bytes():
    """Целевой размер локального кэша, ниже жёсткого лимита.

    Запас нужен SQLite journal, логам, .venv и git: квота
    AlwaysData общая для всего home, а не только media/.
    """
    try:
        mb = int(os.environ.get(
            "SKILLWOOD_MEDIA_CACHE_TARGET_MB",
            str(_DEFAULT_MEDIA_CACHE_TARGET_MB)))
    except ValueError:
        mb = _DEFAULT_MEDIA_CACHE_TARGET_MB
    target = max(0, mb) * 1024 * 1024
    hard_limit = _media_store_max_bytes()
    if hard_limit > 0:
        target = min(target, hard_limit)
    return storage_budget.cache_target(target, hard_limit)


def _media_cleanup_interval_seconds():
    try:
        minutes = int(os.environ.get(
            "SKILLWOOD_MEDIA_CLEANUP_INTERVAL_MINUTES",
            str(_DEFAULT_MEDIA_CLEANUP_INTERVAL_SECONDS // 60)))
    except ValueError:
        minutes = 30
    return max(5, min(minutes, 10) if storage_budget.account_quota() else minutes) * 60


def _media_store_snapshot():
    """Одним обходом считает media/ и запоминает существующие .enc-файлы."""
    root = os.path.realpath(os.path.abspath(_media_root()))
    total = 0
    encrypted_files = {}
    try:
        for base, _dirs, files in os.walk(root):
            for name in files:
                full_path = os.path.join(base, name)
                try:
                    file_stat = os.stat(full_path, follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(file_stat.st_mode):
                    continue
                size = max(0, int(file_stat.st_size or 0))
                total += size
                if not name.lower().endswith(".enc"):
                    continue
                stored_path = os.path.relpath(full_path, root)
                if (stored_path == os.pardir
                        or stored_path.startswith(os.pardir + os.sep)):
                    continue
                stored_path = stored_path.replace(os.sep, "/")
                encrypted_files[stored_path] = (
                    max(file_stat.st_atime, file_stat.st_mtime),
                    full_path,
                    size,
                )
    except OSError:
        return 0, {}
    return total, encrypted_files


def _scan_media_store():
    """Снимает согласованный снимок; повтор нужен только при записи в гонке."""
    with _media_usage_lock:
        total = 0
        encrypted_files = {}
        for _attempt in range(2):
            generation = _media_usage_cache[2]
            total, encrypted_files = _media_store_snapshot()
            if generation == _media_usage_cache[2]:
                _media_usage_cache[0] = time.monotonic()
                _media_usage_cache[1] = total
                return total, encrypted_files
        _media_usage_cache[0] = 0.0
        return max(total, _media_usage_cache[1]), encrypted_files


def _media_store_usage_bytes(force=False):
    """Размер media/ с коротким кэшем; вызывается только перед загрузкой."""
    now = time.monotonic()
    if not force and _media_usage_cache[0] and now - _media_usage_cache[0] < 120:
        return _media_usage_cache[1]
    return _scan_media_store()[0]


def _invalidate_media_usage_cache():
    _media_usage_cache[0] = 0.0
    _media_usage_cache[2] += 1


def _note_media_usage_delta(size):
    """Обновляет уже посчитанный кэш без повторного обхода всего media/."""
    _media_usage_cache[2] += 1
    if _media_usage_cache[0]:
        _media_usage_cache[1] = max(0, _media_usage_cache[1] + int(size or 0))


def discard_cached_preview(path, size):
    """Keep the removal and its delta on the same side of any usage scan."""
    with _media_usage_lock:
        os.remove(path)
        _note_media_usage_delta(-size)


def _encrypted_size_estimate(raw_size):
    """Fernet хранит payload в base64 и добавляет служебные поля."""
    raw_size = max(0, int(raw_size or 0))
    return ((raw_size + 96) * 4 // 3) + 256


def _media_store_has_capacity(incoming_size=0):
    limit = _media_store_max_bytes()
    if limit <= 0:
        return True
    return _media_store_usage_bytes() + max(0, int(incoming_size or 0)) <= limit


def _automatic_video_duration_allowed(msg):
    try:
        limit = max(1, int(os.environ.get(
            "TELEGRAM_AUTO_VIDEO_MAX_SECONDS",
            str(_DEFAULT_AUTOMATIC_VIDEO_MAX_SECONDS))))
    except ValueError:
        limit = _DEFAULT_AUTOMATIC_VIDEO_MAX_SECONDS
    file_obj = getattr(msg, "file", None)
    durations = [getattr(file_obj, "duration", None)]
    durations.extend(getattr(attribute, "duration", None)
                     for attribute in (getattr(
                         getattr(msg, "document", None), "attributes", None) or []))
    known_duration = False
    for duration in durations:
        try:
            seconds = float(duration)
            if not math.isfinite(seconds) or seconds <= 0:
                continue
            known_duration = True
            if seconds > limit:
                return False
        except (TypeError, ValueError, OverflowError):
            continue
    return known_duration


def _background_media_allowed(msg, kind):
    """Keep automatic downloads out of the upload reserve without blocking Telethon."""
    if getattr(getattr(msg, "media", None), "ttl_seconds", None):
        return True
    if kind in ("video", "video_note") and not _automatic_video_duration_allowed(msg):
        return False
    if kind not in _REMOTE_ATTACHMENT_KINDS or not storage_budget.account_quota():
        return True
    target = _media_cache_target_bytes()
    size = getattr(getattr(msg, "file", None), "size", None) or 0
    return bool(_media_usage_cache[0] and target and
                _media_usage_cache[1] + _media_reserved_bytes
                + _encrypted_size_estimate(size) <= target)


class MediaStoreFullError(OSError):
    """Безопасный отказ записи до того, как квота уронит SQLite/WSGI."""


class TelegramMediaUnavailableError(RuntimeError):
    """Медиа нельзя безопасно докачать из Telegram."""


class TelegramFolderError(RuntimeError):
    """Безопасная ошибка CRUD папок, которую можно показать в UI."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def media_reference_guard():
    """Лок защищает commit новой ссылки на файл от cache-eviction.

    Приложение работает одним WSGI-процессом; тот же lock использует
    `reserve_media_write` перед удалением старых Telegram-файлов.
    """
    return _media_eviction_lock


@dataclass
class _MediaReservation:
    size: int
    replacing_size: int = 0
    active: bool = True
    snapshot_at: float = 0.0


def _safe_media_file_path(stored_path):
    """Возвращает абсолютный путь только внутри media/."""
    if not stored_path:
        return None
    # When a concurrent album upload creates the directory, Windows
    # realpath can temporarily return an extended drive prefix for just
    # one path. Resolve both again, keeping the containment check intact.
    for attempt in range(2):
        root = os.path.realpath(os.path.abspath(_media_root()))
        candidate = os.path.realpath(os.path.abspath(
            os.path.join(root, str(stored_path))))
        try:
            common = os.path.commonpath((root, candidate))
        except (OSError, ValueError):
            if os.name == 'nt' and attempt == 0:
                continue
            return None
        return candidate if os.path.normcase(common) == os.path.normcase(root) else None


def _media_eviction_hysteresis(limit):
    """Небольшой запас, чтобы не удалять по одному файлу на каждую запись."""
    return min(
        max(0, int(limit or 0)),
        max(8 * 1024 * 1024,
            min(32 * 1024 * 1024, int(max(0, limit) * 0.02))),
    )


def _remove_cold_file(path, used, size):
    """Skip files touched or replaced since the snapshot was taken."""
    try:
        current = os.stat(path, follow_symlinks=False)
        if (not stat.S_ISREG(current.st_mode) or current.st_size != size
                or max(current.st_atime, current.st_mtime) > used):
            return False
        os.remove(path)
        return True
    except OSError:
        return False


def _evict_reloadable_telegram_media(bytes_needed, existing_files=None):
    """Удаляет только локальный кэш восстановимых Telegram-вложений.

    Строка Attachment остаётся в БД: UI сможет показать «не
    загружено» и по явному клику снова забрать файл из Telegram.
    Одноразовые, удалённые, недоставленные и разделяемые файлы
    не трогаем.
    """
    bytes_needed = max(0, int(bytes_needed or 0))
    if bytes_needed <= 0:
        return 0

    if existing_files is None:
        _total, existing_files = _scan_media_store()
    if not existing_files:
        return 0

    from sqlalchemy import and_, exists, or_
    from sqlalchemy.orm import aliased

    from data import db_sessions
    from data.attachments import Attachment
    from data.contacts import MessengerHandle
    from data.direct import DirectAttachment
    from data.stickers import SavedSticker
    from data.users import Messages

    cutoff = time.time() - _MEDIA_EVICTION_GRACE_SECONDS
    other_attachment = aliased(Attachment)
    db = db_sessions.create_session()
    try:
        # Один запрос вместо четырёх запросов на каждую пачку путей:
        # на сетевой SQLite прежний обход мог держать read-lock минуты.
        rows = (
            db.query(Attachment.stored_path, Attachment.user_id,
                     Attachment.kind, Messages.created_at, Attachment.created_at,
                     Attachment.id)
            .join(Messages, Messages.id == Attachment.message_id)
            .join(MessengerHandle,
                  MessengerHandle.id == Messages.handle_id)
            .filter(
                Attachment.kind.in_(tuple(_EVICTABLE_MEDIA_KINDS)),
                Attachment.user_id == Messages.user_id,
                Messages.user_id == MessengerHandle.user_id,
                Messages.messenger_name == "Telegram",
                MessengerHandle.messenger_name == "Telegram",
                MessengerHandle.tg_chat_id.isnot(None),
                Messages.tg_message_id > 0,
                # Locally uploaded originals can differ from Telegram's
                # compressed copies. They belong to the sender.
                or_(Messages.outgoing.isnot(True),
                    Messages.notification_dedup_key.is_(None)),
                Messages.tg_ttl_seconds.is_(None),
                Messages.deleted_at.is_(None),
                Messages.pinned_at.is_(None),
                or_(Messages.delivery_status.is_(None),
                    Messages.delivery_status == "sent"),
                ~exists().where(
                    DirectAttachment.stored_path == Attachment.stored_path),
                ~exists().where(
                    SavedSticker.stored_path == Attachment.stored_path),
                ~exists().where(and_(
                    other_attachment.stored_path == Attachment.stored_path,
                    other_attachment.id != Attachment.id)),
            )
            .all()
        )
    finally:
        # В rollback-journal режиме отпускаем read-lock до удаления файлов.
        db.rollback()
        db.close()

    candidates = []
    connected = {}
    for stored_path, owner, kind, message_created, attachment_created, attachment_id in rows:
        file_meta = existing_files.get(stored_path)
        if file_meta is None:
            continue
        last_access, full_path, expected_size = file_meta
        # attachment_get явно обновляет atime при просмотре. Поэтому недавно
        # открытый файл остаётся горячим, даже если был скачан давно.
        if last_access > cutoff:
            continue
        if owner not in connected:
            connected[owner] = connected_session(owner)
        if not connected[owner]:
            continue
        # Oldest message first, with video before photo across all accounts.
        # Access time remains a protection for currently viewed files.
        created = message_created or attachment_created
        order_time = created.isoformat() if created else ''
        priority = 0 if kind in ('video', 'video_note') else 1 if kind == 'image' else 2
        candidates.append((priority, order_time, attachment_id,
                           last_access, full_path, expected_size))

    candidates.sort()
    freed = 0
    removed = 0
    for _priority, _created, _id, used, full_path, expected_size in candidates:
        if not _remove_cold_file(full_path, used, expected_size):
            continue
        freed += max(0, int(expected_size or 0))
        removed += 1
        if freed >= bytes_needed:
            break
    if removed:
        _invalidate_media_usage_cache()
        logger.info("Evicted %s old Telegram media files (%s bytes)",
                    removed, freed)
    return freed


def _evict_unreferenced_media(bytes_needed, existing_files=None):
    """Remove old encrypted files that have no reference anywhere in the DB.

    A failed upload or a deleted sticker can leave a file behind.  Keep the
    recent-file grace period because a writer creates its file before the DB
    transaction commits.  Limit the sweep to message files and stickers;
    avatar caches have their own lifetime and may be regenerated elsewhere.
    """
    bytes_needed = max(0, int(bytes_needed or 0))
    if not bytes_needed:
        return 0
    if existing_files is None:
        _total, existing_files = _scan_media_store()
    if not existing_files:
        return 0

    from data import db_sessions
    from data.attachments import Attachment
    from data.contacts import Contact
    from data.direct import DirectAttachment
    from data.stickers import SavedSticker
    from data.users import Messages

    db = db_sessions.create_session()
    try:
        referenced = set()
        for column in (Attachment.stored_path, DirectAttachment.stored_path,
                       SavedSticker.stored_path, Contact.avatar_path,
                       Messages.author_avatar_path):
            referenced.update(path for (path,) in db.query(column).filter(
                column.isnot(None)).distinct() if path)
    finally:
        db.rollback()
        db.close()

    cutoff = time.time() - _MEDIA_EVICTION_GRACE_SECONDS
    candidates = []
    for stored_path, (last_access, full_path, expected_size) in existing_files.items():
        parts = stored_path.split('/')
        if (len(parts) < 2 or not parts[0].isdigit()
                or stored_path in referenced or last_access > cutoff):
            continue
        message_file = (len(parts) == 2 and
                        re.fullmatch(r'[0-9a-f]{32}\.enc', parts[1]))
        sticker_file = (len(parts) >= 3 and parts[1] == 'stickers')
        if not (message_file or sticker_file):
            continue
        if _safe_media_file_path(stored_path) != full_path:
            continue
        candidates.append((last_access, full_path, expected_size))

    candidates.sort(key=lambda item: item[0])
    freed = removed = 0
    for used, full_path, expected_size in candidates:
        if not _remove_cold_file(full_path, used, expected_size):
            continue
        freed += max(0, int(expected_size or 0))
        removed += 1
        if freed >= bytes_needed:
            break
    if removed:
        _invalidate_media_usage_cache()
        logger.info('Evicted %s unreferenced media files (%s bytes)',
                    removed, freed)
    return freed


def _evict_old_media(bytes_needed, existing_files=None):
    """Last resort under quota pressure: remove old photos and videos.

    Keep the Attachment row so the chat explicitly shows an unavailable file.
    Never remove Telegram media here. A deleted message may only have
    its local copy left.
    """
    bytes_needed = max(0, int(bytes_needed or 0))
    if not bytes_needed:
        return 0
    if existing_files is None:
        _total, existing_files = _scan_media_store()
    if not existing_files:
        return 0

    from datetime import datetime, timedelta

    from sqlalchemy import and_, exists
    from sqlalchemy.orm import aliased

    from data import db_sessions
    from data.attachments import Attachment
    from data.direct import DirectAttachment
    from data.stickers import SavedSticker
    from data.users import Messages

    other_attachment = aliased(Attachment)
    db = db_sessions.create_session()
    try:
        rows = (db.query(Attachment.stored_path, Messages.messenger_name)
                .join(Messages, Messages.id == Attachment.message_id)
                .filter(
                    Attachment.user_id == Messages.user_id,
                    Attachment.kind.in_(('image', 'video', 'video_note')),
                    Messages.created_at < datetime.now() - timedelta(
                        seconds=_OLD_MEDIA_MIN_AGE_SECONDS),
                    Messages.pinned_at.is_(None),
                    Messages.tg_ttl_seconds.is_(None),
                    Messages.messenger_name.in_(('MAX', 'VK', 'Synapse')),
                    ~exists().where(
                        DirectAttachment.stored_path == Attachment.stored_path),
                    ~exists().where(
                        SavedSticker.stored_path == Attachment.stored_path),
                    ~exists().where(and_(
                        other_attachment.stored_path == Attachment.stored_path,
                        other_attachment.id != Attachment.id)),
                ).all())
    finally:
        db.rollback()
        db.close()

    cutoff = time.time() - _OLD_MEDIA_MIN_AGE_SECONDS
    priority = {'MAX': 0, 'VK': 1, 'Synapse': 2}
    candidates = []
    for stored_path, messenger in rows:
        file_meta = existing_files.get(stored_path)
        if file_meta is None:
            continue
        last_access, full_path, expected_size = file_meta
        if (last_access > cutoff
                or _safe_media_file_path(stored_path) != full_path):
            continue
        candidates.append((priority[messenger], last_access,
                           full_path, expected_size))
    candidates.sort()

    freed = removed = 0
    for _priority, _last_access, full_path, expected_size in candidates:
        try:
            os.remove(full_path)
        except OSError:
            continue
        freed += max(0, int(expected_size or 0))
        removed += 1
        if freed >= bytes_needed:
            break
    if removed:
        _invalidate_media_usage_cache()
        logger.info('Evicted %s old media files (%s bytes)', removed, freed)
    return freed


def _expire_uploads_and_previews(existing_files, bytes_needed):
    """Only expired, uncommitted album parts and disposable Telegram previews."""
    now = time.time()
    expired, previews = [], []
    for path, (used, full, size) in existing_files.items():
        if (used < now - ALBUM_STAGE_MAX_AGE_SECONDS
                and re.fullmatch(r'\d+/upload_staging/[a-f0-9]{32}\.enc', path)):
            expired.append((used, full, size))
        elif (used < now - _MEDIA_EVICTION_GRACE_SECONDS
              and re.fullmatch(r'\d+/tg_previews/(?:display-)?[0-9-]+\.enc', path)):
            previews.append((used, full, size))
    freed = 0
    for used, full, size in expired:
        if _remove_cold_file(full, used, size):
            freed += size
    for used, full, size in sorted(previews):
        if freed >= bytes_needed and used > now - 7 * 86400:
            break
        if _remove_cold_file(full, used, size):
            freed += size
    if freed:
        _invalidate_media_usage_cache()
    return freed


def _reclaim_cache(requested, files):
    # An old display rendition can be the last surviving copy. Promote it
    # before the preview expiry pass, even when no space needs reclaiming.
    from data.telegram_photo_recovery import recover_deleted_photo_previews
    recover_deleted_photo_previews(files)
    freed = _expire_uploads_and_previews(files, requested)
    if freed < requested:
        freed += _evict_reloadable_telegram_media(requested - freed, files)
    if freed < requested:
        freed += _evict_unreferenced_media(requested - freed, files)
    return freed


def trim_media_cache(force=False):
    """Не удаляем единственные копии вложений, даже при нехватке места."""
    global _media_trimmed_at
    target = _media_cache_target_bytes()
    if target <= 0:
        return {"checked": False, "before": 0, "after": 0, "freed": 0}
    now = time.monotonic()
    interval = _media_cleanup_interval_seconds()
    with _media_trim_lock:
        if (not force and _media_trimmed_at
                and now - _media_trimmed_at < interval):
            return {"checked": False, "before": 0, "after": 0, "freed": 0}
        with _media_process_trim_lock() as process_lock_acquired:
            if not process_lock_acquired:
                return {"checked": False, "before": 0,
                        "after": 0, "freed": 0}
            # force нужен для первого запуска внутри процесса, но не должен
            # заставлять каждый uWSGI worker повторять тот же сетевой обход.
            if _shared_media_trim_is_recent(interval):
                _media_trimmed_at = now
                storage_budget.refresh(_media_root())
                return {"checked": False, "before": 0,
                        "after": 0, "freed": 0}
            # Бронируем интервал до дорогого os.walk: два запроса в одном
            # процессе не запустят два обхода.
            _media_trimmed_at = now
            try:
                storage_budget.refresh(_media_root())
                target = _media_cache_target_bytes()
                with _media_eviction_lock:
                    before, existing_files = _scan_media_store()
                    requested = (before - target + _media_eviction_hysteresis(target)
                                 if before > target else 0)
                    freed = _reclaim_cache(requested, existing_files)
                    after = max(0, before - freed)
                _mark_shared_media_trim()
            except Exception:
                # На старте SQLite может быть занята миграцией или
                # Telegram catch-up. Не бронируем 30-минутный интервал
                # после неудачи: startup-retry сможет повторить чистку.
                _media_trimmed_at = 0.0
                raise
    logger.info(
        "Automatic media cache trim: %s -> %s bytes "
        "(target %s, freed %s)", before, after, target,
        max(0, before - after))
    return {"checked": True, "before": before,
            "after": after, "freed": max(0, before - after)}


async def _trim_media_cache_async(force=False):
    return await asyncio.to_thread(trim_media_cache, force)


def _trim_media_cache_after_startup():
    """Чистить после прогрева, не конкурируя со стартом сайта и SQLite."""
    for attempt, delay in enumerate((5, 30, 60), start=1):
        if delay:
            time.sleep(delay)
        try:
            return trim_media_cache(force=True)
        except Exception as exc:  # noqa: BLE001
            if attempt >= 3:
                logger.warning(
                    "Automatic Telegram media cache trim failed after "
                    "%s attempts: %s", attempt, exc)
    return None


def _schedule_media_cache_trim(force=False):
    """Планировщик работает и без активного подключения к Telegram."""
    global _media_cleanup_thread

    def run_cleanup():
        if force:
            _trim_media_cache_after_startup()
        while True:
            if force:
                time.sleep(_media_cleanup_interval_seconds())
            try:
                trim_media_cache(force=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Automatic media cache trim failed: %s", type(exc).__name__)
            if not force:
                return

    with _media_cleanup_guard:
        if not (_media_cleanup_thread and _media_cleanup_thread.is_alive()):
            _media_cleanup_thread = threading.Thread(
                target=run_cleanup, name="media-cache-trim", daemon=True)
            _media_cleanup_thread.start()
        return _media_cleanup_thread


def schedule_media_cache_trim():
    """Публичный production-hook для фоновой очистки после старта WSGI."""
    return _schedule_media_cache_trim(force=True)


def reserve_media_write(size, replacing_size=0, *, background_photo=False):
    """Атомарно резервирует место для любого writer в этом процессе.

    Если лимит достигнут, вытесняем только кэш и бесхозные файлы.
    Локи берём в порядке eviction -> reservation,
    чтобы параллельные upload-запросы не зависли.
    """
    global _media_reserved_bytes, _media_pressure_at, _photo_pressure_at
    size = max(0, int(size or 0))
    replacing_size = max(0, int(replacing_size or 0))
    # Rotate reloadable files at the soft target. A failed background save
    # must neither spend the interactive reserve nor throttle a manual upload.
    limit = _media_cache_target_bytes() if background_photo else _media_store_max_bytes()
    if background_photo and not limit:
        raise MediaStoreFullError('Кэш фотографий отключён')
    growth = max(0, size - replacing_size)
    def reserve():
        global _media_reserved_bytes
        _media_reserved_bytes += growth
        return _MediaReservation(size=size, replacing_size=replacing_size,
                                 snapshot_at=_media_usage_cache[0])

    with _media_reservation_lock:
        if (limit <= 0 or _media_store_usage_bytes()
                + _media_reserved_bytes + growth <= limit):
            return reserve()

    # Не держим reservation-lock, пока SQLite и os.remove ищут
    # кандидатов. Один eviction за раз не даёт двум upload-ам
    # удалить одни и те же файлы.
    if limit > 0 and growth <= limit:
        with _media_eviction_lock:
            pressure_at = _photo_pressure_at if background_photo else _media_pressure_at
            if pressure_at and time.monotonic() - pressure_at < 15:
                raise MediaStoreFullError('Недостаточно места для этого файла')
            before, existing_files = _scan_media_store()
            with _media_reservation_lock:
                projected = before + _media_reserved_bytes + growth
                if projected <= limit:
                    return reserve()
                needed = projected - limit
            try:
                requested = needed + _media_eviction_hysteresis(limit)
                freed = _reclaim_cache(requested, existing_files)
            except Exception:  # noqa: BLE001
                # Ошибка БД/обхода кэша не должна ронять upload.
                # Ниже повторная проверка либо разрешит запись,
                # либо вернёт штатную 507 через MediaStoreFullError.
                logger.exception("Media eviction failed")
                freed = 0
            after = max(0, before - freed)
            with _media_reservation_lock:
                if after + _media_reserved_bytes + growth <= limit:
                    return reserve()
                if background_photo:
                    _photo_pressure_at = time.monotonic()
                elif not freed:
                    _media_pressure_at = time.monotonic()

    limit_mb = round(limit / 1024 / 1024)
    raise MediaStoreFullError(
        f"Хранилище достигло безопасного лимита {limit_mb} МБ")


def finish_media_write(reservation, committed):
    """Освобождает reservation и обновляет общий кэш после записи."""
    global _media_reserved_bytes
    if reservation is None or not reservation.active:
        return
    growth = max(0, reservation.size - reservation.replacing_size)
    with _media_reservation_lock:
        if committed:
            # A concurrent scan may already include this file. Only apply the
            # delta to the snapshot against which this write was reserved.
            with _media_usage_lock:
                if reservation.snapshot_at and reservation.snapshot_at == _media_usage_cache[0]:
                    _note_media_usage_delta(reservation.size - reservation.replacing_size)
                else:
                    _invalidate_media_usage_cache()
        _media_reserved_bytes = max(0, _media_reserved_bytes - growth)
        reservation.active = False


async def _reserve_media_write_async(size, replacing_size=0):
    """Резервирует место вне event-loop и не теряет reservation при cancel."""
    task = asyncio.create_task(asyncio.to_thread(
        reserve_media_write, size, replacing_size))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # shield оставляет worker жить. Дожидаемся его здесь и снимаем
        # reservation до завершения coroutine: callback мог остаться в уже
        # закрывающемся event-loop, из-за чего asyncio.run зависал при
        # остановке, а зарезервированные байты жили до рестарта WSGI.
        try:
            reservation = await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            reservation = None
        if reservation is not None:
            finish_media_write(reservation, False)
        raise


def _catchup_media_allowed(msg, kind):
    """В догонке автоматически берём свежие небольшие photo/voice/audio.

    Видео и документы остаются ленивыми: иначе один reconnect снова заполнит
    ограниченную квоту AlwaysData. Live-события используют обычный лимит.
    """
    if kind not in ("image", "voice", "audio"):
        return False
    msg_date = getattr(msg, "date", None)
    if msg_date is None:
        return False
    try:
        age = time.time() - msg_date.timestamp()
    except (AttributeError, OSError, OverflowError, ValueError):
        return False
    if age < -300 or age > _CATCHUP_MEDIA_MAX_AGE_SECONDS:
        return False
    size = getattr(getattr(msg, "file", None), "size", None) or 0
    try:
        catchup_mb = int(os.environ.get(
            "TELEGRAM_CATCHUP_IMAGE_MAX_MB",
            str(_DEFAULT_CATCHUP_IMAGE_MAX_MB)))
    except ValueError:
        catchup_mb = _DEFAULT_CATCHUP_IMAGE_MAX_MB
    catchup_limit = max(1, catchup_mb) * 1024 * 1024
    return (not size or size <= min(catchup_limit, _media_max_bytes()))


def is_configured() -> bool:
    aid, ah = _env_api()
    return bool(aid and ah)


def telethon_available() -> bool:
    try:
        import telethon  # noqa: F401
        return True
    except Exception:
        return False


def _ensure_loop():
    global _loop, _thread
    if _loop is not None:
        return
    _loop = asyncio.new_event_loop()

    def _runner():
        asyncio.set_event_loop(_loop)
        _loop.run_forever()

    _thread = threading.Thread(target=_runner, name="tg-bridge", daemon=True)
    _thread.start()


def _call(coro, timeout=60):
    _ensure_loop()
    fut = asyncio.run_coroutine_threadsafe(coro, _loop)
    try:
        return fut.result(timeout=timeout)
    except FutureTimeoutError:
        # Иначе HTTP-запрос уже вернул ошибку, а coroutine позже всё равно
        # выполнит отправку/сброс входа и неожиданно изменит состояние.
        fut.cancel()
        raise


def _async_lock_for(store, owner):
    owner = _normalize_user_id(owner)
    lock = store.get(owner)
    if lock is None:
        lock = asyncio.Lock()
        store[owner] = lock
    return lock


def _client_lock_for(owner):
    return _async_lock_for(_client_locks, owner)


def _handler_lock_for(owner):
    return _async_lock_for(_handler_locks, owner)


def _sync_lock_for(owner):
    return _async_lock_for(_sync_locks, owner)


def _maintenance_lock_for_loop():
    """Сериализует тяжёлое Telegram-обслуживание всех аккаунтов."""
    global _maintenance_lock, _maintenance_lock_loop
    running_loop = asyncio.get_running_loop()
    if (_maintenance_lock is None
            or _maintenance_lock_loop is not running_loop):
        _maintenance_lock = asyncio.Lock()
        _maintenance_lock_loop = running_loop
    return _maintenance_lock


def _startup_lock_for_loop():
    """Не даёт нескольким Telethon-сессиям подключаться одновременно."""
    global _startup_lock, _startup_lock_loop
    running_loop = asyncio.get_running_loop()
    if (_startup_lock is None or _startup_lock_loop is not running_loop):
        _startup_lock = asyncio.Lock()
        _startup_lock_loop = running_loop
    return _startup_lock


def _recently_active(owner):
    last_activity = float(_recent_ui_activity_at_by_user.get(
        _normalize_user_id(owner), 0) or 0)
    return bool(last_activity and time.monotonic() - last_activity
                <= _RECENTLY_ACTIVE_WINDOW)


def _live_updates_ready(owner):
    """Есть ли исправный live-handler, делающий минутный catch-up лишним."""
    owner = _normalize_user_id(owner)
    client = _clients.get(owner)
    if client is None or owner not in _handler_registered_users:
        return False
    try:
        return bool(client.is_connected())
    except Exception:  # noqa: BLE001
        return False


def _dialog_folder_lock_for(owner):
    return _async_lock_for(_dialog_folder_locks, owner)


def _lifecycle_token(owner):
    return int(_lifecycle_generation.get(_normalize_user_id(owner), 0))


def _read_ack_allowed(owner, generation, lifecycle):
    with _read_ack_lock:
        return (_ghost_generations.get(owner, 0) == generation
                and _lifecycle_token(owner) == lifecycle
                and not ghost_mode_enabled(owner))


async def _send_read_ack(owner, peer_id, message_id, topic_id, generation, lifecycle):
    """Send only the visible cursor, rechecking privacy after network waits."""
    if not _read_ack_allowed(owner, generation, lifecycle):
        return False
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError('Telegram account is not authorized')
    peer = await client.get_input_entity(peer_id)
    if not _read_ack_allowed(owner, generation, lifecycle):
        return False
    if topic_id is None:
        await client.send_read_acknowledge(peer, max_id=message_id)
        try:
            await asyncio.to_thread(_remember_telegram_inbox_reads,
                                    owner, {peer_id: message_id})
        except Exception:  # noqa: BLE001
            logger.exception('Could not store confirmed Telegram read cursor')
    else:
        # A forum topic is a thread. Reading the enclosing channel would mark
        # unrelated topics read, so its root and cursor must both be explicit.
        from telethon.tl.functions.messages import ReadDiscussionRequest
        await client(ReadDiscussionRequest(peer=peer, msg_id=topic_id,
                                           read_max_id=message_id))
        topic = cached_forum_topic(peer_id, topic_id, owner)
        if topic:
            topic['read_inbox_max_id'] = max(
                int(topic.get('read_inbox_max_id') or 0), message_id)
    return True


async def _drain_read_acks(key, entry):
    owner, peer_id, topic_id = key
    failures = 0
    try:
        while True:
            with _read_ack_lock:
                if (_read_ack_pending.get(key) is not entry or
                        not _read_ack_allowed(owner, entry['generation'], entry['lifecycle'])):
                    return
                message_id = entry['max_id']
            try:
                sent = await _send_read_ack(owner, peer_id, message_id, topic_id,
                                            entry['generation'], entry['lifecycle'])
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                failures += 1
                logger.warning('Telegram read acknowledgement failed for user_id=%s: %s',
                               owner, exc.__class__.__name__)
                # Keep the coalesced cursor for a temporary disconnect without
                # retrying forever after a restart or an invalid peer.
                if failures >= 8:
                    with _read_ack_lock:
                        if _read_ack_pending.get(key) is entry:
                            _read_ack_pending.pop(key, None)
                    return
                await asyncio.sleep(min(60, 2 ** failures))
                continue
            if not sent:
                return
            failures = 0
            with _read_ack_lock:
                if _read_ack_pending.get(key) is not entry:
                    return
                if entry['max_id'] <= message_id:
                    _read_ack_pending.pop(key, None)
                    return
    finally:
        with _read_ack_lock:
            if _read_ack_pending.get(key) is entry:
                _read_ack_pending.pop(key, None)


def queue_read_ack(chat_id, message_id, *, topic_id=None, user_id=None):
    """Queue a bounded, per-account Telegram read receipt without blocking HTTP."""
    try:
        owner, peer, mid = _normalize_user_id(user_id), int(chat_id), int(message_id)
        topic = int(topic_id) if topic_id is not None else None
    except (TypeError, ValueError):
        return False
    if (not peer or not 0 < mid < 2**31 or
            (topic is not None and not 0 < topic < 2**31)):
        return False
    if ghost_mode_enabled(owner):
        return False
    if not is_configured() or not telethon_available() or not connected_session(owner):
        return False
    key = (owner, peer, topic)
    with _read_ack_lock:
        if ghost_mode_enabled(owner):
            return False
        generation = _ghost_generations.get(owner, 0)
        lifecycle = _lifecycle_token(owner)
        existing = _read_ack_pending.get(key)
        if existing and existing['generation'] == generation and existing['lifecycle'] == lifecycle:
            existing['max_id'] = max(existing['max_id'], mid)
            return True
        if len(_read_ack_pending) >= 512 and key not in _read_ack_pending:
            logger.warning('Telegram read acknowledgement queue is full')
            return False
        entry = {'max_id': mid, 'generation': generation, 'lifecycle': lifecycle}
        _read_ack_pending[key] = entry
        _ensure_loop()
        coro = _drain_read_acks(key, entry)
        try:
            future = asyncio.run_coroutine_threadsafe(coro, _loop)
        except Exception:
            coro.close()
            _read_ack_pending.pop(key, None)
            raise
        entry['future'] = future
        def forget(_):
            with _read_ack_lock:
                if _read_ack_pending.get(key) is entry:
                    _read_ack_pending.pop(key, None)
        future.add_done_callback(forget)
        return True


def _bump_lifecycle(owner):
    owner = _normalize_user_id(owner)
    _lifecycle_generation[owner] = _lifecycle_token(owner) + 1
    return _lifecycle_generation[owner]


async def _get_client(user_id=None):
    global _client
    user_id = _normalize_user_id(user_id)
    async with _client_lock_for(user_id):
        if user_id in _clients:
            client = _clients[user_id]
            try:
                is_connected = client.is_connected()
            except Exception:  # noqa: BLE001
                is_connected = True
            if not is_connected:
                await client.connect()
            return client
        from telethon import TelegramClient
        aid, ah = _env_api()
        # connection_retries поменьше — без VPN серверы Telegram недоступны,
        # нет смысла долго долбиться (по умолчанию 5 попыток).
        client = TelegramClient(_session_path(user_id), aid, ah,
                                connection_retries=3)
        await client.connect()
        _clients[user_id] = client
        if user_id == _owner_user_id():
            _client = client
        return client


def _sender_name(sender) -> str:
    if sender is None:
        return "Telegram"
    fn = getattr(sender, "first_name", None)
    ln = getattr(sender, "last_name", None)
    un = getattr(sender, "username", None)
    name = " ".join(p for p in (fn, ln) if p).strip()
    if not name:
        name = ("@" + un) if un else (getattr(sender, "title", None) or "Telegram")
    return name


def _chat_title(chat) -> str:
    """Название чата (группы/канала) — становится именем контакта."""
    if chat is None:
        return "Telegram"
    return getattr(chat, "title", None) or _sender_name(chat)


async def _resolve_fwd_from(fwd, client=None):
    """Из `MessageFwdHeader` достаёт (имя_автора, его_telegram_chat_id).
    Если автор «спрятал» себя в форвардах (private settings), telethon
    отдаёт только `from_name` без `from_id` — chat_id будет None,
    в UI ник станет некликабельным."""
    from_id = getattr(fwd, "from_id", None)
    from_name = getattr(fwd, "from_name", None)
    chat_id = None
    name = None
    if from_id is not None:
        try:
            from telethon import utils
            chat_id = utils.get_peer_id(from_id)
        except Exception:  # noqa: BLE001
            chat_id = None
        if chat_id is not None:
            try:
                if client is None:
                    client = await _get_client()
                entity = await client.get_entity(from_id)
                name = _sender_name(entity)
            except Exception:  # noqa: BLE001
                name = None
    if not name:
        name = from_name or "Скрытый отправитель"
    return name, chat_id


def _media_kind(msg):
    """Тип вложения в терминах модели Attachment, либо None.

    Порядок важен: видео/голос/аудио/стикер в Telegram — это тоже
    document, поэтому общий `document`-файл проверяем последним."""
    if getattr(msg, "photo", None):
        return "image"
    # Кружочек (video note) — отдельный вид: в UI рисуем круглым плеером,
    # поэтому отличаем его от обычного видео ещё на приёме.
    if getattr(msg, "video_note", None):
        return "video_note"
    if getattr(msg, "voice", None):
        return "voice"
    if getattr(msg, "audio", None):
        return "audio"
    if getattr(msg, "sticker", None):
        return "sticker"
    if getattr(msg, "video", None) or getattr(msg, "gif", None):
        return "video"
    if getattr(msg, "document", None):
        return "file"
    return None


def _media_placeholder(kind, msg):
    """Текст сообщения, когда подписи нет (или медиа слишком крупное)."""
    if kind == "file":
        name = getattr(getattr(msg, "file", None), "name", None)
        return f"📎 {name}" if name else "📎 Файл"
    return {
        "image": "📷 Фото",
        "video": "🎬 Видео",
        # Кружок показываем «голым» — без текстовой подписи в бабле.
        "video_note": "",
        "voice": "🎤 Голосовое сообщение",
        "audio": "🎵 Аудио",
        "sticker": "🩷 Стикер",
    }.get(kind, "📎 Вложение")


def _sticker_pack_key_from_set(stickerset, pack_set=None):
    if stickerset is None and pack_set is None:
        return None
    set_id = getattr(pack_set, "id", None) or getattr(stickerset, "id", None)
    if set_id:
        return f"telegram:{set_id}"
    short_name = (getattr(pack_set, "short_name", None)
                  or getattr(stickerset, "short_name", None))
    if short_name:
        return f"telegram:{short_name}"
    return None


def _sticker_pack_meta_from_message(msg, data=None):
    try:
        stickerset = _sticker_set_from_message(msg)
    except Exception:  # noqa: BLE001
        stickerset = None
    document = getattr(msg, "document", None)
    pack_key = _sticker_pack_key_from_set(stickerset)
    pack_title = getattr(stickerset, "short_name", None) or None
    item_key = getattr(document, "id", None)
    if item_key is None and data:
        item_key = hashlib.sha256(data).hexdigest()
    return pack_key, pack_title, str(item_key) if item_key is not None else None


def _photo_sizes(msg):
    sizes = getattr(getattr(msg, "photo", None), "sizes", None) or []
    return sorted((size for size in sizes
                   if getattr(size, "w", 0) > 0 and getattr(size, "h", 0) > 0),
                  key=lambda size: size.w * size.h)


def _ensure_attachment_stub(db, user_id, message_id, kind, msg):
    """Создаёт стабильную DB-запись для ленивого Telegram-медиа.

    Файла по stored_path может ещё не быть (или он мог быть
    вытеснен). Attachment.id и stored_path не меняем: это даёт UI
    один и тот же URL до и после повторной загрузки.
    """
    if kind not in _REMOTE_ATTACHMENT_KINDS:
        return None
    from data.attachments import Attachment

    existing = (db.query(Attachment)
                .filter(Attachment.user_id == user_id,
                        Attachment.message_id == message_id)
                .order_by(Attachment.id.asc()).first())
    sizes = _photo_sizes(msg) if kind == "image" else []
    if existing is not None:
        if sizes and not existing.photo_width:
            existing.photo_width, existing.photo_height = sizes[-1].w, sizes[-1].h
            db.commit()
        return existing

    file_obj = getattr(msg, "file", None)
    declared_size = getattr(file_obj, "size", None)
    rel_dir = str(user_id)
    stored_path = f"{rel_dir}/{uuid.uuid4().hex}.enc"
    att = Attachment(
        user_id=user_id,
        message_id=message_id,
        kind=kind,
        mime=getattr(file_obj, "mime_type", None),
        original_name=getattr(file_obj, "name", None),
        stored_path=stored_path,
        size=int(declared_size) if declared_size is not None else None,
        photo_width=sizes[-1].w if sizes else None,
        photo_height=sizes[-1].h if sizes else None,
        dedup_key=None,
    )
    db.add(att)
    db.commit()
    return att


def _save_attachment(db, user_id, message_id, kind, data, msg, *, photo_stub=None):
    """Шифрует и кладёт медиа в media/<user_id>/.

    Если файл был вытеснен, повторно используем ту же Attachment-строку
    и stored_path, а не создаём битую ссылку с новым id.
    """
    from data.crypto import encrypt_bytes

    existing = photo_stub or _ensure_attachment_stub(
        db, user_id, message_id, kind, msg)
    if existing is None:
        # Стикеры не ленивые: для них по-прежнему создаём
        # обычную запись только при наличии реальных байтов.
        from data.attachments import Attachment

        rel_dir = str(user_id)
        existing = Attachment(
            user_id=user_id,
            message_id=message_id,
            kind=kind,
            stored_path=f"{rel_dir}/{uuid.uuid4().hex}.enc",
            dedup_key=None,
        )

    existing_full = _safe_media_file_path(existing.stored_path)
    if existing_full is None:
        raise ValueError("Недопустимый путь Telegram-медиа")
    if os.path.exists(existing_full):
        return existing

    os.makedirs(os.path.dirname(existing_full), exist_ok=True)
    encrypted = encrypt_bytes(data)
    try:
        reservation = reserve_media_write(
            len(encrypted), background_photo=photo_stub is not None)
    except MediaStoreFullError as exc:
        _state_for(user_id)["last_media_skip"] = str(exc)
        return None
    committed = False
    temp_path = existing_full + ".tmp-" + uuid.uuid4().hex
    try:
        with open(temp_path, "wb") as f:
            f.write(encrypted)
        os.replace(temp_path, existing_full)
        committed = True
    finally:
        if not committed:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        finish_media_write(reservation, committed)

    file_obj = getattr(msg, "file", None)
    pack_key = pack_title = item_key = None
    if kind == "sticker":
        pack_key, pack_title, item_key = _sticker_pack_meta_from_message(
            msg, data)
    existing.kind = kind
    existing.mime = getattr(file_obj, "mime_type", None)
    existing.original_name = getattr(file_obj, "name", None)
    existing.size = len(data)
    existing.sticker_pack_key = pack_key
    existing.sticker_pack_title = pack_title
    existing.sticker_item_key = item_key
    db.add(existing)
    db.commit()
    _state_for(user_id)["last_media_skip"] = None
    return existing


async def _download_media_payload(msg, kind, user_id=None, progress_callback=None):
    state = _state_for(user_id)
    if kind is None:
        return None, None
    size = getattr(getattr(msg, "file", None), "size", None) or 0
    if size and size > _media_max_bytes():
        size_mb = round(size / 1024 / 1024, 1)
        limit_mb = round(_media_max_bytes() / 1024 / 1024, 1)
        state["last_media_skip"] = (
            f"{kind}: {size_mb} МБ больше лимита {limit_mb} МБ")
        return None, None
    try:
        options = {'progress_callback': progress_callback} if progress_callback else {}
        data = await msg.download_media(file=bytes, **options)
    except Exception as exc:  # noqa: BLE001
        state["error"] = f"download: {exc}"
        logger.exception("Telegram media download failed for user_id=%s",
                         _normalize_user_id(user_id))
        return None, None
    if data is None:
        state["last_media_skip"] = f"{kind}: Telethon не вернул данные"
        return None, None
    # Telegram иногда не передаёт size заранее. После download
    # проверяем фактические байты, а общую квоту применит
    # reserve_media_write уже после шифрования (и при нужде вытеснит
    # старый восстановимый кэш).
    if len(data) > _media_max_bytes():
        size_mb = round(len(data) / 1024 / 1024, 1)
        limit_mb = round(_media_max_bytes() / 1024 / 1024, 1)
        state["last_media_skip"] = (
            f"{kind}: {size_mb} МБ больше лимита {limit_mb} МБ")
        return None, None
    state["last_media_skip"] = None
    return kind, data


def _store_received_photo(stub, msg, data, lifecycle):
    """Recheck the original attachment after the network wait.

    A Telegram delete only sets deleted_at and should not cancel the save.
    Explicit removal in Synapse or an account switch must cancel it.
    """
    from data import db_sessions
    from data.attachments import Attachment
    from data.users import Messages

    owner = stub.user_id
    with db_sessions.create_session() as db:
        current = (db.query(Attachment)
                   .join(Messages, Messages.id == Attachment.message_id)
                   .filter(Attachment.id == stub.id,
                           Attachment.message_id == stub.message_id,
                           Attachment.user_id == owner,
                           Attachment.stored_path == stub.stored_path,
                           Attachment.kind == "image",
                           Messages.user_id == owner,
                           Messages.messenger_name == "Telegram",
                           Messages.tg_message_id == msg.id,
                           Messages.tg_ttl_seconds.is_(None)).first())
        if current is None or _lifecycle_token(owner) != lifecycle:
            return False
        # Release the DB connection before a quota sweep opens its own.
        db.commit()
        return _save_attachment(db, owner, current.message_id, "image", data,
                                msg, photo_stub=current) is not None


async def _cache_received_photo(stub, msg, lifecycle):
    """Keep normal Telegram photos while their source is still available."""
    global _photo_download_slots, _photo_download_loop
    if (stub is None or stub.kind != "image" or not getattr(msg, "id", None)
            or getattr(msg, "web_preview", None) or getattr(msg, "action", None)
            or getattr(getattr(msg, "media", None), "ttl_seconds", None)):
        return False

    loop = asyncio.get_running_loop()
    if _photo_download_loop is not loop:
        _photo_download_loop = loop
        _photo_download_slots = asyncio.Semaphore(2)
    owner = stub.user_id
    key = (owner, stub.message_id)
    if key in _photos_in_flight:
        return False
    _photos_in_flight[key] = False
    saved = False
    try:
        async with _photo_download_slots:
            if _lifecycle_token(owner) != lifecycle:
                return False
            size = getattr(getattr(msg, "file", None), "size", None) or 0
            if (_encrypted_size_estimate(size) > _media_cache_target_bytes()
                    or (_photo_pressure_at and time.monotonic() - _photo_pressure_at < 15)):
                _state_for(owner)["last_media_skip"] = "Нет места в кэше фотографий"
                return False
            path = _safe_media_file_path(stub.stored_path)
            if not path or os.path.isfile(path):
                return False
            kind, data = await asyncio.wait_for(
                _download_media_payload(msg, "image", user_id=owner), timeout=30)
            if kind != "image" or not data or _lifecycle_token(owner) != lifecycle:
                return False
            # Encryption and quota checks may involve a network filesystem.
            saved = await asyncio.to_thread(_store_received_photo, stub, msg, data, lifecycle)
            return saved
    except Exception as exc:
        _state_for(owner)["last_media_skip"] = f"Фото: {type(exc).__name__}"
        logger.warning("Could not cache Telegram photo (%s)", type(exc).__name__)
        return False
    finally:
        deleted = _photos_in_flight.pop(key, False)
        if deleted and not saved and _lifecycle_token(owner) == lifecycle:
            from data.telegram_photo_recovery import recover_deleted_photo_previews
            await asyncio.to_thread(
                recover_deleted_photo_previews, None, message_ids=[stub.message_id])


def _queue_received_photo(stub, msg, lifecycle):
    """Keep forwarding and background catch-up independent of photo I/O."""
    if len(_photo_tasks) >= 2 * _RECENT_SYNC_BACKLOG_TOTAL_LIMIT:
        _state_for(stub.user_id)["last_media_skip"] = "Очередь фотографий заполнена"
        return
    task = asyncio.create_task(_cache_received_photo(stub, msg, lifecycle))
    _photo_tasks.add(task)
    task.add_done_callback(_photo_tasks.discard)


async def _maybe_fetch_avatar(chat, chat_id, user_id=None, client=None,
                              expected_lifecycle=None):
    """Лениво скачивает фото профиля чата и сохраняет его контакту.
    Качает только если у контакта аватара ещё нет или файл был удалён."""
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    from data.crypto import encrypt_bytes

    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    stale_avatar_path = None
    contact_id = None
    db = db_sessions.create_session()
    try:
        handle = (db.query(MessengerHandle)
                  .filter(MessengerHandle.user_id == owner,
                          MessengerHandle.messenger_name == "Telegram",
                          MessengerHandle.tg_chat_id == chat_id).first())
        if handle is None:
            return
        contact = db.query(Contact).filter(
            Contact.id == handle.contact_id).first()
        if contact is None:
            return
        if contact.avatar_path:
            full = os.path.join(_media_root(), contact.avatar_path)
            if os.path.exists(full):
                return
            stale_avatar_path = contact.avatar_path
        contact_id = int(contact.id)
        # Ниже идёт MTProto-запрос. Закрываем read-транзакцию,
        # иначе медленная загрузка аватара блокирует commit
        # HTTP/Android/Telegram-потоков в той же SQLite базе.
        db.rollback()
    finally:
        db.close()

    if client is None:
        client = await _get_client(owner)
    photo = await client.download_profile_photo(chat, file=bytes)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    if not photo:
        if stale_avatar_path:
            db = db_sessions.create_session()
            try:
                contact = (db.query(Contact)
                           .filter(Contact.id == contact_id,
                                   Contact.user_id == owner).first())
                if (contact is not None
                        and contact.avatar_path == stale_avatar_path
                        and not os.path.exists(os.path.join(
                            _media_root(), stale_avatar_path))):
                    contact.avatar_path = None
                    db.commit()
            finally:
                db.close()
        return  # у чата нет фото профиля

    rel_dir = f"{owner}/tg_avatars"
    os.makedirs(os.path.join(_media_root(), rel_dir), exist_ok=True)
    rel_path = f"{rel_dir}/{contact_id}.enc"
    encrypted = encrypt_bytes(photo)
    full_path = os.path.join(_media_root(), rel_path)
    try:
        replacing_size = (os.path.getsize(full_path)
                          if os.path.exists(full_path) else 0)
    except OSError:
        replacing_size = 0
    try:
        # Первый reserve после рестарта считает весь media/. Не держим
        # из-за этого Telegram event-loop и приём новых сообщений.
        reservation = await _reserve_media_write_async(
            len(encrypted), replacing_size)
    except MediaStoreFullError:
        return
    if _lifecycle_token(owner) != expected_lifecycle:
        finish_media_write(reservation, False)
        return
    committed = False
    temp_path = full_path + ".tmp-" + uuid.uuid4().hex
    try:
        with open(temp_path, "wb") as f:
            f.write(encrypted)
        os.replace(temp_path, full_path)
        committed = True
    finally:
        if not committed:
            try:
                os.remove(temp_path)
            except OSError:
                pass
        finish_media_write(reservation, committed)
    if _lifecycle_token(owner) == expected_lifecycle:
        db = db_sessions.create_session()
        try:
            contact = (db.query(Contact)
                       .filter(Contact.id == contact_id,
                               Contact.user_id == owner).first())
            if contact is None:
                return
            contact.avatar_path = rel_path
            db.commit()
        finally:
            db.close()


async def _handle_message(event, user_id=None, client=None,
                          expected_lifecycle=None):
    # A delete can arrive even before get_chat/get_sender completes. Only
    # remember events for photos actually being received on this connection.
    msg = event.message
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    key = (owner, expected_lifecycle, event.chat_id, getattr(msg, "id", None))
    track = bool(getattr(msg, "photo", None) and key[-1] and key not in _pending_photo_events)
    if track:
        _pending_photo_events[key] = None
    try:
        await _receive_message(event, owner, client, expected_lifecycle)
    finally:
        if track:
            _pending_photo_events.pop(key, None)


async def _receive_message(event, user_id, client, expected_lifecycle):
    owner = _normalize_user_id(user_id)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    # Пропускаем чаты с выключенными уведомлениями. Архив Telegram не
    # отбрасываем: такие сообщения попадут в локальный раздел «Архив».
    if event.chat_id in _skip_chat_ids:
        return
    # Discussion-группы каналов (комментарии) — не создаём из них
    # отдельный Contact в БД. См. _known_discussion_groups.
    _ensure_discussion_groups_loaded()
    if _chat_id_variants(event.chat_id) & _known_discussion_groups:
        return
    msg = event.message
    is_out = bool(getattr(msg, "out", False))
    kind = _media_kind(msg)
    preloaded_media = None

    # Одноразовое фото важно забрать до сетевых запросов метаданных чата:
    # после открытия в Telegram оно может исчезнуть. Обычные фото
    # сохраняем после записи сообщения, чтобы не потерять быстрое удаление.
    media = getattr(msg, "media", None)
    if (kind is not None and getattr(media, "ttl_seconds", None)
            and (kind not in ("video", "video_note") or event.is_private)):
        loaded_kind, loaded_data = await _download_media_payload(
            msg, kind, user_id=user_id)
        if loaded_kind is not None and loaded_data is not None:
            preloaded_media = (loaded_kind, loaded_data)

    # Telegram присылает комментарии как обычные сообщения связанной
    # megagroup. Пользователь мог впервые открыть комментарии в оригинальном
    # Telegram, поэтому группа ещё не обязательно есть в нашем реестре.
    # Определяем её до любых запросов к SQLite и до Web Push: это не даёт
    # шквалу комментариев подвесить сайт.
    chat = await event.get_chat()
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    if event.is_private:
        _remember_presence(
            owner, event.chat_id, getattr(chat, "status", None))
    if await _is_linked_discussion_group(
            chat, event.chat_id, user_id=user_id, client=client):
        return

    # Anti-dupe: при пересылке (и в принципе любых исходящих, записанных
    # синхронно из веб-панели) мы уже создали запись в БД с этим
    # tg_message_id. Если эхо прилетело — не дублируем.
    tg_message_id_for_dupe = getattr(msg, "id", None)
    existing_photo = None
    if tg_message_id_for_dupe is not None:
        from data import db_sessions
        from data.attachments import Attachment
        from data.contacts import MessengerHandle
        from data.users import Messages as _Messages
        db = db_sessions.create_session()
        try:
            handle_ids = [hid for (hid,) in db.query(MessengerHandle.id).filter(
                MessengerHandle.user_id == _normalize_user_id(user_id),
                MessengerHandle.messenger_name == "Telegram",
                MessengerHandle.tg_chat_id == event.chat_id).all()]
            if handle_ids:
                exists = db.query(_Messages).filter(
                    _Messages.user_id == _normalize_user_id(user_id),
                    _Messages.tg_message_id == int(tg_message_id_for_dupe),
                    _Messages.handle_id.in_(handle_ids)).first()
                grouped_id = getattr(msg, "grouped_id", None)
                snapshot_changed = False
                if (exists is not None and grouped_id is not None
                        and exists.tg_grouped_id is None):
                    exists.tg_grouped_id = int(grouped_id)
                    snapshot_changed = True
                if exists is not None:
                    snapshot_changed = (
                        _apply_message_discussion_meta(exists, msg)
                        or snapshot_changed)
                    snapshot_changed = (
                        _sync_message_reactions(db, exists.id, msg)
                        or snapshot_changed)
                if snapshot_changed:
                    db.commit()
                # `scheduled` — скрытая idempotency-запись. Реальное эхо
                # должно пройти в record_message, который превратит её в
                # видимое отправленное сообщение и сохранит стабильный id.
                if (exists is not None
                        and exists.delivery_status != 'scheduled'):
                    if kind is None:
                        return
                    attachments = db.query(Attachment).filter(
                        Attachment.user_id == _normalize_user_id(user_id),
                        Attachment.message_id == exists.id).all()
                    if any(
                            att.stored_path and os.path.exists(os.path.join(
                                _media_root(), att.stored_path))
                            for att in attachments):
                        return
                    # The history view may have already created a stub
                    # before the live photo arrived.
                    if kind in _REMOTE_ATTACHMENT_KINDS:
                        stub = _ensure_attachment_stub(
                            db, _normalize_user_id(user_id), exists.id,
                            kind, msg)
                    if kind == "image":
                        existing_photo = stub
                    elif not _catchup_media_allowed(msg, kind):
                        return
        finally:
            db.close()
    if existing_photo is not None:
        await _cache_received_photo(existing_photo, msg, expected_lifecycle)
        return

    # Контакт = сам чат: для лички это собеседник, для группы/канала —
    # название чата. event.get_chat() возвращает собеседника и для
    # входящих, и для исходящих, поэтому исходящие тоже попадают куда надо.
    chat_key = _chat_title(chat)

    if event.is_private:
        chat_type = "private"
    elif event.is_group:
        chat_type = "group"
    else:
        chat_type = "channel"

    # Автор подписи над сообщением.
    author_tg_chat_id = None
    if is_out:
        author = "Вы"
    elif chat_type == "group":
        author = _sender_name(await event.get_sender())
        author_tg_chat_id = getattr(event, "sender_id", None)
    else:  # личка или канал
        author = chat_key
        author_tg_chat_id = getattr(event, "sender_id", None)

    text = msg.message or ""
    if not text and kind is None:
        # Ни текста, ни понятного вложения (например системное событие).
        return

    if is_out and _pop_self_sent_id(
            event.chat_id, getattr(msg, "id", None), user_id):
        return

    # Своё сообщение, отправленное через веб-панель, уже записано
    # маршрутом /send — не дублируем его эхом из Telegram.
    if is_out and _pop_self_sent(event.chat_id, text, user_id):
        return

    await _persist_telegram_message(msg, event.chat_id, chat, chat_key,
                                    chat_type, is_out, author, kind, text,
                                    author_tg_chat_id=author_tg_chat_id,
                                    user_id=user_id, client=client,
                                    preloaded_media=preloaded_media,
                                    expected_lifecycle=expected_lifecycle)


async def _persist_telegram_message(msg, chat_id, chat, chat_key, chat_type,
                                    is_out, author, kind, text,
                                    author_tg_chat_id=None, user_id=None,
                                    client=None, archived=None, muted=None,
                                    download_media=True, notify=True,
                                    preloaded_media=None,
                                    expected_lifecycle=None, created_at=None,
                                    defer_photo=False):
    """Скачивает медиа (если есть), пишет запись в БД и тянет аватар чата.
    Вынесено из `_handle_message`, чтобы тем же кодом сохранять и сообщения,
    созданные синхронно прямо из веб-панели (forward / send) — иначе UI ждёт
    NewMessage-эха из Telethon, которое может задержаться или потеряться."""
    # Скачиваем медиа, если оно есть и не слишком большое. Для catch-up
    # синхронизации истории медиа не тянем автоматически, чтобы после
    # временного обрыва мост не забивал квоту пачкой старых видео/файлов.
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    was_known = _telegram_message_exists(
        owner, chat_id, getattr(msg, "id", None))
    data = None
    if preloaded_media is not None:
        kind, data = preloaded_media
    elif (download_media and kind not in ("image", "video", "video_note")
          and _background_media_allowed(msg, kind)):
        loaded_kind, data = await _download_media_payload(msg, kind, user_id=user_id)
        # If a file exceeds the download limit or Telegram is unavailable,
        # retain its type so the message still gets a lazy attachment.
        if loaded_kind is not None:
            kind = loaded_kind
    if _lifecycle_token(owner) != expected_lifecycle:
        return

    # send_file мог завершиться, пока handler ждал download_media. Проверяем
    # точный id повторно прямо перед записью в БД.
    if is_out and _pop_self_sent_id(
            chat_id, getattr(msg, "id", None), user_id):
        return

    if not text:
        text = _media_placeholder(_media_kind(msg), msg)

    # На какое telegram-сообщение это — ответ (reply).
    reply_to_tg_id = getattr(msg, "reply_to_msg_id", None)

    # Одноразовое медиа: ttl_seconds лежит на MessageMediaPhoto / Document.
    # Мы файл уже скачали выше — он останется у нас даже после ttl.
    ttl = None
    media = getattr(msg, "media", None)
    if media is not None:
        ttl = getattr(media, "ttl_seconds", None)

    # Forward-заголовок: имя оригинального автора + его chat_id (если виден).
    # У Telegram это `Message.fwd_from` (MessageFwdHeader). `from_id` — Peer
    # автора (User/Channel/Chat), `from_name` — fallback для пересылок со
    # «спрятанным» автором (запрет показа имени в форвардах).
    fwd_name = None
    fwd_chat_id = None
    fwd = getattr(msg, "fwd_from", None)
    if fwd is not None:
        fwd_name, fwd_chat_id = await _resolve_fwd_from(fwd, client=client)

    # Forum-чат: Telegram кладёт top-id темы в reply_to. Сам head-message
    # темы имеет `action = MessageActionTopicCreate(title=...)` — оттуда
    # берём название. Для head-сообщения tg_topic_id == tg_message_id.
    is_forum_chat = bool(getattr(chat, "forum", False))
    topic_id = None
    topic_title = None
    reply_to = getattr(msg, "reply_to", None)
    if reply_to is not None and getattr(reply_to, "forum_topic", False):
        topic_id = (getattr(reply_to, "reply_to_top_id", None)
                    or getattr(reply_to, "reply_to_msg_id", None))
    action = getattr(msg, "action", None)
    if action is not None:
        # MessageActionTopicCreate / TopicEdit. Импортим лениво —
        # типы могут отсутствовать в старом Telethon.
        try:
            from telethon.tl.types import (MessageActionTopicCreate,
                                            MessageActionTopicEdit)
            if isinstance(action, (MessageActionTopicCreate,
                                    MessageActionTopicEdit)):
                topic_title = getattr(action, "title", None)
                # Голова темы — это сам этот msg.
                if topic_id is None:
                    topic_id = getattr(msg, "id", None)
                # Сбрасываем кэш — клиент сразу увидит свежий список.
                _forum_topics_cache.pop((owner, int(chat_id)), None)
        except ImportError:
            pass
    if is_forum_chat and topic_id is None:
        topic_id = 1  # General has no forum reply header.
    if topic_id and topic_id != 1 and topic_id == reply_to_tg_id:
        reply_to_tg_id = None  # The topic root is routing, not a quoted message.

    # HTML-версия текста с форматированием (bold/italic/spoiler/code/
    # ссылки). У Telegram это `Message.entities` — список позиционных
    # тегов. Telethon умеет собирать их обратно в HTML через
    # extensions.html.unparse. Если разметки нет — оставляем NULL,
    # UI сам отрисует plain через escapeHtml+linkify.
    text_html = None
    entities = getattr(msg, "entities", None)
    if entities:
        try:
            from telethon.extensions.html import unparse as _tg_html_unparse
            text_html = _tg_html_unparse(text, entities)
        except Exception:  # noqa: BLE001
            text_html = None

    if _lifecycle_token(owner) != expected_lifecycle:
        return

    from data import db_sessions
    from data.contacts import record_message
    notify_message_id = None

    def persist_message_row(db):
        from data.users import User
        if not db.query(User.id).filter(
                User.id == owner, User.deleted_at.is_(None)
                ).with_for_update().first():
            return None
        comments_available, reply_count = _message_discussion_meta(msg)
        message = record_message(db, owner, "Telegram", chat_key, text,
                                 tg_chat_id=chat_id, author=author,
                                 outgoing=is_out, tg_chat_type=chat_type,
                                 tg_message_id=getattr(msg, "id", None),
                                 tg_grouped_id=getattr(msg, "grouped_id", None),
                                 reply_to_tg_id=reply_to_tg_id,
                                 reply_excerpt=getattr(reply_to, 'quote_text', None),
                                 tg_ttl_seconds=ttl,
                                 fwd_from_name=fwd_name,
                                 fwd_from_tg_chat_id=fwd_chat_id,
                                 author_tg_chat_id=author_tg_chat_id,
                                 tg_topic_id=int(topic_id) if topic_id else None,
                                 tg_topic_title=topic_title,
                                 tg_is_forum=is_forum_chat,
                                 created_at=created_at,
                                 tg_comments_available=comments_available,
                                 tg_reply_count=reply_count,
                                 text_html=text_html,
                                 archived=archived,
                                 muted=muted, commit=False)
        if message is not None:
            if kind == "image" and message.deleted_at is None:
                message.deleted_at = _pending_photo_events.get(
                    (owner, expected_lifecycle, chat_id, getattr(msg, "id", None)))
            if getattr(msg, 'views', None) is not None:
                message.tg_views = msg.views
            _sync_message_reactions(db, message.id, msg)
        return message

    # Вся сеть и загрузка медиа уже завершены выше. DB-часть можно безопасно
    # повторить с новой Session, если сетевой SQLite кратко занят другим
    # потоком. Точный tg_message_id не даст создать дубль.
    message = db_sessions.run_write_transaction(persist_message_row)
    if message is not None and not was_known and message.deleted_at is None:
        notify_message_id = message.id

    stub = None
    if message is not None and kind is not None:
        db = db_sessions.create_session()
        try:
            if data is not None:
                _save_attachment(db, owner, message.id, kind, data, msg)
            elif kind in _REMOTE_ATTACHMENT_KINDS:
                stub = _ensure_attachment_stub(db, owner, message.id, kind, msg)
        finally:
            db.close()

    if message is None:
        return

    if (_lifecycle_token(owner) == expected_lifecycle
            and notify and notify_message_id is not None):
        try:
            from data import webpush
            webpush.enqueue_message(notify_message_id)
        except Exception as exc:  # noqa: BLE001
            _state_for(user_id)["error"] = f"webpush: {exc}"

    # Commit the message and enqueue its notification before the download.
    # A delete received during the transfer can now mark the same DB row.
    if download_media and kind == "image" and stub is not None:
        if defer_photo:
            _queue_received_photo(stub, msg, expected_lifecycle)
        else:
            await _cache_received_photo(stub, msg, expected_lifecycle)

    # Фото профиля собеседника/группы — лениво, один раз.
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    try:
        await _maybe_fetch_avatar(
            chat, chat_id, user_id=user_id, client=client,
            expected_lifecycle=expected_lifecycle)
    except Exception as exc:  # noqa: BLE001
        _state_for(user_id)["error"] = f"avatar: {exc}"


def _pop_self_sent(chat_id, text, user_id=None) -> bool:
    """True, если (user_id, chat_id, text) — недавняя отправка из веб-панели.
    Совпадение удаляется, протухшие записи (старше 2 минут) чистятся."""
    now = time.monotonic()
    owner = _normalize_user_id(user_id)
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return False
    found = False
    kept = []
    for rec_owner, rec_cid, rec_text, ts in _recent_self_sent:
        if now - ts >= 120:
            continue
        if not found and rec_owner == owner and rec_cid == cid and rec_text == text:
            found = True
            continue
        kept.append((rec_owner, rec_cid, rec_text, ts))
    _recent_self_sent[:] = kept
    return found


def _pop_self_sent_id(chat_id, message_id, user_id=None) -> bool:
    """Снимает маркер конкретного Telegram-сообщения, отправленного web."""
    if message_id is None:
        return False
    now = time.monotonic()
    try:
        owner = _normalize_user_id(user_id)
        cid = int(chat_id)
        mid = int(message_id)
    except (TypeError, ValueError):
        return False
    found = False
    kept = []
    for rec_owner, rec_cid, rec_mid, ts in _recent_self_sent_ids:
        if now - ts >= 120:
            continue
        if (not found and rec_owner == owner
                and rec_cid == cid and rec_mid == mid):
            found = True
            continue
        kept.append((rec_owner, rec_cid, rec_mid, ts))
    _recent_self_sent_ids[:] = kept
    return found


def _chat_type_from_entity(chat) -> str:
    """Грубый тип Telegram-сущности для catch-up синхронизации."""
    if chat is None:
        return "private"
    if getattr(chat, "broadcast", False):
        return "channel"
    if (getattr(chat, "megagroup", False)
            or getattr(chat, "gigagroup", False)
            or getattr(chat, "title", None)):
        return "group"
    return "private"


def _archive_handle_types_for_entity(chat):
    """Типы handle, совместимые с Telegram-сущностью диалога."""
    return (_chat_type_from_entity(chat),)


def _archive_handle_types_for_peer(peer):
    """Ограничить legacy-поиск ID тем же пространством Telegram peer."""
    name = type(peer).__name__.lower()
    if 'user' in name:
        return ('private',)
    if 'channel' in name:
        # PeerChannel покрывает и каналы, и megagroup/supergroup.
        return ('group', 'channel')
    if 'chat' in name:
        return ('group',)
    return None


def _telegram_message_states(user_id, chat_id, tg_message_ids):
    """Пакетно возвращает состояние недавних Telegram-сообщений чата."""
    from data import db_sessions
    from data.attachments import Attachment
    from data.contacts import MessengerHandle
    from data.users import Messages as _Messages

    owner = _normalize_user_id(user_id)
    message_ids = []
    for value in tg_message_ids:
        try:
            message_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    message_ids = list(dict.fromkeys(message_ids))
    if not message_ids:
        return {}

    db = db_sessions.create_session()
    try:
        rows = (db.query(_Messages.id, _Messages.tg_message_id)
                .join(MessengerHandle,
                      MessengerHandle.id == _Messages.handle_id)
                .filter(
            MessengerHandle.user_id == owner,
            MessengerHandle.messenger_name == "Telegram",
            MessengerHandle.tg_chat_id == chat_id,
            _Messages.user_id == owner,
            _Messages.tg_message_id.in_(message_ids))
                .all())
        if not rows:
            return {}
        local_ids = [int(message_id) for message_id, _tg_id in rows]
        attachment_rows = db.query(
            Attachment.message_id, Attachment.stored_path).filter(
            Attachment.user_id == owner,
            Attachment.message_id.in_(local_ids)).all()
        live_message_ids = {
            int(message_id)
            for message_id, stored_path in attachment_rows
            if stored_path and os.path.exists(
                os.path.join(_media_root(), stored_path))
        }
        return {
            int(tg_id): (int(message_id),
                         int(message_id) in live_message_ids)
            for message_id, tg_id in rows
        }
    finally:
        db.close()


def _telegram_message_state(user_id, chat_id, tg_message_id):
    """Возвращает (message_id, has_live_attachment) для Telegram-id."""
    try:
        key = int(tg_message_id)
    except (TypeError, ValueError):
        return None, False
    return _telegram_message_states(
        user_id, chat_id, [key]).get(key, (None, False))


def _telegram_message_exists(user_id, chat_id, tg_message_id) -> bool:
    message_id, _has_live_attachment = _telegram_message_state(
        user_id, chat_id, tg_message_id)
    return message_id is not None


def _telegram_latest_message_ids(user_id, chat_ids):
    """Один короткий запрос к БД для сверки Telegram dialog.message.id."""
    from sqlalchemy import func
    from data import db_sessions
    from data.contacts import MessengerHandle
    from data.users import Messages as _Messages

    ids = list(dict.fromkeys(int(value) for value in chat_ids))
    if not ids:
        return {}
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    try:
        rows = (db.query(MessengerHandle.tg_chat_id,
                         func.max(_Messages.tg_message_id))
                .join(_Messages, _Messages.handle_id == MessengerHandle.id)
                .filter(MessengerHandle.user_id == owner,
                        MessengerHandle.messenger_name == "Telegram",
                        MessengerHandle.tg_chat_id.in_(ids),
                        _Messages.user_id == owner,
                        _Messages.tg_message_id.isnot(None))
                .group_by(MessengerHandle.tg_chat_id).all())
        return {int(chat_id): int(message_id)
                for chat_id, message_id in rows if message_id is not None}
    finally:
        db.close()


def _backfill_telegram_grouped_id(message_id, msg, user_id=None):
    """Дополняет grouped_id у старой записи при недавней catch-up."""
    grouped_id = getattr(msg, "grouped_id", None)
    if message_id is None or grouped_id is None:
        return False
    from data import db_sessions
    from data.users import Messages as _Messages

    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    try:
        message = db.query(_Messages).filter(
            _Messages.id == int(message_id),
            _Messages.user_id == owner).first()
        if message is None or message.tg_grouped_id is not None:
            return False
        message.tg_grouped_id = int(grouped_id)
        db.commit()
        return True
    finally:
        db.close()


def _message_discussion_meta(msg):
    """Return Telegram channel discussion metadata from Message.replies."""
    replies = getattr(msg, "replies", None)
    if replies is None:
        return False, 0
    try:
        count = max(0, int(getattr(replies, "replies", 0) or 0))
    except (TypeError, ValueError):
        count = 0
    return bool(getattr(replies, "comments", False)), count


def _apply_message_discussion_meta(message, msg):
    available, count = _message_discussion_meta(msg)
    changed = False
    views = getattr(msg, 'views', None)
    if views is not None and getattr(message, 'tg_views', None) != views:
        message.tg_views = views
        changed = True
    if getattr(message, "tg_comments_available", None) != available:
        message.tg_comments_available = available
        changed = True
    if getattr(message, "tg_reply_count", None) != count:
        message.tg_reply_count = count
        changed = True
    return changed


def _normalized_reactions(items):
    return sorted((
        {
            "emoji": item.get("emoji"),
            "count": int(item.get("count") or 0),
            "mine": bool(item.get("mine")),
        }
        for item in (items or [])
        if item.get("emoji")
    ), key=lambda item: item["emoji"])


def _replace_reactions_if_changed(db, message_id, items):
    from data.reactions import MessageReaction, replace_reactions

    wanted = _normalized_reactions(items)
    existing = sorted([
        {"emoji": row.emoji, "count": int(row.count or 0),
         "mine": bool(row.mine)}
        for row in (db.query(MessageReaction)
                    .filter(MessageReaction.message_id == int(message_id))
                    .order_by(MessageReaction.id.asc())
                    .all())
    ], key=lambda item: item["emoji"])
    if existing == wanted:
        return False
    replace_reactions(db, int(message_id), wanted)
    return True


def _sync_message_reactions(db, message_id, msg):
    if not hasattr(msg, "reactions"):
        return False
    return _replace_reactions_if_changed(
        db, message_id, _parse_reactions(getattr(msg, "reactions", None)))


def _sync_telegram_message_snapshots(items, user_id=None):
    """Одной SQLite-сессией обновляет метаданные недавних сообщений."""
    from data import db_sessions
    from data.reactions import MessageReaction, replace_reactions
    from data.users import Messages as _Messages

    owner = _normalize_user_id(user_id)
    snapshots = {
        int(message_id): msg
        for message_id, msg in items
        if message_id is not None
    }
    if not snapshots:
        return 0

    db = db_sessions.create_session()
    try:
        messages = db.query(_Messages).filter(
            _Messages.id.in_(list(snapshots)),
            _Messages.user_id == owner).all()
        existing_reactions = {}
        for row in (db.query(MessageReaction)
                    .filter(MessageReaction.message_id.in_(list(snapshots)))
                    .order_by(MessageReaction.message_id.asc(),
                              MessageReaction.id.asc()).all()):
            existing_reactions.setdefault(int(row.message_id), []).append({
                "emoji": row.emoji,
                "count": int(row.count or 0),
                "mine": bool(row.mine),
            })

        changed_count = 0
        for message in messages:
            msg = snapshots.get(int(message.id))
            if msg is None:
                continue
            changed = False
            grouped_id = getattr(msg, "grouped_id", None)
            if grouped_id is not None and message.tg_grouped_id is None:
                message.tg_grouped_id = int(grouped_id)
                changed = True
            changed = _apply_message_discussion_meta(message, msg) or changed
            if hasattr(msg, "reactions"):
                wanted = _normalized_reactions(
                    _parse_reactions(getattr(msg, "reactions", None)))
                existing = sorted(
                    existing_reactions.get(int(message.id), []),
                    key=lambda item: item["emoji"])
                if existing != wanted:
                    replace_reactions(db, int(message.id), wanted)
                    changed = True
            if changed:
                changed_count += 1
        if changed_count:
            db.commit()
        return changed_count
    finally:
        db.close()


def _sync_telegram_message_snapshot(message_id, msg, user_id=None):
    """Update cached Telegram metadata for an already saved message."""
    if message_id is None:
        return False
    return bool(_sync_telegram_message_snapshots(
        [(message_id, msg)], user_id=user_id))


def _ensure_message_attachment_stub(message_id, msg, kind, user_id=None):
    """Добавляет lazy-stub уже существующему Telegram-сообщению."""
    if kind not in _REMOTE_ATTACHMENT_KINDS:
        return None
    from data import db_sessions
    from data.users import Messages as _Messages

    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    try:
        message = db.query(_Messages).filter(
            _Messages.id == int(message_id),
            _Messages.user_id == owner).first()
        if message is None:
            return None
        return _ensure_attachment_stub(db, owner, message.id, kind, msg)
    finally:
        db.close()


async def _repair_telegram_media(message_id, msg, kind, user_id=None,
                                 expected_lifecycle=None):
    """Докачивает медиа к заглушке без нового message/push."""
    owner = _normalize_user_id(user_id)
    if kind not in _REMOTE_ATTACHMENT_KINDS:
        return False
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if _lifecycle_token(owner) != expected_lifecycle:
        return False

    # Stub появляется даже при временной ошибке Telegram:
    # повторный catch-up или явный клик смогут докачать его.
    stub = _ensure_message_attachment_stub(
        message_id, msg, kind, user_id=owner)
    if kind == "image":
        return await _cache_received_photo(stub, msg, expected_lifecycle)
    if kind in ("video", "video_note"):
        return False
    if not _background_media_allowed(msg, kind):
        return False
    loaded_kind, data = await _download_media_payload(
        msg, kind, user_id=owner)
    if (loaded_kind is None or data is None
            or _lifecycle_token(owner) != expected_lifecycle):
        return False

    from data import db_sessions
    from data.users import Messages as _Messages

    db = db_sessions.create_session()
    try:
        message = db.query(_Messages).filter(
            _Messages.id == int(message_id),
            _Messages.user_id == owner).first()
        if message is None:
            return False
        return _save_attachment(
            db, owner, message.id, loaded_kind, data, msg) is not None
    finally:
        db.close()


async def _repair_telegram_photo(message_id, msg, user_id=None,
                                 expected_lifecycle=None):
    """Совместимый alias для старых вызовов/тестов."""
    return await _repair_telegram_media(
        message_id, msg, "image", user_id=user_id,
        expected_lifecycle=expected_lifecycle)


async def _sync_recent_dialogs(user_id=None, client=None, dialog_limit=None,
                               message_limit=None, only_chat_ids=None,
                               max_new_messages=None):
    """Сериализует ограниченную догонку Telegram-аккаунтов."""
    owner = _normalize_user_id(user_id)
    lock = _sync_lock_for(owner)
    # Reconnect и UI могут попросить догонку одновременно. Второй полный
    # проход не нужен: уже запущенный увидит тот же свежий хвост.
    if lock.locked():
        return 0
    expected_lifecycle = _lifecycle_token(owner)
    async with lock:
        if _lifecycle_token(owner) != expected_lifecycle:
            return 0
        # Все аккаунты используют один Telethon loop и одну сетевую SQLite.
        # Параллельные catch-up проходы только отнимают CPU у HTTP worker.
        async with _maintenance_lock_for_loop():
            if _lifecycle_token(owner) != expected_lifecycle:
                return 0
            return await _sync_recent_dialogs_once(
                owner, client=client, dialog_limit=dialog_limit,
                message_limit=message_limit,
                only_chat_ids=only_chat_ids,
                max_new_messages=max_new_messages,
                expected_lifecycle=expected_lifecycle)


async def _sync_recent_dialogs_once(user_id=None, client=None,
                                    dialog_limit=None, message_limit=None,
                                    expected_lifecycle=None,
                                    only_chat_ids=None,
                                    max_new_messages=None):
    """Best-effort catch-up последних Telegram-сообщений.

    Live NewMessage обычно ловит входящие/исходящие сразу. После рестарта,
    сетевого обрыва или сбоя event-stream догоняем только уже появившиеся в
    Synapse чаты. Не импортируем старую историю нового Telegram-диалога при
    первом подключении аккаунта или пока в нём не произошло live-событие.
    """
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if client is None:
        client = await _get_client(owner)
    if not await client.is_user_authorized():
        return 0
    if _lifecycle_token(owner) != expected_lifecycle:
        return 0
    # После рестарта WSGI пользователь мог попасть сюда раньше startup-задачи.
    # Идемпотентно возвращаем live handler, чтобы следующие сообщения шли
    # сразу, а не продолжали жить только на десятисекундной догонке.
    await _activate(owner, client=client)

    dialog_limit = int(dialog_limit or _RECENT_SYNC_DIALOG_LIMIT)
    message_limit = int(message_limit or _RECENT_SYNC_MESSAGE_LIMIT)
    saved = 0
    seen_dialogs = 0
    archive_states = []
    read_positions = {}
    known_mute_ids = set()
    muted_ids = set()
    async for dialog in client.iter_dialogs(limit=dialog_limit):
        if _lifecycle_token(owner) != expected_lifecycle:
            return saved
        if max_new_messages is not None and saved >= max_new_messages:
            break
        if seen_dialogs >= dialog_limit:
            break
        seen_dialogs += 1
        chat = getattr(dialog, "entity", None)
        chat_id = getattr(dialog, "id", None)
        if chat_id is None and chat is not None:
            try:
                from telethon import utils
                chat_id = utils.get_peer_id(chat)
            except Exception:  # noqa: BLE001
                chat_id = None
        if chat_id is None:
            continue
        try:
            chat_id = int(chat_id)
        except (TypeError, ValueError):
            continue
        if only_chat_ids is not None and chat_id not in only_chat_ids:
            continue
        read_max = getattr(getattr(dialog, "dialog", None),
                           "read_inbox_max_id", None)
        if read_max is not None:
            read_positions[chat_id] = int(read_max)
        if chat_id in _skip_chat_ids:
            continue
        _ensure_discussion_groups_loaded()
        if _chat_id_variants(chat_id) & _known_discussion_groups:
            continue
        if await _is_linked_discussion_group(
                chat, chat_id, user_id=owner, client=client):
            continue

        chat_key = _chat_title(chat)
        chat_type = _chat_type_from_entity(chat)
        if chat_type == "private":
            _remember_presence(
                owner, chat_id, getattr(chat, "status", None))
        archived = int(getattr(dialog, "folder_id", 0) or 0) == 1
        dialog_ids = _chat_id_variants(chat_id)
        known_mute_ids.update(dialog_ids)
        if _is_muted(dialog):
            muted_ids.update(dialog_ids)

        # Метаданные существующих чатов сверяем и без загрузки истории.
        archive_handle_types = _archive_handle_types_for_entity(chat)
        archive_states.append((chat_id, archived, archive_handle_types))
        if (chat_type in ('group', 'channel')
                and hasattr(chat, 'forum')):
            _apply_telegram_forum_state(
                owner, chat_id, bool(getattr(chat, 'forum', False)),
                allowed_types=archive_handle_types)

        latest_local_id = (await asyncio.to_thread(
            _telegram_latest_message_ids, owner, [chat_id])).get(chat_id, 0)
        if not latest_local_id:
            # Иначе iter_messages(limit=8) создаёт новый контакт из старых
            # сообщений, даже если никто не написал после подключения.
            continue
        # При длинном обрыве идём от первого пропущенного сообщения вперёд.
        # Иначе сохранение восьми самых новых перескочит через весь пробел.
        history_kwargs = {"min_id": latest_local_id, "reverse": True}
        per_dialog_limit = (min(message_limit, max_new_messages - saved)
                            if max_new_messages is not None
                            else message_limit)
        recent_messages = []
        async for msg in client.iter_messages(chat or chat_id,
                                              limit=per_dialog_limit,
                                              **history_kwargs):
            recent_messages.append(msg)
        states = await asyncio.to_thread(
            _telegram_message_states, owner, chat_id,
            [getattr(msg, "id", None) for msg in recent_messages])
        snapshots = []
        for msg in recent_messages:
            tg_id = getattr(msg, "id", None)
            try:
                state_key = int(tg_id)
            except (TypeError, ValueError):
                continue
            existing_id, _has_live_attachment = states.get(
                state_key, (None, False))
            if existing_id is not None:
                snapshots.append((existing_id, msg))
        if snapshots:
            await asyncio.to_thread(
                _sync_telegram_message_snapshots, snapshots, owner)

        for msg in recent_messages:
            if _lifecycle_token(owner) != expected_lifecycle:
                return saved
            tg_id = getattr(msg, "id", None)
            if tg_id is None:
                continue
            kind = _media_kind(msg)
            try:
                state_key = int(tg_id)
            except (TypeError, ValueError):
                continue
            existing_id, has_live_attachment = states.get(
                state_key, (None, False))
            if existing_id is not None:
                if (kind in _REMOTE_ATTACHMENT_KINDS
                        and not has_live_attachment):
                    if _catchup_media_allowed(msg, kind):
                        await _repair_telegram_media(
                            existing_id, msg, kind, user_id=owner,
                            expected_lifecycle=expected_lifecycle)
                    else:
                        _ensure_message_attachment_stub(
                            existing_id, msg, kind, user_id=owner)
                continue
            text = getattr(msg, "message", None) or ""
            if not text and kind is None:
                continue
            is_out = bool(getattr(msg, "out", False))
            author_tg_chat_id = None
            if is_out:
                author = "Вы"
            elif chat_type == "group":
                try:
                    sender = await msg.get_sender()
                except Exception:  # noqa: BLE001
                    sender = None
                author = _sender_name(sender)
                author_tg_chat_id = getattr(sender, "id", None)
            else:
                author = chat_key
                author_tg_chat_id = getattr(msg, "sender_id", None)

            await _persist_telegram_message(
                msg, chat_id, chat, chat_key, chat_type,
                is_out, author, kind, text,
                author_tg_chat_id=author_tg_chat_id,
                user_id=owner, client=client,
                download_media=_catchup_media_allowed(msg, kind),
                notify=False, defer_photo=True,
                expected_lifecycle=expected_lifecycle)
            saved += 1
    if _lifecycle_token(owner) == expected_lifecycle:
        # Снимок только изменившихся диалогов не является полным: его
        # применение могло бы снять архив с объединённого контакта.
        if only_chat_ids is None:
            await asyncio.to_thread(
                _apply_telegram_archive_snapshot, owner, archive_states)
        await asyncio.to_thread(
            _apply_telegram_mute_cache, owner,
            known_mute_ids, muted_ids)
        await asyncio.to_thread(
            _remember_telegram_inbox_reads, owner, read_positions)
    return saved


async def _probe_live_dialog_gaps(user_id=None):
    """Дешёвая сверка последних ID без загрузки медиа и истории чатов."""
    owner = _normalize_user_id(user_id)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        return {}, {}
    remote = {}
    read_positions = {}
    async for dialog in client.iter_dialogs(limit=_RECENT_SYNC_DIALOG_LIMIT):
        try:
            chat_id = int(dialog.id)
            latest_id = int(dialog.message.id)
        except (AttributeError, TypeError, ValueError):
            continue
        if chat_id in _skip_chat_ids:
            continue
        remote[chat_id] = latest_id
        read_max = getattr(getattr(dialog, "dialog", None),
                           "read_inbox_max_id", None)
        if read_max is not None:
            read_positions[chat_id] = int(read_max)
    await asyncio.to_thread(
        _remember_telegram_inbox_reads, owner, read_positions)
    local = await asyncio.to_thread(
        _telegram_latest_message_ids, owner, remote.keys())
    return ({chat_id: remote_id for chat_id, remote_id in remote.items()
             if local.get(chat_id, 0) > 0
             and remote_id > local[chat_id]}, local)


async def _safe_sync_recent_dialogs(user_id=None, probe_only=False):
    owner = _normalize_user_id(user_id)
    try:
        if probe_only:
            gaps, before = await _probe_live_dialog_gaps(owner)
            if not gaps:
                _recent_sync_backlog_users.discard(owner)
                return 0
            saved = await _sync_recent_dialogs(
                owner, only_chat_ids=set(gaps),
                message_limit=_RECENT_SYNC_BACKLOG_MESSAGE_LIMIT,
                max_new_messages=_RECENT_SYNC_BACKLOG_TOTAL_LIMIT)
            after = await asyncio.to_thread(
                _telegram_latest_message_ids, owner, gaps.keys())
            if any(before.get(chat_id, 0) < after.get(chat_id, 0) < remote_id
                   for chat_id, remote_id in gaps.items()):
                _recent_sync_backlog_users.add(owner)
            else:
                _recent_sync_backlog_users.discard(owner)
            return saved
        return await _sync_recent_dialogs(owner)
    except Exception as exc:  # noqa: BLE001
        _state_for(owner)["error"] = f"sync_recent: {exc}"
        return 0
    finally:
        _recent_sync_at_by_user[owner] = time.monotonic()
        _recent_sync_inflight_users.discard(owner)


def sync_recent(user_id=None, wait=False):
    """Запускает throttled catch-up недавних Telegram-диалогов.

    В обычном UI режиме не блокируем запрос: догонка завершится в фоне, а
    следующий polling контактов/ленты покажет найденные сообщения.
    """
    if not is_configured() or not telethon_available():
        return None
    owner = _normalize_user_id(user_id)
    now = time.monotonic()
    _recent_ui_activity_at_by_user[owner] = now
    # is_connected() означает живой TCP, а не гарантирует получение всех
    # событий. Раз в пять минут сверяем только верхние ID диалогов; полный
    # catch-up запускаем лишь если Telegram знает отсутствующие у нас ID.
    live_ready = _live_updates_ready(owner)
    if wait:
        _recent_sync_at_by_user[owner] = now
        return _call(_sync_recent_dialogs(owner), timeout=60)
    last = _recent_sync_at_by_user.get(owner, 0)
    if owner in _recent_sync_inflight_users:
        return None
    interval = (_RECENT_SYNC_INTERVAL if not live_ready
                or owner in _recent_sync_backlog_users
                else _LIVE_SYNC_PROBE_INTERVAL)
    if now - last < interval:
        return None
    _recent_sync_at_by_user[owner] = now
    _recent_sync_inflight_users.add(owner)
    _ensure_loop()
    future = asyncio.run_coroutine_threadsafe(
        _safe_sync_recent_dialogs(owner, probe_only=live_ready), _loop)
    _recent_sync_futures[owner] = future

    def _forget(done_future):
        if _recent_sync_futures.get(owner) is done_future:
            _recent_sync_futures.pop(owner, None)

    future.add_done_callback(_forget)
    return None


async def _lookup_message_media(chat_id, tg_message_id, user_id=None):
    owner = _normalize_user_id(user_id)
    try:
        chat_id = int(chat_id)
        tg_message_id = int(tg_message_id)
    except (TypeError, ValueError) as exc:
        raise TelegramMediaUnavailableError(
            "Неверный Telegram ID медиа") from exc

    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise TelegramMediaUnavailableError(
            "Telegram не авторизован")
    try:
        msg = await client.get_messages(chat_id, ids=tg_message_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "Telegram lazy media lookup failed for user_id=%s", owner)
        raise TelegramMediaUnavailableError(
            "Не удалось получить медиа из Telegram") from exc
    if msg is None:
        raise TelegramMediaUnavailableError(
            "Telegram-сообщение больше недоступно")

    kind = _media_kind(msg)
    if kind not in _REMOTE_ATTACHMENT_KINDS:
        raise TelegramMediaUnavailableError(
            "В этом Telegram-сообщении нет доступного медиа")
    media = getattr(msg, "media", None)
    if media is not None and getattr(media, "ttl_seconds", None):
        # Не обещаем restore того, что Telegram по контракту
        # уничтожает после первого просмотра.
        raise TelegramMediaUnavailableError(
            "Одноразовое Telegram-медиа нельзя загрузить повторно")

    return msg, kind


async def _prepare_telegram_media_stream(chat_id, tg_message_id, user_id):
    """Resolve the current Telegram location without saving the file."""
    from telethon.tl import types

    msg, kind = await _lookup_message_media(chat_id, tg_message_id, user_id)
    if kind not in ("image", "video", "video_note"):
        raise TelegramMediaUnavailableError("Этот тип медиа нельзя открыть потоком")
    client = await _get_client(user_id)
    file_obj = getattr(msg, "file", None)
    mime = getattr(file_obj, "mime_type", None) or (
        "image/jpeg" if kind == "image" else "video/mp4")
    location = getattr(msg, "media", None)
    dc_id = None
    embedded = None
    if kind == "image":
        photo = getattr(msg, "photo", None)
        sizes = _photo_sizes(msg)
        if not photo or not sizes:
            raise TelegramMediaUnavailableError("Размер фото недоступен")
        largest = sizes[-1]
        embedded = getattr(largest, "bytes", None)
        if embedded is not None:
            embedded = bytes(embedded)
            size = len(embedded)
        else:
            progressive = getattr(largest, "sizes", None)
            size = max(progressive) if progressive else getattr(largest, "size", None)
            location = types.InputPhotoFileLocation(
                id=photo.id, access_hash=photo.access_hash,
                file_reference=photo.file_reference, thumb_size=largest.type)
            dc_id = photo.dc_id
    else:
        size = getattr(getattr(msg, "document", None), "size", None)
        if size is None:
            size = getattr(file_obj, "size", None)
    try:
        size = int(size)
    except (TypeError, ValueError, OverflowError):
        size = 0
    if size <= 0:
        raise TelegramMediaUnavailableError("Размер медиа недоступен")
    return {"client": client, "location": location, "dc_id": dc_id,
            "size": size, "mime": mime, "kind": kind, "embedded": embedded,
            "auto_allowed": (kind in ("video", "video_note")
                             and _automatic_video_duration_allowed(msg))}


def prepare_telegram_media_stream(chat_id, tg_message_id, user_id):
    if not is_configured() or not telethon_available():
        raise TelegramMediaUnavailableError("Telegram-мост не настроен")
    try:
        return _call(_prepare_telegram_media_stream(
            chat_id, tg_message_id, user_id), timeout=20)
    except TelegramMediaUnavailableError:
        raise
    except Exception as exc:
        raise TelegramMediaUnavailableError(
            "Не удалось получить медиа из Telegram") from exc


def iter_telegram_media_stream(info, start, length):
    """Relay bounded chunks from Telegram to the requesting browser."""
    remaining = int(length)
    embedded = info.get("embedded")
    if embedded is not None:
        yield embedded[start:start + remaining]
        return
    iterator = None
    async def open_iterator():
        nonlocal iterator
        iterator = info["client"].iter_download(
            info["location"], offset=start, chunk_size=512 * 1024,
            request_size=512 * 1024, file_size=info["size"],
            dc_id=info.get("dc_id")).__aiter__()
        return bytes(await iterator.__anext__())
    async def next_chunk():
        return bytes(await iterator.__anext__())
    try:
        chunk = _call(open_iterator(), timeout=30)
        while remaining:
            if not chunk:
                raise TelegramMediaUnavailableError("Telegram прервал передачу")
            yield chunk[:remaining]
            remaining -= min(len(chunk), remaining)
            if remaining:
                chunk = _call(next_chunk(), timeout=30)
    except TelegramMediaUnavailableError:
        raise
    except Exception as exc:
        raise TelegramMediaUnavailableError(
            "Не удалось получить данные из Telegram") from exc
    finally:
        if iterator is not None:
            try:
                _call(iterator.close(), timeout=5)
            except Exception:
                logger.debug("Telegram stream cleanup failed", exc_info=True)


async def _download_photo_preview(chat_id, tg_message_id, user_id):
    msg, kind = await _lookup_message_media(chat_id, tg_message_id, user_id)
    if kind != "image":
        return None
    sizes = _photo_sizes(msg)
    # Never ask Telethon for an unspecified size or for the largest size.
    # A small photo can have just one representation, its original.
    candidates = [s for s in sizes[:-1] if max(s.w, s.h) <= 1280
                  and s.w * s.h < sizes[-1].w * sizes[-1].h]
    for candidate in reversed(candidates):
        # Telethon 1.41 accepts progressive sizes by type string only.
        progressive = getattr(candidate, 'sizes', None)
        size = max(progressive) if progressive else getattr(candidate, 'size', 0)
        if (size or 0) > 768 * 1024:
            continue
        try:
            data = await msg.download_media(
                file=bytes, thumb=candidate.type if progressive else candidate)
        except Exception:
            continue
        if data and len(data) <= 768 * 1024:
            return data
    from telethon.utils import stripped_photo_to_jpg
    for size in getattr(msg.photo, "sizes", None) or []:
        if getattr(size, "type", None) == "i" and getattr(size, "bytes", None):
            return stripped_photo_to_jpg(size.bytes)
    return None


def download_photo_preview(chat_id, tg_message_id, user_id):
    if not is_configured() or not telethon_available():
        return None
    try:
        return _call(_download_photo_preview(chat_id, tg_message_id, user_id),
                     timeout=12)
    except Exception:  # Network/unavailable preview must never fetch the original.
        logger.debug("Telegram preview unavailable", exc_info=True)
        return None


async def _download_message_media(chat_id, tg_message_id, user_id=None,
                                  progress_callback=None):
    """Загружает одно обычное медиа по явному запросу UI."""
    msg, kind = await _lookup_message_media(chat_id, tg_message_id, user_id)
    loaded_kind, data = await _download_media_payload(
        msg, kind, user_id=user_id, progress_callback=progress_callback)
    if loaded_kind is None or data is None:
        raise TelegramMediaUnavailableError(
            "Telegram не отдал медиа; попробуйте позже")
    file_obj = getattr(msg, "file", None)
    mime = getattr(file_obj, "mime_type", None)
    if not mime and loaded_kind == "image":
        mime = "image/jpeg"
    return {
        "kind": loaded_kind,
        "data": data,
        "mime": mime,
        "name": getattr(file_obj, "name", None),
        "size": len(data),
    }


def download_message_media(chat_id, tg_message_id, user_id=None,
                           progress_callback=None):
    """Sync API для POST restore-маршрутов Flask.

    Возвращает dict с kind/data/mime/name/size или бросает
    TelegramMediaUnavailableError с безопасным для UI текстом.
    """
    if not is_configured() or not telethon_available():
        raise TelegramMediaUnavailableError("Telegram-мост не настроен")
    try:
        return _call(_download_message_media(
            chat_id, tg_message_id, user_id=user_id,
            progress_callback=progress_callback), timeout=90)
    except TelegramMediaUnavailableError:
        raise
    except FutureTimeoutError as exc:
        raise TelegramMediaUnavailableError(
            "Telegram не успел отдать медиа") from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("Telegram lazy media download failed for user_id=%s",
                         _normalize_user_id(user_id))
        raise TelegramMediaUnavailableError(
            "Не удалось загрузить медиа из Telegram") from exc


async def _register_handler(user_id=None, client=None):
    """Регистрирует ровно один набор callbacks на пользователя/процесс."""
    owner = _normalize_user_id(user_id)
    async with _handler_lock_for(owner):
        if owner in _handler_registered_users:
            return
        token = _lifecycle_token(owner)
        return await _register_handler_unlocked(
            owner, client=client, registration_token=token)


async def _register_handler_unlocked(user_id=None, client=None,
                                     registration_token=None):
    global _handler_registered
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    if registration_token is None:
        registration_token = _lifecycle_token(owner)
    from telethon import events
    if client is None:
        client = await _get_client(owner)
    if _lifecycle_token(owner) != registration_token:
        return

    # Без incoming=True — ловим и входящие, и исходящие (мои ответы
    # с любого устройства Telegram тоже попадают в ленту).
    @client.on(events.NewMessage())
    async def _on_new(event):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_message(
                event, user_id=owner, client=client,
                expected_lifecycle=registration_token)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"incoming: {exc}"
            logger.exception("Telegram live handler failed for user_id=%s",
                             owner)

    # Событие «печатает…» + смена онлайн-статуса. UserUpdate приходит и на
    # то, и на другое — какие именно поля выставлены, зависит от Telegram.
    @client.on(events.UserUpdate())
    async def _on_user_update(event):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            # UpdateUserStatus несёт `status`; typing-апдейт — нет. Не
            # принимаем отсутствие status за офлайн, иначе «печатает» будет
            # на несколько секунд сбрасывать зелёный индикатор.
            event_status = getattr(event, "status", None)
            event_user_id = (getattr(event, "user_id", None)
                             or getattr(event, "chat_id", None))
            if event_status is not None and event_user_id is not None:
                _remember_presence(owner, event_user_id, event_status)
            action = getattr(event, "action", None)
            activity_kind = _telegram_activity_kind(action)
            if action is not None and (activity_kind is not None
                                       or action.__class__.__name__
                                       == "SendMessageCancelAction"):
                chat_id = int(event.chat_id)
                typing_key = (owner, chat_id)
                exp = time.monotonic() + 6
                user_key = getattr(event, "user_id", None)
                state = _typing.get(typing_key)
                if not isinstance(state, dict):
                    # После горячего обновления мог остаться старый ключ без
                    # owner_id. Переносим его только как совместимый fallback.
                    state = _typing.get(chat_id)
                if not isinstance(state, dict):
                    state = {"expires": exp, "authors": {}}
                authors = state.setdefault("authors", {})
                if activity_kind is None:
                    authors.pop(user_key, None)
                    if authors:
                        state["expires"] = max(
                            info.get("expires", 0)
                            for info in authors.values()
                            if isinstance(info, dict))
                        _typing[typing_key] = state
                    else:
                        _typing.pop(typing_key, None)
                        _typing.pop(chat_id, None)
                    return

                name = None
                try:
                    user = await event.get_user()
                    if user is not None:
                        from telethon.utils import get_display_name
                        name = get_display_name(user) or None
                        user_key = getattr(user, "id", user_key)
                except Exception:  # noqa: BLE001
                    name = None
                if not name:
                    name = "Собеседник"
                state["expires"] = exp
                authors[user_key or name] = {
                    "name": name,
                    "kind": activity_kind,
                    "expires": exp,
                }
                _typing[typing_key] = state
        except Exception:  # noqa: BLE001
            pass

    # Прочтение моих исходящих собеседником: апдейт ставит max_id —
    # все мои сообщения с tg_message_id <= max_id в этом чате прочитаны.
    # Для приватных диалогов и базовых групп — UpdateReadHistoryOutbox,
    # для супергрупп/каналов — UpdateReadChannelOutbox.
    from telethon.tl.types import (UpdateReadHistoryOutbox,
                                    UpdateReadChannelOutbox)

    @client.on(events.Raw([UpdateReadHistoryOutbox, UpdateReadChannelOutbox]))
    async def _on_read_outbox(update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_read_outbox(update, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"read_outbox: {exc}"

    from telethon.tl.types import (UpdateReadHistoryInbox,
                                    UpdateReadChannelInbox)

    @client.on(events.Raw([UpdateReadHistoryInbox, UpdateReadChannelInbox]))
    async def _on_read_inbox(update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_read_inbox(update, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"read_inbox: {exc}"

    # Удаление сообщений собеседником или мной с другого устройства.
    # У нас в БД сообщение не сносится, а помечается deleted_at — в ленте
    # вместо текста показывается «🗑 Сообщение удалено».
    @client.on(events.MessageDeleted())
    async def _on_deleted(event):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_deleted(event, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"deleted: {exc}"

    # Реакции на сообщения (мои и собеседника). У user-API Telegram это один
    # тип апдейта — UpdateMessageReactions — который покрывает и личку, и
    # группы, и каналы. Мы перезаписываем строки message_reactions целиком.
    from telethon.tl.types import UpdateMessageReactions

    @client.on(events.Raw([UpdateMessageReactions]))
    async def _on_reactions(update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_reactions(update, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"reactions: {exc}"

    # Смена mute/unmute в Telegram должна отражаться на сайте без ожидания
    # периодического refresh.
    from telethon.tl.types import UpdateNotifySettings

    @client.on(events.Raw([UpdateNotifySettings]))
    async def _on_notify_settings(update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_notify_settings_update(update, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"notify_settings: {exc}"

    # Смена архива в Telegram должна отражаться на сайте без ожидания
    # следующего периодического refresh.
    from telethon.tl.types import UpdateFolderPeers

    @client.on(events.Raw([UpdateFolderPeers]))
    async def _on_folder_peers(update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_folder_peers_update(update, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"folder_peers: {exc}"

    # Пользовательские Telegram-папки (dialog filters) не имеют отношения к
    # UpdateFolderPeers/архиву. Изменения с другого Telegram-клиента приходят
    # этими тремя update-типами; полный refetch также сохраняет их порядок.
    from telethon.tl.types import (UpdateDialogFilter,
                                    UpdateDialogFilterOrder,
                                    UpdateDialogFilters)

    @client.on(events.Raw([
            UpdateDialogFilter, UpdateDialogFilterOrder,
            UpdateDialogFilters]))
    async def _on_dialog_filters(_update):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _refresh_dialog_folders(owner, client=client, force=True)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"dialog_filters: {exc}"

    # Редактирование сообщений (мои с другого устройства и собеседника).
    # Telegram в UI показывает только финальный текст с пометкой «ред.»;
    # мы храним ВСЕ прошлые версии в `message_edits`, чтобы видеть, что
    # человек хотел сказать изначально.
    @client.on(events.MessageEdited())
    async def _on_edited(event):
        if _lifecycle_token(owner) != registration_token:
            return
        try:
            await _handle_edited(event, user_id=owner)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"edited: {exc}"

    if _lifecycle_token(owner) == registration_token:
        _handler_registered_users.add(owner)
        _handler_registered = True


async def _handle_reactions(update, user_id=None):
    """Принять UpdateMessageReactions/UpdateChannelMessageReactions и записать
    набор реакций в БД. Telegram присылает агрегат — мы храним снимок."""
    from data import db_sessions
    from data.contacts import MessengerHandle
    from data.reactions import replace_reactions
    from data.users import Messages

    msg_id = getattr(update, "msg_id", None)
    if msg_id is None:
        return
    chat_id = None
    peer = getattr(update, "peer", None)
    if peer is not None:
        from telethon import utils
        try:
            chat_id = utils.get_peer_id(peer)
        except Exception:  # noqa: BLE001
            chat_id = None
    if chat_id is None:
        ch = getattr(update, "channel_id", None)
        if ch is not None:
            chat_id = -1000000000000 - int(ch)

    items = _parse_reactions(getattr(update, "reactions", None))
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    try:
        q = db.query(Messages).filter(
            Messages.user_id == owner,
            Messages.messenger_name == "Telegram",
            Messages.tg_message_id == int(msg_id))
        if chat_id is not None:
            handle_ids = [hid for (hid,) in db.query(MessengerHandle.id).filter(
                MessengerHandle.user_id == owner,
                MessengerHandle.messenger_name == "Telegram",
                MessengerHandle.tg_chat_id == chat_id).all()]
            if not handle_ids:
                return
            q = q.filter(Messages.handle_id.in_(handle_ids))
        target = q.first()
        if target is None:
            return
        replace_reactions(db, target.id, items)
        db.commit()
    finally:
        db.close()


def _parse_reactions(reactions_obj):
    """MessageReactions.results -> [{emoji, count, mine}]. Кастомные эмодзи
    (TGS-стикеры) пропускаем — отрисовывать нечем; считаем только обычные."""
    items = []
    if reactions_obj is None:
        return items
    results = getattr(reactions_obj, "results", None) or []
    for rc in results:
        r = getattr(rc, "reaction", None)
        emoticon = getattr(r, "emoticon", None)
        if not emoticon:
            continue
        items.append({
            "emoji": emoticon,
            "count": int(getattr(rc, "count", 0) or 0),
            "mine": getattr(rc, "chosen_order", None) is not None,
        })
    return items


async def _handle_deleted(event, user_id=None):
    """Пометить наши Messages с указанными tg_message_id как удалённые.

    Для каналов/супергрупп `event.chat_id` есть → фильтр по чату.
    Для лички/малых групп `event.chat_id` обычно None. У каналов и
    супергрупп своя нумерация, там такие же id могут принадлежать другим фото."""
    import datetime as _dt
    from sqlalchemy import or_
    from data import db_sessions
    from data.attachments import Attachment
    from data.contacts import MessengerHandle
    from data.telegram_photo_recovery import recover_deleted_photo_previews
    from data.users import Messages

    ids = list(getattr(event, "deleted_ids", None) or [])
    if not ids:
        return
    owner = _normalize_user_id(user_id)
    chat_id = getattr(event, "chat_id", None)
    deleted_at = _dt.datetime.now()
    for key in _pending_photo_events:
        user, lifecycle, peer, tg_id = key
        if (user == owner and lifecycle == _lifecycle_token(owner) and tg_id in ids
                and (peer == chat_id or (chat_id is None and peer > -1_000_000_000_000))):
            _pending_photo_events[key] = deleted_at
    db = db_sessions.create_session()
    try:
        q = db.query(Messages).filter(
            Messages.user_id == owner,
            Messages.messenger_name == "Telegram",
            Messages.tg_message_id.in_(ids),
            Messages.deleted_at.is_(None),
        )
        handles = db.query(MessengerHandle.id).filter(
            MessengerHandle.user_id == owner,
            MessengerHandle.messenger_name == "Telegram")
        if chat_id is not None:
            handles = handles.filter(MessengerHandle.tg_chat_id == chat_id)
        else:
            handles = handles.filter(
                MessengerHandle.tg_chat_id > -1_000_000_000_000,
                or_(MessengerHandle.tg_chat_type.is_(None),
                    MessengerHandle.tg_chat_type != "channel"))
        q = q.filter(Messages.handle_id.in_(handles))
        photos = []
        photo_rows = (q.with_entities(Messages.id)
                      .join(Attachment, Attachment.message_id == Messages.id)
                      .filter(Attachment.user_id == owner, Attachment.kind == "image"))
        for (mid,) in photo_rows:
            if (owner, mid) in _photos_in_flight:
                _photos_in_flight[owner, mid] = True
            else:
                photos.append(mid)
        q.update({Messages.deleted_at: deleted_at},
                 synchronize_session=False)
        db.commit()
    finally:
        db.close()
    if photos:
        await asyncio.to_thread(recover_deleted_photo_previews, None, message_ids=photos)


async def _handle_edited(event, user_id=None):
    """Зафиксировать прошлую версию текста сообщения в `message_edits`.

    Telethon шлёт MessageEdited не только на изменение текста: иногда
    приходит при добавлении pin'а, при правке inline-кнопок и т.п.
    Поэтому сравниваем старый и новый текст; если совпадают — выходим."""
    import datetime as _dt
    from data import db_sessions
    from data.attachments import Attachment
    from data.contacts import MessengerHandle
    from data.edits import push_old_version
    from data.matching import is_media_placeholder
    from data.users import Messages

    msg = event.message
    tg_id = getattr(msg, "id", None)
    chat_id = getattr(event, "chat_id", None)
    if tg_id is None or chat_id is None:
        return
    new_text = msg.message or ""
    # edit_date — момент редактирования по серверному времени Telegram.
    # Если его нет — fallback на «сейчас».
    edit_dt = getattr(msg, "edit_date", None) or _dt.datetime.now()

    owner = _normalize_user_id(user_id)
    target_id = None
    target_has_media = False
    db = db_sessions.create_session()
    try:
        handle_ids = [hid for (hid,) in db.query(MessengerHandle.id).filter(
            MessengerHandle.user_id == owner,
            MessengerHandle.messenger_name == "Telegram",
            MessengerHandle.tg_chat_id == chat_id).all()]
        if not handle_ids:
            return
        target = (db.query(Messages)
                  .filter(Messages.user_id == owner,
                          Messages.tg_message_id == int(tg_id),
                          Messages.handle_id.in_(handle_ids)).first())
        if target is None:
            return
        target_id = int(target.id)
        target_has_media = (db.query(Attachment.id)
                            .filter(Attachment.message_id == target.id)
                            .first() is not None)
        db.rollback()
    finally:
        db.close()

    new_kind = _media_kind(msg)
    saved_kind = None
    media_data = None
    if new_kind == "image":
        # A caption edit can be the first event with a usable photo for a
        # message that was imported as a placeholder.
        await _repair_telegram_photo(target_id, msg, user_id=owner)
    elif (not target_has_media and new_kind is not None
          and new_kind not in ("video", "video_note")):
        # Telegram download может ждать сеть десятки секунд.
        # В это время ни одна SQLite-сессия не остаётся открытой.
        saved_kind, media_data = await _download_media_payload(
            msg, new_kind, user_id=user_id)

    db = db_sessions.create_session()
    try:
        target = (db.query(Messages)
                  .filter(Messages.id == target_id,
                          Messages.user_id == owner).first())
        if target is None:
            return
        old_text = target.text or ""
        target_has_media = (db.query(Attachment.id)
                            .filter(Attachment.message_id == target.id)
                            .first() is not None)
        if (not target_has_media and saved_kind is not None
                and media_data is not None):
            target_has_media = _save_attachment(
                db, owner, target.id, saved_kind, media_data, msg) is not None
        if is_media_placeholder(old_text) and target_has_media:
            target.text = new_text
            db.commit()
            return
        if is_media_placeholder(old_text) and new_kind is not None:
            if new_text:
                target.text = new_text
                db.commit()
            return
        if old_text == new_text:
            return
        push_old_version(db, target.id, old_text, edit_dt)
        target.text = new_text
        db.commit()
    finally:
        db.close()


def _remember_telegram_inbox_reads(user_id, positions):
    """Store monotonic Telegram inbox cursors without affecting other apps."""
    from data import db_sessions
    from data.contacts import MessengerHandle

    valid = {int(chat_id): int(max_id) for chat_id, max_id in positions.items()
             if chat_id is not None and max_id is not None}
    if not valid:
        return 0
    db = db_sessions.create_session()
    try:
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == _normalize_user_id(user_id),
                           MessengerHandle.messenger_name == "Telegram",
                           MessengerHandle.tg_chat_id.in_(valid)).all())
        changed = 0
        for handle in handles:
            value = valid[int(handle.tg_chat_id)]
            if (handle.tg_read_inbox_max_id is None
                    or value > handle.tg_read_inbox_max_id):
                handle.tg_read_inbox_max_id = value
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


async def _handle_read_inbox(update, user_id=None):
    """Apply Telegram reads made on another client to local unread badges."""
    if getattr(update, "top_msg_id", None):
        # A topic-specific cursor must not clear the whole dialog.
        return
    chat_id = None
    peer = getattr(update, "peer", None)
    if peer is not None:
        from telethon import utils
        try:
            chat_id = utils.get_peer_id(peer)
        except Exception:  # noqa: BLE001
            pass
    if chat_id is None and getattr(update, "channel_id", None) is not None:
        chat_id = -1000000000000 - int(update.channel_id)
    max_id = getattr(update, "max_id", None)
    if chat_id is None or max_id is None:
        return
    await asyncio.to_thread(
        _remember_telegram_inbox_reads,
        _normalize_user_id(user_id), {int(chat_id): int(max_id)})


async def _handle_read_outbox(update, user_id=None):
    """Отметить как прочитанные все исходящие в чате с tg_message_id <= max_id."""
    import datetime as _dt
    from data import db_sessions
    from data.contacts import MessengerHandle
    from data.users import Messages

    # peer/channel_id есть в обоих апдейтах, нормализуем к нашему tg_chat_id.
    chat_id = None
    peer = getattr(update, "peer", None)
    if peer is not None:
        from telethon import utils
        try:
            chat_id = utils.get_peer_id(peer)
        except Exception:  # noqa: BLE001
            chat_id = None
    if chat_id is None:
        ch = getattr(update, "channel_id", None)
        if ch is not None:
            chat_id = -1000000000000 - int(ch)
    max_id = getattr(update, "max_id", None)
    if chat_id is None or max_id is None:
        return

    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    try:
        handle_ids = [hid for (hid,) in db.query(MessengerHandle.id).filter(
            MessengerHandle.user_id == owner,
            MessengerHandle.messenger_name == "Telegram",
            MessengerHandle.tg_chat_id == chat_id).all()]
        if not handle_ids:
            return
        db.query(Messages).filter(
            Messages.handle_id.in_(handle_ids),
            Messages.outgoing.is_(True),
            Messages.tg_read_at.is_(None),
            Messages.tg_message_id.isnot(None),
            Messages.tg_message_id <= int(max_id),
        ).update({Messages.tg_read_at: _dt.datetime.now()},
                 synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _telegram_activity_kind(action):
    """Нормализовать MTProto SendMessage*Action без жёсткой зависимости.

    Сравнение по имени класса сохраняет совместимость с разными версиями
    Telethon: набор TL-классов менялся, а сам мост должен импортироваться и
    без установленного Telethon.
    """
    if action is None:
        return None
    return {
        "SendMessageTypingAction": "typing",
        "SendMessageRecordAudioAction": "recording_voice",
        "SendMessageRecordVideoAction": "recording_video",
        "SendMessageRecordRoundAction": "recording_video_note",
        "SendMessageUploadPhotoAction": "uploading_photo",
        "SendMessageUploadVideoAction": "uploading_video",
        "SendMessageUploadRoundAction": "uploading_video_note",
        "SendMessageUploadAudioAction": "uploading_voice",
        "SendMessageUploadDocumentAction": "uploading_file",
        "SendMessageChooseStickerAction": "choosing_sticker",
        "SendMessageChooseContactAction": "choosing_contact",
        "SendMessageGeoLocationAction": "choosing_location",
        "SendMessageGamePlayAction": "playing_game",
    }.get(action.__class__.__name__)


def is_typing(chat_id, user_id=None) -> bool:
    """True, если собеседник выполняет действие в этом чате прямо сейчас."""
    return typing_status(chat_id, user_id=user_id)["typing"]


def typing_status(chat_id, user_id=None) -> dict:
    """Живое действие с именами авторов, если Telegram их прислал."""
    try:
        chat_key = int(chat_id)
    except (TypeError, ValueError):
        return {"active": False, "typing": False, "authors": [],
                "actors": [], "kind": None}
    owner = _normalize_user_id(user_id) if user_id is not None else None
    state = (_typing.get((owner, chat_key))
             if owner is not None else None)
    if state is None:
        state = _typing.get(chat_key)
    now = time.monotonic()
    if isinstance(state, dict):
        authors = state.get("authors") or {}
        alive = []
        actors = []
        for key, info in list(authors.items()):
            if not isinstance(info, dict):
                continue
            if info.get("expires", 0) > now:
                name = (info.get("name") or "").strip()
                if name and name not in alive:
                    alive.append(name)
                    actors.append({
                        "name": name,
                        "kind": info.get("kind") or "typing",
                    })
            else:
                authors.pop(key, None)
        if alive:
            state["expires"] = max(
                info.get("expires", 0)
                for info in authors.values()
                if isinstance(info, dict)
            )
            return {"active": True, "typing": True, "authors": alive,
                    "actors": actors, "kind": actors[0]["kind"]}
        active = bool(state.get("expires", 0) > now)
        return {"active": active, "typing": active, "authors": [],
                "actors": [], "kind": "typing" if active else None}
    active = bool(state is not None and state > now)
    return {"active": active, "typing": active, "authors": [],
            "actors": [], "kind": "typing" if active else None}


def _telegram_status_presence(status):
    """Перевести Telethon UserStatus* в компактный JSON для интерфейса."""
    if status is None:
        return None
    import datetime as _dt

    kind = status.__class__.__name__
    now_utc = _dt.datetime.now(_dt.timezone.utc)

    def aware(value):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=_dt.timezone.utc)
        return value

    def seen_detail(value):
        value = aware(value)
        if value is None:
            return "Не в сети"
        local = value.astimezone()
        now_local = now_utc.astimezone(local.tzinfo)
        if local.date() == now_local.date():
            return f"Был(а) сегодня в {local:%H:%M}"
        if local.date() == (now_local - _dt.timedelta(days=1)).date():
            return f"Был(а) вчера в {local:%H:%M}"
        return f"Был(а) {local:%d.%m.%Y} в {local:%H:%M}"

    if kind == "UserStatusOnline":
        expires = aware(getattr(status, "expires", None))
        online = expires is None or expires > now_utc
        return {
            "online": online,
            "label": "В сети" if online else "Не в сети",
            "detail": "В сети" if online else "Был(а) недавно",
            "last_seen_at_iso": None,
            "online_until": expires.timestamp() if expires else None,
            "source": "telegram",
        }
    if kind == "UserStatusOffline":
        last_seen = aware(getattr(status, "was_online", None))
        return {
            "online": False,
            "label": "Не в сети",
            "detail": seen_detail(last_seen),
            "last_seen_at_iso": last_seen.isoformat() if last_seen else None,
            "online_until": None,
            "source": "telegram",
        }
    approximate = {
        "UserStatusRecently": "Был(а) недавно",
        "UserStatusLastWeek": "Был(а) на этой неделе",
        "UserStatusLastMonth": "Был(а) в этом месяце",
    }.get(kind)
    if approximate:
        return {
            "online": False,
            "label": "Не в сети",
            "detail": approximate,
            "last_seen_at_iso": None,
            "online_until": None,
            "source": "telegram",
        }
    return None


def _presence_key(user_id, chat_id):
    try:
        return _normalize_user_id(user_id), int(chat_id)
    except (TypeError, ValueError):
        return None


def _remember_presence(user_id, chat_id, status):
    key = _presence_key(user_id, chat_id)
    presence = _telegram_status_presence(status)
    if key is None or presence is None:
        return None
    with _presence_lock:
        _presence_by_user[key] = presence
    return presence


async def _refresh_presence(chat_id, user_id=None):
    owner = _normalize_user_id(user_id)
    key = _presence_key(owner, chat_id)
    try:
        client = await _get_client(owner)
        if not await client.is_user_authorized():
            return None
        entity = await client.get_entity(int(chat_id))
        return _remember_presence(owner, chat_id,
                                  getattr(entity, "status", None))
    except Exception as exc:  # noqa: BLE001
        logger.debug("Telegram presence refresh failed for user_id=%s: %s",
                     owner, exc.__class__.__name__)
        return None
    finally:
        if key is not None:
            with _presence_lock:
                _presence_refreshing.discard(key)


def request_presence_refresh(chat_id, user_id=None):
    """Запустить обновление статуса в фоне, не задерживая HTTP polling."""
    if not is_configured() or not telethon_available():
        return None
    key = _presence_key(user_id, chat_id)
    if key is None:
        return None
    now = time.monotonic()
    with _presence_lock:
        if (key in _presence_refreshing
                or now - _presence_refresh_at.get(key, 0)
                < _PRESENCE_REFRESH_INTERVAL):
            return None
        _presence_refresh_at[key] = now
        _presence_refreshing.add(key)
    _ensure_loop()
    try:
        return asyncio.run_coroutine_threadsafe(
            _refresh_presence(key[1], user_id=key[0]), _loop)
    except Exception:
        with _presence_lock:
            _presence_refreshing.discard(key)
        return None


def presence_status(chat_id, user_id=None, refresh=False):
    """Последний известный Telegram-статус без блокирующего MTProto вызова."""
    key = _presence_key(user_id, chat_id)
    if key is None:
        return None
    if refresh:
        request_presence_refresh(chat_id, user_id=user_id)
    with _presence_lock:
        cached = _presence_by_user.get(key)
        presence = dict(cached) if cached else None
    # Telegram может скрывать точный last seen и продолжать отдавать
    # UserStatusRecently, даже когда отдельно уже прислал живое действие
    # SendMessageTyping/RecordAudio/Upload*. Такое действие однозначно
    # означает, что собеседник находится онлайн прямо сейчас, поэтому на
    # короткое время оно приоритетнее приблизительного presence-кэша.
    activity = typing_status(chat_id, user_id=user_id)
    if activity.get("active", activity.get("typing", False)):
        if presence is None:
            presence = {
                "last_seen_at_iso": None,
                "source": "telegram_activity",
            }
        presence.pop("online_until", None)
        presence.update({
            "online": True,
            "label": "В сети",
            "detail": "В сети",
            "inferred_from_activity": True,
        })
        return presence
    if presence is None:
        return None
    online_until = presence.pop("online_until", None)
    if (presence.get("online") and online_until is not None
            and online_until <= time.time()):
        presence.update({
            "online": False,
            "label": "Не в сети",
            "detail": "Был(а) недавно",
        })
    return presence


def _is_muted(dialog) -> bool:
    """True, если у диалога выключены уведомления (mute_until в будущем)."""
    ns = getattr(getattr(dialog, "dialog", None), "notify_settings", None)
    return _notify_settings_muted(ns)


def _notify_settings_muted(settings) -> bool:
    """True, если notify_settings Telegram задаёт mute_until в будущем."""
    import datetime as _dt
    mute_until = getattr(settings, "mute_until", None)
    if mute_until is None:
        return False
    if isinstance(mute_until, (int, float)):
        return mute_until > time.time()
    now = _dt.datetime.now(_dt.timezone.utc)
    if mute_until.tzinfo is None:
        mute_until = mute_until.replace(tzinfo=_dt.timezone.utc)
    return mute_until > now


def _chat_id_variants(chat_id):
    try:
        from data.telegram_ids import chat_id_variants
        return {int(v) for v in chat_id_variants(chat_id)}
    except Exception:  # noqa: BLE001
        try:
            return {int(chat_id)}
        except (TypeError, ValueError):
            return set()


def _apply_telegram_mute_state(user_id, chat_id, muted):
    """Записать mute/unmute конкретного Telegram-диалога в Contact.muted."""
    ids = _chat_id_variants(chat_id)
    if not ids:
        return 0
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    changed = 0
    try:
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == owner,
                           MessengerHandle.messenger_name == "Telegram",
                           MessengerHandle.tg_chat_id.in_(list(ids)))
                   .all())
        for handle in handles:
            contact = db.query(Contact).filter(
                Contact.id == handle.contact_id,
                Contact.user_id == owner).first()
            if contact is not None and bool(contact.muted) != bool(muted):
                contact.muted = bool(muted)
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


def _apply_telegram_mute_cache(user_id, known_ids, muted_ids):
    """Синхронизировать все уже известные Telegram-контакты с кэшем mute."""
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    changed = 0
    try:
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == owner,
                           MessengerHandle.messenger_name == "Telegram",
                           MessengerHandle.tg_chat_id.isnot(None))
                   .all())
        for handle in handles:
            handle_ids = _chat_id_variants(handle.tg_chat_id)
            if not handle_ids or not (handle_ids & known_ids):
                continue
            contact = db.query(Contact).filter(
                Contact.id == handle.contact_id,
                Contact.user_id == owner).first()
            should_mute = bool(handle_ids & muted_ids)
            if contact is not None and bool(contact.muted) != should_mute:
                contact.muted = should_mute
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


def _telegram_handles_for_peer(db, owner, chat_id, allowed_types=None):
    """Найти handle peer без смешивания Telegram user/chat/channel ID."""
    try:
        exact_id = int(chat_id)
    except (TypeError, ValueError):
        return []
    from data.contacts import MessengerHandle
    # Канонический peer id уникален между user/chat/channel. Сначала ищем
    # только его: расширенные варианты (+123 ↔ -1000000000123) могут
    # совпасть у совершенно разных Telegram-сущностей.
    exact_query = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == owner,
                           MessengerHandle.messenger_name == "Telegram",
                           MessengerHandle.tg_chat_id == exact_id))
    handles = exact_query.all()
    if allowed_types:
        allowed_types = tuple(allowed_types)
        handles = [
            handle for handle in handles
            if (handle.tg_chat_type in allowed_types
                # Отрицательные canonical ID не пересекаются с PeerUser,
                # поэтому безопасны и для старых строк без сохранённого типа.
                or (handle.tg_chat_type is None and exact_id < 0))
        ]
    # Fallback нужен для старых строк, где channel_id мог сохраниться без
    # префикса -100. Он безопасен только внутри известного peer-типа.
    safe_legacy_types = tuple(
        chat_type for chat_type in (allowed_types or ())
        if chat_type != 'group')
    if not handles and safe_legacy_types:
        legacy_ids = _chat_id_variants(exact_id) - {exact_id}
        if legacy_ids:
            handles = (db.query(MessengerHandle)
                       .filter(MessengerHandle.user_id == owner,
                               MessengerHandle.messenger_name == "Telegram",
                               MessengerHandle.tg_chat_type.in_(
                                   safe_legacy_types),
                               MessengerHandle.tg_chat_id.in_(
                                   list(legacy_ids)))
                       .all())
    return handles


def _telegram_handle_is_archived(handle, archived_ids):
    """Сопоставить сохранённый handle с каноническими ID из Telegram."""
    try:
        chat_id = int(handle.tg_chat_id)
    except (TypeError, ValueError):
        return False
    chat_type = handle.tg_chat_type
    if chat_type == 'private':
        candidates = {abs(chat_id)}
    elif chat_type == 'channel':
        short_id = abs(chat_id)
        if short_id > 1_000_000_000_000:
            short_id -= 1_000_000_000_000
        candidates = {-(1_000_000_000_000 + short_id)}
    elif chat_type == 'group':
        if chat_id < 0:
            candidates = {chat_id}
        else:
            # Старые строки могли хранить без знака и basic group, и
            # megagroup. Пространство private сюда намеренно не попадает.
            candidates = {
                -chat_id,
                -(1_000_000_000_000 + chat_id),
            }
    else:
        candidates = {chat_id}
    return bool(candidates & archived_ids)


def _apply_telegram_archive_state(user_id, chat_id, archived,
                                  allowed_types=None):
    """Записать archive/unarchive конкретного Telegram-диалога в Contact."""
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    changed = 0
    try:
        handles = _telegram_handles_for_peer(
            db, owner, chat_id, allowed_types=allowed_types)
        contact_ids = {handle.contact_id for handle in handles}
        if not contact_ids:
            return 0
        all_handles = (db.query(MessengerHandle)
                       .filter(MessengerHandle.user_id == owner,
                               MessengerHandle.messenger_name == 'Telegram',
                               MessengerHandle.contact_id.in_(contact_ids),
                               MessengerHandle.tg_chat_id.isnot(None))
                       .all())
        updated_handle_ids = {handle.id for handle in handles}
        cached = _archived_chat_ids_by_user.get(owner)
        archived_ids = set(cached[1]) if cached is not None else set()
        states_by_contact = {}
        for handle in all_handles:
            handle_archived = (bool(archived)
                               if handle.id in updated_handle_ids
                               else _telegram_handle_is_archived(
                                   handle, archived_ids))
            states_by_contact.setdefault(handle.contact_id, []).append(
                handle_archived)
        contacts = (db.query(Contact)
                    .filter(Contact.user_id == owner,
                            Contact.id.in_(contact_ids))
                    .all())
        for contact in contacts:
            # Объединённый контакт скрывается только тогда, когда в архиве
            # находятся все привязанные к нему Telegram-диалоги.
            should_archive = all(states_by_contact.get(contact.id, (False,)))
            if bool(contact.archived) != should_archive:
                contact.archived = should_archive
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


def _apply_telegram_archive_snapshot(user_id, states):
    """Применить полный Telegram-снимок одним запросом и транзакцией."""
    if not states:
        return 0
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    changed = 0
    try:
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == owner,
                           MessengerHandle.messenger_name == 'Telegram',
                           MessengerHandle.tg_chat_id.isnot(None))
                   .all())
        by_exact = {}
        for handle in handles:
            by_exact.setdefault(int(handle.tg_chat_id), []).append(handle)

        handle_states = {}
        affected_contact_ids = set()
        for chat_id, archived, allowed_types in states:
            try:
                exact_id = int(chat_id)
            except (TypeError, ValueError):
                continue
            allowed_types = tuple(allowed_types or ())
            matched = [
                handle for handle in by_exact.get(exact_id, ())
                if (not allowed_types
                    or handle.tg_chat_type in allowed_types
                    or (handle.tg_chat_type is None and exact_id < 0))
            ]
            safe_legacy_types = tuple(
                chat_type for chat_type in allowed_types
                if chat_type != 'group')
            if not matched and safe_legacy_types:
                legacy_ids = _chat_id_variants(exact_id) - {exact_id}
                matched = [
                    handle for handle in handles
                    if handle.tg_chat_type in safe_legacy_types
                    and int(handle.tg_chat_id) in legacy_ids
                ]
            for handle in matched:
                handle_states[handle.id] = bool(archived)
                affected_contact_ids.add(handle.contact_id)

        if affected_contact_ids:
            contacts = (db.query(Contact)
                        .filter(Contact.user_id == owner,
                                Contact.id.in_(list(affected_contact_ids)))
                        .all())
        else:
            contacts = []
        handles_by_contact = {}
        for handle in handles:
            if handle.contact_id in affected_contact_ids:
                handles_by_contact.setdefault(handle.contact_id, []).append(
                    handle)
        for contact in contacts:
            # Объединённый контакт остаётся в основном списке, пока хотя бы
            # один из его Telegram-диалогов не архивирован. Отсутствующий в
            # частичном recent-снимке handle считается активным: так catch-up
            # не может самопроизвольно скрыть контакт.
            should_archive = all(
                handle_states.get(handle.id, False)
                for handle in handles_by_contact.get(contact.id, ()))
            if bool(contact.archived) != should_archive:
                contact.archived = should_archive
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


def _apply_telegram_forum_state(user_id, chat_id, is_forum,
                                allowed_types=None):
    """Сохранить тип форума из уже загруженной Telegram-сущности."""
    import datetime as _dt
    from data import db_sessions
    owner = _normalize_user_id(user_id)
    db = db_sessions.create_session()
    changed = 0
    try:
        handles = _telegram_handles_for_peer(
            db, owner, chat_id, allowed_types=allowed_types)
        checked_at = _dt.datetime.now()
        for handle in handles:
            if bool(handle.tg_is_forum) != bool(is_forum):
                handle.tg_is_forum = bool(is_forum)
                changed += 1
            if handle.tg_forum_checked_at is None:
                handle.tg_forum_checked_at = checked_at
                changed += 1
        if changed:
            db.commit()
        return changed
    finally:
        db.close()


def _set_cached_mute_state(user_id, chat_id, muted):
    owner = _normalize_user_id(user_id)
    ids = _chat_id_variants(chat_id)
    if not ids:
        return
    cached = _muted_chat_ids_by_user.get(owner)
    muted_ids = set(cached[1]) if cached is not None else set()
    if muted:
        muted_ids.update(ids)
    else:
        muted_ids.difference_update(ids)
    _muted_chat_ids_by_user[owner] = (time.monotonic(), muted_ids)


def _set_cached_archive_state(user_id, chat_id, archived):
    owner = _normalize_user_id(user_id)
    try:
        exact_id = int(chat_id)
    except (TypeError, ValueError):
        return
    cached = _archived_chat_ids_by_user.get(owner)
    archived_ids = set(cached[1]) if cached is not None else set()
    if archived:
        archived_ids.add(exact_id)
    else:
        archived_ids.discard(exact_id)
    _archived_chat_ids_by_user[owner] = (time.monotonic(), archived_ids)


async def _refresh_mute_cache(user_id=None, client=None):
    """Возвращает множество chat_id, где в Telegram выключен звук."""
    owner = _normalize_user_id(user_id)
    if client is None:
        client = _clients.get(owner)
    if client is None:
        return set()
    known_ids = set()
    muted_ids = set()
    async for d in client.iter_dialogs():
        try:
            dialog_ids = _chat_id_variants(int(d.id))
        except (TypeError, ValueError):
            continue
        known_ids.update(dialog_ids)
        if _is_muted(d):
            muted_ids.update(dialog_ids)
    _muted_chat_ids_by_user[owner] = (time.monotonic(), muted_ids)
    _apply_telegram_mute_cache(owner, known_ids, muted_ids)
    return muted_ids


async def _chat_muted_by_telegram(chat_id, user_id=None, client=None):
    """Best effort: знает ли Telegram, что в диалоге выключен звук."""
    if not _skip_muted():
        return None
    owner = _normalize_user_id(user_id)
    now = time.monotonic()
    cached = _muted_chat_ids_by_user.get(owner)
    if cached is None or now - cached[0] > _MUTE_CACHE_TTL:
        try:
            ids = await _refresh_mute_cache(owner, client)
        except Exception:  # noqa: BLE001
            return None
    else:
        ids = cached[1]
    variants = _chat_id_variants(chat_id)
    if not variants:
        return None
    return bool(variants & ids)


def _notify_peer_chat_id(peer):
    """Достать обычный chat_id из NotifyPeer, который прислал Telegram."""
    inner = getattr(peer, "peer", None)
    if inner is None:
        return None
    try:
        from telethon import utils
        return int(utils.get_peer_id(inner))
    except Exception:  # noqa: BLE001
        for attr in ("user_id", "chat_id", "channel_id"):
            value = getattr(inner, attr, None)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
    return None


async def _handle_notify_settings_update(update, user_id=None):
    """Telegram сообщил, что у диалога поменялись настройки уведомлений."""
    if not _skip_muted():
        return
    chat_id = _notify_peer_chat_id(getattr(update, "peer", None))
    if chat_id is None:
        return
    muted = _notify_settings_muted(getattr(update, "notify_settings", None))
    _set_cached_mute_state(user_id, chat_id, muted)
    _apply_telegram_mute_state(user_id, chat_id, muted)


async def _handle_folder_peers_update(update, user_id=None):
    """Telegram сообщил, что диалог переместили в/из архива."""
    if not _skip_archived():
        return
    folder_peers = getattr(update, "folder_peers", None) or []
    for folder_peer in folder_peers:
        peer = getattr(folder_peer, "peer", None)
        chat_id = None
        try:
            from telethon import utils
            chat_id = int(utils.get_peer_id(peer))
        except Exception:  # noqa: BLE001
            for attr in ("user_id", "chat_id", "channel_id"):
                value = getattr(peer, attr, None)
                if value is None:
                    continue
                try:
                    chat_id = int(value)
                    break
                except (TypeError, ValueError):
                    continue
        if chat_id is None:
            continue
        archived = int(getattr(folder_peer, "folder_id", 0) or 0) == 1
        _set_cached_archive_state(user_id, chat_id, archived)
        _apply_telegram_archive_state(
            user_id, chat_id, archived,
            allowed_types=_archive_handle_types_for_peer(peer))


_DIALOG_FILTER_FLAGS = (
    "contacts", "non_contacts", "groups", "broadcasts", "bots",
    "exclude_muted", "exclude_read", "exclude_archived",
    "title_noanimate",
)


def _dialog_folder_title(value):
    title = getattr(value, "text", value)
    return str(title or "").strip()


def _dialog_folder_peer_id(peer):
    try:
        from telethon import utils
        return int(utils.get_peer_id(peer))
    except Exception:  # noqa: BLE001
        for attr in ("user_id", "chat_id", "channel_id"):
            value = getattr(peer, attr, None)
            if value is None:
                continue
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            name = peer.__class__.__name__.lower()
            if "channel" in name:
                return -(1_000_000_000_000 + abs(value))
            if "chat" in name:
                return -abs(value)
            return abs(value)
    return None


def _dialog_folder_peer_ids(peers):
    result = []
    for peer in peers or ():
        peer_id = _dialog_folder_peer_id(peer)
        if peer_id is not None and peer_id not in result:
            result.append(peer_id)
    return result


def _normalize_dialog_folder(remote_filter):
    kind = ("chatlist" if remote_filter.__class__.__name__
            == "DialogFilterChatlist" else "regular")
    data = {
        "remote_id": int(getattr(remote_filter, "id", 0) or 0),
        "kind": kind,
        "title": _dialog_folder_title(
            getattr(remote_filter, "title", "")),
        "icon": getattr(remote_filter, "emoticon", None),
        "color": getattr(remote_filter, "color", None),
        "pinned_peer_ids": _dialog_folder_peer_ids(
            getattr(remote_filter, "pinned_peers", ())),
        "include_peer_ids": _dialog_folder_peer_ids(
            getattr(remote_filter, "include_peers", ())),
        "exclude_peer_ids": _dialog_folder_peer_ids(
            getattr(remote_filter, "exclude_peers", ())),
    }
    for field in _DIALOG_FILTER_FLAGS:
        data[field] = bool(getattr(remote_filter, field, False))
    return data


def _dialog_matches_folder(dialog, remote_filter, *, pinned_ids=None,
                           include_ids=None, exclude_ids=None):
    """Apply Telegram's dialog-filter rules to one already loaded dialog.

    Explicit include/pin entries stay visible despite mute/read/archive
    exclusions; an explicit exclude entry wins over everything.  This is the
    same useful precedence Telegram exposes in its folder editor.
    """
    try:
        dialog_id = int(dialog.id)
    except (TypeError, ValueError, AttributeError):
        return False
    pinned_ids = set(
        _dialog_folder_peer_ids(getattr(remote_filter, "pinned_peers", ()))
        if pinned_ids is None else pinned_ids)
    include_ids = set(
        _dialog_folder_peer_ids(getattr(remote_filter, "include_peers", ()))
        if include_ids is None else include_ids)
    exclude_ids = set(
        _dialog_folder_peer_ids(getattr(remote_filter, "exclude_peers", ()))
        if exclude_ids is None else exclude_ids)
    if dialog_id in exclude_ids:
        return False
    if dialog_id in pinned_ids or dialog_id in include_ids:
        return True
    if remote_filter.__class__.__name__ == "DialogFilterChatlist":
        return False

    entity = getattr(dialog, "entity", None)
    is_bot = bool(getattr(entity, "bot", False))
    is_user = bool(getattr(dialog, "is_user", False))
    is_group = bool(getattr(dialog, "is_group", False))
    is_channel = bool(getattr(dialog, "is_channel", False))
    category_match = False
    if is_group:
        category_match = bool(getattr(remote_filter, "groups", False))
    elif is_channel:
        category_match = bool(getattr(remote_filter, "broadcasts", False))
    elif is_user or entity is not None:
        if is_bot:
            category_match = bool(getattr(remote_filter, "bots", False))
        elif bool(getattr(entity, "contact", False)):
            category_match = bool(getattr(remote_filter, "contacts", False))
        else:
            category_match = bool(
                getattr(remote_filter, "non_contacts", False))
    if not category_match:
        return False
    if (bool(getattr(remote_filter, "exclude_muted", False))
            and _is_muted(dialog)):
        return False
    if bool(getattr(remote_filter, "exclude_read", False)):
        unread = int(getattr(dialog, "unread_count", 0) or 0)
        unread_mark = bool(getattr(
            getattr(dialog, "dialog", None), "unread_mark", False))
        if unread <= 0 and not unread_mark:
            return False
    if (bool(getattr(remote_filter, "exclude_archived", False))
            and int(getattr(dialog, "folder_id", 0) or 0) == 1):
        return False
    return True


async def _get_dialog_filters(client):
    from telethon.tl import functions
    response = await client(functions.messages.GetDialogFiltersRequest())
    if isinstance(response, (list, tuple)):
        return list(response)
    return list(getattr(response, "filters", ()) or ())


async def _get_existing_handle_dialogs(owner, client):
    """Fetch dialog metadata only for Telegram handles already in our DB.

    ``iter_dialogs(limit=None)`` may walk hundreds of pages and take minutes.
    Folder materialization only needs locally known chats, so use the bounded
    ``GetPeerDialogs`` request in small batches and never import history or
    create new contacts as a side effect.
    """
    from types import SimpleNamespace

    from telethon import utils
    from telethon.tl import functions, types

    from data import db_sessions
    from data.contacts import MessengerHandle

    db = db_sessions.create_session()
    try:
        chat_ids = [int(value) for (value,) in (
            db.query(MessengerHandle.tg_chat_id)
            .filter(MessengerHandle.user_id == owner,
                    MessengerHandle.messenger_name == "Telegram",
                    MessengerHandle.tg_chat_id.isnot(None))
            .distinct().all())]
    finally:
        db.close()
    input_peers = []
    for chat_id in chat_ids:
        try:
            input_peers.append(await client.get_input_entity(chat_id))
        except Exception:  # noqa: BLE001
            # A deleted/inaccessible dialog remains in the normalized filter
            # JSON, but cannot participate in the visible local membership.
            continue
    dialogs = []
    for offset in range(0, len(input_peers), 100):
        batch = input_peers[offset:offset + 100]
        response = await client(functions.messages.GetPeerDialogsRequest(
            peers=[types.InputDialogPeer(peer=peer) for peer in batch]))
        entities = {}
        for entity in (list(getattr(response, "users", ()) or ())
                       + list(getattr(response, "chats", ()) or ())):
            try:
                entities[int(utils.get_peer_id(entity))] = entity
            except Exception:  # noqa: BLE001
                continue
        for raw_dialog in getattr(response, "dialogs", ()) or ():
            try:
                dialog_id = int(utils.get_peer_id(raw_dialog.peer))
            except Exception:  # noqa: BLE001
                continue
            entity = entities.get(dialog_id)
            class_name = entity.__class__.__name__ if entity is not None else ""
            is_user = class_name in {"User", "UserEmpty"}
            is_group = (class_name in {"Chat", "ChatForbidden"}
                        or bool(getattr(entity, "megagroup", False))
                        or bool(getattr(entity, "gigagroup", False)))
            is_channel = class_name in {"Channel", "ChannelForbidden"}
            dialogs.append(SimpleNamespace(
                id=dialog_id,
                entity=entity,
                is_user=is_user,
                is_group=is_group,
                is_channel=is_channel,
                folder_id=getattr(raw_dialog, "folder_id", None),
                unread_count=getattr(raw_dialog, "unread_count", 0),
                dialog=raw_dialog,
            ))
    return dialogs


def _folder_handle_maps(handles):
    exact = {}
    variants = {}
    for handle in handles:
        if handle.tg_chat_id is None:
            continue
        try:
            chat_id = int(handle.tg_chat_id)
        except (TypeError, ValueError):
            continue
        exact.setdefault(chat_id, []).append(handle)
        for variant in _chat_id_variants(chat_id):
            variants.setdefault(variant, []).append(handle)
    return exact, variants


def _folder_handles_for_peer(peer_id, dialog_type, exact, variants):
    candidates = list(exact.get(peer_id, ()))
    if not candidates:
        candidates = list(variants.get(peer_id, ()))
    if not dialog_type:
        return candidates
    typed = [handle for handle in candidates
             if not handle.tg_chat_type
             or handle.tg_chat_type == dialog_type]
    return typed or candidates


def _write_dialog_folder_snapshot(owner, filters, dialogs):
    """Persist a fully fetched Telegram snapshot in one short transaction."""
    import datetime as _dt

    from data import db_sessions
    from data.chat_folders import ChatFolder, ChatFolderMember
    from data.contacts import MessengerHandle

    normalized = []
    for position, remote_filter in enumerate(filters):
        remote_id = getattr(remote_filter, "id", None)
        if remote_id is None:  # DialogFilterDefault ("All chats")
            continue
        definition = _normalize_dialog_folder(remote_filter)
        if not definition["remote_id"]:
            continue
        normalized.append((position, remote_filter, definition))

    db = db_sessions.create_session()
    try:
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.user_id == owner,
                           MessengerHandle.messenger_name == "Telegram",
                           MessengerHandle.tg_chat_id.isnot(None))
                   .all())
        exact, variants = _folder_handle_maps(handles)
        existing = (db.query(ChatFolder)
                    .filter(ChatFolder.user_id == owner,
                            ChatFolder.messenger_name == "Telegram",
                            ChatFolder.source == "telegram")
                    .all())
        by_remote = {int(folder.remote_id): folder for folder in existing
                     if folder.remote_id is not None}
        seen_remote_ids = set()
        now = _dt.datetime.now()

        for position, remote_filter, definition in normalized:
            remote_id = definition["remote_id"]
            seen_remote_ids.add(remote_id)
            folder = by_remote.get(remote_id)
            is_new = folder is None
            if folder is None:
                folder = ChatFolder(
                    user_id=owner, messenger_name="Telegram",
                    source="telegram", remote_id=remote_id)
                db.add(folder)
                by_remote[remote_id] = folder
            folder.remote_kind = definition["kind"]
            folder.title = definition["title"] or "Telegram"
            folder.icon = definition["icon"]
            folder.color = definition["color"]
            folder.position = position
            folder.read_only = definition["kind"] == "chatlist"
            folder.definition_json = json.dumps(
                definition, ensure_ascii=False, sort_keys=True)
            folder.synced_at = now
            if is_new:
                db.flush()

            desired = {}
            pinned_ids = set(definition["pinned_peer_ids"])
            explicit_ids = pinned_ids | set(definition["include_peer_ids"])
            seen_dialog_ids = set()
            for dialog_position, dialog in enumerate(dialogs):
                try:
                    dialog_id = int(dialog.id)
                except (TypeError, ValueError, AttributeError):
                    continue
                seen_dialog_ids.add(dialog_id)
                if not _dialog_matches_folder(dialog, remote_filter):
                    continue
                dialog_type = _chat_type_from_entity(
                    getattr(dialog, "entity", None))
                for handle in _folder_handles_for_peer(
                        dialog_id, dialog_type, exact, variants):
                    desired[handle.id] = {
                        "position": dialog_position,
                        "pinned": dialog_id in pinned_ids,
                        "membership_source": (
                            "explicit" if dialog_id in explicit_ids
                            else "rule"),
                    }
            # Keep explicit peers visible even if Telegram did not return a
            # Dialog wrapper (for example, a temporarily inaccessible chat).
            trailing_position = len(dialogs)
            for peer_id in explicit_ids - seen_dialog_ids:
                for handle in _folder_handles_for_peer(
                        peer_id, None, exact, variants):
                    desired.setdefault(handle.id, {
                        "position": trailing_position,
                        "pinned": peer_id in pinned_ids,
                        "membership_source": "explicit",
                    })
                    trailing_position += 1

            current = {member.handle_id: member
                       for member in list(folder.members)}
            for handle_id, member in current.items():
                if handle_id not in desired:
                    db.delete(member)
            for handle_id, values in desired.items():
                member = current.get(handle_id)
                if member is None:
                    member = ChatFolderMember(
                        folder_id=folder.id, handle_id=handle_id)
                    db.add(member)
                member.position = values["position"]
                member.pinned = values["pinned"]
                member.membership_source = values["membership_source"]

        stale = [folder for folder in existing
                 if int(folder.remote_id or 0) not in seen_remote_ids]
        for folder in stale:
            # Explicit delete keeps old SQLite databases safe even if foreign
            # key enforcement was disabled when they were created.
            db.query(ChatFolderMember).filter(
                ChatFolderMember.folder_id == folder.id).delete(
                    synchronize_session=False)
            db.delete(folder)
        db.commit()
        return len(normalized)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _dialog_folder_shared_path(owner, suffix):
    root = os.path.join(os.getcwd(), "db")
    os.makedirs(root, exist_ok=True)
    return os.path.join(root, f".telegram-folders-{int(owner)}.{suffix}")


@contextmanager
def _dialog_folder_process_lock(owner):
    """Serialize Telegram folder refreshes across uWSGI workers.

    The lock is non-blocking because this code runs on the shared Telegram
    event loop.  A caller that cannot acquire it retries asynchronously.
    Windows tests only need the per-process asyncio lock above.
    """
    if os.name == "nt":
        yield True
        return
    try:
        import fcntl
    except ImportError:
        yield True
        return
    lock_file = open(_dialog_folder_shared_path(owner, "lock"), "a+b")
    acquired = False
    try:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            yield False
            return
        yield True
    finally:
        if acquired:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        lock_file.close()


@asynccontextmanager
async def _dialog_folder_process_guard(owner):
    """Wait asynchronously for the folder lock shared by all WSGI workers."""
    for _attempt in range(40):
        with _dialog_folder_process_lock(owner) as acquired:
            if acquired:
                yield
                return
        await asyncio.sleep(0.5)
    raise TelegramFolderError(
        "telegram_sync_busy",
        "Папки Telegram уже обновляются. Попробуйте ещё раз чуть позже.")


def _dialog_folder_process_busy(owner):
    """Report a refresh running in another WSGI process without waiting."""
    if os.name == "nt":
        return False
    with _dialog_folder_process_lock(owner) as acquired:
        return not acquired


def _serialize_dialog_folder_process(operation):
    """Serialize refresh and mutations across all AlwaysData workers."""
    operation_signature = inspect.signature(operation)

    async def serialized(*args, **kwargs):
        bound = operation_signature.bind_partial(*args, **kwargs)
        user_id = bound.arguments.get("user_id")
        owner = _normalize_user_id(user_id)
        async with _dialog_folder_process_guard(owner):
            return await operation(*args, **kwargs)
    return serialized


def _shared_dialog_folder_refresh_is_recent(owner, interval=60):
    if os.name == "nt":
        return (time.monotonic()
                - _dialog_folder_refresh_at.get(owner, 0) < interval)
    try:
        age = time.time() - os.path.getmtime(
            _dialog_folder_shared_path(owner, "stamp"))
    except OSError:
        return False
    return 0 <= age < interval


def _mark_shared_dialog_folder_refresh(owner):
    _dialog_folder_refresh_at[owner] = time.monotonic()
    if os.name == "nt":
        return
    path = _dialog_folder_shared_path(owner, "stamp")
    with open(path, "ab"):
        pass
    os.utime(path, None)


@_serialize_dialog_folder_process
async def _refresh_dialog_folders(user_id=None, client=None, force=False):
    owner = _normalize_user_id(user_id)
    async with _dialog_folder_lock_for(owner):
        # Another worker may have completed while this coroutine waited for
        # the process-shared lock.
        if not force and _shared_dialog_folder_refresh_is_recent(owner):
            return 0
        if client is None:
            client = await _get_client(owner)
        if not await client.is_user_authorized():
            raise TelegramFolderError(
                "telegram_not_authorized", "Telegram не авторизован")
        filters = await _get_dialog_filters(client)
        dialogs = await _get_existing_handle_dialogs(owner, client)
        # Snapshot persistence may wait on SQLite/NFS.  Keep that work away
        # from Telethon's event loop so incoming messages and typing events
        # continue to be handled while the short transaction completes.
        result = await asyncio.to_thread(
            _write_dialog_folder_snapshot, owner, filters, dialogs)
        _mark_shared_dialog_folder_refresh(owner)
        return result


def _validated_dialog_folder_title(title):
    title = str(title or "").strip()
    if not title:
        raise TelegramFolderError(
            "invalid_title", "Введите название папки")
    if len(title) > 12:
        raise TelegramFolderError(
            "invalid_title", "Название папки Telegram — не более 12 символов")
    return title


def _remote_filter_by_id(filters, remote_id):
    remote_id = int(remote_id)
    for remote_filter in filters:
        if int(getattr(remote_filter, "id", 0) or 0) == remote_id:
            return remote_filter
    raise TelegramFolderError("folder_not_found", "Папка Telegram не найдена")


async def _resolve_input_peers(client, chat_ids, known_peers=()):
    peer_by_id = {}
    for peer in known_peers or ():
        peer_id = _dialog_folder_peer_id(peer)
        if peer_id is not None:
            peer_by_id[peer_id] = peer
    result = []
    for raw_id in chat_ids:
        chat_id = int(raw_id)
        peer = peer_by_id.get(chat_id)
        if peer is None:
            peer = await client.get_input_entity(chat_id)
        if _dialog_folder_peer_id(peer) not in {
                _dialog_folder_peer_id(item) for item in result}:
            result.append(peer)
    return result


def _remote_filter_has_inclusion(remote_filter):
    if (getattr(remote_filter, "pinned_peers", None)
            or getattr(remote_filter, "include_peers", None)):
        return True
    return any(bool(getattr(remote_filter, field, False)) for field in (
        "contacts", "non_contacts", "groups", "broadcasts", "bots"))


@_serialize_dialog_folder_process
async def _create_dialog_folder(title, chat_ids, user_id=None):
    from telethon.tl import functions, types

    owner = _normalize_user_id(user_id)
    async with _dialog_folder_lock_for(owner):
        client = await _get_client(owner)
        if not await client.is_user_authorized():
            raise TelegramFolderError(
                "telegram_not_authorized", "Telegram не авторизован")
        title = _validated_dialog_folder_title(title)
        chat_ids = list(dict.fromkeys(int(value) for value in chat_ids))
        if not chat_ids:
            raise TelegramFolderError(
                "folder_requires_chats",
                "Добавьте хотя бы один чат в папку Telegram")
        filters = await _get_dialog_filters(client)
        used_ids = {int(getattr(item, "id", 0) or 0) for item in filters}
        remote_id = next((value for value in range(2, 256)
                          if value not in used_ids), None)
        if remote_id is None:
            raise TelegramFolderError(
                "folder_limit", "Достигнут лимит папок Telegram")
        peers = await _resolve_input_peers(client, chat_ids)
        remote_filter = types.DialogFilter(
            id=remote_id,
            title=types.TextWithEntities(text=title, entities=[]),
            pinned_peers=[], include_peers=peers, exclude_peers=[])
        await client(functions.messages.UpdateDialogFilterRequest(
            id=remote_id, filter=remote_filter))
        # We already own the lock, so refresh inline instead of reacquiring it.
        fresh_filters = await _get_dialog_filters(client)
        dialogs = await _get_existing_handle_dialogs(owner, client)
        await asyncio.to_thread(
            _write_dialog_folder_snapshot, owner, fresh_filters, dialogs)
        _mark_shared_dialog_folder_refresh(owner)
        return remote_id


@_serialize_dialog_folder_process
async def _update_dialog_folder(remote_id, *, title=None,
                                member_chat_ids=None, known_chat_ids=None,
                                user_id=None):
    from telethon.tl import functions, types

    owner = _normalize_user_id(user_id)
    async with _dialog_folder_lock_for(owner):
        client = await _get_client(owner)
        if not await client.is_user_authorized():
            raise TelegramFolderError(
                "telegram_not_authorized", "Telegram не авторизован")
        filters = await _get_dialog_filters(client)
        remote_filter = _remote_filter_by_id(filters, remote_id)
        if remote_filter.__class__.__name__ == "DialogFilterChatlist":
            raise TelegramFolderError(
                "folder_read_only",
                "Общая папка Telegram пока доступна только для просмотра")
        if title is not None:
            title = _validated_dialog_folder_title(title)
            remote_filter.title = types.TextWithEntities(
                text=title, entities=[])

        if member_chat_ids is not None:
            desired_ids = set(int(value) for value in member_chat_ids)
            known_ids = set(int(value) for value in (
                known_chat_ids if known_chat_ids is not None
                else member_chat_ids))
            all_existing_peers = list(
                getattr(remote_filter, "pinned_peers", ()) or ()) + list(
                getattr(remote_filter, "include_peers", ()) or ()) + list(
                getattr(remote_filter, "exclude_peers", ()) or ())

            def peer_matches(peer, values):
                peer_id = _dialog_folder_peer_id(peer)
                if peer_id is None:
                    return False
                variants_for_peer = _chat_id_variants(peer_id)
                return any(variants_for_peer & _chat_id_variants(value)
                           for value in values)

            def is_known(peer):
                return peer_matches(peer, known_ids)

            # Preserve remote peers not represented by a local handle.  The
            # web editor can only authoritatively replace its visible scope.
            pinned_peers = [peer for peer in
                            (getattr(remote_filter, "pinned_peers", ()) or ())
                            if (not is_known(peer)
                                or peer_matches(peer, desired_ids))]
            include_peers = [peer for peer in
                             (getattr(remote_filter, "include_peers", ()) or ())
                             if (not is_known(peer)
                                 or peer_matches(peer, desired_ids))]
            exclude_peers = [peer for peer in
                             (getattr(remote_filter, "exclude_peers", ()) or ())
                             if not is_known(peer)]
            already_included = set(_dialog_folder_peer_ids(
                pinned_peers + include_peers))
            missing_desired = [chat_id for chat_id in sorted(desired_ids)
                               if not any(
                                   _chat_id_variants(chat_id)
                                   & _chat_id_variants(included_id)
                                   for included_id in already_included)]
            include_peers.extend(await _resolve_input_peers(
                client, missing_desired, all_existing_peers))

            # If a deselected local chat is included by a dynamic rule, add a
            # Telegram exclusion.  Do not grow exclude_peers for chats which
            # already fail all dynamic rules.
            dialogs = await _get_existing_handle_dialogs(owner, client)
            dialogs_by_variant = {}
            for dialog in dialogs:
                try:
                    dialog_id = int(dialog.id)
                except (TypeError, ValueError, AttributeError):
                    continue
                for variant in _chat_id_variants(dialog_id):
                    dialogs_by_variant.setdefault(variant, dialog)
            base_pinned_ids = set(_dialog_folder_peer_ids(pinned_peers))
            base_include_ids = set(_dialog_folder_peer_ids(include_peers))
            base_exclude_ids = set(_dialog_folder_peer_ids(exclude_peers))
            excluded_ids = known_ids - desired_ids
            to_exclude = []
            for chat_id in sorted(excluded_ids):
                dialog = next((dialogs_by_variant.get(variant)
                               for variant in _chat_id_variants(chat_id)
                               if dialogs_by_variant.get(variant) is not None),
                              None)
                if dialog is not None and _dialog_matches_folder(
                        dialog, remote_filter,
                        pinned_ids=base_pinned_ids,
                        include_ids=base_include_ids,
                        exclude_ids=base_exclude_ids):
                    to_exclude.append(chat_id)
            exclude_peers.extend(await _resolve_input_peers(
                client, to_exclude, all_existing_peers))
            remote_filter.pinned_peers = pinned_peers
            remote_filter.include_peers = include_peers
            remote_filter.exclude_peers = exclude_peers

        if not _remote_filter_has_inclusion(remote_filter):
            raise TelegramFolderError(
                "folder_requires_chats",
                "В папке Telegram должен остаться хотя бы один чат или тип чатов")
        await client(functions.messages.UpdateDialogFilterRequest(
            id=int(remote_id), filter=remote_filter))
        fresh_filters = await _get_dialog_filters(client)
        dialogs = await _get_existing_handle_dialogs(owner, client)
        await asyncio.to_thread(
            _write_dialog_folder_snapshot, owner, fresh_filters, dialogs)
        _mark_shared_dialog_folder_refresh(owner)


@_serialize_dialog_folder_process
async def _set_dialog_folder_membership(remote_id, chat_ids, *, included,
                                        user_id=None):
    """Incrementally change selected peers in one fresh Telegram filter.

    This intentionally does not accept the web UI's cached full membership:
    another Telegram client may have edited the folder since that snapshot.
    Only the requested peers are changed; every unrelated peer and filter flag
    is left exactly as returned by Telegram under the shared mutation guard.
    """
    from telethon.tl import functions

    owner = _normalize_user_id(user_id)
    async with _dialog_folder_lock_for(owner):
        client = await _get_client(owner)
        if not await client.is_user_authorized():
            raise TelegramFolderError(
                "telegram_not_authorized", "Telegram не авторизован")

        target_ids = tuple(dict.fromkeys(int(value) for value in chat_ids))
        if not target_ids:
            raise TelegramFolderError(
                "invalid_member_handles",
                "У контакта нет чата Telegram")

        # Always merge into a just-fetched filter.  The database snapshot is
        # display/cache state and must never be the source for this mutation.
        filters = await _get_dialog_filters(client)
        remote_filter = _remote_filter_by_id(filters, remote_id)
        if remote_filter.__class__.__name__ == "DialogFilterChatlist":
            raise TelegramFolderError(
                "folder_read_only",
                "Общая папка Telegram пока доступна только для просмотра")

        pinned_peers = list(
            getattr(remote_filter, "pinned_peers", ()) or ())
        include_peers = list(
            getattr(remote_filter, "include_peers", ()) or ())
        exclude_peers = list(
            getattr(remote_filter, "exclude_peers", ()) or ())
        all_existing_peers = pinned_peers + include_peers + exclude_peers
        target_peers = await _resolve_input_peers(
            client, target_ids, all_existing_peers)
        # Compare resolved, type-aware peer ids exactly.  User(42), Chat(42)
        # and Channel(42) are distinct Telegram peers even though their bare
        # numeric part is the same.
        target_peer_ids = set(_dialog_folder_peer_ids(target_peers))

        def is_target(peer):
            peer_id = _dialog_folder_peer_id(peer)
            return peer_id is not None and peer_id in target_peer_ids

        def append_missing(peers, additions):
            result = list(peers)
            represented = set(_dialog_folder_peer_ids(result))
            for peer in additions:
                peer_id = _dialog_folder_peer_id(peer)
                if peer_id is not None and peer_id in represented:
                    continue
                result.append(peer)
                if peer_id is not None:
                    represented.add(peer_id)
            return result

        if included:
            # An explicit include wins over a rule/exclusion.  Keep an
            # existing pin, but also put the peer in include_peers so the
            # requested membership remains explicit if it is later unpinned.
            exclude_peers = [peer for peer in exclude_peers
                             if not is_target(peer)]
            include_peers = append_missing(include_peers, target_peers)
        else:
            pinned_peers = [peer for peer in pinned_peers
                            if not is_target(peer)]
            include_peers = [peer for peer in include_peers
                             if not is_target(peer)]
            # Excluding the peer unconditionally is safe and prevents broad
            # dynamic rules (contacts/groups/etc.) from immediately adding it
            # back after its explicit include or pin is removed.
            exclude_peers = append_missing(exclude_peers, target_peers)

        remote_filter.pinned_peers = pinned_peers
        remote_filter.include_peers = include_peers
        remote_filter.exclude_peers = exclude_peers
        if not _remote_filter_has_inclusion(remote_filter):
            raise TelegramFolderError(
                "folder_requires_chats",
                "В папке Telegram должен остаться хотя бы один чат или тип чатов")

        await client(functions.messages.UpdateDialogFilterRequest(
            id=int(remote_id), filter=remote_filter))
        fresh_filters = await _get_dialog_filters(client)
        dialogs = await _get_existing_handle_dialogs(owner, client)
        await asyncio.to_thread(
            _write_dialog_folder_snapshot, owner, fresh_filters, dialogs)
        _mark_shared_dialog_folder_refresh(owner)


@_serialize_dialog_folder_process
async def _delete_dialog_folder(remote_id, user_id=None):
    from telethon.tl import functions

    owner = _normalize_user_id(user_id)
    async with _dialog_folder_lock_for(owner):
        client = await _get_client(owner)
        if not await client.is_user_authorized():
            raise TelegramFolderError(
                "telegram_not_authorized", "Telegram не авторизован")
        filters = await _get_dialog_filters(client)
        remote_filter = _remote_filter_by_id(filters, remote_id)
        if remote_filter.__class__.__name__ == "DialogFilterChatlist":
            raise TelegramFolderError(
                "folder_read_only",
                "Общую папку Telegram нужно покинуть через Telegram")
        await client(functions.messages.UpdateDialogFilterRequest(
            id=int(remote_id), filter=None))
        fresh_filters = await _get_dialog_filters(client)
        dialogs = await _get_existing_handle_dialogs(owner, client)
        await asyncio.to_thread(
            _write_dialog_folder_snapshot, owner, fresh_filters, dialogs)
        _mark_shared_dialog_folder_refresh(owner)


def _call_dialog_folder(coro, timeout=60):
    if not is_configured() or not telethon_available():
        coro.close()
        raise TelegramFolderError(
            "telegram_unavailable", "Telegram-мост не настроен")
    try:
        return _call(coro, timeout=timeout)
    except TelegramFolderError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Telegram folder operation failed")
        raise TelegramFolderError(
            "telegram_unavailable",
            "Не удалось изменить папку Telegram. Попробуйте позже.") from exc


def refresh_dialog_folders(user_id=None):
    return _call_dialog_folder(
        _refresh_dialog_folders(user_id=user_id), timeout=120)


async def _safe_refresh_dialog_folders(user_id=None, force=False):
    owner = _normalize_user_id(user_id)
    _dialog_folder_refresh_errors.pop(owner, None)
    try:
        return await _refresh_dialog_folders(
            user_id=owner, force=force)
    except TelegramFolderError as exc:
        _dialog_folder_refresh_errors[owner] = {
            "code": exc.code,
            "detail": exc.detail,
            "at": time.monotonic(),
        }
        return None
    except Exception:  # noqa: BLE001
        logger.exception(
            "Telegram folder background refresh failed for user_id=%s",
            owner)
        _dialog_folder_refresh_errors[owner] = {
            "code": "telegram_unavailable",
            "detail": "Не удалось обновить папки Telegram. Попробуйте позже.",
            "at": time.monotonic(),
        }
        return None


def queue_dialog_folder_refresh(user_id=None, force=False):
    """Start a coalesced refresh without occupying an HTTP worker."""
    if not is_configured() or not telethon_available():
        raise TelegramFolderError(
            "telegram_unavailable", "Telegram-мост не настроен")
    owner = _normalize_user_id(user_id)
    current = _dialog_folder_refresh_futures.get(owner)
    if current is not None and not current.done():
        return True
    _ensure_loop()
    future = asyncio.run_coroutine_threadsafe(
        _safe_refresh_dialog_folders(owner, force=bool(force)), _loop)
    _dialog_folder_refresh_futures[owner] = future

    def _forget(done_future):
        if _dialog_folder_refresh_futures.get(owner) is done_future:
            # Keep the completed future out of the long-lived user map; the
            # sanitized error, if any, lives separately until the next try.
            _dialog_folder_refresh_futures.pop(owner, None)

    future.add_done_callback(_forget)
    return True


def dialog_folder_refresh_status(user_id=None):
    owner = _normalize_user_id(user_id)
    future = _dialog_folder_refresh_futures.get(owner)
    error = _dialog_folder_refresh_errors.get(owner)
    return {
        # The file-lock check makes status meaningful even when the browser's
        # next request lands on another uWSGI worker.
        "pending": bool((future is not None and not future.done())
                        or _dialog_folder_process_busy(owner)),
        "error": ({"code": error["code"], "detail": error["detail"]}
                  if error else None),
    }


def create_dialog_folder(title, chat_ids, user_id=None):
    return _call_dialog_folder(
        _create_dialog_folder(title, chat_ids, user_id=user_id), timeout=90)


def update_dialog_folder(remote_id, *, title=None, member_chat_ids=None,
                         known_chat_ids=None, user_id=None):
    return _call_dialog_folder(_update_dialog_folder(
        remote_id, title=title, member_chat_ids=member_chat_ids,
        known_chat_ids=known_chat_ids, user_id=user_id), timeout=120)


def set_dialog_folder_membership(remote_id, chat_ids, *, included,
                                 user_id=None):
    return _call_dialog_folder(_set_dialog_folder_membership(
        remote_id, chat_ids, included=included, user_id=user_id), timeout=120)


def delete_dialog_folder(remote_id, user_id=None):
    return _call_dialog_folder(
        _delete_dialog_folder(remote_id, user_id=user_id), timeout=90)


async def _refresh_filter_cache(user_id=None, client=None):
    """Одним проходом пересобирает mute/archive активного аккаунта."""
    global _skip_chat_ids
    owner = _normalize_user_id(user_id)
    if client is None:
        client = _clients.get(owner)
    if client is None:
        return
    async with _maintenance_lock_for_loop():
        _skip_chat_ids = set()
        sync_muted = _skip_muted()
        sync_archived = _skip_archived()
        if not sync_muted:
            _muted_chat_ids_by_user.pop(owner, None)
        if not sync_archived:
            _archived_chat_ids_by_user.pop(owner, None)
        if not sync_muted and not sync_archived:
            return

        known_ids = set()
        muted_ids = set()
        archived_ids = set()
        archive_states = []
        async for dialog in client.iter_dialogs():
            try:
                chat_id = int(dialog.id)
            except (TypeError, ValueError):
                continue
            if sync_muted:
                dialog_ids = _chat_id_variants(chat_id)
                known_ids.update(dialog_ids)
                if _is_muted(dialog):
                    muted_ids.update(dialog_ids)
            if sync_archived:
                archived = int(getattr(dialog, 'folder_id', 0) or 0) == 1
                if archived:
                    archived_ids.add(chat_id)
                archive_states.append((
                    chat_id, archived,
                    _archive_handle_types_for_entity(
                        getattr(dialog, 'entity', None))))

        refreshed_at = time.monotonic()
        if sync_muted:
            _muted_chat_ids_by_user[owner] = (refreshed_at, muted_ids)
            await asyncio.to_thread(
                _apply_telegram_mute_cache, owner, known_ids, muted_ids)
        if sync_archived:
            _archived_chat_ids_by_user[owner] = (
                refreshed_at, archived_ids)
            await asyncio.to_thread(
                _apply_telegram_archive_snapshot, owner, archive_states)


async def _refresh_archive_cache(user_id=None, client=None):
    """Сверить локальные контакты с фактическими папками Telegram."""
    owner = _normalize_user_id(user_id)
    if client is None:
        client = _clients.get(owner)
    if client is None:
        return set()
    ids = set()
    states = []
    # archived=None возвращает все диалоги. Это важно: иначе мы узнаем только
    # о добавлении в архив, но не сможем вернуть локальный контакт обратно.
    async for d in client.iter_dialogs():
        try:
            chat_id = int(d.id)
        except (TypeError, ValueError):
            continue
        archived = int(getattr(d, 'folder_id', 0) or 0) == 1
        if archived:
            ids.add(chat_id)
        states.append((chat_id, archived,
                       _archive_handle_types_for_entity(
                           getattr(d, 'entity', None))))
    _archived_chat_ids_by_user[owner] = (time.monotonic(), ids)
    _apply_telegram_archive_snapshot(owner, states)
    return ids


async def _chat_archived_by_telegram(chat_id, user_id=None, client=None):
    """Best effort: знает ли Telegram, что диалог сейчас в архиве."""
    if not _skip_archived():
        return False
    owner = _normalize_user_id(user_id)
    now = time.monotonic()
    cached = _archived_chat_ids_by_user.get(owner)
    if cached is None or now - cached[0] > _ARCHIVE_CACHE_TTL:
        try:
            ids = await _refresh_archive_cache(owner, client)
        except Exception:  # noqa: BLE001
            return False
    else:
        ids = cached[1]
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return False
    return cid in ids


async def _periodic_refresh(user_id=None, expected_lifecycle=None):
    """Поддерживает live-поток и обновляет состояние активного аккаунта.

    Нативный ``client.catch_up()`` здесь намеренно не используется: его
    события проходят обычный live-handler и могут разом скачать старые
    видео/файлы и отправить повторные Web Push. После реального reconnect
    запускаем нашу ограниченную догонку свежих сообщений без уведомлений.
    """
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    # Несколько сохранённых аккаунтов стартуют вместе. Небольшой стабильный
    # сдвиг не даёт их обслуживанию проснуться в одну секунду.
    next_filter_refresh = time.monotonic() + 300 + (owner % 10) * 15
    next_media_cleanup = (
        time.monotonic() + _media_cleanup_interval_seconds())
    while True:
        await asyncio.sleep(10)
        if _lifecycle_token(owner) != expected_lifecycle:
            return
        try:
            current = _clients.get(owner)
            was_connected = bool(current and current.is_connected())
            client = await _get_client(owner)
            if not await client.is_user_authorized():
                continue
            await _register_handler(owner, client=client)
            if not was_connected and _recently_active(owner):
                await _sync_recent_dialogs(owner, client=client)
            if time.monotonic() >= next_filter_refresh:
                if _recently_active(owner):
                    await _refresh_filter_cache(owner, client=client)
                    next_filter_refresh = (
                        time.monotonic() + _FILTER_REFRESH_INTERVAL)
                else:
                    next_filter_refresh = time.monotonic() + 300
            if time.monotonic() >= next_media_cleanup:
                await _trim_media_cache_async()
                next_media_cleanup = (
                    time.monotonic() + _media_cleanup_interval_seconds())
        except Exception as exc:  # noqa: BLE001
            _state_for(owner)["error"] = f"telegram reconnect: {exc}"
            logger.exception("Telegram maintenance failed for user_id=%s",
                             owner)


async def _activate(user_id=None, client=None):
    """После авторизации вешает live-handler и обслуживание соединения."""
    global _refresh_task
    owner = _normalize_user_id(user_id)
    expected_lifecycle = _lifecycle_token(owner)
    if client is None:
        client = await _get_client(owner)
    _mark_connected(owner)
    await _register_handler(owner, client=client)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    task = _refresh_tasks.get(owner)
    if task is None or task.done():
        # После нового входа прежний throttle мог быть выставлен опросами,
        # пока аккаунт ещё не был авторизован. Дать следующему UI poll сразу
        # сверить Telegram и локальную историю.
        _recent_sync_at_by_user.pop(owner, None)
        task = asyncio.ensure_future(_periodic_refresh(
            owner, expected_lifecycle=expected_lifecycle))
        _refresh_tasks[owner] = task
        if owner == _owner_user_id():
            _refresh_task = task


async def _startup(user_id=None, expected_lifecycle=None):
    # Подгружаем известные discussion-группы каналов из БД, чтобы
    # события о новых комментариях (приходящие сразу после старта моста)
    # не успели породить «призрачный» Contact.
    _ensure_discussion_groups_loaded()
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if _lifecycle_token(owner) != expected_lifecycle:
        return
    state = _state_for(owner)
    authorized = False
    async with _auth_lock_for(owner):
        client = await _get_client(owner)
        if _lifecycle_token(owner) != expected_lifecycle:
            return
        authorized = await client.is_user_authorized()
        if _lifecycle_token(owner) != expected_lifecycle:
            return
        if authorized:
            state["authorized"] = True
            if owner not in _handler_registered_users:
                await _activate(owner, client=client)
    # Догонку истории намеренно не запускаем для всех session-файлов при
    # старте uWSGI. Её запросит polling UI только для вошедшего пользователя;
    # live-handler уже принимает новые сообщения без этого прохода.


def _quiet_telethon_logging():
    """Глушит шумные WARNING'и Telethon о неудачных попытках подключения:
    без VPN до серверов Telegram не достучаться — это ожидаемо, и валить
    этим консоль не нужно. Реальная ошибка всё равно видна на /telegram."""
    import logging
    logging.getLogger("telethon").setLevel(logging.CRITICAL)


async def _safe_startup(user_id=None, expected_lifecycle=None,
                        initial_delay=0):
    owner = _normalize_user_id(user_id)
    if expected_lifecycle is None:
        expected_lifecycle = _lifecycle_token(owner)
    if initial_delay:
        await asyncio.sleep(max(0, initial_delay))
    delay = 5
    while True:
        if _lifecycle_token(owner) != expected_lifecycle:
            return
        try:
            # Несколько session-файлов раньше одновременно запускали
            # connect/auth и забирали весь CPU слабого uWSGI worker. Держим
            # только одну попытку подключения, но освобождаем очередь на
            # время backoff, чтобы проблемный аккаунт не блокировал другие.
            async with _startup_lock_for_loop():
                if _lifecycle_token(owner) != expected_lifecycle:
                    return
                await _startup(
                    owner, expected_lifecycle=expected_lifecycle)
            return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            _state_for(owner)["error"] = f"startup: {exc}"
            logger.exception("Telegram startup failed for user_id=%s", owner)
            await asyncio.sleep(delay)
            delay = min(120, delay * 3)


async def _refresh_status(user_id=None):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    async with _auth_lock_for(owner):
        client = await _get_client(owner)
        if await client.is_user_authorized():
            state["authorized"] = True
            await _activate(owner, client=client)
        else:
            state["authorized"] = False
    return state


def start(user_id=None):
    """Вызывается при старте приложения. Тихо выходит, если мост
    не настроен или telethon недоступен (тесты/обычный режим).

    Подключение к Telegram идёт в ФОНЕ: если Telegram недоступен
    (например, нет VPN), сервер Synapse всё равно стартует сразу и
    полностью работает — недоступна только Telegram-интеграция."""
    if not is_configured() or not telethon_available():
        return
    _quiet_telethon_logging()
    _ensure_loop()
    # Не поднимаем здесь каждый найденный session-файл. На AlwaysData девять
    # сохранённых аккаунтов превращали старт одного слабого uWSGI worker в
    # непрерывную очередь Telethon connect/auth, и Flask не успевал отвечать.
    # Вторичные аккаунты подключатся лениво через status/sync_recent, когда
    # соответствующий пользователь действительно откроет сайт.
    owner = (_normalize_user_id(user_id) if user_id is not None
             else _owner_user_id())
    task = _startup_tasks.get(owner)
    if task is None or task.done():
        expected_lifecycle = _lifecycle_token(owner)
        _startup_tasks[owner] = asyncio.run_coroutine_threadsafe(
            _safe_startup(owner, expected_lifecycle=expected_lifecycle),
            _loop)


class TelegramAuthError(RuntimeError):
    """Безопасная русская ошибка, которую можно показать в интерфейсе."""


def _auth_lock_for(owner):
    lock = _auth_locks.get(owner)
    if lock is None:
        lock = asyncio.Lock()
        _auth_locks[owner] = lock
    return lock


def _auth_retry_key(owner, phone):
    return _normalize_user_id(owner), str(phone or "")


def _auth_retry_seconds(owner, phone):
    deadline = float(_auth_retry_after.get(
        _auth_retry_key(owner, phone), 0) or 0)
    wait = max(0, math.ceil(deadline - time.time()))
    if wait <= 0:
        _auth_retry_after.pop(_auth_retry_key(owner, phone), None)
    return wait


def _set_auth_retry(owner, phone, seconds):
    if not phone:
        return
    try:
        seconds = max(0, int(seconds or 0))
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return
    key = _auth_retry_key(owner, phone)
    _auth_retry_after[key] = max(
        float(_auth_retry_after.get(key, 0) or 0), time.time() + seconds)


def _normalize_phone(phone):
    raw = (phone or "").strip()
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) < 7 or len(digits) > 15:
        raise TelegramAuthError(
            "Проверьте номер телефона. Используйте международный формат, "
            "например +79991234567.")
    return "+" + digits


def _auth_error_message(exc):
    name = exc.__class__.__name__
    seconds = getattr(exc, "seconds", None)
    if name == "FloodWaitError":
        wait = f" Подождите {int(seconds)} сек." if seconds else ""
        return "Telegram временно ограничил повторные запросы." + wait
    messages = {
        "SendCodeUnavailableError": (
            "Telegram уже использовал все доступные способы доставки кода "
            "для этой попытки. Подождите и попробуйте позже либо измените номер."),
        "PhoneNumberFloodError": (
            "Для этого номера было слишком много попыток входа. "
            "Подождите и попробуйте позже."),
        "PhoneNumberInvalidError": (
            "Telegram не распознал номер. Проверьте международный формат."),
        "PhoneNumberBannedError": "Этот номер заблокирован Telegram.",
        "PhoneCodeInvalidError": "Неверный код Telegram. Проверьте и введите снова.",
        "PhoneCodeExpiredError": (
            "Срок действия кода истёк. Запросите новый код или измените номер."),
        "PhoneCodeEmptyError": "Введите код из Telegram.",
        "PhoneCodeHashEmptyError": (
            "Попытка входа устарела. Измените номер и запросите код заново."),
        "PasswordHashInvalidError": "Неверный пароль двухфакторной защиты.",
        "PhonePasswordFloodError": (
            "Слишком много попыток ввода пароля. Попробуйте позже."),
        "ApiIdInvalidError": "Ключи Telegram API на сервере настроены неверно.",
    }
    if name in messages:
        return messages[name]
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return "Не удалось связаться с Telegram. Попробуйте ещё раз чуть позже."
    return "Telegram не смог выполнить запрос. Попробуйте позже или измените номер."


def _raise_auth_error(action, owner, exc, phone=None):
    logger.warning("Telegram auth %s failed for user_id=%s: %s",
                   action, owner, exc.__class__.__name__)
    state = _state_for(owner)
    phone = phone or state.get("phone")
    name = exc.__class__.__name__
    seconds = getattr(exc, "seconds", None)
    if seconds:
        state["resend_available_at"] = max(
            float(state.get("resend_available_at") or 0),
            time.time() + int(seconds))
        _set_auth_retry(owner, phone, seconds)
    if name == "SendCodeUnavailableError":
        state["resend_supported"] = False
        state["resend_available_at"] = None
        _set_auth_retry(owner, phone, 300)
    elif name == "PhoneNumberFloodError":
        state["resend_supported"] = False
        state["resend_available_at"] = None
        _set_auth_retry(owner, phone, 900)
    elif name in ("PhoneCodeExpiredError", "PhoneCodeHashEmptyError"):
        _clear_pending_code(state, keep_phone=True)
        _set_auth_retry(owner, phone, 10)
    raise TelegramAuthError(_auth_error_message(exc)) from None


def _sent_code_method(sent):
    next_type = getattr(sent, "next_type", None)
    type_name = next_type.__class__.__name__ if next_type is not None else ""
    if "Sms" in type_name:
        return "SMS"
    if "Call" in type_name or "FlashCall" in type_name:
        return "звонок"
    if type_name:
        return "другой способ Telegram"
    return None


def _remember_sent_code(state, phone, sent):
    phone_code_hash = getattr(sent, "phone_code_hash", None)
    if not phone_code_hash:
        raise TelegramAuthError(
            "Telegram не создал новую попытку входа. Измените номер и "
            "запросите код заново.")
    timeout = getattr(sent, "timeout", None)
    try:
        timeout = max(0, int(timeout if timeout is not None else 60))
    except (TypeError, ValueError):
        timeout = 60
    method = _sent_code_method(sent)
    state.update({
        "phone": phone,
        "phone_code_hash": phone_code_hash,
        "code_hint": _sent_code_hint(sent),
        "resend_available_at": time.time() + timeout if method else None,
        "resend_supported": bool(method),
        "resend_method": method,
        "needs_password": False,
        "error": None,
    })
    return timeout


def _clear_pending_code(state, keep_phone=True):
    phone = state.get("phone") if keep_phone else None
    state.update({
        "phone": phone,
        "phone_code_hash": None,
        "code_hint": None,
        "resend_available_at": None,
        "resend_supported": False,
        "resend_method": None,
        "needs_password": False,
    })


def _cancel_qr_login(owner):
    login = _qr_logins.pop(owner, None)
    if login is not None:
        task = login.get("task")
        if task is not None and not task.done():
            task.cancel()


async def _wait_for_qr_login(owner, qr_login, login, client, lifecycle):
    from telethon.errors import SessionPasswordNeededError

    try:
        await qr_login.wait()
        if _qr_logins.get(owner) is not login or _lifecycle_token(owner) != lifecycle:
            return
        async with _auth_lock_for(owner):
            if _qr_logins.get(owner) is not login or _lifecycle_token(owner) != lifecycle:
                return
            state = _state_for(owner)
            state["authorized"] = True
            _clear_pending_code(state, keep_phone=True)
            login["phase"] = "authorized"
            login["svg"] = None
            await _activate(owner, client=client)
    except SessionPasswordNeededError:
        if _qr_logins.get(owner) is login and _lifecycle_token(owner) == lifecycle:
            _state_for(owner)["needs_password"] = True
            login["phase"] = "password"
            login["svg"] = None
    except asyncio.TimeoutError:
        if _qr_logins.get(owner) is login:
            login["phase"] = "expired"
            login["svg"] = None
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Telegram QR login failed for user_id=%s: %s",
                       owner, exc.__class__.__name__)
        if _qr_logins.get(owner) is login:
            login["phase"] = "error"
            login["svg"] = None


async def _start_qr_login(user_id=None):
    owner = _normalize_user_id(user_id)
    async with _auth_lock_for(owner):
        client = await _get_client(owner)
        state = _state_for(owner)
        if await client.is_user_authorized():
            state["authorized"] = True
            await _activate(owner, client=client)
            return
        _cancel_qr_login(owner)
        try:
            qr_login = await client.qr_login()
            # SVG строится локально: токен не уходит в сторонний QR-сервис.
            import qrcode
            from qrcode.image.svg import SvgPathFillImage
            svg = qrcode.make(qr_login.url,
                              image_factory=SvgPathFillImage).to_string()
        except Exception as exc:  # noqa: BLE001
            _raise_auth_error("qr_login", owner, exc)
        _clear_pending_code(state, keep_phone=True)
        state["error"] = None
        login = {
            "phase": "pending",
            "expires": qr_login.expires.timestamp(),
            "svg": svg,
        }
        _qr_logins[owner] = login
        login["task"] = asyncio.create_task(_wait_for_qr_login(
            owner, qr_login, login, client, _lifecycle_token(owner)))
        # QRLogin.wait() должен установить обработчик до показа кода.
        await asyncio.sleep(0)


def start_qr_login(user_id=None):
    owner = _normalize_user_id(user_id)
    try:
        _call(_start_qr_login(owner), timeout=20)
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("qr_login", owner, exc)


def qr_login_status(user_id=None):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    if state["authorized"]:
        return {"phase": "authorized"}
    if state["needs_password"]:
        return {"phase": "password"}
    login = _qr_logins.get(owner)
    if login is None:
        return {"phase": "idle"}
    if login["phase"] == "pending" and login["expires"] <= time.time():
        return {"phase": "expired"}
    return {"phase": login["phase"]}


def qr_login_image(user_id=None):
    owner = _normalize_user_id(user_id)
    if qr_login_status(owner)["phase"] != "pending":
        return None
    login = _qr_logins.get(owner)
    return login["svg"] if login is not None else None


async def _request_code(phone, user_id=None, force_sms=False):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    async with _auth_lock_for(owner):
        wait = _auth_retry_seconds(owner, phone)
        if wait > 0:
            raise TelegramAuthError(
                f"Новый код для этого номера можно запросить через {wait} сек.")
        if state.get("phone_code_hash"):
            raise TelegramAuthError(
                "Код уже запрошен. Введите его или нажмите «Изменить номер».")
        client = await _get_client(owner)
        if await client.is_user_authorized():
            state["authorized"] = True
            return
        _cancel_qr_login(owner)
        try:
            # force_sms в новых Telethon не работает; способ выбирает Telegram.
            sent = await client.send_code_request(phone)
            if (not getattr(sent, "phone_code_hash", None)
                    and await client.is_user_authorized()):
                state["phone"] = phone
                state["authorized"] = True
                _clear_pending_code(state, keep_phone=True)
                await _activate(owner, client=client)
                return
            timeout = _remember_sent_code(state, phone, sent)
            _set_auth_retry(owner, phone, timeout)
        except TelegramAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            _raise_auth_error("request_code", owner, exc, phone=phone)


def request_code(phone, user_id=None, force_sms=False):
    normalized = _normalize_phone(phone)
    owner = _normalize_user_id(user_id)
    try:
        _call(_request_code(normalized, user_id=owner,
                            force_sms=False))
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("request_code", owner, exc)


async def _resend_code(user_id=None):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    async with _auth_lock_for(owner):
        phone = state.get("phone")
        phone_code_hash = state.get("phone_code_hash")
        if not phone or not phone_code_hash:
            raise TelegramAuthError(
                "Сначала укажите номер и запросите код Telegram.")
        if not state.get("resend_supported"):
            raise TelegramAuthError(
                "Telegram пока не предложил другой способ доставки. "
                "Текущий код ещё можно ввести.")
        wait = math.ceil(float(state.get("resend_available_at") or 0)
                         - time.time())
        wait = max(wait, _auth_retry_seconds(owner, phone))
        if wait > 0:
            raise TelegramAuthError(
                f"Новый способ доставки станет доступен через {wait} сек.")
        client = await _get_client(owner)
        try:
            from telethon.tl.functions.auth import ResendCodeRequest
            sent = await client(ResendCodeRequest(phone, phone_code_hash))
            if (not getattr(sent, "phone_code_hash", None)
                    and await client.is_user_authorized()):
                state["authorized"] = True
                _clear_pending_code(state, keep_phone=True)
                await _activate(owner, client=client)
                return
            timeout = _remember_sent_code(state, phone, sent)
            _set_auth_retry(owner, phone, timeout)
        except TelegramAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            _raise_auth_error("resend_code", owner, exc, phone=phone)


def resend_code(user_id=None):
    owner = _normalize_user_id(user_id)
    try:
        _call(_resend_code(user_id=owner))
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("resend_code", owner, exc)


async def _submit_code(code, user_id=None):
    from telethon.errors import SessionPasswordNeededError
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    async with _auth_lock_for(owner):
        if not state.get("phone") or not state.get("phone_code_hash"):
            raise TelegramAuthError(
                "Попытка входа устарела. Укажите номер и запросите новый код.")
        client = await _get_client(owner)
        try:
            await client.sign_in(
                state["phone"], code,
                phone_code_hash=state["phone_code_hash"])
        except SessionPasswordNeededError:
            state["needs_password"] = True
            return
        except Exception as exc:  # noqa: BLE001
            _raise_auth_error("submit_code", owner, exc)
        state["authorized"] = True
        _clear_pending_code(state, keep_phone=True)
        await _activate(owner, client=client)


def submit_code(code, user_id=None):
    try:
        _call(_submit_code(code.strip(), user_id=user_id))
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("submit_code", _normalize_user_id(user_id), exc)


async def _submit_password(password, user_id=None):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    async with _auth_lock_for(owner):
        if not state.get("needs_password"):
            raise TelegramAuthError(
                "Сейчас Telegram не ожидает пароль двухфакторной защиты.")
        client = await _get_client(owner)
        try:
            await client.sign_in(password=password)
        except Exception as exc:  # noqa: BLE001
            _raise_auth_error("submit_password", owner, exc)
        state["authorized"] = True
        _clear_pending_code(state, keep_phone=True)
        _cancel_qr_login(owner)
        await _activate(owner, client=client)


def submit_password(password, user_id=None):
    try:
        _call(_submit_password(password, user_id=user_id))
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("submit_password", _normalize_user_id(user_id), exc)


async def _reset_login(user_id=None):
    """Отменяет только незавершённый вход и позволяет исправить номер."""
    global _client, _handler_registered, _refresh_task
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    # Startup может ждать сеть, удерживая auth-lock. Отменяем его ДО входа
    # в lock, иначе reset сам не сможет дойти до cancel и зависнет по timeout.
    startup = _startup_tasks.pop(owner, None)
    if startup is not None and not startup.done():
        startup.cancel()
    _cancel_qr_login(owner)
    async with _auth_lock_for(owner):
        client = _clients.get(owner)
        if client is not None and await client.is_user_authorized():
            raise TelegramAuthError(
                "Telegram уже подключён. Для смены аккаунта сначала отключите его.")
        refresh_task = _refresh_tasks.pop(owner, None)
        if refresh_task is not None:
            refresh_task.cancel()
        sync_future = _recent_sync_futures.pop(owner, None)
        if sync_future is not None and not sync_future.done():
            sync_future.cancel()
        _recent_sync_inflight_users.discard(owner)
        _recent_sync_backlog_users.discard(owner)
        _bump_lifecycle(owner)
        async with _handler_lock_for(owner):
            _handler_registered_users.discard(owner)
            _handler_registered = bool(_handler_registered_users)
        phone = state.get("phone")
        phone_code_hash = state.get("phone_code_hash")
        async with _client_lock_for(owner):
            client = _clients.get(owner)
            if client is not None and phone and phone_code_hash:
                try:
                    from telethon.tl.functions.auth import CancelCodeRequest
                    await client(CancelCodeRequest(phone, phone_code_hash))
                except Exception:  # noqa: BLE001
                    # Код мог уже истечь — локальный сброс всё равно нужен.
                    pass
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            _clients.pop(owner, None)
        if owner == _owner_user_id():
            _client = None
            _refresh_task = None
        _clear_pending_code(state, keep_phone=True)
        state["authorized"] = False
        state["error"] = None
        _dialog_folder_refresh_at.pop(owner, None)


def reset_login(user_id=None):
    try:
        _call(_reset_login(user_id=user_id))
    except TelegramAuthError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_auth_error("reset_login", _normalize_user_id(user_id), exc)


async def _logout(user_id=None):
    global _client, _handler_registered, _refresh_task, _skip_chat_ids
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    startup = _startup_tasks.pop(owner, None)
    if startup is not None and not startup.done():
        startup.cancel()
    _cancel_qr_login(owner)
    sync_future = _recent_sync_futures.pop(owner, None)
    if sync_future is not None and not sync_future.done():
        sync_future.cancel()
    _recent_sync_inflight_users.discard(owner)
    _recent_sync_backlog_users.discard(owner)
    async with _auth_lock_for(owner):
        # Меняем поколение только когда logout действительно получил lock.
        # Иначе HTTP-timeout мог отменить logout, оставив авторизованный
        # аккаунт со всеми прежними handlers уже навсегда неактивными.
        _bump_lifecycle(owner)
        refresh_task = _refresh_tasks.pop(owner, None)
        if refresh_task is not None:
            refresh_task.cancel()
        async with _handler_lock_for(owner):
            _handler_registered_users.discard(owner)
            _handler_registered = bool(_handler_registered_users)
        async with _client_lock_for(owner):
            client = _clients.pop(owner, None)
            if client is not None:
                try:
                    await client.log_out()
                except Exception:  # noqa: BLE001
                    pass
        if owner == _owner_user_id():
            _client = None
            _refresh_task = None
        _skip_chat_ids = set()
        _dialog_folder_refresh_at.pop(owner, None)
        state.update(dict(_STATE_TEMPLATE))
        _clear_connected_marker(owner)
        if owner == _owner_user_id():
            _state.update(dict(_STATE_TEMPLATE))


def logout(user_id=None):
    try:
        _call(_logout(user_id=user_id))
    except Exception as exc:  # noqa: BLE001
        _state_for(user_id)["error"] = str(exc)


_participants_cache = {}


async def _fetch_participants(chat_id, user_id=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    result = []
    async for p in client.iter_participants(int(chat_id), limit=200):
        result.append({
            "name": _sender_name(p),
            "username": ("@" + p.username) if getattr(p, "username", None) else None,
            # tg_user_id нужен, чтобы клик по участнику в правой панели
            # мог найти Contact по этому id в нашей БД или открыть
            # https://t.me/<username> в новой вкладке.
            "tg_user_id": getattr(p, "id", None),
        })
    return result


def get_participants(chat_id, user_id=None):
    """Список участников группы (имя + username). Кэш на 10 минут,
    чтобы повторные открытия чата не били Telegram запросами."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    owner = _normalize_user_id(user_id)
    key = (owner, int(chat_id))
    now = time.monotonic()
    cached = _participants_cache.get(key)
    if cached and now - cached[1] < 600:
        return cached[0]
    data = _call(_fetch_participants(key[1], user_id=owner), timeout=60)
    _participants_cache[key] = (data, now)
    return data


# Кэш для расширенной информации профиля Telegram-контакта.
# 5 минут — компромисс между свежестью и числом запросов к Telegram API.
_user_info_cache = {}
_common_chats_cache = {}


async def _full_user(client, chat_id):
    from telethon.tl.functions.users import GetFullUserRequest
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    input_user = await client.get_input_entity('me' if chat_id is None else int(chat_id))
    return await client(GetFullUserRequest(input_user))


async def _fetch_user_info(chat_id, user_id=None):
    """Через GetFullUserRequest достаём bio (about), phone и username."""
    client = await _get_client(user_id)
    full = await _full_user(client, chat_id)
    user = next((u for u in full.users if u.id == full.full_user.id), None)
    about = getattr(full.full_user, "about", None) if full.full_user else None
    birthday = getattr(full.full_user, 'birthday', None)
    track = getattr(full.full_user, 'saved_music', None)
    music = next(({'title': attr.title, 'performer': attr.performer}
                  for attr in getattr(track, 'attributes', []) if getattr(attr, 'title', None)), None)
    return {
        "id": full.full_user.id,
        "music": music,
        "has_photo": bool(getattr(user, 'photo', None)),
        "contact": bool(getattr(user, 'contact', False)),
        "birthday": ({"year": birthday.year, "month": birthday.month,
                      "day": birthday.day} if birthday else None),
        "about": about or None,
        "phone": getattr(user, "phone", None) if user else None,
        "username": getattr(user, "username", None) if user else None,
        "first_name": getattr(user, "first_name", None) if user else None,
        "last_name": getattr(user, "last_name", None) if user else None,
        "is_bot": bool(getattr(user, "bot", False)) if user else False,
        "is_self": bool(getattr(user, "is_self", False)) if user else False,
    }


def _story_preview(media):
    """Use the embedded preview without starting a download for each story."""
    from telethon import utils
    from telethon.tl import types
    sizes = (getattr(getattr(media, 'photo', None), 'sizes', None) or
             getattr(getattr(media, 'document', None), 'thumbs', None) or [])
    for size in sizes:
        if isinstance(size, types.PhotoStrippedSize):
            return base64.b64encode(utils.stripped_photo_to_jpg(size.bytes)).decode('ascii')
    return None


async def _profile_library(client, kind, offset):
    from telethon.tl import functions, types
    peer = types.InputPeerSelf()
    limit = 18
    if kind == 'stories':
        result = await client(functions.stories.GetPinnedStoriesRequest(
            peer=peer, offset_id=int(offset or 0), limit=limit))
        items = [{'id': story.id, 'caption': story.caption, 'preview': _story_preview(story.media),
                  'kind': 'video' if getattr(story.media, 'document', None) else 'image'}
                 for story in result.stories if isinstance(story, types.StoryItem)]
        cursor = result.stories[-1].id if len(result.stories) == limit else None
        return {'items': items, 'next': cursor}
    result = await client(functions.payments.GetSavedStarGiftsRequest(
        peer=peer, offset=offset, limit=limit, exclude_unsaved=True))
    items = []
    for saved in result.gifts:
        gift = saved.gift
        sticker = getattr(gift, 'sticker', None)
        emoji = next((attr.alt for attr in getattr(sticker, 'attributes', [])
                      if getattr(attr, 'alt', None)), '🎁')
        items.append({'title': getattr(gift, 'title', None) or 'Подарок',
                      'emoji': emoji, 'date': saved.date.isoformat() if saved.date else None})
    return {'items': items, 'next': result.next_offset}


async def _profile_media(client, action, peer, story_id):
    from telethon.tl import functions, types
    if action == 'music':
        full = await _full_user(client, peer)
        media = getattr(full.full_user, 'saved_music', None)
        document = media
        mime = getattr(document, 'mime_type', None)
        if mime not in ('audio/mpeg', 'audio/mp4', 'audio/ogg', 'audio/flac', 'audio/x-m4a'):
            return None
    else:
        result = await client(functions.stories.GetStoriesByIDRequest(
            peer=types.InputPeerSelf(), id=[story_id]))
        media = next((s.media for s in result.stories if s.id == story_id and
                      isinstance(s, types.StoryItem) and s.pinned), None)
        if not media:
            return None
        document = getattr(media, 'document', None)
        mime = 'video/mp4' if document else 'image/jpeg'
    if document and getattr(document, 'size', 0) > _media_max_bytes():
        return None
    data = await client.download_media(media, file=bytes)
    return (data, mime) if data else None


async def _create_dialog(owner, kind, title, username, about):
    from telethon import utils
    from telethon.tl import functions, types

    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    if kind == 'contact':
        person = await client.get_entity('@' + username)
        if not isinstance(person, types.User) or person.bot or person.is_self:
            raise ValueError('not a contact')
        await client(functions.contacts.AddContactRequest(
            id=person, first_name=title, last_name='', phone=''))
        return utils.get_peer_id(person), 'private'
    if kind not in ('group', 'channel'):
        raise ValueError('invalid type')
    result = await client(functions.channels.CreateChannelRequest(
        title=title, about=about, broadcast=kind == 'channel', megagroup=kind == 'group'))
    entity = next(c for c in result.chats if isinstance(c, types.Channel) and c.creator)
    return utils.get_peer_id(entity), kind


def create_dialog(user_id, kind, title, username='', about=''):
    return _call(_create_dialog(_normalize_user_id(user_id), kind, title, username, about))


async def _profile_action(owner, action, changes, peer, photo):
    """Runs only on the owning bridge's event loop. None means the signed-in user."""
    from telethon.tl import functions, types
    if action == 'read' and peer is None:
        return await _fetch_user_info(None, user_id=owner)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError('Telegram не авторизован')
    if action == 'avatar' and peer is None:
        return await client.download_profile_photo('me', file=bytes)
    if action in ('stories', 'gifts') and peer is None:
        return await _profile_library(client, action, changes.get('offset', ''))
    if action in ('story', 'music'):
        return await _profile_media(client, action, peer, changes.get('story_id'))
    if peer is None:
        if action != 'edit':
            raise ValueError('unsupported action')
        profile = {k: changes[k] for k in ('first_name', 'last_name', 'about')
                   if k in changes}
        if profile:
            await client(functions.account.UpdateProfileRequest(**profile))
        if 'username' in changes:
            await client(functions.account.UpdateUsernameRequest(changes['username']))
        if 'birthday' in changes:
            date = changes['birthday']
            await client(functions.account.UpdateBirthdayRequest(
                birthday=types.Birthday(**date) if date else None))
        if photo:
            uploaded = await client.upload_file(photo, file_name='avatar.jpg')
            await client(functions.photos.UploadProfilePhotoRequest(file=uploaded))
        return
    target = await client.get_entity(int(peer))
    if not isinstance(target, types.User) or target.is_self or target.bot:
        raise ValueError('not a contact')
    if action == 'remove':
        await client(functions.contacts.DeleteContactsRequest(id=[target]))
    elif action == 'edit':
        if 'first_name' in changes:
            await client(functions.contacts.AddContactRequest(
                id=target, first_name=changes['first_name'],
                last_name=changes.get('last_name', ''), phone=target.phone or ''))
        if photo:
            uploaded = await client.upload_file(photo, file_name='avatar.jpg')
            suggest = changes.get('suggest', False)
            await client(functions.photos.UploadContactProfilePhotoRequest(
                user_id=target, file=uploaded, suggest=suggest, save=not suggest))
    else:
        raise ValueError('unsupported action')


def profile_action(user_id, action, *, peer=None, changes=None, photo=None):
    owner = _normalize_user_id(user_id)
    try:
        return _call(_profile_action(owner, action, changes or {}, peer, photo), timeout=45)
    finally:
        if peer is not None:
            _user_info_cache.pop((owner, int(peer)), None)


def get_user_info(chat_id, user_id=None):
    """Bio / телефон / @username Telegram-контакта. Кэш 5 минут."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    owner = _normalize_user_id(user_id)
    key = (owner, int(chat_id))
    now = time.monotonic()
    cached = _user_info_cache.get(key)
    if cached and now - cached[1] < 300:
        return cached[0]
    data = _call(_fetch_user_info(key[1], user_id=owner), timeout=30)
    _user_info_cache[key] = (data, now)
    return data


async def _fetch_common_chats(chat_id, limit, user_id=None):
    """Общие группы с пользователем через GetCommonChatsRequest."""
    from telethon.tl.functions.messages import GetCommonChatsRequest
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    input_user = await client.get_input_entity(int(chat_id))
    res = await client(GetCommonChatsRequest(
        user_id=input_user, max_id=0, limit=int(limit)))
    out = []
    for c in getattr(res, "chats", []) or []:
        out.append({
            "id": getattr(c, "id", None),
            "title": getattr(c, "title", "") or "",
            "is_channel": bool(getattr(c, "broadcast", False)),
            "participants_count": getattr(c, "participants_count", None),
        })
    return out


def get_common_chats(chat_id, limit=20, user_id=None):
    """Общие группы/каналы с пользователем. Кэш 5 минут."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    owner = _normalize_user_id(user_id)
    key = (owner, int(chat_id), int(limit))
    now = time.monotonic()
    cached = _common_chats_cache.get(key)
    if cached and now - cached[1] < 300:
        return cached[0]
    data = _call(_fetch_common_chats(key[1], key[2], user_id=owner),
                 timeout=30)
    _common_chats_cache[key] = (data, now)
    return data


# Множество id linked discussion-групп, известных нам как «комментарии
# к каналу». Заполняется лениво при каждом get_comments/send_comment
# и из БД при первом обращении (см. _ensure_discussion_groups_loaded).
# Используется в _handle_message чтобы НЕ создавать в БД Contact с именем
# «Комментарии» — события из этих групп игнорируются.
_known_discussion_groups = set()
_discussion_groups_loaded = False


def _remember_discussion_group(chat_id):
    """Запомнить linked discussion и удалить созданный ранее чат-призрак."""
    variants = _chat_id_variants(chat_id)
    _known_discussion_groups.update(variants)
    _persist_discussion_group(chat_id)
    try:
        _cleanup_discussion_contact(chat_id)
    except Exception:  # noqa: BLE001
        # Фильтр в памяти уже включён, поэтому новые сообщения и push всё
        # равно остановлены; очистку повторит загрузка реестра после рестарта.
        pass


async def _is_linked_discussion_group(chat, chat_id, user_id=None,
                                      client=None):
    """Проверяет, является ли megagroup комментариями Telegram-канала.

    У linked discussion-supergroup поле ChannelFull.linked_chat_id указывает
    обратно на канал. Проверка выполняется до сохранения сообщения, чтобы
    неизвестная ранее группа комментариев не создавала контакт и Web Push.
    """
    _ensure_discussion_groups_loaded()
    variants = _chat_id_variants(chat_id)
    if variants & _known_discussion_groups:
        return True

    # Broadcast-канал тоже имеет linked_chat_id, но сам канал скрывать нельзя:
    # отбрасываем только связанную с ним megagroup комментариев.
    if (chat is None
            or not (getattr(chat, "megagroup", False)
                    or getattr(chat, "gigagroup", False))
            or getattr(chat, "broadcast", False)):
        return False

    owner = _normalize_user_id(user_id)
    positive_ids = [value for value in variants if value > 0]
    canonical_id = min(positive_ids) if positive_ids else int(chat_id)
    key = (owner, canonical_id)
    now = time.monotonic()
    cached = _discussion_check_cache.get(key)
    if cached is not None and now - cached[0] < _DISCUSSION_CHECK_TTL:
        return bool(cached[1])

    if client is None:
        client = await _get_client(owner)
    try:
        from telethon.tl.functions.channels import GetFullChannelRequest
        peer = chat
        get_input_entity = getattr(client, "get_input_entity", None)
        if get_input_entity is not None:
            peer = await get_input_entity(chat)
        full = await client(GetFullChannelRequest(channel=peer))
        linked_chat_id = getattr(
            getattr(full, "full_chat", None), "linked_chat_id", None)
        is_discussion = linked_chat_id is not None
    except Exception as exc:  # noqa: BLE001
        # Ошибка MTProto не должна ломать приём обычных групп. Не кэшируем её:
        # следующий апдейт сможет повторить проверку после восстановления сети.
        _state_for(owner)["error"] = f"discussion_check: {exc}"
        return False

    _discussion_check_cache[key] = (now, is_discussion)
    if len(_discussion_check_cache) > 1024:
        expired_before = now - _DISCUSSION_CHECK_TTL
        for cache_key, value in list(_discussion_check_cache.items()):
            if value[0] < expired_before:
                _discussion_check_cache.pop(cache_key, None)
    if is_discussion:
        _remember_discussion_group(chat_id)
    return is_discussion


def _persist_discussion_group(chat_id):
    """Пишем id discussion-группы в БД. После рестарта Flask in-memory
    set обнуляется, а эта запись остаётся — следующее событие из этой
    группы (новый комментарий от другого пользователя, например)
    корректно игнорируется."""
    try:
        from data import db_sessions
        from data.discussion_groups import DiscussionGroup
        from data.telegram_ids import chat_id_variants
        variants = chat_id_variants(chat_id)
        store_id = min((x for x in variants if x > 0), default=int(chat_id))
        db = db_sessions.create_session()
        try:
            existing = (db.query(DiscussionGroup)
                        .filter(DiscussionGroup.tg_chat_id == int(store_id))
                        .first())
            if existing is None:
                db.add(DiscussionGroup(tg_chat_id=int(store_id)))
                db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        pass


def _ensure_discussion_groups_loaded():
    """Lazy-load discussion-групп из БД в in-memory set. Делается один
    раз за процесс — флаг `_discussion_groups_loaded`. Заодно чистим
    уже сохранённые в контактах «призрачные» чаты — на случай если
    Contact успел создаться до того, как мы зарегистрировали группу
    (или до этого фикса)."""
    global _discussion_groups_loaded
    if _discussion_groups_loaded:
        return
    try:
        from data import db_sessions
        from data.discussion_groups import DiscussionGroup
        from data.telegram_ids import chat_id_variants
        db = db_sessions.create_session()
        try:
            chat_ids = [int(d.tg_chat_id)
                        for d in db.query(DiscussionGroup).all()]
        finally:
            db.close()
        for cid in chat_ids:
            variants = chat_id_variants(cid)
            _known_discussion_groups.update(variants)
            try:
                for v in variants:
                    _cleanup_discussion_contact(v)
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    _discussion_groups_loaded = True


def _cleanup_discussion_contact(chat_id):
    """Если для discussion-группы канала уже успел создаться Contact
    (комментарий пришёл echo'м до того, как мы пометили чат как
    discussion) — удаляем его и связанные handle'ы/сообщения.
    Контакт пользователя, который реально вёл переписку в этой группе
    как в обычной (а не через комментарии), мы здесь тоже снесём — это
    рассматривается как редкий edge-case."""
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle
    from data.telegram_ids import chat_id_variants
    from data.users import Messages as _Messages
    db = db_sessions.create_session()
    try:
        variants = chat_id_variants(chat_id)
        handles = (db.query(MessengerHandle)
                   .filter(MessengerHandle.tg_chat_id.in_(variants))
                   .all())
        contact_ids = {h.contact_id for h in handles}
        if handles:
            handle_ids = [h.id for h in handles]
            db.query(_Messages).filter(
                _Messages.handle_id.in_(handle_ids)).delete(
                synchronize_session=False)
            db.query(MessengerHandle).filter(
                MessengerHandle.id.in_(handle_ids)).delete(
                synchronize_session=False)
        for cid in contact_ids:
            remaining = (db.query(MessengerHandle)
                         .filter(MessengerHandle.contact_id == cid)
                         .count())
            if remaining == 0:
                db.query(Contact).filter(Contact.id == cid).delete(
                    synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _comment_media_kind(m):
    """Какого вида медиа в комментарии (грубо: photo / video / file / None)."""
    if getattr(m, "photo", None):
        return "photo"
    if getattr(m, "video", None):
        return "video"
    if getattr(m, "voice", None):
        return "voice"
    if getattr(m, "media", None):
        return "file"
    return None


async def _get_comments(chat_id, msg_id, limit, user_id=None):
    """Получает комментарии к посту канала через linked discussion group.
    Возвращает dict: {available, items, discussion_chat_id, top_msg_id}.
    Если у канала нет discussion group — available=False."""
    from telethon.tl.functions.messages import GetDiscussionMessageRequest
    from telethon.tl.types import PeerChannel
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    peer = await client.get_input_entity(int(chat_id))
    try:
        res = await client(GetDiscussionMessageRequest(
            peer=peer, msg_id=int(msg_id)))
    except Exception as exc:  # noqa: BLE001
        # Канал без discussion group — Telegram возвращает ошибку.
        return {"available": False, "reason": "no_discussion",
                "detail": str(exc), "items": []}
    if not getattr(res, "messages", None):
        return {"available": False, "reason": "no_discussion", "items": []}
    top = res.messages[0]
    # peer_id у top — PeerChannel(channel_id) discussion-группы.
    disc_peer = getattr(top, "peer_id", None)
    if isinstance(disc_peer, PeerChannel):
        disc_id = int(disc_peer.channel_id)
    else:
        disc_id = int(getattr(disc_peer, "channel_id", 0)
                       or getattr(disc_peer, "chat_id", 0)
                       or getattr(disc_peer, "user_id", 0))
    # Запоминаем discussion-группу — события из неё не должны рождать
    # «призрачный» Contact в нашей БД. Дублируем в БД, чтобы пережило
    # рестарт Flask (in-memory set обнуляется).
    if disc_id:
        from data.telegram_ids import chat_id_variants
        _known_discussion_groups.update(chat_id_variants(disc_id))
        _persist_discussion_group(disc_id)
    items = []
    try:
        async for m in client.iter_messages(disc_peer,
                                             reply_to=top.id,
                                             limit=int(limit)):
            sender = await m.get_sender() if m.from_id else None
            author = "Аноним"
            if sender is not None:
                author = (" ".join(filter(None, [
                    getattr(sender, "first_name", None),
                    getattr(sender, "last_name", None),
                ])) or getattr(sender, "username", None)
                    or getattr(sender, "title", None) or "Аноним")
            media_kind = _comment_media_kind(m)
            items.append({
                "id": int(m.id),
                "author": author,
                "text": m.text or "",
                "date": m.date.isoformat() if m.date else None,
                "outgoing": bool(getattr(m, "out", False)),
                "has_media": media_kind is not None,
                "media_kind": media_kind,
            })
    except Exception:  # noqa: BLE001
        # iter_messages может упасть если у канала нет comments вообще.
        pass
    # iter_messages возвращает свежие сверху — переворачиваем, чтобы
    # старые шли первыми (как в самом Telegram).
    items.reverse()
    return {"available": True, "items": items,
            "discussion_chat_id": disc_id, "top_msg_id": int(top.id)}


def get_comments(chat_id, msg_id, limit=50, user_id=None):
    """Sync-обёртка для _get_comments."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    data = _call(_get_comments(chat_id, msg_id, limit, user_id=user_id),
                 timeout=60)
    # Если discussion-группа известна, заодно подчистим «фейковый»
    # Contact (если он уже успел создаться до того, как мы её узнали).
    disc_id = data.get("discussion_chat_id") if isinstance(data, dict) else None
    if disc_id:
        try:
            _cleanup_discussion_contact(disc_id)
        except Exception:  # noqa: BLE001
            pass
    return data


async def _download_comment_media(disc_chat_id, msg_id, user_id=None):
    """Скачивает медиа конкретного комментария по (disc_chat_id, msg_id).
    Возвращает (bytes, mime) или (None, None)."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    msg = await client.get_messages(int(disc_chat_id), ids=int(msg_id))
    if msg is None or msg.media is None:
        return None, None
    data = await client.download_media(msg, file=bytes)
    mime = "image/jpeg"
    doc = getattr(msg, "document", None)
    if doc is not None and getattr(doc, "mime_type", None):
        mime = doc.mime_type
    return data, mime


def download_comment_media(disc_chat_id, msg_id, user_id=None):
    """Sync-обёртка."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_download_comment_media(disc_chat_id, msg_id,
                                         user_id=user_id), timeout=60)


async def _send_comment(discussion_chat_id, top_msg_id, text, user_id=None):
    """Отправляет комментарий в linked discussion group канала."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    sent = await client.send_message(int(discussion_chat_id), text,
                                      reply_to=int(top_msg_id))
    return {"id": int(sent.id) if sent else None}


def send_comment(discussion_chat_id, top_msg_id, text, user_id=None):
    """Sync-обёртка для _send_comment."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    # Запоминаем discussion-группу ДО отправки, чтобы echo собственного
    # сообщения не успел породить Contact. Параллельно сохраняем
    # в БД — для устойчивости к рестарту.
    from data.telegram_ids import chat_id_variants
    _known_discussion_groups.update(chat_id_variants(discussion_chat_id))
    _persist_discussion_group(int(discussion_chat_id))
    result = _call(_send_comment(discussion_chat_id, top_msg_id, text,
                                 user_id=user_id), timeout=30)
    # И на всякий случай чистим, если он всё-таки успел создаться.
    try:
        _cleanup_discussion_contact(int(discussion_chat_id))
    except Exception:  # noqa: BLE001
        pass
    return result


async def _fetch_profile_photos(chat_id, limit, user_id=None):
    """Возвращает список id всех фотографий профиля пользователя/чата.
    Бинарник каждого скачивается лениво по запросу — здесь только id."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    try:
        entity = await client.get_entity('me' if chat_id is None else int(chat_id))
    except Exception:  # noqa: BLE001
        return []
    photos = []
    async for ph in client.iter_profile_photos(entity, limit=int(limit)):
        photos.append({"id": int(getattr(ph, "id", 0))})
    return photos


def fetch_profile_photos(chat_id, limit=20, user_id=None):
    """Sync-обёртка."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_fetch_profile_photos(chat_id, limit, user_id=user_id),
                 timeout=60)


async def _download_profile_photo_by_id(chat_id, photo_id, user_id=None):
    """Скачивает конкретное фото профиля по id (через iter_profile_photos
    с лимитом 50 — обычно у людей сильно меньше)."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    try:
        entity = await client.get_entity('me' if chat_id is None else int(chat_id))
    except Exception:  # noqa: BLE001
        return None
    async for ph in client.iter_profile_photos(entity, limit=50):
        if int(getattr(ph, "id", 0)) == int(photo_id):
            return await client.download_media(ph, file=bytes)
    return None


def download_profile_photo_by_id(chat_id, photo_id, user_id=None):
    """Sync-обёртка."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_download_profile_photo_by_id(chat_id, photo_id,
                                               user_id=user_id), timeout=120)


async def _download_profile_photo(chat_id, user_id=None):
    """Скачивает текущую аватарку Telegram-сущности по id или username."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    try:
        entity = await client.get_entity(
            chat_id if isinstance(chat_id, str) else int(chat_id))
        return await client.download_profile_photo(entity, file=bytes)
    except Exception:  # noqa: BLE001
        return None


def download_profile_photo(chat_id, user_id=None, timeout=60):
    """Sync-обёртка для текущей аватарки профиля."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_download_profile_photo(chat_id, user_id=user_id),
                 timeout=timeout)


async def _resolve_entity_info(chat_id, user_id=None):
    """Получает имя/тип Telegram-сущности (пользователь / группа / канал)
    по её peer-id. Нужно, чтобы создавать локальный Contact для
    пользователей, с которыми мы ещё не переписывались (клик по
    участнику группы или по общему чату в профиле)."""
    from telethon.tl.types import User as _User, Chat as _Chat, Channel as _Channel
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    e = await client.get_entity(chat_id if isinstance(chat_id, str) else int(chat_id))
    if isinstance(e, _User):
        name = " ".join(filter(None, [
            getattr(e, "first_name", None),
            getattr(e, "last_name", None),
        ])) or getattr(e, "username", None) or f"user{e.id}"
        return {
            "kind": "private",
            "chat_id": int(e.id),
            "title": name,
            "username": getattr(e, "username", None),
        }
    if isinstance(e, _Channel):
        return {
            "kind": "channel" if getattr(e, "broadcast", False) else "group",
            "chat_id": int(e.id),
            "title": getattr(e, "title", "") or f"chat{e.id}",
            "username": getattr(e, "username", None),
        }
    if isinstance(e, _Chat):
        return {
            "kind": "group",
            "chat_id": int(e.id),
            "title": getattr(e, "title", "") or f"chat{e.id}",
            "username": None,
        }
    raise RuntimeError("Неизвестный тип Telegram-сущности")


def resolve_entity_info(chat_id, user_id=None):
    """Sync-обёртка для _resolve_entity_info."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_resolve_entity_info(chat_id, user_id=user_id), timeout=30)


def resolve_username_info(username, user_id=None):
    """Проверяет Telegram @username и возвращает данные найденной сущности."""
    username = (username or "").strip()
    if username.startswith("@"):
        username = username[1:]
    if not username:
        raise RuntimeError("Пустой username")
    return resolve_entity_info(username, user_id=user_id)


async def _set_block(chat_id, block, user_id=None):
    """Block/Unblock пользователя в Telegram. block=True — заблокировать,
    block=False — снять блокировку."""
    from telethon.tl.functions.contacts import (BlockRequest,
                                                 UnblockRequest)
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    input_user = await client.get_input_entity(int(chat_id))
    if block:
        await client(BlockRequest(id=input_user))
    else:
        await client(UnblockRequest(id=input_user))


def set_block(chat_id, block=True, user_id=None):
    """Заблокировать (или разблокировать) пользователя в самом Telegram."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_set_block(chat_id, bool(block), user_id=user_id), timeout=30)


async def _set_mute(chat_id, muted, user_id=None):
    """Mute/Unmute Telegram-диалога через настройки уведомлений."""
    import datetime as _dt
    from telethon.tl import functions, types
    owner = _normalize_user_id(user_id)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    peer = await client.get_input_entity(int(chat_id))
    if muted:
        mute_until = _dt.datetime(2038, 1, 19, 3, 14, 7,
                                  tzinfo=_dt.timezone.utc)
    else:
        mute_until = _dt.datetime.fromtimestamp(0, tz=_dt.timezone.utc)
    settings = types.InputPeerNotifySettings(mute_until=mute_until)
    await client(functions.account.UpdateNotifySettingsRequest(
        peer=types.InputNotifyPeer(peer),
        settings=settings,
    ))
    _set_cached_mute_state(owner, chat_id, muted)
    _apply_telegram_mute_state(owner, chat_id, muted)


def set_mute(chat_id, muted=True, user_id=None):
    """Выключить или включить звук у Telegram-диалога."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_set_mute(chat_id, bool(muted), user_id=user_id), timeout=30)


async def _set_archive(chat_id, archived, user_id=None):
    """Перенести Telegram-диалог в архив или вернуть в общий список."""
    owner = _normalize_user_id(user_id)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    peer = await client.get_input_entity(int(chat_id))
    await client.edit_folder(peer, 1 if archived else 0)
    try:
        from telethon import utils
        resolved_chat_id = int(utils.get_peer_id(peer))
    except Exception:  # noqa: BLE001
        resolved_chat_id = int(chat_id)
    _set_cached_archive_state(owner, resolved_chat_id, archived)
    _apply_telegram_archive_state(
        owner, resolved_chat_id, archived,
        allowed_types=_archive_handle_types_for_peer(peer))


def set_archive(chat_id, archived=True, user_id=None):
    """Архивировать или вернуть Telegram-диалог в самом Telegram."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_set_archive(chat_id, bool(archived), user_id=user_id), timeout=30)


async def _send_message(chat_id, text, reply_to=None, parse_mode=None,
                         silent=False, schedule=None, user_id=None, quote=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    # Регистрируем ДО отправки: Telegram пришлёт это сообщение обратно
    # как исходящее событие, и обработчик должен его узнать и не дублировать.
    # При parse_mode='md' Telethon снимает markdown-метки из text — мы
    # кладём в self-sent тот же plain, что web-panel уже сохранила в БД,
    # чтобы дедупликация по тексту совпала.
    # Для scheduled-сообщений echo не придёт сразу, поэтому в self_sent
    # не пишем — оно нужно только для дедупа реального события.
    if not schedule:
        plain = text
        if parse_mode == 'md':
            try:
                from telethon.extensions import markdown as _tg_md
                plain, _ = _tg_md.parse(text)
            except Exception:  # noqa: BLE001
                pass
        _recent_self_sent.append((
            _normalize_user_id(user_id), int(chat_id), plain, time.monotonic()))
    if quote and reply_to:
        from telethon.tl import types, functions
        from telethon.extensions import markdown
        plain, entities = markdown.parse(text) if parse_mode == 'md' else (text, None)
        target = await client.get_input_entity(int(chat_id))
        req = functions.messages.SendMessageRequest(
            peer=target, message=plain, entities=entities, silent=silent,
            schedule_date=schedule, reply_to=types.InputReplyToMessage(
                reply_to_msg_id=reply_to, quote_text=quote[0], quote_offset=quote[1]))
        result = await client(req)
        if isinstance(result, types.UpdateShortSentMessage):
            return result.id
        return getattr(client._get_response_message(req, result, target), 'id', None)
    kwargs = {"reply_to": reply_to, "parse_mode": parse_mode}
    if silent:
        kwargs["silent"] = True
    if schedule:
        kwargs["schedule"] = schedule
    sent = await client.send_message(int(chat_id), text, **kwargs)
    return getattr(sent, "id", None)


def send_message(chat_id, text, reply_to=None, parse_mode=None,
                  silent=False, schedule=None, user_id=None, quote=None):
    """Отправляет текст в Telegram-чат от имени владельца аккаунта.
    `reply_to` — id telegram-сообщения, на которое отвечаем (или None).
    `parse_mode='md'` — Telethon разберёт markdown.
    `silent=True` — сообщение без уведомления у получателя.
    `schedule=datetime` — отправить отложенно (попадёт в Scheduled).
    Возвращает id отправленного сообщения (для scheduled — id будущего)."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_send_message(chat_id, text, reply_to, parse_mode,
                               silent, schedule, user_id=user_id, quote=quote))


async def _send_file(chat_id, data, filename, caption, reply_to=None,
                     parse_mode=None, silent=False, schedule=None,
                     user_id=None, voice_note=False, video_note=False):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    import io
    bio = io.BytesIO(data)
    bio.name = filename or "file"
    kwargs = {"caption": caption or None, "reply_to": reply_to,
              "parse_mode": parse_mode}
    if video_note:
        from telethon.tl.types import DocumentAttributeVideo
        # The fast-start MP4 produced by the web app has a movie header
        # before the media payload. Telethon with no hachoir reports 1x1.
        index = data.find(b'mvhd', 0, 4096)
        duration = 0
        if index >= 0 and index + 36 <= len(data):
            version = data[index + 4]
            start = index + (24 if version else 16)
            scale = int.from_bytes(data[start:start+4], 'big')
            ticks = int.from_bytes(data[start+4:start+(12 if version else 8)], 'big')
            duration = ticks / scale if scale else 0
        kwargs.update(video_note=True, mime_type='video/mp4', attributes=[
            DocumentAttributeVideo(duration=duration, w=384, h=384,
                                   round_message=True, supports_streaming=True)])
    elif voice_note:
        kwargs["voice_note"] = True
        if (filename or "").lower().endswith(".ogg"):
            kwargs["mime_type"] = "audio/ogg"
        try:
            from telethon.tl.types import DocumentAttributeAudio
            kwargs["attributes"] = [
                DocumentAttributeAudio(duration=0, voice=True)
            ]
        except Exception:  # noqa: BLE001
            pass
    if silent:
        kwargs["silent"] = True
    if schedule:
        kwargs["schedule"] = schedule
    sent = await client.send_file(int(chat_id), bio, **kwargs)
    sent_id = getattr(sent, "id", None)
    if not schedule and sent_id is not None:
        now = time.monotonic()
        _recent_self_sent_ids[:] = [
            row for row in _recent_self_sent_ids if now - row[3] < 120]
        _recent_self_sent_ids.append((
            _normalize_user_id(user_id), int(chat_id), int(sent_id), now))
    return sent_id


def send_file(chat_id, data, filename, caption="", reply_to=None,
              parse_mode=None, silent=False, schedule=None, user_id=None,
              voice_note=False, video_note=False):
    """Отправляет файл в Telegram-чат. Поддерживает `silent` (без звука)
    и `schedule` (отложенная отправка — datetime). Возвращает id
    отправленного Telegram-сообщения."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_send_file(chat_id, data, filename, caption, reply_to,
                            parse_mode, silent, schedule, user_id=user_id,
                            voice_note=voice_note, video_note=video_note),
                 timeout=120)


async def _send_album(chat_id, items, caption="", reply_to=None,
                      parse_mode=None, silent=False, schedule=None,
                      user_id=None):
    """Отправляет список фото/видео одним нативным Telegram-альбомом."""
    if len(items) < 2:
        raise ValueError("Для альбома нужно минимум два файла")
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    import io

    files = []
    for data, filename in items:
        bio = io.BytesIO(data)
        bio.name = filename or "media"
        files.append(bio)
    captions = [caption or ""] + [""] * (len(files) - 1)
    kwargs = {
        "caption": captions,
        "reply_to": reply_to,
        "parse_mode": parse_mode,
    }
    if silent:
        kwargs["silent"] = True
    if schedule:
        kwargs["schedule"] = schedule
    sent = await client.send_file(int(chat_id), files, **kwargs)
    sent_messages = list(sent) if isinstance(sent, (list, tuple)) else [sent]
    result = [
        {
            "id": getattr(message, "id", None),
            "grouped_id": getattr(message, "grouped_id", None),
        }
        for message in sent_messages
    ]
    if not schedule:
        now = time.monotonic()
        _recent_self_sent_ids[:] = [
            row for row in _recent_self_sent_ids if now - row[3] < 120]
        owner = _normalize_user_id(user_id)
        for row in result:
            if row["id"] is not None:
                _recent_self_sent_ids.append((
                    owner, int(chat_id), int(row["id"]), now))
    return result


async def _queued_album_send(chat_id, items, caption, callback,
                             reply_to=None, parse_mode=None, silent=False,
                             schedule=None, user_id=None):
    """Фоновая загрузка нативного альбома через общий media semaphore."""
    sent_items = []
    error = None
    try:
        global _file_send_semaphore, _file_send_semaphore_loop
        running_loop = asyncio.get_running_loop()
        if (_file_send_semaphore is None
                or _file_send_semaphore_loop is not running_loop):
            try:
                limit = max(1, int(os.environ.get(
                    "TELEGRAM_FILE_SEND_CONCURRENCY", "2")))
            except ValueError:
                limit = 2
            _file_send_semaphore = asyncio.Semaphore(limit)
            _file_send_semaphore_loop = running_loop
        async with _file_send_semaphore:
            loaded = []
            for data, filename in items:
                payload = (await asyncio.to_thread(data)
                           if callable(data) else data)
                if payload is None:
                    raise RuntimeError(
                        "Локальный файл альбома недоступен")
                loaded.append((payload, filename))
            sent_items = await asyncio.wait_for(
                _send_album(
                    chat_id, loaded, caption, reply_to, parse_mode,
                    silent, schedule, user_id=user_id),
                timeout=300)
    except Exception as exc:  # noqa: BLE001
        error = exc
        _state_for(user_id)["error"] = f"album send: {exc}"
    if callback is not None:
        callback_error = None
        for attempt in range(3):
            try:
                await asyncio.to_thread(callback, sent_items, error)
                callback_error = None
                break
            except Exception as exc:  # noqa: BLE001
                callback_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.2 * (attempt + 1))
        if callback_error is not None:
            _state_for(user_id)["error"] = (
                f"album callback: {callback_error}")
    return sent_items


def queue_album(chat_id, items, caption="", callback=None, reply_to=None,
                parse_mode=None, silent=False, schedule=None, user_id=None):
    """Ставит 2–10 фото/видео в очередь как один Telegram-альбом."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    if not 2 <= len(items) <= 10:
        raise ValueError("Telegram-альбом должен содержать от 2 до 10 файлов")
    _ensure_loop()
    try:
        max_pending = max(1, int(os.environ.get(
            "TELEGRAM_FILE_QUEUE_MAX", "8")))
    except ValueError:
        max_pending = 8
    global _pending_file_sends
    with _pending_file_sends_lock:
        if _pending_file_sends >= max_pending:
            raise RuntimeError(
                "Очередь медиа заполнена — повторите отправку позже")
        _pending_file_sends += 1
    try:
        future = asyncio.run_coroutine_threadsafe(
            _queued_album_send(
                chat_id, items, caption, callback, reply_to, parse_mode,
                silent, schedule, user_id=user_id),
            _loop)
    except Exception:
        with _pending_file_sends_lock:
            _pending_file_sends = max(0, _pending_file_sends - 1)
        raise

    def _release_slot(_future):
        global _pending_file_sends
        with _pending_file_sends_lock:
            _pending_file_sends = max(0, _pending_file_sends - 1)

    future.add_done_callback(_release_slot)
    return future


async def _queued_file_send(chat_id, data, filename, caption, callback,
                            reply_to=None, parse_mode=None, silent=False,
                            schedule=None, user_id=None, voice_note=False, video_note=False):
    """Фоновая оболочка: Telethon работает в своём loop, callback с БД —
    в worker-thread, чтобы не задерживать входящие Telegram-события."""
    sent_id = None
    error = None
    try:
        global _file_send_semaphore, _file_send_semaphore_loop
        running_loop = asyncio.get_running_loop()
        if (_file_send_semaphore is None
                or _file_send_semaphore_loop is not running_loop):
            try:
                limit = max(1, int(os.environ.get(
                    "TELEGRAM_FILE_SEND_CONCURRENCY", "2")))
            except ValueError:
                limit = 2
            _file_send_semaphore = asyncio.Semaphore(limit)
            _file_send_semaphore_loop = running_loop
        async with _file_send_semaphore:
            payload = (await asyncio.to_thread(data)
                       if callable(data) else data)
            if payload is None:
                raise RuntimeError("Локальный файл отправки недоступен")
            sent_id = await asyncio.wait_for(
                _send_file(
                    chat_id, payload, filename, caption, reply_to, parse_mode,
                    silent, schedule, user_id=user_id,
                    voice_note=voice_note, video_note=video_note),
                timeout=180)
    except Exception as exc:  # noqa: BLE001
        error = exc
        _state_for(user_id)["error"] = f"media send: {exc}"
    if callback is not None:
        callback_error = None
        for attempt in range(3):
            try:
                await asyncio.to_thread(callback, sent_id, error)
                callback_error = None
                break
            except Exception as exc:  # noqa: BLE001
                callback_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.2 * (attempt + 1))
        if callback_error is not None:
            _state_for(user_id)["error"] = (
                f"media callback: {callback_error}")
    return sent_id


def queue_file(chat_id, data, filename, caption="", callback=None,
               reply_to=None, parse_mode=None, silent=False, schedule=None,
               user_id=None, voice_note=False, video_note=False):
    """Ставит медиа в уже существующий Telethon-loop и сразу возвращает
    concurrent Future. HTTP-запрос не ждёт загрузку файла в Telegram."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _ensure_loop()
    try:
        max_pending = max(1, int(os.environ.get(
            "TELEGRAM_FILE_QUEUE_MAX", "8")))
    except ValueError:
        max_pending = 8
    global _pending_file_sends
    with _pending_file_sends_lock:
        if _pending_file_sends >= max_pending:
            raise RuntimeError(
                "Очередь медиа заполнена — повторите отправку позже")
        _pending_file_sends += 1
    try:
        future = asyncio.run_coroutine_threadsafe(
            _queued_file_send(
                chat_id, data, filename, caption, callback, reply_to,
                parse_mode, silent, schedule, user_id=user_id,
                voice_note=voice_note, video_note=video_note),
            _loop)
    except Exception:
        with _pending_file_sends_lock:
            _pending_file_sends = max(0, _pending_file_sends - 1)
        raise

    def _release_slot(_future):
        global _pending_file_sends
        with _pending_file_sends_lock:
            _pending_file_sends = max(0, _pending_file_sends - 1)

    future.add_done_callback(_release_slot)
    return future


async def _delete_message(chat_id, message_id, revoke, user_id=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    message_ids = (message_id if isinstance(message_id, (list, tuple, set))
                   else [message_id])
    await client.delete_messages(int(chat_id),
                                 [int(value) for value in message_ids],
                                 revoke=bool(revoke))


def delete_message(chat_id, message_id, revoke=True, user_id=None):
    """Удаляет сообщение в самом Telegram. revoke=True — у всех (где это
    разрешено правилами TG: своё личное/групповое сообщение, либо если ты
    админ группы). revoke=False — удалить только из своего клиента."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_delete_message(chat_id, message_id, revoke, user_id=user_id))


def delete_messages(chat_id, message_ids, revoke=True, user_id=None):
    """Удаляет несколько сообщений одним Telegram-запросом."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    ids = [int(message_id) for message_id in message_ids]
    if not ids:
        return
    _call(_delete_message(chat_id, ids, revoke, user_id=user_id))


async def _edit_message(chat_id, message_id, text, user_id=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    await client.edit_message(int(chat_id), int(message_id), text)


def edit_message(chat_id, message_id, text, user_id=None):
    """Редактирует своё сообщение в Telegram."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_edit_message(chat_id, message_id, text, user_id=user_id))


async def _pin_message(chat_id, message_id, notify, user_id=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    await client.pin_message(int(chat_id), int(message_id),
                             notify=notify)


def pin_message(chat_id, message_id, notify=False, user_id=None):
    """Закрепляет сообщение в Telegram-чате. `notify=False` — закрепляем
    «тихо» (без шумного «вы закрепили это сообщение» всем участникам).
    Это симметрично UI-сценарию «📌 в контекстном меню»."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_pin_message(chat_id, message_id, notify, user_id=user_id))


async def _unpin_message(chat_id, message_id, user_id=None):
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    await client.unpin_message(int(chat_id), int(message_id))


def unpin_message(chat_id, message_id, user_id=None):
    """Снимает закреп с сообщения в Telegram-чате."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_unpin_message(chat_id, message_id, user_id=user_id))


async def _fetch_forum_topics(chat_id: int, user_id=None) -> list:
    """Тянет список тем у Telegram-форума через MTProto.
    Возвращает [{id, title, top_message_id}] или [] если чат не форум /
    Telethon не настроен."""
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        return []
    try:
        from telethon.tl.functions.channels import GetForumTopicsRequest
        entity = await client.get_input_entity(int(chat_id))
        # offset_date=0/offset_id=0 — с начала, limit=100 (хватает на
        # большинство форумов; для очень крупных можно пагинировать).
        res = await client(GetForumTopicsRequest(
            channel=entity, offset_date=0, offset_id=0,
            offset_topic=0, limit=100))
    except Exception:  # noqa: BLE001
        return []
    messages = {m.id: m for m in getattr(res, "messages", [])}
    users = {u.id: u for u in getattr(res, "users", [])}
    group = next((c for c in getattr(res, "chats", []) if getattr(c, "forum", False)), None)
    emoji_ids = [t.icon_emoji_id for t in res.topics if getattr(t, "icon_emoji_id", None)]
    emoji = {}
    if emoji_ids:
        try:
            from telethon.tl.functions.messages import GetCustomEmojiDocumentsRequest
            docs = await client(GetCustomEmojiDocumentsRequest(document_id=emoji_ids))
            emoji = {doc.id: attr.alt for doc in docs for attr in doc.attributes
                     if getattr(attr, "alt", None)}
        except Exception:
            pass  # The colored initial remains available.
    out = []
    for t in (getattr(res, "topics", None) or []):
        tid = getattr(t, "id", None)
        title = getattr(t, "title", None)
        if tid is None or not title:
            continue
        top = messages.get(getattr(t, "top_message", None))
        sender = users.get(getattr(top, "sender_id", None)) or getattr(top, "sender", None)
        date = getattr(top, "date", None)
        settings = getattr(t, "notify_settings", None)
        out.append({
            "id": int(tid),
            "title": title,
            "top_message_id": getattr(t, "top_message", None),
            "last_author": "Вы" if getattr(top, "out", False) else (_sender_name(sender) if sender else ""),
            "last_preview": (getattr(top, "message", "") or "")[:100],
            "last_time": date.astimezone().strftime("%H:%M") if date else "",
            "last_at": date.isoformat() if date else None,
            "unread": getattr(t, "unread_count", 0),
            "read_inbox_max_id": getattr(t, "read_inbox_max_id", None),
            "pinned": bool(getattr(t, "pinned", False)),
            "closed": bool(getattr(t, "closed", False)),
            "hidden": bool(getattr(t, "hidden", False)),
            "muted": (_notify_settings_muted(settings)
                      if getattr(settings, "mute_until", None) is not None else None),
            "icon": emoji.get(getattr(t, "icon_emoji_id", None)),
            "icon_color": getattr(t, "icon_color", None),
            "participants_count": getattr(group, "participants_count", None),
        })
    return out


# Кэш на список тем форум-чата. Запрос MTProto тяжёлый (~0.5-2 сек),
# а fetch_forum_topics дёргается при каждом открытии форум-контакта.
# Без кэша интерфейс тупит как раз там, где должен быстро отвечать.
_forum_topics_cache = {}  # chat_id -> (topics, monotonic_ts)
_FORUM_TOPICS_TTL = 60  # секунд


def fetch_forum_topics(chat_id: int, user_id=None) -> list:
    """Sync-обёртка с кэшем на 60 сек. Тянет темы форума с сервера
    Telegram через MTProto. Возвращает пустой список при любой ошибке."""
    if not is_configured() or not telethon_available():
        return []
    owner = _normalize_user_id(user_id)
    now = time.monotonic()
    cache_key = (owner, int(chat_id))
    cached = _forum_topics_cache.get(cache_key)
    if cached and now - cached[1] < _FORUM_TOPICS_TTL:
        return cached[0]
    try:
        topics = _call(_fetch_forum_topics(chat_id, user_id=owner),
                       timeout=20)
    except Exception:  # noqa: BLE001
        topics = []
    # Кэшируем даже пустой ответ — иначе при «not a forum» мы будем
    # лупиться по MTProto на каждом открытии. Пустота протухнет за 60 с.
    _forum_topics_cache[cache_key] = (topics, now)
    return topics


def invalidate_forum_topics_cache(chat_id: int = None):
    """Сбросить кэш (всю или для одного чата). Вызывать когда мы знаем,
    что в форуме создалась/переименовалась тема (например после новой
    `MessageActionTopicCreate`)."""
    if chat_id is None:
        _forum_topics_cache.clear()
    else:
        for key in list(_forum_topics_cache):
            if key[1] == int(chat_id):
                _forum_topics_cache.pop(key, None)


def cached_forum_topic(chat_id, topic_id, user_id):
    topics, _ = _forum_topics_cache.get((_normalize_user_id(user_id), int(chat_id)), ([], None))
    return next((t for t in topics if t["id"] == topic_id), {})


def _forum_message_topic(msg):
    header = getattr(msg, "reply_to", None)
    if not getattr(header, "forum_topic", False):
        return 1
    return getattr(header, "reply_to_top_id", None) or getattr(header, "reply_to_msg_id", None)


async def _refresh_channel(chat_id, owner):
    """Fetch one broadcast peer's privileges and actual pinned posts on open."""
    from telethon.tl.types import InputMessagesFilterPinned
    from telethon.tl.functions.channels import GetFullChannelRequest
    token = _lifecycle_token(owner)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        return None
    channel = await client.get_entity(int(chat_id))
    if not getattr(channel, 'broadcast', False):
        return None
    rights = getattr(channel, 'admin_rights', None)
    info = dict(can_post=bool(getattr(channel, 'creator', False)
                              or getattr(rights, 'post_messages', False)),
                subscribers=getattr(channel, 'participants_count', None),
                pins=None)
    if info['subscribers'] is None:
        try:
            full = await client(GetFullChannelRequest(channel))
            info['subscribers'] = getattr(full.full_chat, 'participants_count', None)
        except Exception:
            logger.debug('Subscriber count unavailable', exc_info=True)
    try:
        posts = await client.get_messages(channel, limit=100, filter=InputMessagesFilterPinned())
        by_id = {m.id: m for m in posts}
        known = await asyncio.to_thread(_telegram_message_states, owner, chat_id, list(by_id))
        existing = [(row[0], by_id[mid]) for mid, row in known.items() if mid in by_id]
        if existing:
            await asyncio.to_thread(_sync_telegram_message_snapshots, existing, owner)
        title = _chat_title(channel)
        for mid in sorted(by_id.keys() - known.keys()):
            msg = by_id[mid]
            text, kind = getattr(msg, 'message', None) or '', _media_kind(msg)
            if not text and not kind:
                continue
            date = getattr(msg, 'date', None)
            outgoing = bool(getattr(msg, 'out', False))
            await _persist_telegram_message(
                msg, chat_id, channel, title, 'channel', outgoing,
                'Вы' if outgoing else title, kind, text, user_id=owner, client=client,
                created_at=date.astimezone().replace(tzinfo=None) if date else None,
                download_media=False, notify=False, expected_lifecycle=token)
        info['pins'] = set(by_id)
    except Exception:
        logger.debug('Keeping cached Telegram channel pins', exc_info=True)
    return info if token == _lifecycle_token(owner) else None


def refresh_channel(chat_id, user_id):
    if not is_configured() or not telethon_available():
        return None
    try:
        return _call(_refresh_channel(chat_id, user_id), timeout=5)
    except Exception:
        logger.debug('Channel refresh unavailable', exc_info=True)
        return None


async def _refresh_forum_thread(chat_id, topic_id, owner):
    """Fetch one topic explicitly. Telegram's regular dialog sync spans all topics."""
    from telethon.tl.functions.messages import SearchRequest
    from telethon.tl.types import InputMessagesFilterPinned
    token = _lifecycle_token(owner)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        return None
    group = await client.get_entity(int(chat_id))
    if not getattr(group, 'forum', False):
        return None
    recent = await client.get_messages(group, limit=40, reply_to=topic_id if topic_id != 1 else None)
    pinned = None
    try:
        result = await client(SearchRequest(
            peer=group, q='', filter=InputMessagesFilterPinned(), top_msg_id=topic_id,
            min_date=None, max_date=None, offset_id=0, add_offset=0, limit=100,
            max_id=0, min_id=0, hash=0))
        pinned = {m.id: m for m in result.messages if _forum_message_topic(m) == topic_id}
    except Exception:
        pass  # Keep the local pins when search is unavailable.
    by_id = {m.id: m for m in recent if _forum_message_topic(m) == topic_id}
    by_id.update(pinned or {})
    known = await asyncio.to_thread(_telegram_message_states, owner, chat_id, list(by_id))
    for mid in sorted(by_id.keys() - known.keys()):
        msg = by_id[mid]
        text, kind = getattr(msg, 'message', None) or '', _media_kind(msg)
        if not text and not kind:
            continue
        outgoing = bool(getattr(msg, 'out', False))
        sender = getattr(msg, 'sender', None)
        date = getattr(msg, 'date', None)
        await _persist_telegram_message(
            msg, chat_id, group, _chat_title(group), 'group', outgoing,
            'Вы' if outgoing else _sender_name(sender), kind, text,
            author_tg_chat_id=getattr(sender, 'id', None), user_id=owner, client=client,
            created_at=date.astimezone().replace(tzinfo=None) if date else None,
            download_media=False, notify=False, expected_lifecycle=token)
    if token == _lifecycle_token(owner) and pinned is not None:
        return set(pinned)
    return None


def refresh_forum_thread(chat_id, topic_id, user_id):
    if not is_configured() or not telethon_available():
        return None
    try:
        return _call(_refresh_forum_thread(chat_id, topic_id, user_id), timeout=5)
    except Exception:
        return None


async def _forward_to_destination(client, source_chat_id, ids, target_chat_id, topic_id):
    if topic_id and topic_id != 1:
        from telethon.tl.functions.messages import ForwardMessagesRequest
        request = ForwardMessagesRequest(
            from_peer=await client.get_input_entity(int(source_chat_id)),
            to_peer=await client.get_input_entity(int(target_chat_id)),
            id=ids, top_msg_id=topic_id)
        updates = await client(request)
        return [update.message for update in updates.updates
                if getattr(update, "message", None) is not None]
    return await client.forward_messages(int(target_chat_id), ids, int(source_chat_id))


async def _forward_message(source_chat_id, message_id, target_chat_id,
                           user_id=None, topic_id=None):
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    res = await _forward_to_destination(client, source_chat_id, [int(message_id)],
                                        target_chat_id, topic_id)
    if not res:
        return None
    msg = res[0] if isinstance(res, list) else res

    # Записываем пересланное сразу в нашу БД, иначе UI ждёт NewMessage-эха
    # из Telethon, которое для forward'нутых нередко приходит с задержкой
    # или вовсе не приходит — и сообщение «теряется» в нашем чате, хотя в
    # Telegram оно ушло. Anti-dupe в `_handle_message` отбросит эхо, если
    # оно всё-таки прилетит позже.
    if msg is not None:
        try:
            chat = await client.get_entity(int(target_chat_id))
            chat_key = _chat_title(chat)
            from telethon.tl.types import (User as _TgUser, Chat as _TgChat,
                                           Channel as _TgChannel)
            if isinstance(chat, _TgUser):
                chat_type = "private"
            elif isinstance(chat, _TgChannel) and not getattr(chat, "megagroup", False):
                chat_type = "channel"
            else:
                chat_type = "group"
            kind = _media_kind(msg)
            text = getattr(msg, "message", None) or ""
            if text or kind is not None:
                await _persist_telegram_message(
                    msg, int(target_chat_id), chat, chat_key, chat_type,
                    True, "Вы", kind, text, user_id=owner, client=client,
                    defer_photo=True)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"forward_persist: {exc}"

    return getattr(msg, "id", None)


def forward_message(source_chat_id, message_id, target_chat_id, user_id=None, topic_id=None):
    """Пересылает сообщение из source-чата в target-чат через Telethon.
    Возвращает id нового сообщения в target."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_forward_message(source_chat_id, message_id, target_chat_id,
                                  user_id=user_id, topic_id=topic_id))


async def _forward_messages_bulk(source_chat_id, message_ids, target_chat_id,
                                 user_id=None, topic_id=None):
    """Массовый forward — одним запросом гонит несколько сообщений.
    Telegram сохраняет порядок и группирует медиа-альбомы. Локально для
    каждого результата пишем Messages+Attachment, чтобы UI не ждал echo."""
    owner = _normalize_user_id(user_id)
    state = _state_for(owner)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    ids = [int(x) for x in message_ids]
    res = await _forward_to_destination(client, source_chat_id, ids,
                                        target_chat_id, topic_id)
    msgs = res if isinstance(res, list) else [res]
    sent_ids = []
    try:
        chat = await client.get_entity(int(target_chat_id))
        chat_key = _chat_title(chat)
        from telethon.tl.types import (User as _TgUser, Chat as _TgChat,
                                       Channel as _TgChannel)
        if isinstance(chat, _TgUser):
            chat_type = "private"
        elif isinstance(chat, _TgChannel) and not getattr(
                chat, "megagroup", False):
            chat_type = "channel"
        else:
            chat_type = "group"
        for msg in msgs:
            if msg is None:
                continue
            sent_ids.append(int(getattr(msg, "id", 0)))
            try:
                kind = _media_kind(msg)
                text = getattr(msg, "message", None) or ""
                if text or kind is not None:
                    await _persist_telegram_message(
                        msg, int(target_chat_id), chat, chat_key,
                        chat_type, True, "Вы", kind, text,
                        user_id=owner, client=client, defer_photo=True)
            except Exception as exc:  # noqa: BLE001
                state["error"] = f"forward_bulk_persist: {exc}"
    except Exception as exc:  # noqa: BLE001
        state["error"] = f"forward_bulk_entity: {exc}"
    return sent_ids


def forward_messages_bulk(source_chat_id, message_ids, target_chat_id,
                          user_id=None, topic_id=None):
    """Sync-обёртка: пересылает список сообщений одним вызовом."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_forward_messages_bulk(
        source_chat_id, message_ids, target_chat_id, user_id=user_id, topic_id=topic_id),
        timeout=120)


def _sticker_set_from_message(msg):
    """Возвращает stickerset из Telegram-стикера или None для одиночного файла."""
    document = getattr(msg, "document", None)
    for attr in getattr(document, "attributes", []) or []:
        if getattr(attr, "stickerset", None) is not None:
            stickerset = attr.stickerset
            try:
                from telethon.tl.types import InputStickerSetEmpty
                if isinstance(stickerset, InputStickerSetEmpty):
                    return None
            except Exception:  # noqa: BLE001
                pass
            return stickerset
    return None


async def _save_sticker_from_message(chat_id, message_id, mode,
                                     user_id=None):
    owner = _normalize_user_id(user_id)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    msg = await client.get_messages(int(chat_id), ids=int(message_id))
    if msg is None or not getattr(msg, "sticker", None):
        raise RuntimeError("Это сообщение не является стикером")
    document = getattr(msg, "document", None)
    if document is None:
        raise RuntimeError("Telegram не отдал файл стикера")
    if mode == "single":
        from telethon.tl.functions.messages import FaveStickerRequest
        await client(FaveStickerRequest(id=document, unfave=False))
        return {"ok": True, "mode": "single"}
    if mode == "pack":
        stickerset = _sticker_set_from_message(msg)
        if stickerset is None:
            raise RuntimeError("У этого стикера нет доступного стикерпака")
        from telethon.tl.functions.messages import InstallStickerSetRequest
        await client(InstallStickerSetRequest(stickerset=stickerset,
                                              archived=False))
        return {"ok": True, "mode": "pack"}
    raise RuntimeError("Неизвестный режим сохранения")


def save_sticker_from_message(chat_id, message_id, mode, user_id=None):
    """Сохраняет Telegram-стикер: mode=single в избранное, mode=pack ставит пак."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_save_sticker_from_message(
        chat_id, message_id, mode, user_id=user_id), timeout=30)


async def _sticker_pack_from_message(chat_id, message_id, user_id=None):
    owner = _normalize_user_id(user_id)
    client = await _get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    msg = await client.get_messages(int(chat_id), ids=int(message_id))
    if msg is None or not getattr(msg, "sticker", None):
        raise RuntimeError("Это сообщение не является стикером")
    stickerset = _sticker_set_from_message(msg)
    if stickerset is None:
        raise RuntimeError("У этого стикера нет доступного стикерпака")
    from telethon.tl.functions.messages import GetStickerSetRequest
    pack = await client(GetStickerSetRequest(stickerset=stickerset, hash=0))
    docs = list(getattr(pack, "documents", []) or [])
    pack_set = getattr(pack, "set", None)
    title = getattr(pack_set, "title", None) or "Стикерпак"
    pack_key = _sticker_pack_key_from_set(stickerset, pack_set)
    items = []
    for doc in docs:
        mime = getattr(doc, "mime_type", None) or "application/octet-stream"
        alt = ""
        for attr in getattr(doc, "attributes", []) or []:
            alt = getattr(attr, "alt", None) or alt
        data = await client.download_media(doc, file=bytes)
        if not data:
            continue
        items.append({
            "id": str(getattr(doc, "id", "") or ""),
            "item_key": str(getattr(doc, "id", "") or ""),
            "mime": mime,
            "alt": alt,
            "data_url": "data:{};base64,{}".format(
                mime, base64.b64encode(data).decode("ascii")),
        })
    return {"ok": True, "title": title, "count": len(items),
            "pack_key": pack_key, "stickers": items}


def sticker_pack_from_message(chat_id, message_id, user_id=None):
    """Возвращает название и inline-превью стикеров из пака исходного сообщения."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    return _call(_sticker_pack_from_message(
        chat_id, message_id, user_id=user_id), timeout=90)


async def _reaction_options(chat_id, user_id):
    """Only standard emoji allowed in this dialog and included in this account."""
    from telethon.tl import functions, types
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    peer = await client.get_input_entity(int(chat_id))
    rules = None
    if isinstance(peer, types.InputPeerChannel):
        info = await client(functions.channels.GetFullChannelRequest(channel=peer))
        rules = info.full_chat.available_reactions
    elif isinstance(peer, types.InputPeerChat):
        info = await client(functions.messages.GetFullChatRequest(chat_id=peer.chat_id))
        rules = info.full_chat.available_reactions
    if isinstance(rules, types.ChatReactionsNone):
        return []
    allowed = None
    if isinstance(rules, types.ChatReactionsSome):
        allowed = {r.emoticon for r in rules.reactions if isinstance(r, types.ReactionEmoji)}
        if not allowed:
            return []
    available = await client(functions.messages.GetAvailableReactionsRequest(hash=0))
    premium = bool(getattr(await client.get_me(), 'premium', False))
    return [dict(emoji=item.reaction, title=item.title) for item in available.reactions
            if not item.inactive and (not item.premium or premium)
            and (allowed is None or item.reaction in allowed)]


def reaction_options(chat_id, user_id):
    return _call(_reaction_options(chat_id, user_id), timeout=12)


async def _send_reaction(chat_id, message_id, emoji, user_id=None):
    """Toggle: emoji=None или '' снимает мою реакцию."""
    from telethon.tl.functions.messages import SendReactionRequest
    from telethon.tl.types import ReactionEmoji
    client = await _get_client(user_id)
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram не авторизован")
    entity = await client.get_input_entity(int(chat_id))
    reactions = []
    if emoji:
        reactions = [ReactionEmoji(emoticon=emoji)]
    await client(SendReactionRequest(peer=entity, msg_id=int(message_id),
                                     reaction=reactions))


def send_reaction(chat_id, message_id, emoji, user_id=None):
    """Поставить (или снять, если emoji пуст) реакцию на сообщение."""
    if not is_configured() or not telethon_available():
        raise RuntimeError("Telegram-мост не настроен")
    _call(_send_reaction(chat_id, message_id, emoji, user_id=user_id))


def status(user_id=None, refresh=True) -> dict:
    if refresh and is_configured() and telethon_available():
        try:
            _call(_refresh_status(user_id), timeout=10)
        except Exception as exc:  # noqa: BLE001
            _state_for(user_id)["error"] = (
                "Не удалось обновить соединение с Telegram. "
                "Попробуйте ещё раз чуть позже.")
            logger.warning("Telegram status refresh failed for user_id=%s: %s",
                           _normalize_user_id(user_id),
                           exc.__class__.__name__)
    state = _state_for(user_id)
    resend_available_at = float(state.get("resend_available_at") or 0)
    resend_seconds = max(0, math.ceil(resend_available_at - time.time()))
    return {
        "available": telethon_available(),
        "configured": is_configured(),
        "authorized": state["authorized"],
        "qr_phase": qr_login_status(user_id)["phase"],
        "needs_password": state["needs_password"],
        "phone": state["phone"],
        "awaiting_code": bool(state.get("phone_code_hash")),
        "code_hint": state["code_hint"],
        "resend_supported": bool(state.get("resend_supported")),
        "resend_method": state.get("resend_method"),
        "resend_seconds": resend_seconds,
        "resend_available_at_ms": int(resend_available_at * 1000),
        # В state/log остаётся техническая причина, но в HTML не выводим
        # внутренние английские исключения Telethon/SQLite.
        "error": ("Telegram временно недоступен. Мост автоматически "
                  "попробует подключиться снова."
                  if state["error"] else None),
        "last_media_skip": state["last_media_skip"],
        "skip_muted": _skip_muted(),
        "skip_archived": _skip_archived(),
        "ghost_mode": ghost_mode_enabled(user_id),
    }
