"""One-off removal of the oldest chat photos/videos authorised by the owner."""
import importlib.util
import os
import re
import stat
import sys
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, text

TARGET_KIB = 512 * 1024
PATH_PATTERN = re.compile(r'\d+/[0-9a-f]{32}\.enc')


def collect(connection):
    protected = set()
    for sql in (
        'SELECT avatar_path FROM contacts WHERE avatar_path IS NOT NULL',
        'SELECT author_avatar_path FROM messages WHERE author_avatar_path IS NOT NULL',
        'SELECT stored_path FROM saved_stickers',
        "SELECT stored_path FROM attachments WHERE kind IS NULL OR kind NOT IN ('image','video','video_note')",
        "SELECT stored_path FROM direct_attachments WHERE kind IS NULL OR kind NOT IN ('image','video','video_note')",
    ):
        protected.update(row[0] for row in connection.execute(text(sql)) if row[0])

    candidates = {}
    queries = (
        """SELECT a.stored_path, COALESCE(m.created_at, a.created_at)
           FROM attachments a JOIN messages m ON m.id = a.message_id
           WHERE a.user_id = m.user_id AND a.kind IN ('image','video','video_note')""",
        """SELECT a.stored_path, COALESCE(m.created_at, a.created_at)
           FROM direct_attachments a JOIN direct_messages m ON m.id = a.message_id
           WHERE a.kind IN ('image','video','video_note')""",
    )
    for query in queries:
        for path, created in connection.execute(text(query)):
            if not path or path in protected or not PATH_PATTERN.fullmatch(path) or not created:
                continue
            timestamp = created if isinstance(created, datetime) else datetime.fromisoformat(str(created))
            candidates[path] = min(timestamp, candidates.get(path, timestamp))
    return sorted(candidates.items(), key=lambda item: (item[1], item[0]))


def clean(connection, root, needed_bytes):
    root = os.path.realpath(root)
    needed_bytes = max(0, int(needed_bytes))
    if not needed_bytes:
        return 0, 0
    reclaimed = count = 0
    for path, _created in collect(connection):
        full = os.path.join(root, path)
        try:
            if os.path.commonpath((root, os.path.realpath(full))) != root:
                continue
            before = os.stat(full, follow_symlinks=False)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or max(before.st_mtime, before.st_atime) > time.time() - 15 * 60):
                continue
            # Abort for a file touched, replaced or changed since inspection.
            after = os.stat(full, follow_symlinks=False)
            if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_atime_ns) != (
                    after.st_ino, after.st_size, after.st_mtime_ns, after.st_atime_ns):
                continue
            os.unlink(full)
        except OSError:
            continue
        reclaimed += getattr(before, 'st_blocks', (before.st_size + 511) // 512) * 512
        count += 1
        if reclaimed >= needed_bytes:
            break
    return reclaimed, count


def main():
    import fcntl

    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        raise RuntimeError('Missing measured account usage')
    loader = importlib.util.spec_from_file_location('storage_diagnostic',
                                                    Path(__file__).with_name('storage-diagnostic.py'))
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    url = module.account_database_url()
    if not url:
        raise RuntimeError('No verified database connection')
    engine = create_engine(url, connect_args={'connect_timeout': 5})
    root = os.path.realpath(os.path.expanduser('~/synapse/media'))
    if root != '/home/synapseivan/synapse/media':
        raise RuntimeError('Unexpected media directory')
    with engine.connect() as connection:
        if connection.scalar(text('SELECT current_database()')) != 'synapseivan_synapse':
            raise RuntimeError('Unexpected database')
        pg_size = int(connection.scalar(text('SELECT pg_database_size(current_database())')))
        needed = max(0, int(sys.argv[1]) + (pg_size + 1023) // 1024 - TARGET_KIB) * 1024
        with open(Path(root) / '.cache-trim.lock', 'a+b') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            reclaimed, count = clean(connection, root, needed)
    print('old_media_freed', reclaimed // 1024)
    print('old_media_count', count)
    print('old_media_needed', needed // 1024)


if __name__ == '__main__':
    main()
