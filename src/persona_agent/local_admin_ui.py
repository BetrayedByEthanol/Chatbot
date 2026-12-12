"""Native local administration window, no browser listener or new backend.

Tk is imported only by this executable. Closing the window is not a
presence event, worker stop, consent revocation or database mutation.
"""
import argparse
import json
import os
import queue
import threading
import sys
from uuid import UUID,uuid4

from .local_admin_core import (
    Inspector,UserAdmin,ConfigurationAdmin,ClientError,METADATA_VIEWS,PRIVATE_VIEWS,
    TARGET_OPTIONS,USER_ACTIONS,GOAL_ACTIONS,TARGET_KINDS,SessionIssuer,IssuedCredential,LifecycleOutcome,ReconciliationAdmin,PersonaRoleAdmin,RetentionAdmin,PublishGrantAdmin,GlobalHealthAdmin,DiagnosticRetentionAdmin,
)
from .local_transport import runtime_directory,control,LocalUnavailable
from .local_chat import safe_text

# Fields are deliberately fixed, not arbitrary serialized owner commands.
# Tuple: field, kind, choices, default. Optional blank fields are omitted.
GOAL_FIELDS={
    "CREATE_GOAL":(
        ("title","text",(),""),
        ("desired_outcome","text",(),""),
        ("success_criterion","text",(),""),
        ("horizon","choice",("SHORT","MEDIUM","LONG","OPEN"),"OPEN"),
        ("parent_goal_id","optional",(),""),
        ("expected_parent_version","optional-int",(),""),
        ("target_at","optional",(),""),
        ("evaluation_start_at","optional",(),""),
        ("evaluation_end_at","optional",(),""),
    ),
    "SET_STATUS":(
        ("goal_id","text",(),""),("expected_goal_version","int",(),""),
        ("new_status","choice",("ACTIVE","PAUSED","ABANDONED"),"PAUSED"),
    ),
    "SET_ARBITRATION":(
        ("goal_id","text",(),""),("expected_goal_version","int",(),""),
        ("other_goal_id","text",(),""),("expected_other_goal_version","int",(),""),
        ("conflict_kind","choice",("RESOURCE","OUTCOME","DEADLINE","AUTHORIZATION"),"RESOURCE"),
        ("decision","choice",("REVIEW_REQUIRED","PREFER","RESOLVED"),"REVIEW_REQUIRED"),
        ("preferred_goal_id","optional",(),""),("expires_at","optional",(),""),
        ("expected_revision","int",(),"0"),
    ),
}
OP_FIELDS=(("target_id","text",(),""),("expected_version","int",(),""))
METADATA_IDS={
    "conversation":"conversation_id","turns":"turn_id","dialogue":"thread_id","dialogue-acts":"act_id",
    "summaries":"summary_id","memory":"memory_id","episodes":"episode_id","thoughts":"reflection_id",
    "intentions":"intention_id","predictions":"prediction_id","goals":"goal_id",
    "goal-relationships":"relationship_id","strategies":"strategy_id","strategy-selections":"selection_id",
    "goal-evidence":"evidence_id","tasks":"task_id","task-outcomes":"report_id",
    "procedures":"variant_id","runs":"run_id","operations":"operation_id","tools":"tool_call_id",
    "notifications":"occurrence_id","events":"event_id",
}


def action_fields(action):
    if action in GOAL_FIELDS:
        return GOAL_FIELDS[action]
    if action=="CORRECT_MEMORY_FROM_TURN":
        return OP_FIELDS+(("evidence_turn_id","text",(),""),)
    if action=="RENAME_PERSONA":
        return OP_FIELDS+(("new_label","text",(),""),)
    if action in USER_ACTIONS:
        return OP_FIELDS
    raise ClientError("Unsupported action.")


def form_change(action,values,*,new_id=None):
    """Pure field conversion; actual Pydantic owner contracts validate next."""
    definitions=action_fields(action)
    if set(values)!={f[0] for f in definitions}:
        raise ClientError("Unexpected action fields.")
    result={}
    for name,kind,choices,_ in definitions:
        value=values[name].strip()
        if kind.startswith("optional") and not value:
            continue
        if not value:
            raise ClientError("Complete all required fields.")
        if kind=="choice" and value not in choices:
            raise ClientError("Invalid choice.")
        result[name]=int(value) if kind in ("int","optional-int") else value
    if action=="CREATE_GOAL":
        result["goal_id"]=str(new_id or uuid4())
    return result


def error_message(exc):
    # Never render repr(exc), Pydantic input, SQL, provider errors or tokens.
    if isinstance(exc,ClientError):
        return str(exc)
    try:
        from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict,StaleSelection
    except ImportError:
        return "Runtime dependencies unavailable. Install the application dependencies."
    if isinstance(exc,(PermissionDenied,StaleSelection)):
        return "Access denied or target unavailable. Check credential, consent and scope."
    if isinstance(exc,(VersionConflict,IdempotencyConflict)):
        return "Revision or request conflict. Read the receipt and refresh state."
    if isinstance(exc,(ValueError,TypeError,KeyError)):
        return "Invalid or incomplete request. Check field values and expected versions."
    return "Local request unavailable; a submitted change may have committed. Read its receipt before retrying."


class AdminWindow:
    def __init__(self,root,directory,env=None):
        import tkinter as tk
        from tkinter import ttk,messagebox,simpledialog
        self.tk,self.ttk,self.dialog,self.prompt=tk,ttk,messagebox,simpledialog
        self.root=root
        self.directory=directory
        self.env=os.environ if env is None else env
        self.inspector=None
        self.user=None
        self.config=None
        self.role_admin=None
        self.role_snapshot=None
        self.retention_admin=None
        self.diagnostic_retention_admin=None
        self.diagnostic_retention_snapshot=None
        self.publish_grant_admin=None
        self.publish_grant_snapshot=None
        self.global_health_admin=None
        self.reconciliation=None
        self.issuer=None
        self.config_snapshot=None
        self.config_loaded_kind=None
        self.buttons=[]
        self.busy=False
        self.closed=False
        self.epoch=0
        self.result_queue=queue.Queue(maxsize=1)
        self.page_cursor=None
        self.page_query=None
        # A diagnostic tail watermark survives navigation within this
        # inspector connection, including reaching the current end.
        self.diagnostic_query=None
        self.diagnostic_after=None
        self.clear_timer=None
        self.rows={}
        self.result_source=None
        root.title("Persona • Local administration")
        root.geometry("1220x780")
        root.minsize(1000,650)
        root.protocol("WM_DELETE_WINDOW",self.close)
        header=ttk.Frame(root,padding=(14,10))
        header.pack(fill="x")
        ttk.Label(header,text="Persona administration",font=("TkDefaultFont",16,"bold")).pack(side="left")
        ttk.Label(header,text="Local operator • separate user and inspection credentials").pack(side="right")
        self.status=tk.StringVar(value="Ready. Connect credentials for the desired page.")
        ttk.Label(root,textvariable=self.status,padding=(14,4),wraplength=1100).pack(fill="x")
        navigation=ttk.Frame(root,padding=(14,0))
        navigation.pack(fill="x")
        ttk.Label(navigation,text="Administration page").pack(side="left",padx=(0,8))
        self.page_choice=tk.StringVar(value="Runtime")
        self.page_picker=ttk.Combobox(navigation,textvariable=self.page_choice,state="readonly",width=25)
        self.page_picker.pack(side="left")
        panes=ttk.Panedwindow(root,orient="horizontal")
        panes.pack(fill="both",expand=True,padx=12,pady=8)
        self.tabs=ttk.Notebook(panes)
        panes.add(self.tabs,weight=3)
        output=ttk.Frame(panes,padding=(10,0))
        panes.add(output,weight=2)
        self.result_title=tk.StringVar(value="Result • no request sent")
        ttk.Label(output,textvariable=self.result_title,font=("TkDefaultFont",11,"bold")).pack(anchor="w")
        self.tree=ttk.Treeview(output,columns=("kind","id","status","version"),show="headings",height=6,
                               selectmode="browse")
        for col,width in (("kind",85),("id",200),("status",100),("version",55)):
            self.tree.heading(col,text=col.title())
            self.tree.column(col,width=width,minwidth=40)
        self.tree.pack(fill="x",pady=(6,4))
        frame=ttk.Frame(output)
        frame.pack(fill="both",expand=True)
        self.result=tk.Text(frame,wrap="word",state="disabled",exportselection=False,
                            font=("TkFixedFont",10),undo=False)
        bar=ttk.Scrollbar(frame,orient="vertical",command=self.result.yview)
        self.result.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y")
        self.result.pack(fill="both",expand=True)
        # No private export function. Prevent clipboard/selection transfers
        # from this display (including metadata) and never write results to disk.
        for seq in ("<<Copy>>","<<Cut>>","<<Paste>>","<Control-c>","<Control-x>",
                    "<Control-Insert>","<Button-2>","<Button-3>"):
            self.result.bind(seq,lambda _: "break")
        actions=ttk.Frame(output)
        actions.pack(fill="x",pady=6)
        self.button(actions,"Copy selected metadata UUID",self.copy_metadata_id).pack(side="left")
        self.button(actions,"Clear displayed result",self.clear_result).pack(side="right")
        self.runtime_tab=self.tab("Runtime")
        self.inspect_tab=self.tab("Inspection")
        self.user_tab=self.tab("User controls")
        self.consent_tab=self.tab("Consent")
        self.config_tab=self.tab("Configuration")
        self.role_tab=self.tab("Persona role")
        self.issuer_tab=self.tab("Credentials")
        self.lifecycle_tab=self.tab("Lifecycle")
        self.reconciliation_tab=self.tab("Reconciliation")
        self.retention_tab=self.tab("Retention")
        self.publish_grant_tab=self.tab("Publishing grant")
        self.retry_tab=self.tab("Procedure retry")
        self.global_health_tab=self.tab("Global health")
        self.build_runtime()
        self.build_inspection()
        self.build_user()
        self.build_consent()
        self.build_config()
        self.build_role()
        self.build_issuer()
        self.build_lifecycle()
        self.build_reconciliation()
        self.build_retention()
        self.build_publish_grant()
        self.build_procedure_retry()
        self.build_global_health()
        self.page_picker.configure(values=tuple(self.tabs.tab(tab,"text") for tab in self.tabs.tabs()))
        self.page_picker.bind("<<ComboboxSelected>>",self.select_page)
        self.tabs.bind("<<NotebookTabChanged>>",self.tab_changed)
        self.root.after(80,self.poll)
        # Configuration is merely available; never read it or start workers
        # on launch. Preconfigured tokens are optional, not default authority.
        if self.env.get("PERSONA_APPLICATION_TOKEN"):
            self.user=UserAdmin(directory,self.env["PERSONA_APPLICATION_TOKEN"])
            self.user_scope.set("Application credential loaded; verify selected scope with Health.")
        if self.env.get("PERSONA_INSPECTION_TOKEN") and self.env.get("PERSONA_INSPECTION_INSTANCE_ID"):
            try:
                self.inspector=Inspector(self.env.get("PERSONA_INSPECTION_DSN",""),
                    self.env["PERSONA_INSPECTION_TOKEN"],UUID(self.env["PERSONA_INSPECTION_INSTANCE_ID"]))
                self.inspection_scope.set("Inspection instance: "+str(self.inspector.instance_id))
            except ValueError:
                self.status.set("Invalid preconfigured inspection scope.")

    def tab(self,name):
        # Scrollable forms keep all controls accessible at smaller displays.
        outer=self.ttk.Frame(self.tabs)
        self.tabs.add(outer,text=name)
        canvas=self.tk.Canvas(outer,highlightthickness=0)
        scroll=self.ttk.Scrollbar(outer,orient="vertical",command=canvas.yview)
        scroll.pack(side="right",fill="y")
        canvas.pack(fill="both",expand=True)
        canvas.configure(yscrollcommand=scroll.set)
        frame=self.ttk.Frame(canvas,padding=12)
        item=canvas.create_window((0,0),window=frame,anchor="nw")
        frame.bind("<Configure>",lambda _:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda event:canvas.itemconfigure(item,width=event.width))
        return frame

    def button(self,parent,text,command):
        widget=self.ttk.Button(parent,text=text,command=lambda:self.guard(command))
        self.buttons.append(widget)
        return widget

    def guard(self,command):
        if self.busy:
            return
        try:
            command()
        except (KeyboardInterrupt,SystemExit):
            self.status.set("Request interrupted.")
        except Exception as exc:
            self.clear_result()
            self.status.set(error_message(exc))

    def row(self,parent,label,var,*,choices=(),width=38):
        frame=self.ttk.Frame(parent)
        frame.pack(fill="x",pady=2)
        self.ttk.Label(frame,text=label,width=25,anchor="w").pack(side="left")
        if choices:
            widget=self.ttk.Combobox(frame,textvariable=var,values=choices,state="readonly",width=width)
        else:
            widget=self.ttk.Entry(frame,textvariable=var,width=width)
        widget.pack(side="left",fill="x",expand=True)
        return widget

    def label(self,parent,text):
        self.ttk.Label(parent,text=text,wraplength=570,justify="left").pack(anchor="w",fill="x",pady=5)

    def bar(self,parent,items):
        frame=self.ttk.Frame(parent)
        frame.pack(fill="x",pady=5)
        for text,cmd in items:
            self.button(frame,text,cmd).pack(side="left",padx=(0,4))
        return frame

    def clear_result(self):
        if self.clear_timer is not None:
            self.root.after_cancel(self.clear_timer)
            self.clear_timer=None
        self.result.configure(state="normal")
        self.result.delete("1.0","end")
        self.result.configure(state="disabled")
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.rows={}
        self.result_source=None
        self.result_title.set("Result • cleared")

    def select_page(self,_=None):
        name=self.page_choice.get()
        for tab in self.tabs.tabs():
            if self.tabs.tab(tab,"text")==name:
                self.tabs.select(tab)
                return
        raise ClientError("Unknown administration page.")

    def tab_changed(self,_=None):
        selected=self.tabs.select()
        if selected:
            self.page_choice.set(self.tabs.tab(selected,"text"))
        # A response completing after a tab change is not disclosed in the
        # newly selected page. No content or pending command is auto-replayed.
        self.epoch+=1
        self.clear_result()
        self.page_cursor=None
        self.page_query=None
        # The retention picker holds private scoped metadata; do not retain
        # the list or opaque references across navigation. A frozen pending
        # draft is deliberately retained for exact retry/receipt.
        self.retention_cursor=None
        self.retention_records={}
        self.retention_picker.configure(values=("",))
        self.retention_choice.set("")
        self.retention_select()
        self.clear_diagnostic_retention_fields()
        self.publish_grant_snapshot=None
        self.publish_grant_scope.set("Trusted publishing operator: read scoped grant" if self.publish_grant_admin
                                     else "Trusted publishing operator: not loaded")
        self.clear_retry_fields()
        self.global_health_cursor=None

    def close(self):
        if self.busy and not self.dialog.askyesno("Request in progress",
                "A submitted action may commit after closing; a newly issued credential may be lost. Close anyway?",
                parent=self.root,default="no"):
            return
        self.closed=True
        self.clear_result()
        # Pending network call may still commit. Closing the UI does not
        # cancel any owner operation or send an application/control request.
        self.root.destroy()

    def job(self,title,work,*,after=None,private=False,source=None):
        if self.busy:
            return
        self.clear_result()
        self.busy=True
        for button in self.buttons:
            button.configure(state="disabled")
        self.status.set(title+" …")
        epoch=self.epoch
        def run():
            try:
                value=work()
                self.result_queue.put((epoch,title,value,None,after,private,source))
            except BaseException as exc:
                # The UI thread never receives a traceback or raw error.
                self.result_queue.put((epoch,title,None,error_message(exc),None,False,None))
        threading.Thread(target=run,daemon=True,name="local-admin-request").start()

    def poll(self):
        if self.closed:
            return
        try:
            epoch,title,value,error,after,private,source=self.result_queue.get_nowait()
        except queue.Empty:
            self.root.after(80,self.poll)
            return
        self.busy=False
        for button in self.buttons:
            button.configure(state="normal")
        if error:
            self.status.set(error)
        elif epoch!=self.epoch:
            # Newly issued secrets cannot be fetched again. Do not lose one
            # just because the user viewed a different page while waiting.
            issued=value.credential if isinstance(value,LifecycleOutcome) else value
            if isinstance(issued,IssuedCredential):
                try:
                    self.show_issued(issued)
                except Exception:
                    if not self.closed:
                        self.status.set("Credential issuance completed; the one-time secret could not be displayed.")
            if not self.closed:
                self.status.set("Request finished on another page. Reopen its receipt or refresh explicitly.")
        else:
            try:
                if isinstance(value,LifecycleOutcome):
                    # A switch outcome is historical metadata plus a separate
                    # one-time secret object. Never render the raw response.
                    if after is not None:
                        after(value.receipt)
                    if value.credential is not None:
                        self.show_issued(value.credential)
                    if not self.closed and (self.tabs.tab(self.tabs.select(),"text")=="Lifecycle" or epoch==self.epoch):
                        self.render(title,value.receipt,private=True,source="lifecycle")
                elif isinstance(value,IssuedCredential):
                    # Only this one-time dialog receives the raw new bearer.
                    # Never serialize it in the generic result panel.
                    self.show_issued(value)
                    self.render(title,{"kind":value.kind,"session_id":str(value.session_id),
                        "expires_at":value.expires_at.isoformat(),
                        "conversation_id":str(value.conversation_id) if value.conversation_id else None,
                        "credential":"ISSUED_ONCE_NOT_RETRIEVABLE"},source="issuer")
                else:
                    if after is not None:
                        after(value)
                    self.render(title,value,private=private,source=source)
            except Exception:
                self.clear_result()
                self.status.set("Result unavailable. Read the receipt or refresh explicitly.")
        if not self.closed:
            self.root.after(80,self.poll)

    def render(self,title,value,*,private=False,source=None):
        self.clear_result()
        self.result_source=source
        self.result_title.set(title+(" • private snapshot (clears in 30 s)" if private else " • snapshot"))
        self.result.configure(state="normal")
        self.result.insert("1.0",safe_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)))
        self.result.configure(state="disabled")
        if value.get("type")=="error":
            self.status.set("Request rejected: "+str(value.get("code","UNAVAILABLE")))
        elif value.get("expected_version_matches") is False or value.get("expected_revision_matches") is False:
            self.status.set("Stale preview. Reload current state; this preview cannot be applied.")
        elif value.get("result_status")=="ERASURE_PENDING":
            self.status.set("Retention review pending. Physical erasure is not confirmed.")
        elif value.get("status")=="PENDING" or value.get("owner_validation") in ("PENDING_APPROVAL","PENDING_APPLY"):
            self.status.set("Pending approval or owner validation; no mutation confirmed.")
        elif value.get("available") is False:
            self.status.set("This view is unavailable; see the recorded reason.")
        else:
            self.status.set("Request completed. See the owner result for current and historical status.")
        # Expose only identifiers/status/version in the picker. Never promote
        # inspection metadata to a user authority; picker only accepts results
        # obtained through the current user credential.
        candidates=[]
        metadata_view=source.split(":",1)[1] if isinstance(source,str) and source.startswith("inspection-metadata:") else None
        if source=="user" or metadata_view in METADATA_IDS:
            if isinstance(value.get("records"),list):
                candidates.extend(value["records"])
            if isinstance(value.get("goal"),dict):
                candidates.append(value["goal"])
            if isinstance(value.get("target"),dict):
                candidates.append({**value["target"],"_kind":value.get("kind")})
            candidates.extend(value.get("operations",{}).get("records",[]) if isinstance(value.get("operations"),dict) else [])
            candidates.extend(value.get("managed_capability_policy",[]))
            if isinstance(value.get("persona_configuration"),dict):
                candidates.append({**value["persona_configuration"],"_kind":"PERSONA"})
            candidates.extend({**row,"_kind":"PROCEDURE_GRANT"}
                for row in value.get("procedure_grants",{}).get("records",[]))
            candidates.extend({**row,"_kind":row["kind"]}
                for row in value.get("research_grants",{}).get("records",[]))
        for index,row in enumerate(candidates):
            # User target types use the explicit read kind or known owner
            # records. Metadata rows use the view's own identifier, not
            # referenced operation/goal IDs from a different domain.
            if metadata_view in METADATA_IDS:
                key=METADATA_IDS[metadata_view]
                kind=key[:-3].upper()
            else:
                kind=row.get("_kind") or ("OPERATION" if "operation_id" in row else
                    "TASK" if "task_id" in row else "GOAL" if "goal_id" in row else
                    "CAPABILITY" if "capability" in row else "")
                key={"GOAL":"goal_id","OPERATION":"operation_id","TASK":"task_id"}.get(kind,"target_id")
            target=row.get(key) or row.get("target_id")
            version=row.get("version",row.get("review_version",row.get("revision")))
            if not kind or not target or (source=="user" and type(version) is not int):
                continue
            try:
                target=str(UUID(str(target)))
            except ValueError:
                continue
            iid=str(index)
            self.rows[iid]=(kind,target,version)
            self.tree.insert("","end",iid=iid,values=(kind,target,row.get("status",row.get("record_status","")),
                                                     version if version is not None else ""))
        if private:
            self.clear_timer=self.root.after(30000,self.clear_result)

    def copy_metadata_id(self):
        selected=self.tree.selection()
        if (not isinstance(self.result_source,str) or not self.result_source.startswith("inspection-metadata:")
                or not selected or selected[0] not in self.rows):
            raise ClientError("Select an identifier from a metadata inspection result, not private content.")
        _,identifier,_=self.rows[selected[0]]
        self.root.clipboard_clear()
        self.root.clipboard_append(identifier)
        self.status.set("Copied metadata UUID only. A target identifier does not grant authority.")

    def confirm_exact(self,title,value):
        """Scrollable exact confirmation, no default affirmative keyboard action."""
        window=self.tk.Toplevel(self.root)
        window.title(title)
        window.geometry("760x580")
        window.transient(self.root)
        window.grab_set()
        self.ttk.Label(window,text="Review the complete frozen request. Confirm only if this exact change is intended.",
                       wraplength=700,padding=12).pack(fill="x")
        text=self.tk.Text(window,wrap="word",exportselection=False,undo=False)
        text.pack(fill="both",expand=True,padx=12,pady=6)
        text.insert("1.0",safe_text(json.dumps(value,ensure_ascii=False,indent=2)))
        text.configure(state="disabled")
        for seq in ("<<Copy>>","<<Cut>>","<Control-c>","<Control-Insert>","<Button-2>"):
            text.bind(seq,lambda _: "break")
        decision=[False]
        def approve():
            decision[0]=True
            window.destroy()
        frame=self.ttk.Frame(window,padding=12)
        frame.pack(fill="x")
        self.ttk.Button(frame,text="Cancel",command=window.destroy).pack(side="right",padx=4)
        self.ttk.Button(frame,text="Confirm exact action",command=approve).pack(side="right",padx=4)
        window.protocol("WM_DELETE_WINDOW",window.destroy)
        self.root.wait_window(window)
        return decision[0]

    def build_runtime(self):
        tab=self.runtime_tab
        self.label(tab,"Runtime controls are trusted host actions, separate from user approval. Closing this window does not stop the application or workers.")
        self.bar(tab,[("Runtime status",lambda:self.job("Runtime status",lambda:control(self.directory,"status"))),
                      ("Dependency doctor",self.doctor)])
        self.bar(tab,[("Request graceful stop",lambda:self.stop(False)),
                      ("Force stop…",lambda:self.stop(True))])
        self.label(tab,"Start/restart using persona-local. Process liveness and cached startup dependency checks are not workload or provider health certificates.")
        self.ttk.Separator(tab).pack(fill="x",pady=10)
        self.user_scope=self.tk.StringVar(value="Application: disconnected")
        self.inspection_scope=self.tk.StringVar(value="Inspection: disconnected")
        self.ttk.Label(tab,textvariable=self.user_scope,wraplength=550).pack(anchor="w")
        self.bar(tab,[("Connect user credential",self.connect_user),
                      ("Verify user scope",self.verify_user)])
        self.ttk.Label(tab,textvariable=self.inspection_scope,wraplength=550).pack(anchor="w")
        self.bar(tab,[("Connect inspection credential",self.connect_inspector)])
        self.label(tab,"Configuration uses the separately configured PERSONA_ADMIN_* operator environment. It never uses either bearer as a configuration authority.")

    def doctor(self):
        from .local_runtime import Settings,check_dependencies
        settings=Settings.from_env(self.env)
        self.job("Dependency doctor",lambda:check_dependencies(settings))

    def stop(self,force):
        warning=("Force stop only owned runtime processes? In-flight effects may require recovery."
                 if force else "Request graceful runtime stop? Active work drains; no database reset.")
        if self.dialog.askyesno("Explicit runtime action",warning,parent=self.root,default="no"):
            self.job("Runtime stop",lambda:control(self.directory,"force-stop" if force else "stop"))

    def connect_user(self):
        if self.user is not None and (self.user.pending is not None or self.user._consent is not None or self.user.lifecycle.pending is not None or self.user.procedure_retry.pending is not None):
            if not self.dialog.askyesno("Replace credential","Discard local pending approval state? Server receipts remain.",
                                        parent=self.root,default="no"):
                return
        token=self.prompt.askstring("Application credential","Existing application bearer:",show="*",parent=self.root)
        if token:
            self.user=UserAdmin(self.directory,token)
            self.clear_retry_fields()
            self.epoch+=1
            self.clear_result()
            self.user_scope.set("Application credential loaded; verify selected scope with Health.")
            self.verify_user()

    def verify_user(self):
        user=self.require_user()
        def received(value):
            if value.get("type")=="operational_admin_health":
                self.user_scope.set("Application scope: "+value["instance_id"]+" • generation "+str(value["generation"]))
            else:
                self.user_scope.set("Application credential unavailable or no longer selected.")
        self.job("Authenticated selected scope",lambda:user.read("health"),after=received,source="user")

    def connect_inspector(self):
        instance=self.prompt.askstring("Inspection scope","Authorized instance UUID:",
            initialvalue=str(self.inspector.instance_id) if self.inspector else self.env.get("PERSONA_INSPECTION_INSTANCE_ID",""),
            parent=self.root)
        if not instance:
            return
        iid=UUID(instance)
        token=self.prompt.askstring("Inspection credential","Existing inspection bearer:",show="*",parent=self.root)
        if token:
            self.inspector=Inspector(self.env.get("PERSONA_INSPECTION_DSN",""),token,iid)
            self.epoch+=1
            self.clear_result()
            self.page_cursor=None
            self.page_query=None
            self.diagnostic_query=None
            self.diagnostic_after=None
            self.inspection_scope.set("Inspection instance: "+str(iid))

    def build_inspection(self):
        tab=self.inspect_tab
        self.ttk.Label(tab,textvariable=self.inspection_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Metadata and consented content are separate. Private snapshots are explicitly requested, cleared on page change or after 30 seconds; no export or capture control is provided.")
        self.inspect_mode=self.tk.StringVar(value="Metadata")
        self.inspect_view=self.tk.StringVar(value="instance")
        self.inspect_target=self.tk.StringVar()
        mode=self.row(tab,"Access",self.inspect_mode,choices=("Metadata","Private (consent required)"))
        self.view_picker=self.row(tab,"View",self.inspect_view,choices=METADATA_VIEWS)
        self.view_picker.bind("<<ComboboxSelected>>",lambda _:self.tab_changed())
        self.row(tab,"Target UUID / epoch",self.inspect_target)
        def mode_changed(_=None):
            private=self.inspect_mode.get()!="Metadata"
            views=PRIVATE_VIEWS if private else METADATA_VIEWS
            self.view_picker.configure(values=views)
            self.inspect_view.set(views[0])
            self.inspect_target.set("")
            self.tab_changed()
        mode.bind("<<ComboboxSelected>>",mode_changed)
        self.bar(tab,[("Read selected view",lambda:self.inspect(False)),("Next page",lambda:self.inspect(True)),
                      ("Reset diagnostic tail",self.reset_diagnostic_tail)])
        self.label(tab,"Diagnostics refresh resumes from the last collection watermark for this credential. Next page drains the remaining backlog; reset explicitly to reread retained history.")
        self.label(tab,"Target is required for trace, context, retrieval, specific status/run/step, prediction and alignment views. Use exact UUID or Background epoch; no arbitrary query.")
        self.label(tab,"Private views are historical snapshots, not continuous authorization. Refresh to revalidate consent and current source eligibility.")

    def reset_diagnostic_tail(self):
        if not self.dialog.askyesno("Reset diagnostic tail",
                "Forget the local diagnostic watermark and reread retained history from the beginning? No stored records are changed.",
                parent=self.root,default="no"):
            return
        self.diagnostic_query=None
        self.diagnostic_after=None
        if self.page_query is not None and self.page_query[2]=="diagnostics":
            self.page_query=None
            self.page_cursor=None
        self.clear_result()
        self.status.set("Diagnostic tail reset. Read diagnostics to begin again.")

    def inspect(self,next_page):
        if self.inspector is None:
            raise ClientError("Connect an inspection credential first.")
        inspector=self.inspector
        private=self.inspect_mode.get()!="Metadata"
        view=self.inspect_view.get()
        target=self.inspect_target.get().strip()
        signature=(inspector,private,view,target)
        cursor=None
        if next_page:
            if self.page_query!=signature or self.page_cursor is None:
                raise ClientError("No next page for the current query.")
            cursor=self.page_cursor
        elif not private and view=="diagnostics" and self.diagnostic_query==signature:
            # At the end, next_after is still the authoritative refresh
            # watermark, even for empty pages and retention gaps.
            cursor=self.diagnostic_after
        options={"private":private,"target":target}
        if not private and view=="diagnostics":
            options["after"]=cursor
        elif not private and view=="alignment":
            options["after_task"]=cursor
        else:
            options["before"]=cursor
        if private and not self.dialog.askyesno("Explicit private inspection",
                    "Display the consent-gated private "+view+" snapshot? No export.",parent=self.root,default="no"):
            return
        def received(result):
            self.page_query=signature
            if not private and view=="diagnostics":
                self.diagnostic_query=signature
                self.diagnostic_after=result["next_after"]
                self.page_cursor=self.diagnostic_after if result["has_more"] else None
            elif not private and view=="alignment":
                self.page_cursor=result.get("next_after_task")
            else:
                self.page_cursor=result.get("next_before")
        self.job("Inspection: "+view,lambda:inspector.read(view,**options),
                 after=received,private=private,source="inspection-private" if private else "inspection-metadata:"+view)

    def require_user(self):
        if self.user is None:
            raise ClientError("Connect an application credential first.")
        return self.user

    def build_user(self):
        tab=self.user_tab
        self.ttk.Label(tab,textvariable=self.user_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Read and modify only the authenticated selected persona. Inspection results never provide execution authority.")
        self.user_view=self.tk.StringVar(value="health")
        self.user_target=self.tk.StringVar()
        self.user_kind=self.tk.StringVar(value="OPERATION")
        self.user_grant_cursor=None
        self.user_research_grant_cursor=None
        self.user_grant_client=None
        self.row(tab,"Read",self.user_view,choices=("health","goals","arbitrations","goal-detail","target","status"))
        self.row(tab,"Target kind",self.user_kind,choices=TARGET_KINDS)
        self.row(tab,"Target UUID",self.user_target)
        self.bar(tab,[("Read",self.user_read),("Next grant page",lambda:self.user_read(True)),
                      ("Next research grants",lambda:self.user_read(next_research=True)),
                      ("Use selected record",self.use_record)])
        self.ttk.Separator(tab).pack(fill="x",pady=6)
        self.action=self.tk.StringVar(value="SET_STATUS")
        picker=self.row(tab,"Action",self.action,choices=USER_ACTIONS)
        self.form=self.ttk.Frame(tab)
        self.form.pack(fill="x")
        self.field_vars={}
        picker.bind("<<ComboboxSelected>>",lambda _:self.make_form())
        self.make_form()
        self.bar(tab,[("Preview new",self.user_prepare),("Retry exact preview",self.user_preview),
                      ("Approve exact…",self.user_approve)])
        self.bar(tab,[("Read pending receipt",self.user_receipt),("Discard local draft",self.user_discard)])
        self.receipt_family=self.tk.StringVar(value="goal_admin")
        self.receipt_id=self.tk.StringVar()
        self.row(tab,"Receipt kind",self.receipt_family,choices=("goal_admin","operational_admin"))
        self.row(tab,"Existing request UUID",self.receipt_id)
        self.bar(tab,[("Read existing receipt",self.user_existing_receipt),
                      ("Record presence…",self.record_presence)])
        self.label(tab,"Dates use ISO 8601 with timezone. Blank optional fields omitted. Preview is frozen; later form edits do not change it. Pending erasure is not physical deletion.")

    def make_form(self):
        for widget in self.form.winfo_children():
            widget.destroy()
        self.field_vars={}
        for name,kind,choices,default in action_fields(self.action.get()):
            var=self.tk.StringVar(value=default)
            self.field_vars[name]=var
            self.row(self.form,name+(" (optional)" if kind.startswith("optional") else ""),var,choices=choices)

    def user_read(self,next_grants=False,*,next_research=False):
        user=self.require_user()
        view,target,kind=self.user_view.get(),self.user_target.get().strip(),self.user_kind.get()
        cursor=None
        research_cursor=None
        if next_research:
            if view!="health" or self.user_grant_client is not user or self.user_research_grant_cursor is None:
                raise ClientError("No next research grant page for this credential.")
            research_cursor=self.user_research_grant_cursor
        if next_grants:
            if view!="health" or self.user_grant_client is not user or self.user_grant_cursor is None:
                raise ClientError("No next Procedure grant page for this credential.")
            cursor=self.user_grant_cursor
        def received(value):
            if value.get("type")=="operational_admin_health":
                self.user_scope.set("Application scope: "+value["instance_id"]+" • generation "+str(value["generation"]))
                self.user_grant_client=user
                self.user_grant_cursor=value.get("procedure_grants",{}).get("next_after")
                self.user_research_grant_cursor=value.get("research_grants",{}).get("next_after")
            elif view=="health":
                self.user_grant_cursor=None
                self.user_research_grant_cursor=None
        self.job("User read: "+view,lambda:user.read(view,target=target,kind=kind,after_grant=cursor,after_research_grant=research_cursor),
                 after=received,source="user",private=True)

    def use_record(self):
        selected=self.tree.selection()
        if self.result_source!="user" or not selected or selected[0] not in self.rows:
            raise ClientError("Select a record from an authenticated user read.")
        kind,target,version=self.rows[selected[0]]
        action=self.action.get()
        expected=("GOAL" if action in ("SET_STATUS","SET_ARBITRATION") else
            {"CANCEL_TASK":"TASK","CANCEL_OPERATION":"OPERATION","RESUME_OPERATION":"OPERATION",
             "ENABLE_CAPABILITY":"CAPABILITY","DISABLE_CAPABILITY":"CAPABILITY","RETRACT_MEMORY":"MEMORY",
             "CORRECT_MEMORY_FROM_TURN":"MEMORY","REQUEST_MEMORY_ERASURE":"MEMORY",
             "REJECT_REFLECTION":"REFLECTION","DISMISS_AFFECT":"AFFECT",
             "RENAME_PERSONA":"PERSONA","REVOKE_PROCEDURE_GRANT":"PROCEDURE_GRANT",
             "REVOKE_RESEARCH_GRANT":"RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT":"SYNTHESIS_GRANT"}.get(action))
        if expected!=kind:
            raise ClientError("Selected record does not match the current action.")
        self.field_vars["goal_id" if kind=="GOAL" else "target_id"].set(target)
        self.field_vars["expected_goal_version" if kind=="GOAL" else "expected_version"].set(str(version))
        self.status.set("Form target populated. Preview and explicit confirmation still required.")

    def user_prepare(self):
        user=self.require_user()
        action=self.action.get()
        fields=form_change(action,{k:v.get() for k,v in self.field_vars.items()})
        self.job("User change preview",lambda:user.prepare(action,fields),after=self.remember_receipt,private=True)

    def remember_receipt(self,value):
        if self.user and self.user.pending:
            self.receipt_family.set(self.user.pending.family)
            self.receipt_id.set(self.user.pending.request_id)

    def user_preview(self):
        user=self.require_user()
        self.job("Retry exact preview",user.preview,after=self.remember_receipt,private=True)

    def user_approve(self):
        user=self.require_user()
        pending=user._pending()
        if not pending.digest:
            raise ClientError("No valid exact preview. Retry preview or read receipt.")
        if self.confirm_exact("Authenticated user approval",json.loads(pending.review_json)):
            self.job("Commit exact user approval",lambda:user.approve(confirmed=True),after=self.remember_receipt,private=True)

    def user_receipt(self):
        user=self.require_user()
        self.job("User approval receipt",user.receipt,after=self.remember_receipt,private=True)

    def user_existing_receipt(self):
        user=self.require_user()
        family,rid=self.receipt_family.get(),self.receipt_id.get().strip()
        self.job("User approval receipt",lambda:user.receipt(family,rid),private=True)

    def user_discard(self):
        user=self.require_user()
        if self.dialog.askyesno("Discard local draft","Discard only the local preview? This does not undo a committed action.",
                                parent=self.root,default="no"):
            user.discard()
            self.clear_result()
            self.status.set("Local draft cleared. Server receipt remains readable by request UUID.")

    def record_presence(self):
        user=self.require_user()
        if user.scope is None:
            raise ClientError("Verify the selected application scope first.")
        if self.confirm_exact("Primary activity",{"action":"presence",**user.scope}):
            self.job("Explicit primary activity",lambda:user.presence(confirmed=True))

    def build_consent(self):
        tab=self.consent_tab
        self.ttk.Label(tab,textvariable=self.user_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Grant only a specific principal, role, content class and bounded duration. A grant is not an inspection credential; trusted provisioning issues the separate credential. No export or capture grants are issued here.")
        self.principal=self.tk.StringVar()
        self.role=self.tk.StringVar(value="OBSERVER")
        self.content_scope=self.tk.StringVar(value="MEMORY")
        self.ttl=self.tk.StringVar(value="300")
        self.grant_id=self.tk.StringVar()
        self.row(tab,"Inspector principal UUID",self.principal)
        self.row(tab,"Role",self.role,choices=("USER","OBSERVER","ADMINISTRATOR","DEVELOPER"))
        self.row(tab,"Content scope",self.content_scope,choices=("CONVERSATION","MEMORY","COGNITION","AFFECT","RELATIONSHIP","WORKFLOW"))
        self.row(tab,"TTL seconds (1–900)",self.ttl)
        self.bar(tab,[("Prepare / confirm grant…",self.consent_prepare),("Retry exact grant…",self.consent_retry),
                      ("Discard local request",self.consent_discard)])
        self.row(tab,"Grant UUID",self.grant_id)
        self.bar(tab,[("Revoke grant…",self.consent_revoke)])
        self.label(tab,"Grant withdrawal is monotonic. Closing this UI does not revoke a grant; it expires according to the existing owner contract.")

    def consent_prepare(self):
        user=self.require_user()
        request=user.prepare_consent(self.principal.get(),self.role.get(),self.content_scope.get(),int(self.ttl.get()))
        self.submit_consent(user,request)

    def consent_retry(self):
        user=self.require_user()
        if user._consent is None:
            raise ClientError("No prepared consent request.")
        self.submit_consent(user,json.loads(user._consent))

    def submit_consent(self,user,request):
        if user.scope is None:
            raise ClientError("Verify the selected application scope first.")
        if self.confirm_exact("Explicit inspection consent",{"authenticated_scope":user.scope,"request":request}):
            def received(value):
                if value.get("type")=="inspection_consent":
                    self.grant_id.set(value["grant_id"])
            self.job("Inspection consent",lambda:user.consent(confirmed=True),after=received)

    def consent_discard(self):
        if self.dialog.askyesno("Discard local request","Discard the local consent draft only? Existing grants are unaffected.",
                                parent=self.root,default="no"):
            self.require_user().discard_consent()
            self.clear_result()

    def consent_revoke(self):
        user=self.require_user()
        rid=str(UUID(self.grant_id.get().strip()))
        if self.confirm_exact("Withdraw inspection consent",{"action":"revoke_inspection","grant_id":rid}):
            self.job("Consent withdrawal",lambda:user.revoke_consent(rid,confirmed=True))

    def build_config(self):
        tab=self.config_tab
        self.config_scope=self.tk.StringVar(value="Trusted local operator: not loaded")
        self.ttk.Label(tab,textvariable=self.config_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"User-wide model registry and budget configuration. Separate trusted host environment required. Existing credential references only; no raw provider keys or secret retrieval.")
        self.config_kind=self.tk.StringVar(value="REPLACE_REGISTRY")
        picker=self.row(tab,"Configuration kind",self.config_kind,choices=("REPLACE_REGISTRY","REPLACE_BUDGETS"))
        picker.bind("<<ComboboxSelected>>",lambda _:self.config_editor_reset())
        self.bar(tab,[("Load current configuration",self.load_config),("List audit scopes",self.config_scopes)])
        self.revision=self.tk.StringVar(value="Not loaded")
        self.ttk.Label(tab,textvariable=self.revision).pack(anchor="w")
        self.editor=self.tk.Text(tab,height=14,wrap="none",undo=False,exportselection=False,font=("TkFixedFont",10))
        self.editor.pack(fill="both",expand=True,pady=5)
        self.bar(tab,[("Preview new",self.config_prepare),("Retry preview",self.config_preview),
                      ("Apply exact…",self.config_apply)])
        self.bar(tab,[("Read pending receipt",self.config_receipt),("Discard local draft",self.config_discard)])
        self.config_receipt_id=self.tk.StringVar()
        self.row(tab,"Existing request UUID",self.config_receipt_id)
        self.bar(tab,[("Read existing receipt",self.config_existing_receipt)])
        self.label(tab,"Advanced typed spec editor: load the current owner revision, edit its JSON specification, preview and confirm the exact replacement. No implicit routing fallback or provider probe.")

    def require_config(self):
        if self.config is None:
            self.config=ConfigurationAdmin(self.env)
            auth=self.config.authority
            self.config_scope.set("Trusted operator: "+str(auth.principal_id)+"\nUser: "+str(auth.user_id)+
                                  "\nAudit instance: "+str(auth.instance_id))
        return self.config

    def config_editor_reset(self):
        self.editor.delete("1.0","end")
        self.config_loaded_kind=None
        self.revision.set("Not loaded • load current configuration")
        self.clear_result()

    def load_config(self):
        config=self.require_config()
        kind=self.config_kind.get()
        def received(value):
            self.config_snapshot=value
            self.config_loaded_kind=kind
            key="registry" if kind=="REPLACE_REGISTRY" else "budgets"
            self.editor.delete("1.0","end")
            self.editor.insert("1.0",json.dumps(value[key]["spec"],indent=2,ensure_ascii=True))
            self.revision.set("Loaded owner revision: "+str(value[key]["revision"]))
        self.job("Trusted operator configuration",config.read,after=received)

    def config_scopes(self):
        config=self.require_config()
        self.job("Operator audit scopes",config.scopes)

    def config_prepare(self):
        config=self.require_config()
        kind=self.config_kind.get()
        if self.config_snapshot is None or self.config_loaded_kind!=kind:
            raise ClientError("Load current configuration for this kind first.")
        raw=self.editor.get("1.0","end-1c")
        if len(raw.encode("utf-8"))>262144:
            raise ClientError("Configuration specification exceeds bound.")
        spec=json.loads(raw)
        revision=self.config_snapshot["registry" if kind=="REPLACE_REGISTRY" else "budgets"]["revision"]
        self.job("Configuration preview",lambda:config.prepare(kind,spec,revision),after=self.remember_config)

    def remember_config(self,value):
        if self.config and self.config.pending:
            self.config_receipt_id.set(self.config.pending.request_id)

    def config_preview(self):
        config=self.require_config()
        self.job("Retry exact configuration preview",config.preview,after=self.remember_config)

    def config_apply(self):
        config=self.require_config()
        pending=config._pending()
        if not pending.digest:
            raise ClientError("No valid exact configuration preview.")
        if self.confirm_exact("Trusted operator configuration replacement",json.loads(pending.review_json)):
            self.job("Commit configuration replacement",lambda:config.apply(confirmed=True),after=self.remember_config)

    def config_receipt(self):
        config=self.require_config()
        self.job("Configuration receipt",config.receipt,after=self.remember_config)

    def config_existing_receipt(self):
        config=self.require_config()
        rid=self.config_receipt_id.get().strip()
        self.job("Configuration receipt",lambda:config.receipt(rid))

    def config_discard(self):
        config=self.require_config()
        if self.dialog.askyesno("Discard local draft","Discard only the local configuration preview? Committed changes are unaffected.",
                                parent=self.root,default="no"):
            config.discard()
            self.clear_result()


    def build_role(self):
        tab=self.role_tab
        self.label(tab,"Shared persona definition • changes affect every instance using this definition. Separate PERSONA_ROLE_* trusted host configuration required. Role prose cannot grant capabilities. Existing Background epochs and undelivered old-role output become ineligible; return and depart again to prepare a new epoch.")
        self.role_scope=self.tk.StringVar(value="Definition operator: not loaded")
        self.ttk.Label(tab,textvariable=self.role_scope,wraplength=550).pack(anchor="w")
        self.bar(tab,[("Load approved role",self.role_load)])
        self.role_editor=self.tk.Text(tab,height=12,wrap="word",undo=False,exportselection=False,font=("TkFixedFont",10))
        self.role_editor.pack(fill="both",expand=True,pady=5)
        self.bar(tab,[("Preview new",self.role_prepare),("Retry preview",self.role_preview),
                      ("Apply exact…",self.role_apply)])
        self.role_receipt_id=self.tk.StringVar()
        self.row(tab,"Request UUID",self.role_receipt_id)
        self.bar(tab,[("Read receipt",self.role_receipt),("Discard draft",self.role_discard)])

    def require_role_admin(self):
        if self.role_admin is None:
            self.role_admin=PersonaRoleAdmin(self.env)
        return self.role_admin

    def role_load(self):
        admin=self.require_role_admin()
        def received(value):
            self.role_snapshot=value
            self.role_scope.set("Definition: "+value["persona_id"]+" • revision "+str(value["revision"])
                                +" • affected instances "+str(value["affected_instance_count"]))
            self.role_editor.delete("1.0","end")
            self.role_editor.insert("1.0",json.dumps(value["spec"],indent=2,ensure_ascii=True))
        self.job("Shared definition role",admin.read,after=received)

    def role_prepare(self):
        admin=self.require_role_admin()
        if self.role_snapshot is None:
            raise ClientError("Load current role configuration first.")
        raw=self.role_editor.get("1.0","end-1c")
        if len(raw.encode("utf-8"))>16384:
            raise ClientError("Role configuration exceeds bound.")
        spec=json.loads(raw)
        revision=self.role_snapshot["revision"]
        self.job("Shared role preview",lambda:admin.prepare(spec,revision),after=self.role_remember)

    def role_remember(self,value):
        if self.role_admin and self.role_admin.pending:
            self.role_receipt_id.set(self.role_admin.pending.request_id)

    def role_preview(self):
        self.job("Retry role preview",self.require_role_admin().preview,after=self.role_remember)

    def role_apply(self):
        admin=self.require_role_admin()
        pending=admin._pending()
        if not pending.digest:
            raise ClientError("No current exact role preview.")
        if self.confirm_exact("Replace shared persona definition role",json.loads(pending.review_json)):
            self.job("Commit shared persona role",lambda:admin.apply(confirmed=True),after=self.role_remember)

    def role_receipt(self):
        admin=self.require_role_admin()
        rid=self.role_receipt_id.get().strip()
        self.job("Persona role receipt",lambda:admin.receipt(rid))

    def role_discard(self):
        if self.dialog.askyesno("Discard role draft","Discard the local draft only? Committed revisions are unaffected.",
                                parent=self.root,default="no"):
            self.require_role_admin().discard()
            self.clear_result()

    def build_procedure_retry(self):
        tab=self.retry_tab
        self.ttk.Label(tab,textvariable=self.user_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Authenticated selected Foreground only. Renew a safe stopped read-only Procedure step or replace a retired BLOCKED step. Enter a fresh genuine source turn after the stop, and its exact quote. No direct enqueue or retry of research, synthesis, unknown effects or terminal results.")
        self.retry_source=self.tk.StringVar()
        self.retry_evidence=self.tk.StringVar()
        self.retry_quote=self.tk.StringVar()
        self.retry_approval=self.tk.StringVar()
        self.row(tab,"Old operation UUID",self.retry_source)
        self.row(tab,"Fresh evidence turn UUID",self.retry_evidence)
        self.row(tab,"Exact evidence quote",self.retry_quote)
        self.bar(tab,[("Prepare retry",self.retry_prepare),("Show frozen preview",self.retry_show)])
        self.label(tab,"Send the exact approval phrase in the same authenticated conversation and with the same application credential using the chat client. Read its genuine input turn UUID; enter it below. No automatic chat message or fabricated approval. New grant is only for the next prepared Background epoch.")
        self.row(tab,"Separate approval turn UUID",self.retry_approval)
        self.bar(tab,[("Commit / replay exact…",self.retry_apply),("Discard local draft",self.retry_discard)])
        self.retry_receipt_id=self.tk.StringVar()
        self.row(tab,"New retry operation UUID",self.retry_receipt_id)
        self.bar(tab,[("Read exact receipt",self.retry_receipt),("Read latest input UUID",self.retry_latest)])

    def clear_retry_fields(self):
        self.retry_source.set("")
        self.retry_evidence.set("")
        self.retry_quote.set("")
        self.retry_approval.set("")
        self.retry_receipt_id.set("")

    def retry_prepare(self):
        client=self.require_user().procedure_retry
        args=(self.retry_source.get().strip(),self.retry_evidence.get().strip(),self.retry_quote.get())
        def received(value):
            if client.pending is not None:
                self.retry_receipt_id.set(client.pending.request_id)
        self.job("Procedure retry preview",lambda:client.prepare(*args),after=received,private=True)

    def retry_show(self):
        client=self.require_user().procedure_retry
        if client.pending is None:
            raise ClientError("No frozen retry draft.")
        self.render("Exact retry preview",json.loads(client.pending.review_json),private=True)

    def retry_apply(self):
        client=self.require_user().procedure_retry
        if client.pending is None:
            raise ClientError("No frozen retry draft.")
        rid=str(UUID(self.retry_approval.get().strip()))
        frozen=json.loads(client.pending.review_json)
        if self.confirm_exact("Stage next-epoch Procedure retry only",{**frozen,"approval_turn_id":rid}):
            self.job("Commit or replay exact Procedure retry",lambda:client.apply(rid,confirmed=True),private=True)

    def retry_receipt(self):
        client=self.require_user().procedure_retry
        rid=self.retry_receipt_id.get().strip()
        self.job("Historical Procedure retry receipt",lambda:client.receipt(rid),private=True)

    def retry_latest(self):
        client=self.require_user()
        self.job("Latest authenticated input UUID",lambda:client.read("status"),private=True)

    def retry_discard(self):
        if self.dialog.askyesno("Discard retry draft","Discard the local draft only? Committed grants are unaffected.",
                                parent=self.root,default="no"):
            self.require_user().procedure_retry.discard()
            self.clear_retry_fields()
            self.clear_result()

    def build_global_health(self):
        tab=self.global_health_tab
        self.global_health_cursor=None
        self.label(tab,"Explicit trusted deployment operator only (PERSONA_GLOBAL_HEALTH_DSN and PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID). Aggregate P0 operation/lease states, recent terminal transitions and configured resource pool accounting. No private contents or cross-user identifiers, no mutation. Runtime tab process liveness is separate; time-due does not mean claimable.")
        self.bar(tab,[("Read global health",lambda:self.global_health_read(False)),
                      ("Next resource pools",lambda:self.global_health_read(True))])
        self.label(tab,"The local supervisor may refer to a different configured database. Its process status is an independent observation, not a joined per-worker progress record.")
        self.bar(tab,[("Local supervisor status",lambda:self.job("Local supervisor process status",
                    lambda:control(self.directory,"status"),private=True))])

    def global_health_read(self,next_page):
        if self.global_health_admin is None:
            self.global_health_admin=GlobalHealthAdmin(self.env)
        if next_page and self.global_health_cursor is None:
            raise ClientError("No next resource pool page.")
        client=self.global_health_admin
        cursor=self.global_health_cursor if next_page else None
        def received(value):
            self.global_health_cursor=value["resource_pools"]["next_after"]
        self.job("Global operator health",lambda:client.read(after=cursor),after=received,private=True)

    def build_retention(self):
        tab=self.retention_tab
        self.retention_scope=self.tk.StringVar(value="Trusted retention operator: not loaded")
        self.ttk.Label(tab,textvariable=self.retention_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Memory request review only: no Memory deletion, timer, policy enforcement or propagation certification. Use opaque external references, never private content. Collected diagnostic policy is a separate owner section below.")
        self.retention_cursor=None
        self.retention_records={}
        self.retention_choice=self.tk.StringVar()
        self.retention_picker=self.row(tab,"Memory request",self.retention_choice,choices=("",))
        self.retention_picker.bind("<<ComboboxSelected>>",self.retention_select)
        self.retention_target=self.tk.StringVar(value="No request selected")
        self.ttk.Label(tab,textvariable=self.retention_target,wraplength=550).pack(anchor="w")
        self.bar(tab,[("List requests",lambda:self.retention_list(False)),
                      ("Next page",lambda:self.retention_list(True)),
                      ("Dependency inventory",self.retention_plan)])
        self.label(tab,"Dependency inventory is a read-only planning snapshot of the selected request. Known links, same-slot and broad/legacy candidates are not a deletion list. No zero count certifies absence; external copies and owner contracts remain unresolved.")
        self.retention_blocker=self.tk.StringVar(value="")
        self.retention_policy=self.tk.StringVar()
        self.retention_inventory=self.tk.StringVar()
        self.row(tab,"Review blocker",self.retention_blocker,choices=("", "POLICY_UNAPPROVED",
            "COPY_INVENTORY_INCOMPLETE","OWNER_ERASURE_CONTRACT_MISSING"))
        self.row(tab,"Policy reference UUID",self.retention_policy)
        self.row(tab,"Inventory reference UUID",self.retention_inventory)
        self.bar(tab,[("Preview new",self.retention_prepare),("Retry preview",self.retention_preview),
                      ("Record exact…",self.retention_apply)])
        self.retention_receipt_id=self.tk.StringVar()
        self.row(tab,"Review request UUID",self.retention_receipt_id)
        self.bar(tab,[("Read receipt",self.retention_receipt),("Discard draft",self.retention_discard)])
        self.build_diagnostic_retention(tab)

    def build_diagnostic_retention(self,tab):
        self.ttk.Separator(tab).pack(fill="x",pady=12)
        self.ttk.Label(tab,text="Collected diagnostics — separate live-store policy",font=("TkDefaultFont",11,"bold")).pack(anchor="w")
        self.label(tab,"Explicit approved references required. Shortening max age can expire current diagnostic records. Exact timestamp erasure permanently removes only collected diagnostic rows through the cutoff and fences old inserts. No Memory, process-buffer, backup or provider deletion. No default period or cutoff.")
        self.diagnostic_retention_scope=self.tk.StringVar(value="No scoped diagnostic policy loaded")
        self.ttk.Label(tab,textvariable=self.diagnostic_retention_scope,wraplength=550).pack(anchor="w")
        self.bar(tab,[("Read diagnostic policy",self.diagnostic_retention_read)])
        self.diagnostic_retention_action=self.tk.StringVar()
        self.diagnostic_retention_policy=self.tk.StringVar()
        self.diagnostic_retention_inventory=self.tk.StringVar()
        self.diagnostic_retention_authorization=self.tk.StringVar()
        self.diagnostic_retention_age=self.tk.StringVar()
        self.diagnostic_retention_cutoff=self.tk.StringVar()
        self.diagnostic_retention_receipt_id=self.tk.StringVar()
        self.row(tab,"Diagnostic action",self.diagnostic_retention_action,choices=("",
            "APPROVE_DIAGNOSTIC_RETENTION","ERASE_COLLECTED_DIAGNOSTICS"))
        self.row(tab,"Approved policy UUID",self.diagnostic_retention_policy)
        self.row(tab,"Copy inventory UUID",self.diagnostic_retention_inventory)
        self.row(tab,"Action authorization UUID",self.diagnostic_retention_authorization)
        self.row(tab,"Max age seconds (policy only)",self.diagnostic_retention_age)
        self.row(tab,"Through ISO timestamp (erase only)",self.diagnostic_retention_cutoff)
        self.bar(tab,[("Preview diagnostic action",self.diagnostic_retention_prepare),
                      ("Retry exact preview",self.diagnostic_retention_preview),
                      ("Confirm exact diagnostic action…",self.diagnostic_retention_apply)])
        self.row(tab,"Diagnostic receipt request UUID",self.diagnostic_retention_receipt_id)
        self.bar(tab,[("Read diagnostic receipt",self.diagnostic_retention_receipt),
                      ("Discard diagnostic draft",self.diagnostic_retention_discard)])

    def clear_diagnostic_retention_fields(self):
        self.diagnostic_retention_snapshot=None
        self.diagnostic_retention_scope.set("No scoped diagnostic policy loaded")
        for value in (self.diagnostic_retention_action,self.diagnostic_retention_policy,
                      self.diagnostic_retention_inventory,self.diagnostic_retention_authorization,
                      self.diagnostic_retention_age,self.diagnostic_retention_cutoff,
                      self.diagnostic_retention_receipt_id):
            value.set("")

    def require_diagnostic_retention(self):
        if self.diagnostic_retention_admin is None:
            self.diagnostic_retention_admin=DiagnosticRetentionAdmin(self.env)
        return self.diagnostic_retention_admin

    def diagnostic_retention_read(self):
        client=self.require_diagnostic_retention()
        def received(value):
            self.diagnostic_retention_snapshot=value["head"]
            self.diagnostic_retention_scope.set("Instance: "+value["instance_id"]+
                " • Revision "+str(value["head"]["retention_revision"]))
            self.diagnostic_retention_policy.set(value["head"]["policy_ref"] or "")
            self.diagnostic_retention_inventory.set(value["head"]["inventory_ref"] or "")
        self.job("Scoped diagnostic policy",client.read,after=received,private=True)

    def diagnostic_retention_prepare(self):
        client=self.require_diagnostic_retention()
        head=self.diagnostic_retention_snapshot
        if head is None:
            raise ClientError("Read the current diagnostic policy first.")
        action=self.diagnostic_retention_action.get()
        if action=="APPROVE_DIAGNOSTIC_RETENTION":
            if self.diagnostic_retention_cutoff.get().strip():
                raise ClientError("Clear the erasure cutoff for policy approval.")
            value=int(self.diagnostic_retention_age.get().strip())
        elif action=="ERASE_COLLECTED_DIAGNOSTICS":
            if self.diagnostic_retention_age.get().strip():
                raise ClientError("Clear the maximum age field for erasure.")
            value=self.diagnostic_retention_cutoff.get().strip()
        else:
            raise ClientError("Choose an exact diagnostic action.")
        args=(action,head["retention_revision"],self.diagnostic_retention_policy.get().strip(),
              self.diagnostic_retention_inventory.get().strip(),self.diagnostic_retention_authorization.get().strip())
        self.job("Exact diagnostic retention preview",lambda:client.prepare(*args,value=value),
                 after=self.diagnostic_retention_remember,private=True)

    def diagnostic_retention_remember(self,value):
        client=self.require_diagnostic_retention()
        if client.pending is not None:
            self.diagnostic_retention_receipt_id.set(client.pending.request_id)
        if value.get("type")=="diagnostic_retention_receipt":
            self.diagnostic_retention_snapshot=None
            self.diagnostic_retention_scope.set("Action recorded; reload diagnostic policy.")

    def diagnostic_retention_preview(self):
        self.job("Retry exact diagnostic retention preview",self.require_diagnostic_retention().preview,
                 after=self.diagnostic_retention_remember,private=True)

    def diagnostic_retention_apply(self):
        client=self.require_diagnostic_retention()
        p=client._pending()
        if not p.digest:
            raise ClientError("No eligible diagnostic action preview.")
        title=("Erase collected diagnostic rows through exact cutoff" if p.change["action"]=="ERASE_COLLECTED_DIAGNOSTICS"
               else "Approve diagnostic policy (may expire existing rows)")
        if self.confirm_exact(title,json.loads(p.review_json)):
            self.job(title,lambda:client.apply(confirmed=True),after=self.diagnostic_retention_remember,private=True)

    def diagnostic_retention_receipt(self):
        client=self.require_diagnostic_retention()
        rid=str(UUID(self.diagnostic_retention_receipt_id.get().strip()))
        self.job("Historical diagnostic retention receipt",lambda:client.receipt(rid),private=True)

    def diagnostic_retention_discard(self):
        if self.dialog.askyesno("Discard diagnostic draft","Discard local draft only? Committed policy and erasure remain.",
                                parent=self.root,default="no"):
            self.require_diagnostic_retention().discard()
            self.clear_diagnostic_retention_fields()
            self.clear_result()

    def require_retention(self):
        if self.retention_admin is None:
            self.retention_admin=RetentionAdmin(self.env)
            auth=self.retention_admin.authority
            self.retention_scope.set("Trusted operator: "+str(auth.principal_id)+" • Instance: "+str(auth.instance_id))
        return self.retention_admin

    def retention_list(self,next_page):
        client=self.require_retention()
        if next_page and self.retention_cursor is None:
            raise ClientError("No next retention page.")
        cursor=self.retention_cursor if next_page else None
        def received(value):
            self.retention_cursor=value["next_after"]
            self.retention_records={r["memory_id"]:r for r in value["records"]}
            self.retention_picker.configure(values=("",*self.retention_records))
            self.retention_choice.set("")
            self.retention_select()
        self.job("Pending retention reviews",lambda:client.list(after=cursor),after=received,private=True)

    def retention_select(self,_=None):
        row=self.retention_records.get(self.retention_choice.get())
        self.retention_target.set("No request selected" if row is None else
            "Erasure request: "+row["erasure_request_id"]+" • Memory version "+str(row["requested_version"])
            +" • Review "+str(row["review_revision"])+" • "+row["blocker"])
        self.retention_blocker.set(row["blocker"] if row and row["blocker"]!="NOT_REVIEWED" else "")
        self.retention_policy.set((row.get("policy_ref") or "") if row else "")
        self.retention_inventory.set((row.get("inventory_ref") or "") if row else "")

    def retention_plan(self):
        row=self.retention_records.get(self.retention_choice.get())
        if row is None:
            raise ClientError("List and select a pending erasure request first.")
        client=self.require_retention()
        args=(row["memory_id"],row["erasure_request_id"],row["requested_version"])
        self.job("Memory erasure dependency inventory (no deletion)",lambda:client.plan(*args),private=True)

    def retention_prepare(self):
        client=self.require_retention()
        row=self.retention_records.get(self.retention_choice.get())
        if row is None:
            raise ClientError("List and select a pending erasure request first.")
        args=(row["memory_id"],row["erasure_request_id"],row["requested_version"],row["review_revision"],
              self.retention_blocker.get(),self.retention_policy.get().strip(),self.retention_inventory.get().strip())
        self.job("Retention review preview",lambda:client.prepare(*args),after=self.retention_remember,private=True)

    def retention_remember(self,value):
        if self.retention_admin and self.retention_admin.pending:
            self.retention_receipt_id.set(self.retention_admin.pending.request_id)
        if value.get("type")=="retention_review_receipt":
            self.retention_cursor=None
            self.retention_records={}
            self.retention_picker.configure(values=("",))
            self.retention_choice.set("")
            self.retention_select()

    def retention_preview(self):
        self.job("Retry exact retention review",self.require_retention().preview,
                 after=self.retention_remember,private=True)

    def retention_apply(self):
        client=self.require_retention()
        p=client._pending()
        if not p.digest:
            raise ClientError("No current eligible review preview.")
        if self.confirm_exact("Record retention review (no deletion)",json.loads(p.review_json)):
            self.job("Record retention review",lambda:client.apply(confirmed=True),
                     after=self.retention_remember,private=True)

    def retention_receipt(self):
        client=self.require_retention()
        rid=str(UUID(self.retention_receipt_id.get().strip()))
        self.job("Retention review receipt",lambda:client.receipt(rid),private=True)

    def retention_discard(self):
        if self.dialog.askyesno("Discard review draft","Discard local draft only? Committed review remains.",
                                parent=self.root,default="no"):
            self.require_retention().discard()
            self.clear_result()

    def build_publish_grant(self):
        tab=self.publish_grant_tab
        self.publish_grant_scope=self.tk.StringVar(value="Trusted publishing operator: not loaded")
        self.ttk.Label(tab,textvariable=self.publish_grant_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Withdraw the configured user's existing shared-definition publishing grant. Only the grant for this user and persona definition is affected (one instance per pair). Other definitions, other publishers, published versions, private variants, execution grants and selection are unchanged. No issuance or restoration here.")
        self.bar(tab,[("Read publishing grant",self.publish_grant_read)])
        self.bar(tab,[("Preview withdrawal",self.publish_grant_prepare),("Retry preview",self.publish_grant_preview),
                      ("Withdraw exact…",self.publish_grant_apply)])
        self.publish_grant_receipt_id=self.tk.StringVar()
        self.row(tab,"Withdrawal request UUID",self.publish_grant_receipt_id)
        self.bar(tab,[("Read receipt",self.publish_grant_receipt),("Discard draft",self.publish_grant_discard)])

    def require_publish_grant(self):
        if self.publish_grant_admin is None:
            self.publish_grant_admin=PublishGrantAdmin(self.env)
        return self.publish_grant_admin

    def publish_grant_read(self):
        client=self.require_publish_grant()
        def received(value):
            self.publish_grant_snapshot=value
            self.publish_grant_scope.set("User: "+value["user_id"]+" • Definition: "+value["persona_id"]
                +" • "+value["target"]["status"]+" • Affected instances: "+str(value["affected_instance_count"]))
        self.job("Scoped publishing grant",client.read,after=received,private=True)

    def publish_grant_prepare(self):
        client=self.require_publish_grant()
        value=self.publish_grant_snapshot
        if value is None or value["target"]["status"]!="ACTIVE":
            raise ClientError("Read an active scoped publishing grant first.")
        args=(value["persona_id"],value["target"]["grant_id"],value["target"]["version"])
        self.job("Publishing withdrawal preview",lambda:client.prepare(*args),
                 after=self.publish_grant_remember,private=True)

    def publish_grant_remember(self,value):
        if self.publish_grant_admin and self.publish_grant_admin.pending:
            self.publish_grant_receipt_id.set(self.publish_grant_admin.pending.request_id)
        if value.get("type")=="publish_grant_receipt":
            self.publish_grant_snapshot=None
            self.publish_grant_scope.set("Withdrawal recorded; read current scoped grant.")

    def publish_grant_preview(self):
        self.job("Retry exact publishing withdrawal",self.require_publish_grant().preview,
                 after=self.publish_grant_remember,private=True)

    def publish_grant_apply(self):
        client=self.require_publish_grant()
        p=client._pending()
        if not p.digest:
            raise ClientError("No current eligible withdrawal preview.")
        if self.confirm_exact("Withdraw exact user-definition publishing grant",json.loads(p.review_json)):
            self.job("Withdraw publishing grant",lambda:client.apply(confirmed=True),
                     after=self.publish_grant_remember,private=True)

    def publish_grant_receipt(self):
        client=self.require_publish_grant()
        rid=str(UUID(self.publish_grant_receipt_id.get().strip()))
        self.job("Publishing withdrawal receipt",lambda:client.receipt(rid),private=True)

    def publish_grant_discard(self):
        if self.dialog.askyesno("Discard withdrawal draft","Discard local draft only? Committed withdrawal remains.",
                                parent=self.root,default="no"):
            self.require_publish_grant().discard()
            self.clear_result()

    def build_reconciliation(self):
        tab=self.reconciliation_tab
        self.reconciliation_scope=self.tk.StringVar(value="Trusted local operator: not loaded")
        self.ttk.Label(tab,textvariable=self.reconciliation_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"External effects with OUTCOME_UNKNOWN remain quarantined. Independently verify the provider's final outcome and record evidence in your protected operator inventory before settling. This is not a retry or a provider verification service.")
        self.reconciliation_cursor=None
        self.reconciliation_operation=self.tk.StringVar()
        self.reconciliation_version=self.tk.StringVar()
        self.reconciliation_outcome=self.tk.StringVar(value="")
        self.reconciliation_evidence=self.tk.StringVar()
        self.reconciliation_receipt_id=self.tk.StringVar()
        self.bar(tab,[("List unknown effects",lambda:self.reconciliation_list(False)),
                      ("Next page",lambda:self.reconciliation_list(True))])
        self.row(tab,"Operation UUID",self.reconciliation_operation)
        self.row(tab,"Expected operation version",self.reconciliation_version)
        self.row(tab,"Independently verified outcome",self.reconciliation_outcome,choices=("","CONFIRMED","FAILED"))
        self.row(tab,"External evidence UUID",self.reconciliation_evidence)
        self.label(tab,"Use only an opaque UUID identifying the independently reviewed provider evidence. Do not enter credentials, raw results, URLs or evidence content. FAILED means verified failure, not uncertainty.")
        self.bar(tab,[("Preview new",self.reconciliation_prepare),("Retry exact preview",self.reconciliation_preview),
                      ("Settle exact…",self.reconciliation_apply)])
        self.bar(tab,[("Read pending receipt",lambda:self.reconciliation_receipt(False)),
                      ("Discard local draft",self.reconciliation_discard)])
        self.row(tab,"Existing request UUID",self.reconciliation_receipt_id)
        self.bar(tab,[("Read existing receipt",lambda:self.reconciliation_receipt(True))])
        self.label(tab,"Separate trusted host configuration required. This control does not select or activate a persona, impersonate a worker or resend an external action. A missing or ambiguous provider outcome must remain quarantined.")

    def require_reconciliation(self):
        if self.reconciliation is None:
            self.reconciliation=ReconciliationAdmin(self.env)
            auth=self.reconciliation.authority
            self.reconciliation_scope.set("Trusted operator: "+str(auth.principal_id)+" • Instance: "+str(auth.instance_id))
        return self.reconciliation

    def reconciliation_list(self,next_page):
        client=self.require_reconciliation()
        if next_page and self.reconciliation_cursor is None:
            raise ClientError("No next unknown-effect page.")
        cursor=self.reconciliation_cursor if next_page else None
        def received(value):
            self.reconciliation_cursor=value["next_after"]
        self.job("Quarantined external effects",lambda:client.list(after=cursor),after=received,private=True)

    def reconciliation_prepare(self):
        client=self.require_reconciliation()
        op=self.reconciliation_operation.get().strip()
        version=int(self.reconciliation_version.get())
        outcome=self.reconciliation_outcome.get()
        evidence=self.reconciliation_evidence.get().strip()
        self.job("Operator reconciliation preview",lambda:client.prepare(op,version,outcome,evidence),
                 after=self.remember_reconciliation,private=True)

    def remember_reconciliation(self,value):
        if self.reconciliation and self.reconciliation.pending:
            self.reconciliation_receipt_id.set(self.reconciliation.pending.request_id)
        if value.get("type")=="operator_reconciliation_receipt":
            self.reconciliation_cursor=None

    def reconciliation_preview(self):
        client=self.require_reconciliation()
        self.job("Retry exact reconciliation preview",client.preview,after=self.remember_reconciliation,private=True)

    def reconciliation_apply(self):
        client=self.require_reconciliation()
        p=client._pending()
        if not p.digest:
            raise ClientError("No valid eligible reconciliation preview.")
        if self.confirm_exact("Attest independently verified provider outcome (no retry)",json.loads(p.review_json)):
            self.job("Settle quarantined external effect",lambda:client.apply(confirmed=True),
                     after=self.remember_reconciliation,private=True)

    def reconciliation_receipt(self,existing):
        client=self.require_reconciliation()
        rid=str(UUID(self.reconciliation_receipt_id.get().strip())) if existing else None
        self.job("Operator reconciliation receipt",lambda:client.receipt(rid),
                 after=self.remember_reconciliation,private=True)

    def reconciliation_discard(self):
        if self.dialog.askyesno("Discard local reconciliation draft",
                "Discard only the local preview? A committed settlement is not undone.",
                parent=self.root,default="no"):
            self.require_reconciliation().discard()
            self.clear_result()

    def build_lifecycle(self):
        tab=self.lifecycle_tab
        self.ttk.Label(tab,textvariable=self.user_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Explicit authenticated lifecycle actions. Listing, opening and closing clients do not activate a persona. A selected Background session can return; an inactive generation cannot act.")
        self.lifecycle_cursor=None
        self.lifecycle_cursor_client=None
        self.lifecycle_action=self.tk.StringVar(value="SWITCH")
        self.lifecycle_target=self.tk.StringVar()
        self.lifecycle_conversation=self.tk.StringVar()
        self.lifecycle_receipt_id=self.tk.StringVar()
        self.bar(tab,[("Read owned personas",lambda:self.lifecycle_read(False)),
                      ("Next personas",lambda:self.lifecycle_read(True))])
        self.row(tab,"Action",self.lifecycle_action,choices=("SWITCH","DEPART","RETURN"))
        self.lifecycle_picker=self.row(tab,"Target instance UUID",self.lifecycle_target,choices=("",))
        self.lifecycle_picker.configure(state="normal")
        self.row(tab,"Existing target conversation (optional)",self.lifecycle_conversation)
        self.label(tab,"Switch: enter an owned target UUID; leave conversation blank for a new conversation. Departure/return use the selected persona and exact presence revision. A switch issues a new bearer once; old generation is fenced.")
        self.bar(tab,[("Preview new",self.lifecycle_prepare),("Retry preview",self.lifecycle_preview),
                      ("Approve exact…",self.lifecycle_approve)])
        self.bar(tab,[("Read pending receipt",lambda:self.lifecycle_receipt(False)),
                      ("Discard local draft",self.lifecycle_discard)])
        self.row(tab,"Existing request UUID",self.lifecycle_receipt_id)
        self.bar(tab,[("Read exact historical receipt",lambda:self.lifecycle_receipt(True))])
        self.label(tab,"If a switch response is lost, read its historical receipt with the original live bearer. The successor secret is not retrievable; use trusted issuance for the committed target/generation/conversation. No automatic replay, selection or new credential on reconnect.")

    def lifecycle_read(self,next_page):
        client=self.require_user().lifecycle
        cursor=None
        if next_page:
            if self.lifecycle_cursor_client is not client or self.lifecycle_cursor is None:
                raise ClientError("No next persona page for this credential.")
            cursor=self.lifecycle_cursor
        def received(value):
            if value.get("type")=="lifecycle_list":
                self.lifecycle_cursor_client=client
                self.lifecycle_cursor=value["next_after_instance"]
                self.lifecycle_picker.configure(values=tuple(row["instance_id"] for row in value["records"]
                    if row["mode"]=="INACTIVE"))
                if value["mode"]=="BACKGROUND":
                    self.user.scope=None
                self.user_scope.set("Application scope: "+value["instance_id"]+" • generation "+
                                    str(value["generation"])+" • "+value["mode"])
            else:
                self.lifecycle_cursor=None
                self.user_scope.set("Application lifecycle scope unavailable.")
        self.job("Owned personas and selected lifecycle",lambda:client.list(after_instance=cursor),
                 after=received,private=True,source="lifecycle")

    def lifecycle_prepare(self):
        user=self.require_user()
        if user.pending is not None or user._consent is not None:
            raise ClientError("Resolve or discard the existing user or consent draft before changing lifecycle.")
        client=user.lifecycle
        action=self.lifecycle_action.get()
        target=self.lifecycle_target.get().strip() if action=="SWITCH" else None
        conversation=self.lifecycle_conversation.get().strip() if action=="SWITCH" else None
        self.job("Lifecycle preview",lambda:client.prepare(action,target,conversation),
                 after=self.remember_lifecycle,private=True)

    def remember_lifecycle(self,value):
        if self.user and self.user.lifecycle.pending:
            self.lifecycle_receipt_id.set(self.user.lifecycle.pending.request_id)
        if value.get("status")=="COMMITTED":
            self.lifecycle_cursor=None
            self.lifecycle_cursor_client=None
            self.user.scope=None
            self.user_scope.set("Historical lifecycle outcome: "+value["mode"]+" • generation "+str(value["generation"]) +
                                ". Verify current scope before acting." +
                                (" New bearer required." if value.get("reconnect_required") else ""))

    def lifecycle_preview(self):
        client=self.require_user().lifecycle
        self.job("Retry exact lifecycle preview",client.preview,after=self.remember_lifecycle,private=True)

    def lifecycle_approve(self):
        client=self.require_user().lifecycle
        pending=client._pending()
        if not pending.digest:
            raise ClientError("No valid exact lifecycle preview.")
        if self.confirm_exact("Authenticated lifecycle transition",json.loads(pending.review_json)):
            self.job("Commit lifecycle transition",lambda:client.approve(confirmed=True),
                     after=self.remember_lifecycle,private=True)

    def lifecycle_receipt(self,existing):
        client=self.require_user().lifecycle
        rid=str(UUID(self.lifecycle_receipt_id.get().strip())) if existing else None
        self.job("Historical lifecycle receipt",lambda:client.receipt(rid),
                 after=self.remember_lifecycle,private=True)

    def lifecycle_discard(self):
        if self.dialog.askyesno("Discard local lifecycle draft",
                "Discard only the local approval state? A committed lifecycle transition is not undone.",
                parent=self.root,default="no"):
            self.require_user().lifecycle.discard()
            self.clear_result()

    def build_issuer(self):
        tab=self.issuer_tab
        self.issuer_scope=self.tk.StringVar(value="Trusted session issuer: not loaded")
        self.ttk.Label(tab,textvariable=self.issuer_scope,wraplength=550).pack(anchor="w")
        self.label(tab,"Optional separately configured trusted OS issuer (PERSONA_SESSION_ISSUER_*). Existing owner contracts only. This is not login, persona selection or a grant inferred from an inspector role.")
        self.bar(tab,[("Show configured issuer scope",self.show_issuer_scope)])
        self.generation=self.tk.StringVar()
        self.conversation_id=self.tk.StringVar()
        self.app_ttl=self.tk.StringVar(value="3600")
        self.row(tab,"Selected generation",self.generation)
        self.row(tab,"Conversation UUID (optional)",self.conversation_id)
        self.row(tab,"Application TTL seconds",self.app_ttl)
        self.bar(tab,[("Issue application bearer…",self.issue_app)])
        self.ttk.Separator(tab).pack(fill="x",pady=6)
        self.issue_principal=self.tk.StringVar()
        self.issue_role=self.tk.StringVar(value="DEVELOPER")
        self.issue_content=self.tk.StringVar(value="METADATA_ONLY")
        self.issue_grant=self.tk.StringVar()
        self.issue_ttl=self.tk.StringVar(value="300")
        self.row(tab,"Inspection principal UUID",self.issue_principal)
        self.row(tab,"Role",self.issue_role,choices=("USER","OBSERVER","ADMINISTRATOR","DEVELOPER"))
        self.row(tab,"Content",self.issue_content,choices=("METADATA_ONLY","CONVERSATION","MEMORY",
            "COGNITION","AFFECT","RELATIONSHIP","WORKFLOW"))
        self.row(tab,"Existing consent grant UUID",self.issue_grant)
        self.row(tab,"Inspection TTL seconds",self.issue_ttl)
        self.bar(tab,[("Issue inspection bearer…",self.issue_inspection)])
        self.ttk.Separator(tab).pack(fill="x",pady=6)
        self.revoke_kind=self.tk.StringVar(value="application")
        self.revoke_id=self.tk.StringVar()
        self.row(tab,"Session kind",self.revoke_kind,choices=("application","inspection"))
        self.row(tab,"Session UUID (user-wide)",self.revoke_id)
        self.bar(tab,[("Revoke session…",self.revoke_session)])
        self.label(tab,"Issued secrets are returned once in a separate dialog. No credential lookup/export or automatic session replacement. Application issuance requires the currently selected Foreground instance; existing trusted primary-user selection ingress remains separate.")

    def require_issuer(self):
        if self.issuer is None:
            self.issuer=SessionIssuer(self.env)
            auth=self.issuer
            self.issuer_scope.set("Issuer: "+str(auth.principal_id)+"\nUser: "+str(auth.user_id)+
                                  "\nIssuance instance: "+str(auth.instance_id))
        return self.issuer

    def show_issuer_scope(self):
        self.require_issuer()

    def issuer_identity(self,issuer):
        return {"issuer_principal_id":str(issuer.principal_id),"user_id":str(issuer.user_id),
                "instance_id":str(issuer.instance_id)}

    def issue_app(self):
        issuer=self.require_issuer()
        generation=int(self.generation.get())
        conv=self.conversation_id.get().strip()
        ttl=int(self.app_ttl.get())
        if self.confirm_exact("Trusted application session issuance",{
                **self.issuer_identity(issuer),"generation":generation,"conversation_id":conv or "NEW",
                "ttl_seconds":ttl,"action":"ISSUE_APPLICATION_SESSION"}):
            self.job("Application credential issuance",lambda:issuer.issue_application(
                generation=generation,conversation_id=conv or None,ttl_seconds=ttl))

    def issue_inspection(self):
        issuer=self.require_issuer()
        principal,role=self.issue_principal.get().strip(),self.issue_role.get()
        scope=self.issue_content.get()
        grant=self.issue_grant.get().strip()
        ttl=int(self.issue_ttl.get())
        content=None if scope=="METADATA_ONLY" else scope
        if self.confirm_exact("Trusted inspection session issuance",{
                **self.issuer_identity(issuer),"principal_id":principal,"role":role,
                "content_scope":scope,"grant_id":grant or None,"ttl_seconds":ttl,
                "private_export":False,"private_capture":False,"action":"ISSUE_INSPECTION_SESSION"}):
            self.job("Inspection credential issuance",lambda:issuer.issue_inspection(
                principal_id=principal,role=role,ttl_seconds=ttl,content_scope=content,grant_id=grant or None))

    def revoke_session(self):
        issuer=self.require_issuer()
        kind,sid=self.revoke_kind.get(),str(UUID(self.revoke_id.get().strip()))
        if self.confirm_exact("Trusted user-wide session withdrawal",{
                "user_id":str(issuer.user_id),"issuer_principal_id":str(issuer.principal_id),
                "kind":kind,"session_id":sid,"action":"REVOKE_SESSION","scope":"USER_WIDE"}):
            self.job("Session withdrawal",lambda:issuer.revoke(kind,sid,confirmed=True))

    def show_issued(self,credential):
        # The result queue holds this object transiently. It is never passed
        # through a general JSON renderer, saved, logged or auto-copied.
        self.revoke_kind.set(credential.kind)
        self.revoke_id.set(str(credential.session_id))
        window=self.tk.Toplevel(self.root)
        window.title("New credential • displayed once")
        window.geometry("630x240")
        window.transient(self.root)
        window.grab_set()
        self.ttk.Label(window,text="A new bearer has been issued. Deliver it confidentially; do not save it in logs. "
            "Closing this dialog cannot recover the secret. Session UUID is available for withdrawal.",
            wraplength=570,padding=12).pack(fill="x")
        self.ttk.Label(window,text=str(credential.session_id)).pack()
        token=self.tk.StringVar(value=credential.token)
        entry=self.ttk.Entry(window,textvariable=token,show="*",state="readonly",width=58,exportselection=False)
        entry.pack(padx=12,pady=8,fill="x")
        for seq in ("<<Copy>>","<<Cut>>","<Control-c>","<Control-Insert>","<Button-2>"):
            entry.bind(seq,lambda _: "break")
        def reveal():
            entry.configure(show="")
        def finish():
            token.set("")
            window.destroy()
        def adopt():
            if credential.kind=="application":
                if self.user is not None and (self.user.pending is not None or self.user._consent is not None or self.user.lifecycle.pending is not None or self.user.procedure_retry.pending is not None):
                    if not self.dialog.askyesno("Replace credential","Discard local pending drafts? Committed receipts remain.",
                                                parent=window,default="no"):
                        return
                self.user=UserAdmin(self.directory,credential.token)
                self.clear_retry_fields()
                self.user_scope.set("New application bearer loaded; verify scope with Health.")
            else:
                dsn=self.env.get("PERSONA_INSPECTION_DSN")
                if not dsn:
                    self.dialog.showerror("Inspection configuration",
                        "Set the separate PERSONA_INSPECTION_DSN before adopting an inspection credential.",
                        parent=window)
                    return
                self.inspector=Inspector(dsn,credential.token,self.issuer.instance_id)
                self.inspection_scope.set("Inspection instance: "+str(self.issuer.instance_id))
                self.page_query=None
                self.page_cursor=None
                self.diagnostic_query=None
                self.diagnostic_after=None
            self.epoch+=1
            self.clear_result()
            finish()
        frame=self.ttk.Frame(window,padding=8)
        frame.pack(fill="x")
        self.ttk.Button(frame,text="Reveal once",command=reveal).pack(side="left",padx=3)
        self.ttk.Button(frame,text="Use in this window",command=adopt).pack(side="left",padx=3)
        self.ttk.Button(frame,text="Close",command=finish).pack(side="right",padx=3)
        window.protocol("WM_DELETE_WINDOW",finish)
        self.root.wait_window(window)


def main(argv=None):
    parser=argparse.ArgumentParser(description="Native local Persona administration")
    parser.add_argument("--runtime-dir")
    args=parser.parse_args(argv)
    try:
        directory=runtime_directory(args.runtime_dir)
        import tkinter as tk
        root=tk.Tk()
        AdminWindow(root,directory)
        root.mainloop()
        return 0
    except (ImportError,LocalUnavailable,OSError,ValueError):
        sys.stderr.write("Administration UI unavailable. Check private runtime directory and install system Tk.\n")
        return 4
    except Exception:
        sys.stderr.write("Administration UI unavailable. A local graphical session is required.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
