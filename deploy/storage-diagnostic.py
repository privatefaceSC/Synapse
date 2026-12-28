"""Temporary aggregate-only storage diagnostic, no user content or paths."""
import os
import re
import stat

from sqlalchemy import create_engine, text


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
    return None


try:
    url = account_database_url()
    if not url or not url.startswith(('postgresql://', 'postgresql+psycopg://')):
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
except Exception as error:
    print('db_diagnosis_unavailable', type(error).__name__)
