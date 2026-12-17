"""Explicit destructive reset of the checkout-owned synthetic database.

Caller holds ManagedDB.exclusive. No FORCE, Docker volume deletion, adoption
or external DSN. A private intent journal makes an interrupted reset resumable.
"""
from contextlib import contextmanager
import json
import os
import sys
from pathlib import Path
from uuid import UUID
from scripts import dev_db as db
from scripts import dev_db_config as cfg
from scripts import dev_tasks as tasks


def _marker(managed):
    return managed.directory/"reset.json"


def _sync(directory):
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_intent(managed):
    if not cfg.reset_pending(managed.root):
        return None
    cfg.private_directory(managed.directory)
    # This file contains only nonsecret profile fields, label and original OID.
    try:
        value=json.loads(cfg.read_private(_marker(managed)))
        if set(value)!={"project","old_oid","profile","label"} or value["project"]!=managed.project:
            raise ValueError
        if type(value["old_oid"]) is not int or value["old_oid"]<=0:
            raise ValueError
        profile=tasks.validate(value["profile"])
        if not cfg.matches(profile) or profile["DEV_ROUTING"]!="legacy":
            raise ValueError
        if not isinstance(value["label"],str) or not 1<=len(value["label"])<=80 or any(
                ord(c)<32 or ord(c)==127 for c in value["label"]):
            raise ValueError
        return value
    except (OSError,ValueError,TypeError,KeyError):
        raise db.DevDBError("Unsafe or invalid reset intent; manual review required.") from None


def write_intent(managed,intent):
    raw=json.dumps(intent,separators=(",",":"),ensure_ascii=False).encode("utf-8")
    if len(raw)>1024:
        raise db.DevDBError("Reset intent exceeds private file limit.")
    # Atomic publication before any destructive database action.
    import tempfile
    fd,path=tempfile.mkstemp(prefix=".reset-",dir=managed.directory)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.link(path,_marker(managed))
    finally:
        os.unlink(path)
    _sync(managed.directory)


@contextmanager
def maintenance(managed):
    import psycopg
    _,container=managed.resources()
    if not container:
        raise db.DevDBError("Managed PostgreSQL container missing; inspect owned resources.")
    managed.credentials()
    if not container["State"]["Running"]:
        managed.compose("up","-d","--no-recreate","postgres")
    if any(k.startswith("PG") and k!="PGPASSFILE" for k in os.environ):
        raise db.DevDBError("Clear ambient PG* overrides except PGPASSFILE.")
    password=cfg.read_private(managed.directory/"password").decode("ascii").strip()
    import time
    for attempt in range(60):
        try:
            conn=psycopg.connect(host=cfg.HOST,port=cfg.PORT,dbname="postgres",user=cfg.USER,
                         password=password,autocommit=True,connect_timeout=3,
                         options="-c lock_timeout=3000 -c statement_timeout=120000")
            break
        except psycopg.OperationalError:
            if attempt==59:
                raise db.DevDBError("Managed PostgreSQL maintenance connection unavailable.") from None
            time.sleep(1)
    with conn:
        yield conn


def database_row(conn):
    row=conn.execute("""SELECT oid,pg_get_userbyid(datdba),datallowconn FROM pg_database
        WHERE datname=%s AND NOT datistemplate""",(cfg.NAME,)).fetchone()
    if row and row[1]!=cfg.USER:
        raise db.DevDBError("Managed database owner mismatch.")
    return row


def verify_original(managed,profile):
    with managed.connect(allow_reset=True) as conn:
        db.require_idle_db(conn)
        db.require_journal(conn,managed.project)
        db.pending(db.migration_plan(managed.root),db.history(conn))
        row=conn.execute("""SELECT b.user_id,b.instance_id,b.principal_id,p.label
            FROM persona_dev_setup.bootstrap b JOIN persona_instances p
            ON p.id=b.instance_id AND p.user_id=b.user_id WHERE b.singleton""").fetchone()
        if row is None or tuple(map(str,row[:3]))!=tuple(profile[k] for k in
                ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID")):
            raise db.DevDBError("Reset requires the original managed bootstrap profile.")
        from persona_agent.restore_startup import startup_blockers
        if startup_blockers(conn):
            raise db.DevDBError("Restore startup is blocked; do not reset through this workflow.")
        return row[3]


def reset(managed,*,model=None):
    """Destructive only after explicit caller approval; caller holds runtime lock."""
    try:
        with cfg.dashboard_lock(managed.root):
            return _reset(managed,model=model)
    except BlockingIOError:
        raise db.DevDBError("Close the managed dashboard before reset.") from None


def _reset(managed,*,model=None):
    """Resumable, no auto-drop of replacement."""
    from psycopg import sql
    plan=db.migration_plan(managed.root)
    intent=read_intent(managed)
    with maintenance(managed) as control:
        if not control.execute("SELECT pg_try_advisory_lock(354004)").fetchone()[0]:
            raise db.DevDBError("Another reset is active.")
        old=database_row(control)
        ident=sql.Identifier(cfg.NAME)
        if intent is None:
            current=tasks.load(managed.profile)
            if not cfg.matches(current) or old is None or not old[2]:
                raise db.DevDBError("Reset requires an existing managed bootstrap database.")
            label=verify_original(managed,current) or "Development persona"
            if not isinstance(label,str) or not 1<=len(label)<=80 or any(ord(c)<32 or ord(c)==127 for c in label):
                raise db.DevDBError("Existing persona label is not safe for reset; review it first.")
            profile=tasks.validate(dict(current,DEV_ROUTING="legacy",DEV_MODEL=model or current["DEV_MODEL"]))
            intent={"project":managed.project,"old_oid":old[0],"profile":profile,"label":label}
            # Verify safe cache files before committing to destruction.
            for kind in ("application","inspection"):
                path=managed.directory/f"local-{kind}.json"
                if os.path.lexists(path):
                    cfg.read_private(path)
            write_intent(managed,intent)
        profile=intent["profile"]
        if old is not None and old[0]==intent["old_oid"]:
            # An interrupted drop may have left connection admission disabled.
            # Reopen only this exact recorded database, then revalidate identity.
            if not old[2]:
                control.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(ident))
            current=tasks.load(managed.profile)
            if not cfg.matches(current) or any(current[k]!=profile[k] for k in
                    ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID","DEV_RUNTIME_DIR")):
                raise db.DevDBError("Original deployment scope changed; manual review required.")
            verify_original(managed,profile)
            control.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(ident))
            try:
                # DROP without FORCE atomically refuses any racing client.
                control.execute(sql.SQL("DROP DATABASE {}").format(ident))
            except Exception:
                control.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(ident))
                raise db.DevDBError("Database still in use or reset blocked; close clients and retry.") from None
            old=None
        if old is None:
            control.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(
                ident,sql.Identifier(cfg.USER)))
        # Never drop a new database on resume. Existing journal must match;
        # unjournaled nonempty replacement is refused by initialize_journal.
        with managed.connect(allow_reset=True) as conn:
            db.apply_migrations(conn,managed.project,plan)
            receipt,_=db.bootstrap(conn,managed.project,plan,intent["label"])
        user,_,instance,principal=receipt
        fresh=tasks.validate(dict(profile,DEV_USER_ID=str(user),DEV_INSTANCE_ID=str(instance),
                                  DEV_PRINCIPAL_ID=str(principal)))
        # A concurrent manual profile edit must not be overwritten.
        current=tasks.load(managed.profile)
        if (tuple(current[k] for k in ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID"))
                not in (tuple(profile[k] for k in ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID")),
                        tuple(fresh[k] for k in ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID")))
                or not cfg.matches(current)):
            raise db.DevDBError("Development profile changed during reset; manual review required.")
        tasks.save(managed.profile,fresh)
        for kind in ("application","inspection"):
            path=managed.directory/f"local-{kind}.json"
            if os.path.lexists(path):
                cfg.read_private(path)
                path.unlink()
        _sync(managed.profile.parent)
        _marker(managed).unlink()
        _sync(managed.directory)
        return fresh


def interactive_reset(managed):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise db.DevDBError("Reset requires a trusted interactive terminal.")
    prior=read_intent(managed)
    profile=prior["profile"] if prior else tasks.load(managed.profile)
    if not cfg.matches(profile):
        raise db.DevDBError("Reset is limited to the managed synthetic development database.")
    model=profile["DEV_MODEL"]
    if not model:
        model=input("Installed local Ollama model for fresh legacy configuration: ").strip()
        tasks.validate(dict(profile,DEV_ROUTING="legacy",DEV_MODEL=model))
    print("PERMANENTLY DELETE all managed database contents, including memory, conversations, goals, models, budgets and credentials.")
    print("Close dashboard and clients, stop runtime/evaluation. Keep local Docker volume, DB password, persona label and model tag; regenerate IDs.")
    if input("Type RESET DEVELOPMENT DATABASE to confirm: ")!="RESET DEVELOPMENT DATABASE":
        print("No changes.")
        return
    reset(managed,model=model)
    print("Fresh managed database, migrations and initial persona ready. Run just run-all.")
