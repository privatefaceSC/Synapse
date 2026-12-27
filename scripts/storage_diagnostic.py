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
counts = subprocess.run(["git", "count-objects", "-v"], cwd=app,
                        capture_output=True, check=True, timeout=15).stdout.decode()
git_data = dict(line.split(": ", 1) for line in counts.splitlines())
command = ["nice", "-n", "15", "git", "-c", "pack.threads=1", "-c",
           "pack.windowMemory=16m", "-c", "core.deltaBaseCacheLimit=4m",
           "pack-objects", "--all", "--reflog", "--unpacked",
           "--incremental", "--stdout"]
process = subprocess.Popen(command, cwd=app, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
packed = 0
while True:
    chunk = process.stdout.read(65536)
    if not chunk:
        break
    packed += len(chunk)
    if packed > 32 * 1024 * 1024:
        process.terminate()
        break
process.wait(timeout=90)
print(json.dumps({"loose": git_data["size"], "loose_count": git_data["count"],
                  "packed": git_data["size-pack"], "packed_count": git_data["packs"],
                  "estimate_bytes": packed, "estimate_return": process.returncode},
                 separators=(",", ":")))
