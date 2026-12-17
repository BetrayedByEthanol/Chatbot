"""Fixed connection profile and private credentials for the managed dev DB."""
from pathlib import Path
import os
import re
import stat

HOST, PORT, NAME, USER = "127.0.0.1", "55432", "persona_dev_managed", "persona_dev"
CONNECTION = dict(DEV_DB_HOST=HOST, DEV_DB_PORT=PORT, DEV_DB_NAME=NAME, DEV_DB_USER=USER)


def matches(profile):
    return all(profile.get(key) == value for key, value in CONNECTION.items())


def private_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Managed database directory must be owned and private (0700).")


def read_private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError("Managed database credential file must be owned and private (0600).")
        result = stream.read(1025)
    if len(result) > 1024:
        raise ValueError("Managed database credential file is invalid.")
    return result


def passfile(root):
    directory = Path(root) / ".dev-db"
    private_directory(directory)
    password = read_private(directory / "password")
    if not re.fullmatch(rb"[0-9a-f]{64}\n", password):
        raise ValueError("Managed database credential file is invalid.")
    path = directory / "pgpass"
    expected = f"{HOST}:{PORT}:{NAME}:{USER}:".encode() + password
    if read_private(path) != expected:
        raise ValueError("Managed database credential files do not match.")
    return path


def reset_pending(root):
    return os.path.lexists(Path(root)/".dev-db"/"reset.json")


def dashboard_lock(root):
    """Exclusive managed dashboard lifetime lock; reset never overlaps it."""
    from contextlib import contextmanager
    import fcntl
    @contextmanager
    def acquire():
        directory=Path(root)/".dev-db"
        private_directory(directory)
        fd=os.open(directory/"admin.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
        try:
            info=os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
                    or info.st_mode&0o077 or info.st_nlink!=1):
                raise ValueError("Unsafe managed dashboard lock.")
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    return acquire()
