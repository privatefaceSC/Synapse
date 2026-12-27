"""Temporary aggregate-only account usage inspection."""
import json
import os
import pathlib
import subprocess

home = pathlib.Path.home()
app = home / "synapse"
media = app / "media"

def du(path):
    if not path.exists():
        return 0
    r = subprocess.run(["du", "-skx", "--", str(path)], capture_output=True, timeout=90)
    if r.returncode:
        return -1
    return int(r.stdout.split()[0])

result = {"home": du(home), "app": du(app), "media": du(media),
          "venv": du(app / ".venv"), "git": du(app / ".git"),
          "db_files": du(app / "db"), "admin": du(home / "admin"),
          "cache": du(home / ".cache")}
result.update({
    "git_objects": du(app / ".git" / "objects"),
    "git_packs": du(app / ".git" / "objects" / "pack"),
    "sqlite_main": du(app / "db" / "blogs.db"),
    "logs": du(home / "admin" / "logs"),
    "admin_tmp": du(home / "admin" / "tmp"),
})
site_packages = list((app / ".venv" / "lib").glob("python*/site-packages"))
if site_packages:
    site = site_packages[0]
    result["site_packages"] = du(site)
    for package in ("imageio_ffmpeg", "cryptography", "telethon", "sqlalchemy", "pip", "psycopg_binary", "pytest"):
        result[package] = du(site / package)
groups = {"message": 0, "previews": 0, "staging": 0,
          "avatars": 0, "stickers": 0, "other": 0}
for root, dirs, files in os.walk(media, followlinks=False):
    for file in files:
        path = pathlib.Path(root) / file
        try:
            s = path.stat(follow_symlinks=False)
            if not path.is_file() or path.is_symlink():
                continue
        except OSError:
            continue
        parts = path.relative_to(media).parts
        if len(parts) == 2 and parts[0].isdigit() and file.endswith(".enc"):
            group = "message"
        elif "tg_previews" in parts:
            group = "previews"
        elif "upload_staging" in parts:
            group = "staging"
        elif "avatar" in str(parts).lower():
            group = "avatars"
        elif "stickers" in parts:
            group = "stickers"
        else:
            group = "other"
        groups[group] += s.st_blocks * 512
result["groups"] = {k: round(v / 1024) for k, v in groups.items()}
print(json.dumps(result, separators=(",", ":")))
