"""Managed-only unified local administration. No public login or new owner.

The launcher is trusted same-UID. Browser credentials never reach the shell,
process environment, runtime workers, or client storage.
"""
import hashlib
import json
import os
from threading import Lock
import sys
from scripts import dev_tasks as tasks,dev_db as db,dev_db_config as cfg,dev_sessions


class Deployment:
    def __init__(self,managed,profile,ambient,action):
        self.managed=managed
        self.original=profile
        # The managed launcher has validated scope and passfile but has
        # deliberately not injected model-derived inference defaults.
        # Keep a snapshot of the original explicit overrides, never the
        # result of env(), which depends on the currently saved profile.
        self.ambient=dict(ambient)
        self.action=action
        self.lock=Lock()

    def profile(self):
        if cfg.reset_pending(self.managed.root):
            raise tasks.ConfigError("Database reset incomplete.")
        current=tasks.load(self.managed.profile)
        if any(current[k]!=self.original[k] for k in tasks.FIELDS if k not in ("DEV_ROUTING","DEV_MODEL")):
            raise tasks.ConfigError("Deployment scope changed; reopen the dashboard.")
        return current

    def env(self):
        profile=self.profile()
        env=tasks.environment(profile,self.ambient,self.action)
        env["PGPASSFILE"]=str(cfg.passfile(self.managed.root))
        return env

    def _view(self,profile):
        from persona_agent.admin_deployment import RoutingView
        digest=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return RoutingView(routing=profile["DEV_ROUTING"],model=profile["DEV_MODEL"],revision=digest)

    def view(self):
        return self._view(self.profile())

    def save(self,edit):
        from persona_agent.runtime import VersionConflict
        from persona_agent.model_registry_contracts import RouteRequest,ModelCapability,plan_route
        from persona_agent.model_registry import read_registry,REGISTRY_OPERATOR
        from persona_agent.lifecycle import TrustedPlatformActor
        from persona_agent.local_runtime import Settings
        if not edit.confirmed:
            raise ValueError("confirmation required")
        with self.lock:
            profile=self.profile()
            if edit.expected_revision!=self._view(profile).revision:
                raise VersionConflict("deployment configuration changed")
            updated=tasks.validate(dict(profile,DEV_ROUTING=edit.routing,DEV_MODEL=edit.model))
            with self.managed.connect() as conn:
                user,instance,_=dev_sessions._scope(conn,self.managed,profile,self.env())
                if edit.routing=="registry":
                    snapshot=read_registry(conn,TrustedPlatformActor(user_id=user,source_id=REGISTRY_OPERATOR),instance)
                    launch=Settings.from_env(tasks.environment(updated,self.ambient,self.action))
                    workloads=["CONVERSATION"]
                    if "summary" in launch.workers:
                        workloads.extend(("SHORT_SUMMARY","LONG_SUMMARY"))
                    if "cognition" in launch.workers:
                        workloads.append("COGNITIVE_REFLECTION")
                    if "goal-evaluation" in launch.workers:
                        workloads.append("GOAL_EVALUATION")
                    for workload in workloads:
                        plan=plan_route(snapshot,RouteRequest(instance_id=instance,workload=workload,
                            capability=ModelCapability.STRUCTURED if workload=="COGNITIVE_REFLECTION" else ModelCapability.TEXT,
                            context_chars=1,output_tokens=1))
                        if not plan.eligible:
                            raise ValueError("required workload has no eligible private profile")
            if self.profile()!=profile:
                raise VersionConflict("deployment profile changed")
            tasks.save(self.managed.profile,updated)
            return self._view(updated)

    def issue(self,ttl):
        from persona_agent.lifecycle import TrustedPlatformActor
        from persona_agent.application_auth import issue_application_session,issue_lifecycle_recovery_session
        from persona_agent.inspection import issue_inspection_session,InspectionRole
        from persona_agent.runtime import StaleSelection
        profile=self.profile()
        env=self.env()
        with self.managed.connect() as conn:
            user,instance,principal=dev_sessions._scope(conn,self.managed,profile,env)
            actor=TrustedPlatformActor(user_id=user,source_id=f"managed-dashboard:{principal}")
            inspection=issue_inspection_session(conn,actor,instance,principal_id=principal,
                role=InspectionRole.DEVELOPER,ttl_seconds=ttl)
            result={"inspection":inspection.token}
            selection=conn.execute("SELECT instance_id,generation,mode FROM persona_selection WHERE user_id=%s",(user,)).fetchone()
            if selection and selection[0]==instance:
                try:
                    if selection[2]=="FOREGROUND":
                        result["application"]=issue_application_session(conn,actor,instance,selection[1],ttl_seconds=ttl).token
                    elif selection[2]=="BACKGROUND":
                        result["lifecycle"]=issue_lifecycle_recovery_session(conn,actor,instance,selection[1],ttl_seconds=ttl).token
                except StaleSelection:
                    pass
            return result

    def issue_application(self,ttl,expected_generation):
        """Only for an already authenticated administrator's missing application delegate."""
        from persona_agent.lifecycle import TrustedPlatformActor
        from persona_agent.application_auth import issue_application_session
        from persona_agent.runtime import StaleSelection
        profile=self.profile()
        env=self.env()
        with self.managed.connect() as conn:
            user,instance,principal=dev_sessions._scope(conn,self.managed,profile,env)
            selection=conn.execute("SELECT instance_id,generation,mode FROM persona_selection WHERE user_id=%s",(user,)).fetchone()
            if (selection is None or selection[0]!=instance or selection[1]!=expected_generation
                    or selection[2]!="FOREGROUND"):
                raise StaleSelection("application session requires selected Foreground persona")
            actor=TrustedPlatformActor(user_id=user,source_id=f"managed-dashboard:{principal}")
            return issue_application_session(conn,actor,instance,expected_generation,ttl_seconds=ttl).token


def main():
    from persona_agent.admin_web import launch
    from persona_agent.local_transport import LocalUnavailable
    if len(sys.argv)!=2 or sys.argv[1] not in ("run-all","start-admin-ui","start-model-admin","start-admin-ui-config"):
        return 2
    action=sys.argv[1]
    managed=db.ManagedDB()
    try:
        profile=tasks.load(managed.profile)
        if not cfg.matches(profile):
            raise tasks.ConfigError("Unified dashboard requires the managed development database.")
        with cfg.dashboard_lock(managed.root):
            deployment=Deployment(managed,profile,dict(os.environ),action)
            env=deployment.env()
            with managed.connect() as conn:
                dev_sessions._scope(conn,managed,profile,env)
            return launch(directory=profile["DEV_RUNTIME_DIR"] or None,
                dashboard_dir=managed.root/"dashboard"/"dist",port=8765,
                start_runtime=action=="run-all",open_browser=True,env=env,terminal=sys.stderr,
                enable_local_models=action!="start-admin-ui-config",enable_credentials=action=="start-admin-ui-config",
                enable_evaluation=True,unified_issuer=deployment.issue,deployment=deployment,
                unified_application_issuer=deployment.issue_application,environment_loader=deployment.env)
    except (ValueError,OSError,LocalUnavailable,dev_sessions.SessionError):
        print("Managed dashboard unavailable; check database, private profile, reset status and existing dashboard.",file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("Managed dashboard startup failed; check local prerequisites.",file=sys.stderr)
        return 4


if __name__=="__main__":
    raise SystemExit(main())
