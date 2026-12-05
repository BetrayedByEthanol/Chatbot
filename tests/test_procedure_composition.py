"""P3-F4.1a: bounded declarative composition and immutable selected paths."""
import hashlib
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.procedure_contracts import (
    ParameterSpec,ProcedureComponent,ProcedureCondition,ProcedureDefinition,ProcedureStep,
    procedure_content_hash,procedure_approval_phrase,validate_variant,
)
from persona_agent.procedure_composition import render_plan,resolve_components


def step(sid,instruction=None):
    return ProcedureStep(step_id=sid,instruction=instruction or "Complete "+sid,
                         executor="USER",success_test="Review "+sid)


def leaf(*,policy="STABLE",steps=None,parameters=(),conditions=None,components=()):
    return ProcedureDefinition(title="Reviewed method",purpose="Complete approved local work",
        applicability="Local demonstration",limitations="No external effects",
        policy=policy,preconditions=("Input ready",),parameters=parameters,
        steps=steps or (step("prepare"),step("verify")),
        step_conditions=conditions or {},components=components,
        success_tests=("Review selected path",))


def guarded(child_id,*,version=1):
    return leaf(policy="PARAMETERIZED",
        parameters=(ParameterSpec(name="mode",kind="CHOICE",choices=("full","quick")),
                    ParameterSpec(name="extra",kind="BOOLEAN")),
        steps=(step("prepare"),step("full"),step("quick"),step("finish")),
        conditions={"full":ProcedureCondition(parameter="mode",equals="full"),
                    "quick":ProcedureCondition(parameter="mode",equals="quick")},
        components=(ProcedureComponent(alias="check",after_step_id="prepare",
            template_id=child_id,template_version=version,
            condition=ProcedureCondition(parameter="extra",equals=True)),))


def test_legacy_definition_serialization_preserves_hash_and_nested_approval():
    from persona_agent.procedure_contracts import PublishSharedProcedureCommand
    definition=leaf()
    old=dict(title=definition.title,purpose=definition.purpose,
        applicability=definition.applicability,limitations=definition.limitations,
        policy=definition.policy,preconditions=list(definition.preconditions),parameters=[],
        steps=[s.model_dump(mode="json") for s in definition.steps],
        success_tests=list(definition.success_tests))
    assert definition.model_dump(mode="json")==old
    canonical=json.dumps(old,sort_keys=True,separators=(",",":")).encode()
    assert procedure_content_hash(definition)==hashlib.sha256(canonical).hexdigest()
    cmd=PublishSharedProcedureCommand(instance_id=uuid4(),expected_generation=1,
        idempotency_key="publish",conversation_id=uuid4(),evidence_turn_id=uuid4(),
        evidence_quote="Publish this reviewed method",template_id=uuid4(),persona_id=uuid4(),
        expected_current_version=0,definition=definition,review_note="Reviewed local method")
    payload=cmd.model_dump(mode="json",exclude={"approval_turn_id","idempotency_key","expected_generation"})
    assert payload["definition"]==old
    payload["definition"]=old
    expected=hashlib.sha256(json.dumps({"command_type":type(cmd).__name__,"payload":payload},
        sort_keys=True,separators=(",",":")).encode()).hexdigest()[:24].upper()
    assert procedure_approval_phrase(cmd)=="APPROVE PROCEDURE CHANGE "+expected
    steps,path=render_plan(definition,{}, {},None,lambda *_:pytest.fail("legacy must not load a child"))
    assert path is None and steps==definition.steps


@pytest.mark.parametrize("mode,extra,expected,omitted",[
    ("full",True,("prepare","check__prepare","check__verify","full","finish"),("quick",)),
    ("quick",False,("prepare","quick","finish"),("check__prepare","check__verify","full")),
    ("quick",True,("prepare","check__prepare","check__verify","quick","finish"),("full",)),
])
def test_materialized_path_has_exact_pins_and_no_fake_completion(mode,extra,expected,omitted):
    child_id=uuid4()
    definition=guarded(child_id)
    child=leaf()
    def load(tid,version):
        assert (tid,version)==(child_id,1)
        return child
    steps,path=render_plan(definition,{"mode":mode,"extra":extra},{},None,load)
    assert tuple(s.step_id for s in steps)==path.selected_step_ids==expected
    assert set(path.omitted_step_ids)==set(omitted)
    assert path.components[0].included is extra
    assert path.components[0].definition_sha256==procedure_content_hash(child)
    assert path.definition_sha256==procedure_content_hash(definition)
    with pytest.raises(ValueError,match="pinned component resolution"):
        validate_variant(definition,{"mode":mode,"extra":extra},{},None)


@pytest.mark.parametrize("case",["unknown_step","missing_parameter","optional_parameter","wrong_choice",
    "all_conditional","conditional_anchor","duplicate_alias","stable_guard","numeric_boolean"])
def test_invalid_condition_or_component_contract(case):
    child=uuid4()
    definition=guarded(child).model_dump(mode="python")
    if case=="unknown_step":
        definition["step_conditions"]["missing"]={"parameter":"extra","equals":True}
    elif case=="missing_parameter":
        definition["step_conditions"]["full"]={"parameter":"missing","equals":True}
    elif case=="optional_parameter":
        definition["parameters"][0]["required"]=False
    elif case=="wrong_choice":
        definition["step_conditions"]["full"]["equals"]="unknown"
    elif case=="all_conditional":
        definition["step_conditions"].update(prepare={"parameter":"extra","equals":True},
                                             finish={"parameter":"extra","equals":False})
    elif case=="conditional_anchor":
        definition["components"][0]["after_step_id"]="full"
    elif case=="duplicate_alias":
        definition["components"]=tuple(definition["components"])*2
    elif case=="stable_guard":
        definition.update(policy="STABLE",parameters=())
    else:
        definition["components"][0]["condition"]["equals"]=1
    with pytest.raises(ValidationError):
        ProcedureDefinition.model_validate(definition)


@pytest.mark.parametrize("case",["self","nested","budget","collision","child_parameters"])
def test_all_pinned_leaves_validated_even_if_runtime_branch_would_skip(case):
    child_id=uuid4()
    parent=guarded(child_id)
    child=leaf()
    if case=="nested":
        child=guarded(uuid4())
    elif case=="budget":
        child=leaf(steps=tuple(step("s"+str(i)) for i in range(17)))
    elif case=="collision":
        data=parent.model_dump(mode="python")
        data["steps"]=(*data["steps"],step("check__prepare"))
        parent=ProcedureDefinition.model_validate(data)
    elif case=="child_parameters":
        child=leaf(policy="PARAMETERIZED",parameters=(ParameterSpec(name="required",kind="TEXT"),),
                   steps=(step("prepare","Process {required}"),))
    with pytest.raises(ValueError):
        resolve_components(parent,lambda *_:child,parent_template_id=child_id if case=="self" else uuid4())


def test_leaf_parameterization_and_adaptation_policies_are_preserved():
    cid=uuid4()
    child=leaf(policy="ADAPTIVE",parameters=(ParameterSpec(name="mode",kind="CHOICE",
        choices=("one","two")),),steps=(step("first","Use {mode}"),step("optional"),),
        conditions={"optional":ProcedureCondition(parameter="mode",equals="two")})
    parent=leaf(components=(ProcedureComponent(alias="child",after_step_id="prepare",
        template_id=cid,template_version=2,parameters={"mode":"one"}),))
    steps,path=render_plan(parent,{}, {},None,lambda *_:child)
    assert tuple(s.step_id for s in steps)==("prepare","child__first","verify")
    assert steps[1].instruction=="Use one"
    assert path.omitted_step_ids==("child__optional",)
    with pytest.raises(ValueError,match="only adaptive"):
        render_plan(parent,{},{"prepare":"Rewrite"}, "Substantive new approach",lambda *_:child)
    adaptive=leaf(policy="ADAPTIVE",components=parent.components)
    with pytest.raises(ValueError,match="existing user instruction"):
        render_plan(adaptive,{},{"child__first":"Rewrite"},"Substantive new approach",lambda *_:child)


@pytest.mark.parametrize("params",[{"mode":"full"},{"mode":"invalid","extra":True},
    {"mode":"full","extra":"true"},{"mode":"full","extra":1}])
def test_branch_inputs_require_validated_values(params):
    with pytest.raises(ValueError):
        render_plan(guarded(uuid4()),params,{},None,lambda *_:leaf())


# Keep the pure contract tests executable without a database dependency.
@pytest.fixture
def postgres():
    return pytest.importorskip("psycopg")


def _publish(dsn,user,persona,instance,conv,tid,version,defined):
    from test_phase3_procedures import call,actor,publication
    from persona_agent.procedure_state import publish_shared_procedure
    return call(dsn,publish_shared_procedure,actor(user),
                publication(dsn,user,persona,instance,conv,tid,version,defined))


def _read(dsn,user,instance,run):
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_run_state import read_procedure_run
    return call(dsn,read_procedure_run,actor(user),instance,run)


@pytest.mark.parametrize("extra",[False,True])
def test_persisted_path_restarts_finishes_and_never_admits_omitted_step(dsn,postgres,extra):
    from test_phase3_runs import published,start_command,record,run_status,correction
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_run_state import start_procedure_run,correct_procedure_step
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,persona,instance,conv,child=published(dsn,defined=leaf())
    parent=uuid4()
    _publish(dsn,user,persona,instance,conv,parent,0,guarded(child))
    command=start_command(dsn,user,instance,conv,parent,parameters={"mode":"quick","extra":extra})
    started=call(dsn,start_procedure_run,actor(user),command)
    assert call(dsn,start_procedure_run,actor(user),command).replayed
    view=_read(dsn,user,instance,command.run_id)
    assert view.path.components[0].included is extra
    assert all(x.status=="NOT_STARTED" for x in view.steps)
    with pytest.raises(PermissionDenied,match="not in the pinned procedure run"):
        record(dsn,user,instance,conv,command.run_id,1,"full",1,"USER_REPORTED_DONE")
    with pytest.raises(VersionConflict,match="all user steps"):
        run_status(dsn,user,instance,conv,command.run_id,1,"FINISH")
    paused=run_status(dsn,user,instance,conv,command.run_id,1,"PAUSE")
    resumed=run_status(dsn,user,instance,conv,command.run_id,paused.version,"RESUME")
    assert _read(dsn,user,instance,command.run_id).path==view.path
    version=resumed.version
    confirmations=[]
    for item in view.steps:
        reported=record(dsn,user,instance,conv,command.run_id,version,item.step_id,1,"USER_REPORTED_DONE")
        confirmed=record(dsn,user,instance,conv,command.run_id,reported.version,item.step_id,2,"USER_CONFIRMED")
        version=confirmed.version
        confirmations.append(confirmed)
    finished=run_status(dsn,user,instance,conv,command.run_id,version,"FINISH")
    assert finished.action=="RUN_USER_CONFIRMED"
    after=_read(dsn,user,instance,command.run_id)
    assert after.path==view.path and after.next_step_id is None
    assert not after.task_completion_changed and not after.operation_dispatch_authorized
    first=confirmations[0]
    call(dsn,correct_procedure_step,actor(user),correction(dsn,user,instance,conv,
        command.run_id,finished.version,first.step_id,first.step_version,first.step_event_id))
    corrected=_read(dsn,user,instance,command.run_id)
    assert corrected.path==view.path and corrected.next_step_id==first.step_id
    assert corrected.status=="NEEDS_REVIEW"
    with postgres.connect(dsn,autocommit=True) as conn:
        payload=conn.execute("SELECT payload FROM events WHERE event_id=%s",(started.event_id,)).fetchone()[0]
        assert payload["path"]==view.path.model_dump(mode="json")
        assert "parameters" not in payload["path"]
        assert conn.execute(
            "SELECT count(*) FROM procedure_run_step_events WHERE run_id=%s AND step_id='full'",
            (command.run_id,)).fetchone()==(0,)


def test_shared_and_private_version_pins_survive_new_child_and_variant_revisions(dsn,postgres):
    from test_phase3_runs import published,start_command
    from test_phase3_procedures import call,actor,variant_command,revise_command
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.procedure_state import (
        read_shared_procedure,create_personalized_approach,read_personalized_approach,
        revise_personalized_approach,
    )
    user,persona,instance,conv,child=published(dsn,defined=leaf())
    parent=uuid4()
    defined=guarded(child)
    _publish(dsn,user,persona,instance,conv,parent,0,defined)
    private=variant_command(dsn,user,instance,conv,parent,1,params={"mode":"full","extra":True})
    call(dsn,create_personalized_approach,actor(user),private)
    old=start_command(dsn,user,instance,conv,parent,variant=private.variant_id,revision=1)
    call(dsn,start_procedure_run,actor(user),old)
    before=_read(dsn,user,instance,old.run_id)
    assert before.steps[1].step.instruction=="Complete prepare"
    _publish(dsn,user,persona,instance,conv,child,1,leaf(steps=(step("prepare","Revised child"),)))
    new=start_command(dsn,user,instance,conv,parent,parameters={"mode":"full","extra":True})
    call(dsn,start_procedure_run,actor(user),new)
    assert _read(dsn,user,instance,new.run_id).path==before.path
    assert _read(dsn,user,instance,new.run_id).steps[1].step.instruction=="Complete prepare"
    _publish(dsn,user,persona,instance,conv,parent,1,guarded(child,version=2))
    revised=revise_command(dsn,user,instance,conv,private.variant_id,1,2,
        params={"mode":"quick","extra":True})
    call(dsn,revise_personalized_approach,actor(user),revised)
    private_view=call(dsn,read_personalized_approach,actor(user),instance,private.variant_id)
    assert private_view.rendered_steps[1].instruction=="Revised child"
    latest=start_command(dsn,user,instance,conv,parent,version=2,variant=private.variant_id,revision=2)
    call(dsn,start_procedure_run,actor(user),latest)
    after=_read(dsn,user,instance,latest.run_id)
    assert after.path.components[0].template_version==2
    assert after.path.selected_step_ids==("prepare","check__prepare","quick","finish")
    assert _read(dsn,user,instance,old.run_id)==before
    shared=call(dsn,read_shared_procedure,actor(user),instance,parent,1)
    assert shared.content_hash==procedure_content_hash(defined)


@pytest.mark.parametrize("invalid",["wrong_persona","unknown_version","nested","self"])
def test_publication_rejects_invalid_pins_atomically(dsn,postgres,invalid):
    from test_phase3_runs import published
    from persona_agent.runtime import PermissionDenied
    user,persona,instance,conv,child=published(dsn,defined=leaf())
    parent=uuid4()
    if invalid=="wrong_persona":
        _,_,_,_,child=published(dsn,defined=leaf())
    elif invalid=="nested":
        middle=uuid4()
        _publish(dsn,user,persona,instance,conv,middle,0,guarded(child))
        child=middle
    elif invalid=="self":
        child=parent
    with pytest.raises((ValueError,PermissionDenied)):
        _publish(dsn,user,persona,instance,conv,parent,0,
                 guarded(child,version=99 if invalid=="unknown_version" else 1))
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_templates WHERE template_id=%s",
                            (parent,)).fetchone()==(0,)


@pytest.mark.parametrize("extra",[True,False])
def test_existing_guidance_follows_selected_composed_path_across_sessions(dsn,postgres,extra):
    from test_phase3_runs import published,start_command
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_run_state import start_procedure_run
    from test_mvp06b_guided_procedures import answer,DONE,CONFIRM
    from persona_agent.procedure_guidance_contracts import ROUTE_ID
    user,persona,instance,conv,child=published(dsn,defined=leaf(
        steps=(step("inspect","Inspect the selected child method"),)))
    parent=uuid4()
    _publish(dsn,user,persona,instance,conv,parent,0,guarded(child))
    command=start_command(dsn,user,instance,conv,parent,parameters={"mode":"quick","extra":extra})
    call(dsn,start_procedure_run,actor(user),command)
    before=_read(dsn,user,instance,command.run_id)
    expected=("prepare","check__inspect","quick","finish") if extra else ("prepare","quick","finish")
    assert before.path.selected_step_ids==expected
    _,first=answer(dsn,user,instance,conv,"Guide me through procedure: Reviewed method.")
    assert first.model_id==ROUTE_ID and "Complete prepare" in first.text
    for index,sid in enumerate(expected):
        if index==1:
            # Named continuation recovers the exact selected path in a
            # different conversation; it must not compile a new one.
            conv=uuid4()
            _,reply=answer(dsn,user,instance,conv,"Continue procedure: Reviewed method.")
            assert reply.model_id==ROUTE_ID
            assert before.steps[index].step.instruction in reply.text
        active=_read(dsn,user,instance,command.run_id)
        assert active.next_step_id==sid
        answer(dsn,user,instance,conv,DONE)
        _,reply=answer(dsn,user,instance,conv,CONFIRM)
        if index+1<len(expected):
            assert before.steps[index+1].step.instruction in reply.text
        assert "Complete full" not in reply.text
        if not extra:
            assert "Inspect the selected child method" not in reply.text
    after=_read(dsn,user,instance,command.run_id)
    assert after.path==before.path and after.next_step_id is None
    assert all(s.status=="USER_CONFIRMED" for s in after.steps)
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM operations WHERE user_id=%s AND instance_id=%s",
            (user,instance)).fetchone()==(0,)
