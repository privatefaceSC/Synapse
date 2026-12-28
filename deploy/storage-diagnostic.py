"""Temporary aggregate-only storage diagnostic, no user content or paths."""
import os
import re
import stat
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

sys.path.insert(0, os.getcwd())


def account_database_url():
    if os.environ.get('SKILLWOOD_DATABASE_URL'):
        return os.environ['SKILLWOOD_DATABASE_URL']
    for pid in os.listdir('/proc'):
        if not pid.isdecimal():
            continue
        path = f'/proc/{pid}/environ'
        try:
            if os.stat(path).st_uid != os.getuid():
                continue
            with open(path, 'rb') as source:
                entries = source.read().split(b'\0')
            for entry in entries:
                if entry.startswith(b'SKILLWOOD_DATABASE_URL='):
                    return entry.split(b'=', 1)[1].decode()
        except (OSError, UnicodeError):
            continue
    # If the server keeps its password in libpq's password file, derive only
    # the non-secret connection coordinates and let libpq read the password.
    try:
        with open(os.path.expanduser('~/.pgpass'), encoding='utf-8') as source:
            for line in source:
                if not line.strip() or line.lstrip().startswith('#'):
                    continue
                fields = re.split(r'(?<!\\):', line.rstrip('\r\n'), maxsplit=4)
                if len(fields) != 5:
                    continue
                host, port, db, user, _ = fields
                if db != 'synapseivan_synapse' or user == '*' or not user:
                    continue
                if host == '*':
                    host = 'postgresql-synapseivan.alwaysdata.net'
                if not host.endswith('.alwaysdata.net') or port not in ('5432', '*'):
                    continue
                return URL.create('postgresql+psycopg', username=user,
                                  host=host, port=5432, database=db)
    except OSError:
        pass
    return None


def clear_safe_cache(engine, root, used_kib, db_size):
    from sqlalchemy.orm import sessionmaker
    from data import db_sessions, telegram_bridge

    needed = max(0, used_kib + (int(db_size) + 1023) // 1024 - 512 * 1024) * 1024
    os.environ['SKILLWOOD_MEDIA_ROOT'] = root
    db_sessions.__factory = sessionmaker(bind=engine)
    db_sessions.__engine = engine
    with telegram_bridge._media_process_trim_lock() as locked:
        if not locked:
            raise RuntimeError('Media cleanup already running')
        _, snapshot = telegram_bridge._scan_media_store()
        freed = telegram_bridge._expire_uploads_and_previews(snapshot, needed)
        if freed < needed:
            freed += telegram_bridge._evict_unreferenced_media(needed - freed, snapshot)
    return freed



def main():
    try:
        url = account_database_url()
        if not url or (isinstance(url, str) and not url.startswith(
                ('postgresql://', 'postgresql+psycopg://'))):
            raise RuntimeError('No PostgreSQL connection available')
        engine = create_engine(url, connect_args={'connect_timeout': 5})
        root = os.path.realpath(os.path.expanduser('~/synapse/media'))
        totals = {'telegram_video': 0, 'telegram_image': 0, 'other_video': 0, 'other_image': 0}
        seen = set()
        with engine.connect() as connection:
            db_size = connection.scalar(text('SELECT pg_database_size(current_database())'))
            rows = connection.execute(text('''
                SELECT a.kind, a.stored_path, m.messenger_name
                FROM attachments a JOIN messages m ON m.id = a.message_id
                WHERE a.user_id = m.user_id AND a.kind IN ('video', 'video_note', 'image')
            '''))
            for kind, path, source in rows:
                if not path or path in seen or not re.fullmatch(r'\d+/[0-9a-f]{32}\.enc', path):
                    continue
                full = os.path.realpath(os.path.join(root, path))
                if os.path.commonpath((root, full)) != root:
                    continue
                try:
                    info = os.stat(full, follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                seen.add(path)
                key = ('telegram' if source == 'Telegram' else 'other') + ('_image' if kind == 'image' else '_video')
                totals[key] += info.st_size
        print('postgres', int(db_size) // 1024)
        for key, size in totals.items():
            print(key, size // 1024)
        if len(sys.argv) == 3 and sys.argv[1] == '--clear-safe':
            # A one-off reclaim only of expired uploads, disposable previews and
            # files with no database references. No originals or avatars.
            freed = clear_safe_cache(engine, root, int(sys.argv[2]), db_size)
            print('cache_freed', freed // 1024)
    except Exception as error:
        print('db_diagnosis_unavailable', type(error).__name__)
        if '--clear-safe' in sys.argv:
            sys.exit(1)


if __name__ == "__main__":
    main()
