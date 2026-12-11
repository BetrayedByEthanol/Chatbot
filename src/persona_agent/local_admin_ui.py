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
    TARGET_OPTIONS,USER_ACTIONS,GOAL_ACTIONS,TARGET_KINDS,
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


def action_fields(action):
    if action in GOAL_FIELDS:
        return GOAL_FIELDS[action]
    if action=="CORRECT_MEMORY_FROM_TURN":
        return OP_FIELDS+(("evidence_turn_id","text",(),""),)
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
    from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
    if isinstance(exc,ClientError):
        return str(exc)
    if isinstance(exc,PermissionDenied):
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
        self.config_snapshot=None
        self.config_loaded_kind=None
        self.buttons=[]
        self.busy=False
        self.closed=False
        self.epoch=0
        self.result_queue=queue.Queue(maxsize=1)
        self.page_cursor=None
        self.page_query=None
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
        self.button(output,"Clear displayed result",self.clear_result).pack(anchor="e",pady=6)
        self.runtime_tab=self.tab("Runtime")
        self.inspect_tab=self.tab("Inspection")
        self.user_tab=self.tab("User controls")
        self.consent_tab=self.tab("Consent")
        self.config_tab=self.tab("Configuration")
        self.build_runtime()
        self.build_inspection()
        self.build_user()
        self.build_consent()
        self.build_config()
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
        frame=self.ttk.Frame(self.tabs,padding=12)
        self.tabs.add(frame,text=name)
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

    def tab_changed(self,_=None):
        # A response completing after a tab change is not disclosed in the
        # newly selected page. No content or pending command is auto-replayed.
        self.epoch+=1
        self.clear_result()
        self.page_cursor=None
        self.page_query=None

    def close(self):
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
            self.status.set("Request finished on another page. Reopen its receipt or refresh explicitly.")
        else:
            try:
                if after is not None:
                    after(value)
                self.render(title,value,private=private,source=source)
            except Exception:
                self.clear_result()
                self.status.set("Result unavailable. Read the receipt or refresh explicitly.")
        self.root.after(80,self.poll)

    def render(self,title,value,*,private=False,source=None):
        self.clear_result()
        self.result_source=source
        self.result_title.set(title+(" • private snapshot (clears in 30 s)" if private else " • snapshot"))
        self.result.configure(state="normal")
        self.result.insert("1.0",safe_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)))
        self.result.configure(state="disabled")
        self.status.set("Request completed." if value.get("type")!="error"
                        else "Request rejected: "+str(value.get("code","UNAVAILABLE")))
        # Expose only identifiers/status/version in the picker. Never promote
        # inspection metadata to a user authority; picker only accepts results
        # obtained through the current user credential.
        candidates=[]
        if source=="user":
            if isinstance(value.get("records"),list):
                candidates.extend(value["records"])
            if isinstance(value.get("goal"),dict):
                candidates.append(value["goal"])
            if isinstance(value.get("target"),dict):
                candidates.append({**value["target"],"_kind":value.get("kind")})
            candidates.extend(value.get("operations",{}).get("records",[]) if isinstance(value.get("operations"),dict) else [])
            candidates.extend(value.get("managed_capability_policy",[]))
        for index,row in enumerate(candidates):
            kind=row.get("_kind") or ("GOAL" if "goal_id" in row and "operation_id" not in row and "task_id" not in row
                else "OPERATION" if "operation_id" in row else "TASK" if "task_id" in row
                else "CAPABILITY" if "capability" in row else "")
            key={"GOAL":"goal_id","OPERATION":"operation_id","TASK":"task_id"}.get(kind,"target_id")
            target=row.get(key) or row.get("target_id")
            if not kind or not target or type(row.get("version")) is not int:
                continue
            iid=str(index)
            self.rows[iid]=(kind,str(target),row["version"])
            self.tree.insert("","end",iid=iid,values=(kind,target,row.get("status",""),row["version"]))
        if private:
            self.clear_timer=self.root.after(30000,self.clear_result)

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
        if self.user is not None and (self.user.pending is not None or self.user._consent is not None):
            if not self.dialog.askyesno("Replace credential","Discard local pending approval state? Server receipts remain.",
                                        parent=self.root,default="no"):
                return
        token=self.prompt.askstring("Application credential","Existing application bearer:",show="*",parent=self.root)
        if token:
            self.user=UserAdmin(self.directory,token)
            self.epoch+=1
            self.clear_result()
            self.user_scope.set("Application credential loaded; verify selected scope with Health.")
            self.verify_user()

    def verify_user(self):
        user=self.require_user()
        def received(value):
            if value.get("type")=="operational_admin_health":
                self.user_scope.set("Application scope: "+value["instance_id"]+" • generation "+str(value["generation"]))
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
        self.row(tab,"Target UUID / epoch",self.inspect_target)
        def mode_changed(_=None):
            private=self.inspect_mode.get()!="Metadata"
            views=PRIVATE_VIEWS if private else METADATA_VIEWS
            self.view_picker.configure(values=views)
            self.inspect_view.set(views[0])
            self.inspect_target.set("")
            self.tab_changed()
        mode.bind("<<ComboboxSelected>>",mode_changed)
        self.bar(tab,[("Read selected view",lambda:self.inspect(False)),("Next page",lambda:self.inspect(True))])
        self.label(tab,"Target is required for trace, context, retrieval, specific status/run/step, prediction and alignment views. Use exact UUID or Background epoch; no arbitrary query.")
        self.label(tab,"Private views are historical snapshots, not continuous authorization. Refresh to revalidate consent and current source eligibility.")

    def inspect(self,next_page):
        if self.inspector is None:
            raise ClientError("Connect an inspection credential first.")
        inspector=self.inspector
        private=self.inspect_mode.get()!="Metadata"
        view=self.inspect_view.get()
        target=self.inspect_target.get().strip()
        signature=(inspector,private,view,target)
        before=None
        if next_page:
            if self.page_query!=signature or not self.page_cursor:
                raise ClientError("No next page for the current query.")
            before=self.page_cursor
        if private and not self.dialog.askyesno("Explicit private inspection",
                    "Display the consent-gated private "+view+" snapshot? No export.",parent=self.root,default="no"):
            return
        def received(result):
            self.page_query=signature
            self.page_cursor=result.get("next_before")
        self.job("Inspection: "+view,lambda:inspector.read(view,private=private,target=target,before=before),
                 after=received,private=private,source="inspection")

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
        self.row(tab,"Read",self.user_view,choices=("health","goals","arbitrations","goal-detail","target","status"))
        self.row(tab,"Target kind",self.user_kind,choices=TARGET_KINDS)
        self.row(tab,"Target UUID",self.user_target)
        self.bar(tab,[("Read",self.user_read),("Use selected record",self.use_record)])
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

    def user_read(self):
        user=self.require_user()
        view,target,kind=self.user_view.get(),self.user_target.get().strip(),self.user_kind.get()
        def received(value):
            if value.get("type")=="operational_admin_health":
                self.user_scope.set("Application scope: "+value["instance_id"]+" • generation "+str(value["generation"]))
        self.job("User read: "+view,lambda:user.read(view,target=target,kind=kind),after=received,source="user",private=True)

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
             "REJECT_REFLECTION":"REFLECTION","DISMISS_AFFECT":"AFFECT"}.get(action))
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
        if self.dialog.askyesno("Primary activity","Record explicit user activity for the selected persona?",
                                parent=self.root,default="no"):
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
        if self.confirm_exact("Explicit inspection consent",request):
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
