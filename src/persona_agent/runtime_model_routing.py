"""F3b owner-bound private runtime inference using the F3a registry.

RegistryRuntime is a trusted host injection marker, not a gateway callable
by arbitrary clients. Owners bind it at their actual inference boundary.
Workload and scope come from committed turn/claim/owner evidence, never
model output or request routing parameters. All live persona data is
PRIVATE: no cloud dispatch or automatic legacy fallback.
"""
from dataclasses import dataclass,replace
from uuid import uuid4
from time import monotonic_ns
import json

from psycopg.rows import dict_row

from .conversation_contracts import ModelMessage,ModelReply,ModelUnavailable,StaleConversation
from .model_registry import _current
from .model_registry_contracts import Workload,ModelCapability,DataClass,RouteRequest,plan_route
from .model_admission import lock_registry,profile_available,source_busy,insert_dispatch,finish_dispatch
from .registered_model_gateway import _build_gateway,with_usage_observer
from .inference_usage import InferenceUsage
from .budget_contracts import BudgetUnavailable
from .context_accounting import context_allocation
from .execution_budgets import current_budget,dispatch_priority,profile_budget,reserve_live_dispatch
from .operation_contracts import require_idle,require_claim,require_current_authority,StaleOperation
from .legacy_inference import legacy_inference_settings


@dataclass(frozen=True,slots=True)
class RegistryRuntime:
    """Explicit local operator selection; no arbitrary route or credential."""
    pass


def registry_mode_enabled(env=None):
    import os
    value=(os.environ if env is None else env).get("PERSONA_MODEL_ROUTING","legacy")
    if value not in ("legacy","registry"):
        raise ValueError("invalid model routing mode")
    return value=="registry"


def configured_gateway(model,*,registry=None,legacy_workload=None,**settings):
    """Legacy settings are opt-in per call site; registry remains authoritative."""
    if registry is None:
        registry=registry_mode_enabled()
    if type(registry) is not bool:
        raise ValueError("invalid model routing mode")
    if registry:
        return RegistryRuntime()
    from .model_gateway import OllamaChatGateway
    if legacy_workload is not None:
        settings={**legacy_inference_settings(legacy_workload),**settings}
    return OllamaChatGateway(model=model,**settings)


class _BoundGateway:
    """Internal one-owner binding, with a short guarded admission per call."""
    _OPTIONAL_METHODS=frozenset(("generate_interpreted",
                    "generate_with_goal_suggestion","generate_with_cognitive_goal_suggestion"))
    _STRUCTURED_METHODS=_OPTIONAL_METHODS|{"generate_structured"}

    def __init__(self,connection,user_id,instance_id,workload,source_kind,source_id,
                 guard,*,claim_generation=None,expected_model=None,context_chars=1,context_getter=None):
        self._connection=connection
        self._uid=user_id
        self._iid=instance_id
        self._workload=workload
        self._kind=source_kind
        self._source=source_id
        self._claim=claim_generation
        self._guard=guard
        self._expected_model=expected_model
        self._context_chars=max(1,context_chars)
        self._context_getter=context_getter
        require_idle(connection)
        with connection.cursor(row_factory=dict_row) as cur:
            self._snapshot=_current(cur,user_id)

    def _plan(self,capability,chars,tokens):
        return plan_route(self._snapshot,RouteRequest(instance_id=self._iid,
            workload=self._workload,capability=capability,data_class=DataClass.PRIVATE,
            context_chars=chars,output_tokens=tokens))

    def _profile(self,pid):
        return next(p for p in self._snapshot.spec.profiles if p.profile_id==pid)

    @property
    def model(self):
        # Only the existing exact-model research approval may read this.
        return self._expected_model

    def __getattr__(self,name):
        if name not in self._STRUCTURED_METHODS:
            raise AttributeError(name)
        # Advisory method availability, not a reservation. Required schema
        # generation must not be hidden by a preceding TEXT-only candidate.
        # STRUCTURED profiles also require TEXT, so this is equivalent to
        # the previous optional capability check. Final admission still
        # checks the actual prompt, output budget, capacity and owner fences.
        # Optional conversation enrichment may downgrade at that boundary;
        # explicit generate_structured never does.
        plan=self._plan(ModelCapability.STRUCTURED,min(self._context_chars,1_000_000),1)
        if not any(self._expected_model is None or self._profile(pid).model==self._expected_model
                   for pid in plan.eligible):
            raise AttributeError(name)
        def invoke(messages,**kwargs):
            return self._invoke(name,messages,**kwargs)
        return invoke

    def generate(self,messages):
        return self._invoke("generate",messages)

    def _invoke(self,method,messages,**kwargs):
        require_idle(self._connection)
        if (not messages or len(messages)>256 or any(type(m) is not ModelMessage
                or m.role not in ("system","user","assistant") or type(m.content) is not str
                for m in messages)):
            raise ModelUnavailable("invalid registered inference input")
        optional=method in self._OPTIONAL_METHODS
        plain=kwargs.pop("_plain_messages",messages) if optional else messages
        on_plain=kwargs.pop("_on_plain",None) if optional else None
        if not plain or len(plain)>256 or any(type(m) is not ModelMessage
                or m.role not in ("system","user","assistant") or type(m.content) is not str
                for m in plain):
            raise ModelUnavailable("invalid registered plain inference input")
        chars=sum(len(m.content) for m in plain)
        enriched_chars=None
        enriched_plan=None
        if optional:
            from .model_gateway import interpreted_messages
            enriched=interpreted_messages(messages,
                suggest_goal=method=="generate_with_goal_suggestion" or kwargs.get("suggest_goal",False),
                suggest_cognitive_goal=method=="generate_with_cognitive_goal_suggestion" or kwargs.get("suggest_cognitive_goal",False))
            enriched_chars=sum(len(m.content) for m in enriched)
            if len(enriched)<=256 and 1<=enriched_chars<=1_000_000:
                enriched_plan=self._plan(ModelCapability.STRUCTURED,enriched_chars,1)
        tokens=kwargs.get("max_tokens",1)
        if not 1<=chars<=1_000_000 or type(tokens) is not int or not 1<=tokens<=8192:
            raise ModelUnavailable("registered inference input exceeds bounds")
        capability=ModelCapability.TEXT if optional or method=="generate" else ModelCapability.STRUCTURED
        dispatch_id=uuid4()
        profile=None
        reason="NO_POLICY"
        decisions=[]
        plan=self._plan(capability,chars,tokens)
        with self._connection.transaction(),self._connection.cursor(row_factory=dict_row) as cur:
            # This per-user registry lock is only used by model admission
            # and provisioning. Ordinary owner writes do not acquire it.
            # Take it before owner reads, then revalidate the source and
            # authority after any wait, in the existing owner lock order.
            current=lock_registry(cur,self._uid)
            budget=current_budget(cur,self._uid)
            priority=dispatch_priority(cur,self._uid,self._iid,self._kind,self._source,self._claim)
            if current.revision!=self._snapshot.revision:
                reason="STALE_REGISTRY"
            elif source_busy(cur,self._uid,self._iid,self._kind,self._source):
                reason="SOURCE_BUSY"
            else:
                reason=plan.reason.value
                for candidate in plan.candidates:
                    entry=candidate.model_dump(mode="json")
                    if candidate.profile_id in plan.eligible:
                        p=self._profile(candidate.profile_id)
                        if self._expected_model is not None and p.model!=self._expected_model:
                            entry["reason"]="APPROVED_MODEL_MISMATCH"
                        elif not profile_available(cur,self._uid,p,priority=priority,
                                reserved_slots=(profile_budget(budget,p.profile_id).p0_reserved_slots
                                                if profile_budget(budget,p.profile_id) else 0)):
                            entry["reason"]="CAPACITY"
                            reason="CAPACITY"
                        elif profile is None:
                            profile=p
                            entry["reason"]="SELECTED"
                        else:
                            entry["reason"]="LOWER_PREFERENCE"
                    decisions.append(entry)
                if profile is None and reason=="ELIGIBLE":
                    reason="UNSUPPORTED"
            if profile is not None and optional:
                # Preserve policy order: first capacity-eligible plain profile,
                # then enrich only if the complete wire prompt fits that same
                # profile. Never switch profiles just to obtain metadata.
                if enriched_plan is not None and profile.profile_id in enriched_plan.eligible:
                    chars=enriched_chars
                    capability=ModelCapability.STRUCTURED
                    enrichment="SELECTED"
                else:
                    if ModelCapability.STRUCTURED not in profile.capabilities:
                        enrichment="CAPABILITY_MISSING"
                    elif enriched_plan is None:
                        enrichment="CONTEXT_LIMIT"
                    else:
                        enrichment=next(c.reason.value for c in enriched_plan.candidates
                                        if c.profile_id==profile.profile_id)
                    method="generate"
                    messages=plain
                    kwargs={}
                    if on_plain is not None:
                        # Restore owner context/lineage before its authority
                        # guard and subsequent result commit.
                        on_plain()
                for entry in decisions:
                    if entry["profile_id"]==str(profile.profile_id):
                        entry["optional_enrichment"]=enrichment
            # Check live lease/session/current source after the registry
            # lock wait. This is the short dispatch linearization boundary.
            self._guard(cur)
            if priority!=dispatch_priority(cur,self._uid,self._iid,self._kind,self._source,self._claim):
                raise StaleOperation("registered operation priority changed during admission")
            owner_context=self._context_getter() if self._context_getter is not None else None
            observations=(owner_context.processing_observations if owner_context is not None
                          and tuple(messages)==owner_context.messages else ())
            schema_chars=(len(json.dumps(kwargs.get("schema") or {},default=str))
                          if method=="generate_structured" else 0)
            wire=enriched if optional and profile is not None and method!="generate" else (
                messages if profile is not None else plain)
            allocation=context_allocation(messages if profile is not None else plain,
                wire_messages=wire,observations=observations,schema_chars=schema_chars)
            fields=dict(dispatch_id=dispatch_id,user_id=self._uid,instance_id=self._iid,
                revision=self._snapshot.revision,source_kind=self._kind,source_id=self._source,
                claim_generation=self._claim,workload=self._workload,capability=capability,
                data_class=DataClass.PRIVATE,context_chars=chars,
                output_tokens=(kwargs.get("max_tokens") if method=="generate_structured"
                               else profile.max_output_tokens if profile else None),
                mode=plan.mode,decisions=decisions,profile=profile,
                priority_class=priority,budget_policy_revision=budget.revision or None,
                context_allocation=allocation)
            if profile is None:
                insert_dispatch(cur,**fields,status="REJECTED",reason=reason)
            else:
                try:
                    # Roll back only provisional admission; record denial in
                    # the outer transaction. No locks span transport.
                    with self._connection.transaction():
                        insert_dispatch(cur,**fields,status="ACTIVE",reason="ADMITTED")
                        reserve_live_dispatch(cur,budget,user_id=self._uid,instance_id=self._iid,
                            dispatch_id=dispatch_id,profile=profile,context_chars=chars,
                            output_tokens=fields["output_tokens"],
                            schema_chars=schema_chars)
                except BudgetUnavailable:
                    for entry in decisions:
                        if entry["profile_id"]==str(profile.profile_id):
                            entry["reason"]="BUDGET"
                    insert_dispatch(cur,**fields,status="REJECTED",reason="BUDGET")
                    profile=None
                    reason="BUDGET"
        if profile is None:
            raise ModelUnavailable("registered model budget unavailable" if reason=="BUDGET"
                                   else "registered model route unavailable")
        provider=next(p for p in self._snapshot.spec.providers if p.provider_id==profile.provider_id)
        observed=[]
        start=monotonic_ns()
        try:
            gateway=with_usage_observer(_build_gateway(self._uid,provider,profile),observed.append)
            result=getattr(gateway,method)(messages,**kwargs)
            if type(result) is not ModelReply or result.model_id!=profile.model:
                raise ModelUnavailable("registered model identity mismatch")
        except Exception as exc:
            finish_dispatch(self._connection,self._uid,self._iid,dispatch_id,success=False,
                            reason="MODEL_UNAVAILABLE" if isinstance(exc,ModelUnavailable) else "INTERNAL_ERROR",
                            usage=observed[-1] if observed else InferenceUsage(),
                            duration_ms=(monotonic_ns()-start)//1_000_000)
            if isinstance(exc,ModelUnavailable):
                raise
            raise ModelUnavailable("registered model invocation failed") from None
        finish_dispatch(self._connection,self._uid,self._iid,dispatch_id,success=True,reason="COMPLETED",
                        usage=observed[-1] if observed else InferenceUsage(),
                        duration_ms=(monotonic_ns()-start)//1_000_000)
        return replace(result,dispatch_id=dispatch_id)


def bind_conversation(connection,gateway,actor,context,*,context_getter=None):
    if type(gateway) is not RegistryRuntime:
        return gateway
    from .conversation import _pending_response_anchor,_selection
    from .memory_read_policy import require_historical_read_fence
    from .raw_context import require_raw_context_fence
    from .response_lineage import require_preference_fence
    initial=context
    def guard(cur):
        context=initial if context_getter is None else context_getter()
        if (context.turn_id,context.instance_id)!=(initial.turn_id,initial.instance_id):
            raise StaleConversation("registered response scope changed")
        item=_pending_response_anchor(cur,actor,context.turn_id)
        from .persona_role import role_revision_matches
        if not role_revision_matches(cur,actor.user_id,context.instance_id,context.role_revision):
            raise StaleConversation("persona role revision retired before model dispatch")
        if (item["instance_id"]!=context.instance_id or item["conversation_id"]!=context.conversation_id
            or item["selection_generation"]!=context.selection_generation
            or item["revision"]!=context.conversation_revision):
            raise StaleConversation("registered response context changed")
        # Follow Conversation's stable linked-conversation lock order. A
        # linked Procedure may change without advancing the current chat.
        revisions={context.conversation_id:context.conversation_revision}
        fence=context.procedure_fence
        if fence is not None and fence.prior_conversation_id is not None:
            if (fence.prior_conversation_id in revisions
                and revisions[fence.prior_conversation_id]!=fence.prior_conversation_revision):
                raise StaleConversation("registered linked dialogue context changed")
            revisions[fence.prior_conversation_id]=fence.prior_conversation_revision
        for cid,revision in sorted(revisions.items(),key=lambda item:item[0].int):
            cur.execute("""SELECT revision FROM conversations
                           WHERE conversation_id=%s AND user_id=%s AND instance_id=%s FOR SHARE""",
                        (cid,actor.user_id,context.instance_id))
            current=cur.fetchone()
            if current is None or current["revision"]!=revision:
                raise StaleConversation("registered response or linked dialogue context changed during admission")
        if fence is not None:
            cur.execute("""SELECT version FROM procedure_runs
                           WHERE run_id=%s AND user_id=%s AND instance_id=%s FOR SHARE""",
                        (fence.run_id,actor.user_id,context.instance_id))
            run=cur.fetchone()
            if run is None or run["version"]!=fence.run_version:
                raise StaleConversation("registered procedure context changed before dispatch")
        # Match the owner lock order: pinned approach revision before
        # preference and historical evidence, then predictive control.
        if context.approach_projection is not None:
            from .approach_suitability import lock_approach_revision
            lock_approach_revision(cur,actor.user_id,context.instance_id,context.approach_projection.revision_id)
        if context.preference_fence is not None:
            require_preference_fence(cur,actor.user_id,context.instance_id,context.preference_fence)
        for fence in (context.historical_fence,context.presentation_fence,context.cognitive_goal_fence):
            if fence is not None:
                require_historical_read_fence(cur,actor.user_id,context.instance_id,fence)
        if context.raw_context_fence is not None:
            require_raw_context_fence(cur,actor.user_id,context.instance_id,
                                      context.conversation_id,context.raw_context_fence)
        if context.subjective_projection is not None:
            from .subjective_context import require_subjective_projection
            require_subjective_projection(cur,actor.user_id,context.instance_id,context.subjective_projection)
        elif context.approach_projection is not None:
            from .approach_suitability import require_approach_projection
            require_approach_projection(cur,actor.user_id,context.instance_id,context.approach_projection)
        elif context.predictive_fence is not None:
            from .predictive_admission import require_predictive_fence
            require_predictive_fence(cur,actor.user_id,context.instance_id,context.predictive_fence)
        # Session expiry can pass while waiting for the owner/evidence
        # locks. Recheck at the end of the short admission transaction.
        _selection(cur,actor,context.instance_id,context.selection_generation,context.conversation_id)
    return _BoundGateway(connection,actor.user_id,context.instance_id,Workload.CONVERSATION,
        "TURN",context.turn_id,guard,context_chars=sum(len(m.content) for m in context.messages),
        context_getter=context_getter or (lambda:initial))


def bind_operation(connection,gateway,lease,workload,*,owner_guard=None,expected_model=None):
    if type(gateway) is not RegistryRuntime:
        return gateway
    # Fixed workload mapping; no model-provided operation name or scope.
    from .summary_contracts import SUMMARY_OPERATION
    from .cognitive_contracts import COGNITIVE_OPERATION
    from .goal_autonomy_contracts import GOAL_EVALUATION_OPERATION
    from .external_research_contracts import SYNTHESIS_OPERATION
    types={Workload.SHORT_SUMMARY:SUMMARY_OPERATION,Workload.LONG_SUMMARY:SUMMARY_OPERATION,
           Workload.COGNITIVE_REFLECTION:COGNITIVE_OPERATION,Workload.GOAL_EVALUATION:GOAL_EVALUATION_OPERATION,
           Workload.RESEARCH:SYNTHESIS_OPERATION}
    if workload not in types or not callable(owner_guard):
        raise ModelUnavailable("unsupported registered operation workload or missing owner guard")
    def guard(cur):
        op=require_claim(cur,lease)
        if op["operation_type"]!=types[workload]:
            raise StaleOperation("registered workload does not match claimed operation")
        require_current_authority(cur,op)
        owner_guard(cur)
        require_claim(cur,lease)
    return _BoundGateway(connection,lease.user_id,lease.instance_id,workload,"OPERATION",
        lease.operation_id,guard,claim_generation=lease.claim_generation,expected_model=expected_model)


def bind_delivery(connection,gateway,lease,event,source,owner_guard):
    if type(gateway) is not RegistryRuntime:
        return gateway
    from .event_delivery import _locked_claim
    def guard(cur):
        _locked_claim(cur,lease)
        owner_guard(cur)
        _locked_claim(cur,lease)
    return _BoundGateway(connection,event["user_id"],event["instance_id"],Workload.MEMORY_EXTRACTION,
        "DELIVERY",lease.delivery_id,guard,claim_generation=lease.claim_generation)


def bind_review(connection,gateway,actor,command,owner_guard,*,workload=Workload.SEMANTIC_REVIEW,source_id=None):
    if type(gateway) is not RegistryRuntime:
        return gateway
    from .goal_state import _selected
    def guard(cur):
        _selected(cur,actor,command)
        owner_guard(cur)
    return _BoundGateway(connection,actor.user_id,command.instance_id,workload,
        "REVIEW",source_id or command.proposal_id,guard)
