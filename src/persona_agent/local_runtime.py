"""F6a persistent local supervisor; OS-owned control, authenticated application."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass,field
import fcntl
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from uuid import uuid4

from .worker_control_contracts import WorkerChange, WorkerSnapshot, WorkerView, DRAIN_SECONDS

from .local_transport import (
    APP_SOCKET,CONTROL_SOCKET,MAX_REQUEST,MAX_RESPONSE,LocalUnavailable,
    runtime_directory,same_uid,control,
)
from .local_worker import CORE_WORKERS,OPTIONAL_WORKERS,WORKERS
from .model_runtime_settings import RuntimeModelSettings, startup_model_settings

# Schema feature sentinels, not a full migration journal/checksum proof.
SCHEMA_TABLES=("persona_selection","application_sessions","operations","outbox",
               "model_registry_revisions","operational_capability_policy","memory_erasure_requests","application_lifecycle_approvals","application_lifecycle_denials","procedure_admin_grant_withdrawals","operator_reconciliation_receipts","research_admin_grant_withdrawals","persona_role_revisions","memory_retention_reviews","procedure_publish_grant_withdrawals","diagnostic_retention_receipts","memory_source_withdrawals","memory_erasure_preparations")


@dataclass(frozen=True)
class Settings:
    dsn:str=field(repr=False)
    model:str|None
    registry:bool
    workers:tuple[str,...]
    model_settings:RuntimeModelSettings|None=None

    @classmethod
    def from_env(cls,env):
        dsn=env.get("PERSONA_APPLICATION_DSN")
        model=env.get("PERSONA_APPLICATION_MODEL")
        mode=env.get("PERSONA_MODEL_ROUTING","legacy")
        # Existing legacy background model workers use this default endpoint.
        if (not dsn or mode not in ("legacy","registry") or
            (mode=="legacy" and (not model or env.get("PERSONA_APPLICATION_MODEL_URL",
                "http://127.0.0.1:11434")!="http://127.0.0.1:11434"))):
            raise LocalUnavailable("invalid local runtime configuration")
        workers=tuple(env.get("PERSONA_LOCAL_WORKERS",",".join(CORE_WORKERS)).split(","))
        if not workers or len(set(workers))!=len(workers) or any(w not in WORKERS for w in workers):
            raise LocalUnavailable("invalid worker selection")
        if mode=="legacy":
            from .legacy_inference import legacy_inference_settings
            for workload,role in (("CONVERSATION",None),("SUMMARY","summary"),
                                  ("COGNITIVE_REFLECTION","cognition"),("GOAL_EVALUATION","goal-evaluation")):
                if role is None or role in workers:
                    try:
                        legacy_inference_settings(workload,env)
                    except ValueError:
                        raise LocalUnavailable("invalid legacy inference configuration") from None
        return cls(dsn,model,mode=="registry",workers,
                   startup_model_settings(model,mode=="registry",workers,env))


def check_dependencies(settings,*,probe=True,env=None):
    env=os.environ if env is None else env
    from .restore_startup import external_startup_blockers,startup_blockers
    result={"database":"UNAVAILABLE","schema":"NOT_CHECKED","provider":"NOT_CHECKED",
            "restore_startup":"NOT_CHECKED","restore_blockers":[]}
    external=external_startup_blockers(env)
    if external:
        result.update(restore_startup="BLOCKED",restore_blockers=external)
        return result
    try:
        import psycopg
        with psycopg.connect(settings.dsn,autocommit=True,connect_timeout=3,
                             options="-c statement_timeout=3000 -c lock_timeout=1000") as conn:
            result["database"]="REACHABLE"
            rows=conn.execute("SELECT name,to_regclass(name) IS NOT NULL FROM unnest(%s::text[]) AS names(name)",
                              (list(SCHEMA_TABLES),)).fetchall()
            missing=[name for name,exists in rows if not exists]
            # Detect the final F5d owner revision field as well.
            version=conn.execute("""SELECT EXISTS(SELECT 1 FROM information_schema.columns
                        WHERE table_schema=current_schema() AND table_name='cognitive_reflections'
                          AND column_name='review_version')""").fetchone()[0]
            recovery=conn.execute("""SELECT EXISTS(SELECT 1 FROM information_schema.columns
                        WHERE table_schema=current_schema() AND table_name='application_sessions'
                          AND column_name='lifecycle_only')""").fetchone()[0]
            missing=missing+([] if version else ["cognitive_reflections.review_version"])+(
                [] if recovery else ["application_sessions.lifecycle_only"])
            result["schema"]="FEATURE_SENTINELS_PRESENT" if not missing else "INCOMPLETE"
            result["missing_features"]=missing
            blockers=startup_blockers(conn,env=env,full=True)
            result.update(restore_startup="BLOCKED" if blockers else "PREACTIVATION_READY",
                          restore_blockers=blockers)
            if blockers:
                return result
    except Exception:
        return result
    if settings.registry:
        result["provider"]="REGISTRY_OWNER_PROBE_REQUIRED"
    elif probe:
        # No proxy, redirects, model inference, secret header or private input.
        import http.client
        conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=3)
        try:
            conn.request("GET","/api/tags")
            response=conn.getresponse()
            raw=response.read(1024*1024+1)
            if response.status!=200 or len(raw)>1024*1024:
                raise ValueError("invalid provider inventory")
            models={item["name"] for item in json.loads(raw)["models"]}
            needed={settings.model}
            if "summary" in settings.workers:
                needed.add(env.get("SUMMARY_MODEL") or settings.model)
            if "cognition" in settings.workers:
                needed.add(env.get("COGNITIVE_MODEL") or settings.model)
            if "goal-evaluation" in settings.workers:
                needed.add(env.get("OLLAMA_MODEL") or settings.model)
            result["provider"]="MODELS_LISTED" if all(m in models or f"{m}:latest" in models for m in needed) else "MODEL_NOT_LISTED"
        except Exception:
            result["provider"]="UNAVAILABLE"
        finally:
            conn.close()
    return result


def service_environment(env):
    # Application and inspection bearers belong only to clients, not the
    # runtime and child processes. Keep operator DB/provider configuration.
    return {k:v for k,v in env.items() if k!="PERSONA_APPLICATION_TOKEN"
            and not k.startswith(("PERSONA_INSPECTION_","PERSONA_ADMIN_",
                                  "PERSONA_SESSION_ISSUER_","PERSONA_MODEL_ADMIN_","PERSONA_ROLE_","PERSONA_GLOBAL_HEALTH_",
                                  "PERSONA_MODEL_KEY_"))}


def _ready(report):
    return (report["database"]=="REACHABLE" and report["schema"]=="FEATURE_SENTINELS_PRESENT"
            and report.get("restore_startup")=="PREACTIVATION_READY"
            and report["provider"] in ("MODELS_LISTED","REGISTRY_OWNER_PROBE_REQUIRED"))


def _lock(directory):
    path=directory/"owner.lock"
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077 or s.st_nlink!=1:
            raise LocalUnavailable("unsafe runtime lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _listen(directory,name):
    path=directory/name
    try:
        s=path.lstat()
        if not stat.S_ISSOCK(s.st_mode) or s.st_uid!=os.getuid():
            raise LocalUnavailable("refusing to replace non-socket endpoint")
        path.unlink()
    except FileNotFoundError:
        pass
    server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    try:
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(16)
        server.setblocking(False)
        return server
    except BaseException:
        server.close()
        raise


def _send(peer,value):
    raw=json.dumps(value,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode()+b"\n"
    if len(raw)>MAX_RESPONSE:
        raw=b'{"type":"error","code":"RESPONSE_TOO_LARGE"}\n'
    peer.sendall(raw)


class Supervisor:
    """One runtime owns all child Popen handles; never kill by saved PID."""
    def __init__(self,directory,lock_fd,application,settings,dependencies,*,spawn=None,diagnostics=None):
        self.directory=directory
        self.lock_fd=lock_fd
        self.app=application
        self.settings=settings
        self.dependencies=dependencies
        from .diagnostic_level_control import RuntimeDiagnosticLevels
        self.diagnostic_levels=RuntimeDiagnosticLevels(diagnostics,settings.workers)
        self.spawn=spawn or self._spawn
        self.children={}
        self.failures={}
        self.next_restart={}
        self.attempts={}
        # Deployment-local overrides; the startup allowlist remains fixed.
        self.worker_epoch=uuid4()
        self.worker_enabled=set(settings.workers)
        self.worker_revisions={role:0 for role in WORKERS}
        self.worker_drains={}
        self.worker_drain_timeouts=set()
        self.active=set()
        self.mutex=threading.Lock()
        self.draining=False
        self.force=False
        self.started=time.monotonic()
        self.shutdown=threading.Event()

    def _spawn(self,role):
        return subprocess.Popen([sys.executable,"-m","persona_agent.local_worker",role,str(os.getpid())],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            pass_fds=(self.lock_fd,),close_fds=True,env=service_environment(os.environ))

    def _alive(self,role):
        child=self.children.get(role)
        return child is not None and child.poll() is None

    def _worker_changed(self,role):
        self.worker_revisions[role]+=1

    def maintain(self):
        if self.draining:
            return
        now=time.monotonic()
        for role in self.settings.workers:
            alive=self._alive(role)
            if role in self.worker_drains:
                if now>=self.worker_drains[role] and role not in self.worker_drain_timeouts:
                    # The deadline is for an observed exit, not an inferred
                    # historical exit time. Never start a late replacement.
                    self.worker_enabled.discard(role)
                    self.worker_drain_timeouts.add(role)
                    self._worker_changed(role)
                if not alive:
                    del self.worker_drains[role]
                    self._worker_changed(role)
                if alive:
                    continue
            if role not in self.worker_enabled or alive:
                continue
            if now<self.next_restart.get(role,0):
                continue
            attempts=[x for x in self.attempts.get(role,[]) if now-x<60]
            self.attempts[role]=attempts
            if len(attempts)>=5:
                self.failures[role]="RESTART_LIMIT"
                self.next_restart[role]=now+60
                self._worker_changed(role)
                continue
            attempts.append(now)
            self._worker_changed(role)
            try:
                self.children[role]=self.spawn(role)
                self.failures.pop(role,None)
            except OSError:
                self.failures[role]="SPAWN_FAILED"
            self.next_restart[role]=now+min(2**(len(attempts)-1),16)

    def worker_snapshot(self):
        now=time.monotonic()
        rows=[]
        for role in WORKERS:
            configured=role in self.settings.workers
            enabled=role in self.worker_enabled
            alive=self._alive(role)
            deadline=self.worker_drains.get(role)
            timed_out=role in self.worker_drain_timeouts
            retry=max(0,self.next_restart.get(role,0)-now)
            if not configured:
                state="NOT_CONFIGURED"
            elif self.draining:
                state="SUPERVISOR_DRAINING"
            elif deadline is not None:
                state="DRAIN_TIMEOUT" if timed_out else ("RESTART_PENDING" if enabled else "DRAINING")
            elif not enabled:
                state="DISABLED"
            elif alive:
                state="RUNNING"
            elif self.failures.get(role)=="RESTART_LIMIT" and retry>0:
                state="RESTART_LIMIT"
            elif self.failures.get(role)=="SPAWN_FAILED":
                state="SPAWN_FAILED"
            elif retry>0:
                state="BACKOFF"
            else:
                state="WAITING"
            rows.append(WorkerView(role=role,configured=configured,enabled=enabled,
                revision=str(self.worker_revisions[role]),state=state,process_alive=alive,
                last_drain_timed_out=timed_out,
                drain_remaining_seconds=min(DRAIN_SECONDS,max(0,deadline-now)) if deadline is not None else None,
                retry_after_seconds=min(60,retry) if configured and enabled and not alive and retry>0 else None,
                recent_start_attempts=sum(now-x<60 for x in self.attempts.get(role,[]))))
        return WorkerSnapshot(epoch=self.worker_epoch,workers=rows).model_dump(mode="json")

    def change_worker(self,change):
        """Called only by the supervisor control loop, never a request thread."""
        role=change.role
        if change.expected_epoch!=self.worker_epoch or change.expected_revision!=str(self.worker_revisions[role]):
            return "STALE"
        if self.draining or self.shutdown.is_set() or role not in self.settings.workers:
            return "BLOCKED"
        if role in self.worker_drains:
            return "BLOCKED"
        enabled=role in self.worker_enabled
        alive=self._alive(role)
        action=change.action
        if action=="enable":
            if enabled:
                return "NO_CHANGE"
            # A disabled role is never re-enabled while an old child drains.
            if alive:
                return "BLOCKED"
            self.worker_enabled.add(role)
        elif action=="disable":
            if not enabled:
                return "NO_CHANGE"
        elif not enabled or not alive:
            # Restart is a graceful replacement of an existing child, not a
            # mechanism to clear cooldown or replay failed operations.
            return "BLOCKED"
        if action in ("disable","restart") and alive:
            try:
                self.children[role].terminate()
            except OSError:
                return "SIGNAL_FAILED"
            self.worker_drains[role]=time.monotonic()+DRAIN_SECONDS
        if action=="disable":
            self.worker_enabled.discard(role)
        self.worker_drain_timeouts.discard(role)
        self._worker_changed(role)
        return "ACCEPTED"

    def status(self):
        with self.mutex:
            active=len(self.active)
        workers={}
        for role in self.settings.workers:
            child=self.children.get(role)
            workers[role]=(self.failures.get(role) or
                           ("PROCESS_ALIVE" if child is not None and child.poll() is None else "NOT_RUNNING"))
        return {"type":"runtime_status","state":"DRAINING" if self.draining else "RUNNING",
                "application":"DRAINING" if self.draining else "LISTENING","active_requests":active,
                "workers":workers,"worker_health_semantics":"process liveness only; not progress or claim eligibility",
                "startup_dependencies":self.dependencies,"uptime_seconds":int(time.monotonic()-self.started),
                "worker_control":self.worker_snapshot()}

    def request_stop(self,force=False):
        if not self.draining:
            self.draining=True
            for role,child in self.children.items():
                if child.poll() is None and role not in self.worker_drains:
                    child.terminate()
        self.force=self.force or force

    def _serve_application(self,peer):
        try:
            with peer:
                peer.settimeout(3)
                with peer.makefile("rb") as reader:
                    raw=reader.readline(MAX_REQUEST+1)
                if len(raw)>MAX_REQUEST or not raw.endswith(b"\n"):
                    _send(peer,{"type":"error","code":"INVALID_REQUEST"})
                    return
                result=self.app.handle(raw)
                _send(peer,result)
        except Exception:
            # Closed client does not acknowledge delivery or cancel the owner.
            pass
        finally:
            with self.mutex:
                self.active.discard(threading.current_thread())

    def _accept_application(self,server):
        peer,_=server.accept()
        if not same_uid(peer):
            peer.close()
            return
        with self.mutex:
            if self.draining or len(self.active)>=8:
                with peer:
                    peer.settimeout(.1)
                    try:
                        # Consume one bounded request before closing so a
                        # normal client receives the rejection, not EPIPE.
                        with peer.makefile("rb") as reader:
                            reader.readline(MAX_REQUEST+1)
                        _send(peer,{"type":"error","code":"DRAINING" if self.draining else "BUSY"})
                    except OSError:
                        pass
                return
            thread=threading.Thread(target=self._serve_application,args=(peer,),daemon=True)
            self.active.add(thread)
            thread.start()

    def _accept_control(self,server):
        peer,_=server.accept()
        # A same-UID operator may manage this service, but never mint an
        # application user or authorize a private owner command by this path.
        with peer:
            if not same_uid(peer):
                return
            peer.settimeout(.25)
            try:
                with peer.makefile("rb") as reader:
                    raw=reader.readline(513)
                if len(raw)>512 or not raw.endswith(b"\n"):
                    raise ValueError("invalid control request")
                request=json.loads(raw)
                if type(request) is not dict:
                    raise ValueError("invalid control request")
                if request.get("action")=="diagnostic-level":
                    if set(request)!={"action","change"}:
                        raise ValueError("invalid level request")
                    from .diagnostic_level_control import LevelChange
                    change=LevelChange.model_validate(request["change"])
                    _send(peer,self.diagnostic_levels.apply(change,draining=self.draining).model_dump(mode="json"))
                    return
                if request=={"action":"model-settings"}:
                    from .model_runtime_settings import RuntimeModelReport
                    _send(peer,RuntimeModelReport(
                        state="DRAINING" if self.draining else "RUNNING",
                        settings=self.settings.model_settings,
                        worker_states={role:state for role,state in self.status()["workers"].items()
                                       if role in ("summary","cognition","goal-evaluation")}).model_dump(mode="json"))
                    return
                if request=={"action":"diagnostic-status"}:
                    _send(peer,self.diagnostic_levels.snapshot(draining=self.draining).model_dump(mode="json"))
                    return
                if request.get("action")=="worker-control":
                    if set(request)!={"action","change"}:
                        raise ValueError("invalid worker request")
                    change=WorkerChange.model_validate(request["change"])
                    outcome=self.change_worker(change)
                    _send(peer,{"type":"worker_control_result","outcome":outcome,
                                "runtime":self.status()})
                    return
                if set(request)!={"action"}:
                    raise ValueError("invalid control request")
                action=request["action"]
                if action=="stop":
                    self.request_stop()
                elif action=="force-stop":
                    self.request_stop(force=True)
                elif action!="status":
                    raise ValueError("unknown control action")
                _send(peer,self.status())
            except (OSError,ValueError,TypeError):
                return

    def serve(self,app_server,control_server):
        with selectors.DefaultSelector() as selector:
            selector.register(app_server,selectors.EVENT_READ,self._accept_application)
            selector.register(control_server,selectors.EVENT_READ,self._accept_control)
            while True:
                if self.shutdown.is_set():
                    self.request_stop()
                self.maintain()
                if self.force:
                    break
                with self.mutex:
                    idle=not self.active
                if self.draining and idle and all(c.poll() is not None for c in self.children.values()):
                    break
                for key,_ in selector.select(timeout=.2):
                    try:
                        key.data(key.fileobj)
                    except OSError:
                        continue

    def finish(self):
        # Unexpected supervisor failure follows explicit crash recovery
        # semantics: stop only direct children, never touch DB or providers.
        self.request_stop()
        deadline=time.monotonic()+3
        for child in self.children.values():
            if child.poll() is None and not self.force:
                try:
                    child.wait(timeout=max(0,deadline-time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)


def serve(directory,settings):
    from .application_host import AuthenticatedTextApplication
    from .runtime_model_routing import configured_gateway
    from .diagnostics import DiagnosticBuffer,Severity
    lock_fd=_lock(directory)
    try:
        dependencies=check_dependencies(settings)
        if not _ready(dependencies):
            return 4
        gateway=configured_gateway(settings.model,registry=settings.registry,legacy_workload="CONVERSATION")
        buffer=DiagnosticBuffer(minimum_level=Severity[os.environ.get("PERSONA_DIAGNOSTIC_LEVEL","INFO").upper()])
        app=AuthenticatedTextApplication(settings.dsn,gateway,diagnostics=buffer)
        with ExitStack() as stack:
            user=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_USER_ID")
            instance=os.environ.get("PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID")
            if bool(user)!=bool(instance):
                return 2
            if user:
                from uuid import UUID
                from .diagnostic_maintenance import DiagnosticMaintenance
                stack.enter_context(DiagnosticMaintenance(settings.dsn,buffer,UUID(user),UUID(instance)))
            app_server=stack.enter_context(_listen(directory,APP_SOCKET))
            ctrl_server=stack.enter_context(_listen(directory,CONTROL_SOCKET))
            supervisor=Supervisor(directory,lock_fd,app,settings,dependencies,diagnostics=buffer)
            # Signal handler only requests a cooperative drain. No process
            # cleanup is delegated to a client closing its connection.
            shutdown=threading.Event()
            signal.signal(signal.SIGTERM,lambda *_:shutdown.set())
            signal.signal(signal.SIGINT,lambda *_:shutdown.set())
            supervisor.shutdown=shutdown
            try:
                supervisor.serve(app_server,ctrl_server)
            finally:
                supervisor.finish()
        return 0
    finally:
        # Still hold the owner lock; never unlink another supervisor's socket.
        for endpoint in (APP_SOCKET,CONTROL_SOCKET):
            path=directory/endpoint
            try:
                if stat.S_ISSOCK(path.lstat().st_mode):
                    path.unlink()
            except FileNotFoundError:
                pass
        os.close(lock_fd)


def main(argv=None):
    parser=argparse.ArgumentParser(description="Persistent local persona runtime (Linux)")
    parser.add_argument("--runtime-dir")
    sub=parser.add_subparsers(dest="action",required=True)
    for action in ("start","status","doctor","stop","restart","open","_serve"):
        cmd=sub.add_parser(action)
        if action in ("stop","restart"):
            cmd.add_argument("--force",action="store_true",help="explicit crash-style stop; durable recovery on restart")
        if action=="open":
            cmd.add_argument("client",choices=("chat","admin"))
            cmd.add_argument("--manual-ack",action="store_true",help="chat delivery testing only")
    args=parser.parse_args(argv)
    try:
        directory=runtime_directory(args.runtime_dir,create=args.action in ("start","restart","_serve","doctor"))
        if args.action=="_serve":
            return serve(directory,Settings.from_env(os.environ))
        if args.action=="open":
            if args.client=="admin":
                if args.manual_ack:
                    raise LocalUnavailable("manual ACK is a chat option")
                from .local_admin_ui import main as admin
                return admin(["--runtime-dir",str(directory)])
            from .local_chat import main as chat
            return chat(["--runtime-dir",str(directory)]+(["--manual-ack"] if args.manual_ack else []))
        if args.action=="doctor":
            report=check_dependencies(Settings.from_env(os.environ))
            print(json.dumps(report,indent=2))
            return 0 if _ready(report) else 4
        if args.action=="status":
            print(json.dumps(control(directory,"status"),indent=2))
            return 0
        if args.action in ("stop","restart"):
            try:
                stopping=control(directory,"force-stop" if args.force else "stop")
            except (OSError,LocalUnavailable):
                if args.action!="restart":
                    raise
                # A stopped deployment can be restarted; an orphaned child
                # retaining the ownership lock must finish before replacement.
                fd=_lock(directory)
                os.close(fd)
                stopping=None
            if stopping is not None:
                print(json.dumps(stopping,indent=2))
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                try:
                    control(directory,"status",timeout=.5)
                except (OSError,LocalUnavailable):
                    try:
                        fd=_lock(directory)
                    except BlockingIOError:
                        pass
                    else:
                        os.close(fd)
                        break
                time.sleep(.2)
            else:
                print("Runtime is still draining; no unowned process was signalled.",file=sys.stderr)
                return 4
            if args.action=="stop":
                return 0
        # Detached supervisor: private environment only, no persistent log
        # with request bodies or secrets; owned lock makes concurrent start safe.
        try:
            current=control(directory,"status")
        except (OSError,LocalUnavailable):
            current=None
        if current is not None:
            print(json.dumps(current,indent=2))
            return 0 if current["state"]=="RUNNING" else 4
        report=check_dependencies(Settings.from_env(os.environ))
        if not _ready(report):
            print(json.dumps(report,indent=2))
            return 4
        child=subprocess.Popen([sys.executable,"-m","persona_agent.local_runtime",
            "--runtime-dir",str(directory),"_serve"],start_new_session=True,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            close_fds=True,env=service_environment(os.environ))
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            try:
                result=control(directory,"status",timeout=.5)
            except (OSError,LocalUnavailable):
                if child.poll() is not None:
                    return 4
                time.sleep(.2)
            else:
                print(json.dumps(result,indent=2))
                return 0 if result["state"]=="RUNNING" else 4
        # Don't leave a start that appears to have failed but activates later.
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        return 4
    except (OSError,ValueError,LocalUnavailable,KeyError):
        print("Local runtime unavailable or configuration invalid. Check runtime directory and dependencies.",file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        return 130


if __name__=="__main__":
    raise SystemExit(main())
