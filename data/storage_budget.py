"""Disk budget for the AlwaysData account. Measurements run off the request path."""

import logging
import os
import subprocess
import time


logger = logging.getLogger(__name__)
MIB = 1024 ** 2
_budget = None
_measured_at = None


def account_quota():
    # This deployment shares one quota between PostgreSQL and the home directory.
    # Other installations retain their existing media-only limits by default.
    default = 1024 if os.environ.get('SKILLWOOD_MEDIA_ROOT') == (
        '/home/synapseivan/synapse/media') else 0
    try:
        return max(0, int(os.environ.get('SKILLWOOD_ACCOUNT_DISK_MB', default))) * MIB
    except ValueError:
        return default * MIB


def _other_usage(root):
    home = os.path.realpath(os.path.expanduser('~'))
    media = os.path.realpath(root)
    if (home == '/' or home == media or os.path.commonpath((home, media)) != home
            or any(c in media for c in '*?[')):
        raise ValueError('media outside account')
    # Never traverse the media tree twice. This scan runs at most once per hour.
    result = subprocess.run(
        ['du', '-skx', '--exclude=' + media, '--', home],
        capture_output=True, check=True, timeout=90)
    used = int(result.stdout.split()[0]) * 1024
    from data import db_sessions
    from sqlalchemy import text
    with db_sessions.create_session() as db:
        if db.get_bind().dialect.name == 'postgresql':
            used += int(db.scalar(text('SELECT pg_database_size(current_database())')))
    return used


def refresh(root):
    global _budget, _measured_at
    quota = account_quota()
    if not quota or (_measured_at is not None and time.monotonic() - _measured_at < 3600):
        return
    try:
        other = _other_usage(root)
    except Exception as exc:
        # A failed measurement must never disable the limit or block the sweep.
        logger.warning('Using fallback media budget (%s)', type(exc).__name__)
        return
    # Keep a hard floor for the database, and a larger soft reserve for
    # interactive uploads. Background media should not spend that reserve.
    _budget = max(1, quota - other - 16 * MIB)
    _measured_at = time.monotonic()


def media_limit(configured):
    quota = account_quota()
    if not quota:
        return configured
    # Leave space for competing writes, database growth and temporary files.
    cap = _budget if _budget is not None else quota // 4
    return min(configured or cap, cap)


def cache_target(configured, limit):
    if not account_quota() or not configured:
        return configured
    return min(configured, max(1, limit // 2, limit - 64 * MIB))
