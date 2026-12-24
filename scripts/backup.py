"""Take a full copy of the site (database and uploaded images) or restore one.

    python scripts/backup.py save kontturi-2027-01-18.zip
    python scripts/backup.py restore kontturi-2027-01-18.zip

Uses the same environment variables as the site and needs PostgreSQL's own
pg_dump and pg_restore, at least as new as the server. Restoring is only
allowed into an empty database, so a live site can never be overwritten.
The file holds user accounts and login keys: keep it encrypted and private.
"""
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()

from django.core.files.base import File  # noqa: E402
from django.core.files.storage import default_storage  # noqa: E402
from django.db import connection  # noqa: E402

DATABASE = "database.dump"
MEDIA = "media/"


def run(program, *arguments):
    """The password travels in the environment, never on the command line."""
    options = connection.settings_dict
    environment = {
        **os.environ,
        "PGHOST": options["HOST"], "PGPORT": str(options["PORT"] or 5432),
        "PGUSER": options["USER"], "PGPASSWORD": options["PASSWORD"], "PGDATABASE": options["NAME"],
        "PGSSLMODE": options["OPTIONS"].get("sslmode", "require"),
    }
    if options["OPTIONS"].get("sslrootcert"):
        environment["PGSSLROOTCERT"] = str(options["OPTIONS"]["sslrootcert"])
    subprocess.run([program, "--no-password", *arguments], env=environment, check=True)


def stored_files(folder=""):
    folders, files = default_storage.listdir(folder)
    for name in files:
        yield folder + name
    for name in folders:
        yield from stored_files(folder + name + "/")


def save(target):
    if target.exists():
        raise SystemExit(f"{target} already exists.")
    count = 0
    with tempfile.TemporaryDirectory() as folder:
        dump = Path(folder) / DATABASE
        run("pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--file={dump}")
        partial = target.with_name(target.name + ".part")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as archive:
            os.chmod(partial, 0o600)
            archive.write(dump, DATABASE)
            for name in stored_files():
                with default_storage.open(name) as source, archive.open(MEDIA + name, "w", force_zip64=True) as copy:
                    for chunk in source.chunks():
                        copy.write(chunk)
                count += 1
        partial.rename(target)
    print(f"Saved the database and {count} files to {target}.")


def restore(source):
    if connection.introspection.table_names():
        raise SystemExit("The database is not empty. Restore into a new, empty database.")
    connection.close()
    count = 0
    with zipfile.ZipFile(source) as archive, tempfile.TemporaryDirectory() as folder:
        if archive.testzip():
            raise SystemExit("The backup file is damaged.")
        dump = archive.extract(DATABASE, folder)
        run("pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction",
            f"--dbname={connection.settings_dict['NAME']}", dump)
        for entry in archive.infolist():
            name = entry.filename.removeprefix(MEDIA)
            if entry.filename.startswith(MEDIA) and name and not default_storage.exists(name):
                with archive.open(entry) as content:
                    default_storage.save(name, File(content))
                count += 1
    print(f"Restored the database and {count} files.")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in {"save", "restore"}:
        raise SystemExit(__doc__)
    {"save": save, "restore": restore}[sys.argv[1]](Path(sys.argv[2]))
