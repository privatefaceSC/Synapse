"""Bound the number of HTTP workers waiting on Telegram media I/O."""

import threading

# AlwaysData runs four request threads. Two slots keep capacity available for
# chat navigation and uploads even when Telegram is slow.
REMOTE_MEDIA_SLOTS = threading.BoundedSemaphore(2)
# Preview generation is low priority; retain another slot for streaming and
# visible contact avatars.
REMOTE_PREVIEW_SLOT = threading.BoundedSemaphore(1)
