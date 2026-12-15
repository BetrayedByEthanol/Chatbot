"""Linux same-UID local IPC. No TCP, cookies, credentials on disk or PID signals."""
import json
import os
from pathlib import Path
import socket
import stat

MAX_REQUEST=65536
MAX_RESPONSE=2*1024*1024
APP_SOCKET="application.sock"
CONTROL_SOCKET="control.sock"


class LocalUnavailable(Exception):
    pass


def runtime_directory(value=None,*,create=False):
    if not hasattr(os,"getuid") or not hasattr(socket,"AF_UNIX") or not hasattr(socket,"SO_PEERCRED"):
        raise LocalUnavailable("Linux local transport required")
    xdg=os.environ.get("XDG_RUNTIME_DIR")
    default=Path(xdg)/"persona-local" if xdg else Path(f"/tmp/persona-local-{os.getuid()}")
    path=Path(value or os.environ.get("PERSONA_RUNTIME_DIR") or default)
    if not path.is_absolute() or ".." in path.parts or len(os.fsencode(path/APP_SOCKET))>=104:
        raise LocalUnavailable("runtime directory must be a short absolute path")
    # Validate ancestry before even creating a directory. Sticky /tmp is
    # allowed; the runtime directory itself must be private and owned.
    for parent in path.parents:
        p=parent.lstat()
        if not stat.S_ISDIR(p.st_mode) or p.st_uid not in (0,os.getuid()) or (
                p.st_mode&0o022 and not p.st_mode&stat.S_ISVTX):
            raise LocalUnavailable("unsafe runtime directory ancestry")
    if create:
        path.mkdir(mode=0o700,exist_ok=True)
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077:
        raise LocalUnavailable("runtime directory must be a private owned directory")
    return path


def same_uid(peer):
    import struct
    _,uid,_=struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    return uid==os.getuid()


def exchange(directory,endpoint,payload,*,timeout=310):
    if endpoint not in (APP_SOCKET,CONTROL_SOCKET):
        raise LocalUnavailable("invalid local endpoint")
    path=runtime_directory(directory)/endpoint
    s=path.lstat()
    if not stat.S_ISSOCK(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077:
        raise LocalUnavailable("unsafe local endpoint")
    raw=json.dumps(payload,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode()+b"\n"
    if len(raw)>MAX_REQUEST:
        raise LocalUnavailable("request too large")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as peer:
        peer.settimeout(timeout)
        peer.connect(str(path))
        if not same_uid(peer):
            raise LocalUnavailable("unexpected server principal")
        peer.sendall(raw)
        with peer.makefile("rb") as reader:
            line=reader.readline(MAX_RESPONSE+1)
        if not line.endswith(b"\n") or len(line)>MAX_RESPONSE:
            raise LocalUnavailable("invalid local response")
        result=json.loads(line)
        if type(result) is not dict:
            raise LocalUnavailable("invalid local response")
        return result


def control(directory,action,*,timeout=3):
    return exchange(directory,CONTROL_SOCKET,{"action":action},timeout=timeout)


def worker_control(directory,change,*,timeout=3):
    """Fixed same-UID worker command; the supervisor checks epoch/revision."""
    from .worker_control_contracts import WorkerChange
    if type(change) is not WorkerChange:
        raise LocalUnavailable("invalid worker change")
    return exchange(directory,CONTROL_SOCKET,{"action":"worker-control",
                    "change":change.model_dump(mode="json")},timeout=timeout)


def application_request(directory,token,request,*,timeout=310):
    return exchange(directory,APP_SOCKET,{"token":token,"request":request},timeout=timeout)
