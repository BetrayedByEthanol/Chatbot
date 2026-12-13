"""Trusted local configuration CLI, separate from inspection and user chat."""
import os
import sys

from .developer_cli import Parser, UsageError, _uuid, _write


def build_parser():
    parser=Parser(prog="persona-admin",description="Trusted local configuration administration")
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("scopes",help="list owned instance metadata; never select a persona")
    sub.add_parser("show",help="read user-wide model and budget configuration")
    sub.add_parser("preview",help="read exact typed configuration change on stdin")
    apply=sub.add_parser("apply",help="apply the same stdin change with explicit digest confirmation")
    apply.add_argument("--confirm",required=True,help="SHA-256 from the exact preview")
    receipt=sub.add_parser("receipt",help="read back one committed administrative request")
    receipt.add_argument("--request",required=True,type=_uuid)
    retention_list=sub.add_parser("retention-list",help="list pending scoped memory erasure requests")
    retention_list.add_argument("--after",type=_uuid)
    retention_list.add_argument("--limit",type=int,default=50)
    identity=sub.add_parser("memory-identity",help="read opaque scoped Memory identity metadata")
    identity.add_argument("--memory",required=True,type=_uuid)
    historical=sub.add_parser("memory-write-receipt",help="read historical exact Memory write receipt without source content")
    historical.add_argument("--memory",required=True,type=_uuid)
    historical.add_argument("--receipt",required=True,type=_uuid)
    candidate_history=sub.add_parser("memory-candidate-history",help="read exact prepared Memory candidate decision metadata")
    candidate_history.add_argument("--memory",required=True,type=_uuid)
    candidate_history.add_argument("--candidate",required=True,type=_uuid)
    candidate_history.add_argument("--origin",required=True,choices=("EXPLICIT_EXTRACTION","REVIEWED_MODEL"))
    journal=sub.add_parser("memory-journal-history",help="read exact prepared Memory event metadata and delivery disposition")
    journal.add_argument("--memory",required=True,type=_uuid)
    journal.add_argument("--event",required=True,type=_uuid)
    journal.add_argument("--delivery",type=_uuid,help="read exact retired delivery disposition instead")
    plan=sub.add_parser("memory-erasure-plan",help="read-only exact pending Memory dependency inventory")
    plan.add_argument("--memory",required=True,type=_uuid)
    plan.add_argument("--request",required=True,type=_uuid)
    plan.add_argument("--version",required=True,type=int)
    audit=sub.add_parser("memory-audit-preview",help="read-only exact pending Memory journal and candidate metadata")
    audit.add_argument("--memory",required=True,type=_uuid)
    audit.add_argument("--request",required=True,type=_uuid)
    audit.add_argument("--version",required=True,type=int)
    sub.add_parser("memory-restore-checkpoint",help="capture scoped metadata baseline for independent protected storage")
    restore=sub.add_parser("memory-restore-verify",help="compare restored scope against independently pinned checkpoint")
    restore.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-post-restore-checkpoint",help="capture v2 scoped offline retention metadata")
    post_restore=sub.add_parser("memory-post-restore-verify",help="compare restored scope against external v2 checkpoint")
    post_restore.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-removal-preview",help="read-only exact prepared Memory removal transaction preflight")
    sub.add_parser("memory-erasure-prepare-preview",help="preview exact Memory owner preparation (no erasure)")
    prepare_apply=sub.add_parser("memory-erasure-prepare-apply",help="freeze exact linked Memory owner rows (no erasure)")
    prepare_apply.add_argument("--confirm",required=True)
    prepare_receipt=sub.add_parser("memory-erasure-prepare-receipt",help="read exact historical preparation receipt")
    prepare_receipt.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("source-withdrawal-preview",help="preview exact whole-turn source exclusion")
    source_apply=sub.add_parser("source-withdrawal-apply",help="record separately approved whole-turn exclusion")
    source_apply.add_argument("--confirm",required=True)
    source_receipt=sub.add_parser("source-withdrawal-receipt",help="read exact historical source withdrawal receipt")
    source_receipt.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("retention-governance-show",help="read scoped effective policy and active holds")
    sub.add_parser("retention-governance-preview",help="preview exact policy, hold or invalidation command")
    governance_apply=sub.add_parser("retention-governance-apply",help="record confirmed governance revision")
    governance_apply.add_argument("--confirm",required=True)
    governance_receipt=sub.add_parser("retention-governance-receipt",help="read exact historical governance receipt")
    governance_receipt.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("memory-owner-disposition-preview",help="preview exact prepared owner-object review")
    owner_apply=sub.add_parser("memory-owner-disposition-apply",help="record confirmed owner review; no execution")
    owner_apply.add_argument("--confirm",required=True)
    for action in ("memory-owner-disposition-receipt","memory-owner-disposition-check"):
        owner=sub.add_parser(action,help="read historical owner review or compare it to current state")
        owner.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("memory-disposition-bundle-preview",help="derive exact required direct reviews and compare a bundle")
    bundle_history=sub.add_parser("memory-disposition-bundle-history",help="read exact historical consumption metadata")
    bundle_history.add_argument("--request",required=True,type=_uuid)
    owner_effect_history=sub.add_parser("memory-owner-effect-history",help="verify exact historical owner effect receipt")
    owner_effect_history.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("memory-cross-owner-inventory",help="discover exact known cross-owner dependency identities")
    sub.add_parser("memory-cross-owner-review-preview",help="preview one owner's exact review attestations")
    cross_apply=sub.add_parser("memory-cross-owner-review-apply",help="record confirmed cross-owner review; no execution")
    cross_apply.add_argument("--confirm",required=True)
    cross_history=sub.add_parser("memory-cross-owner-review-receipt",help="read exact historical cross-owner review")
    cross_history.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("memory-cross-owner-reconcile",help="compare selected owner reviews with current known inventory")
    sub.add_parser("memory-owner-remediation-preview",help="preview one reviewed owner safety effect")
    remediation_apply=sub.add_parser("memory-owner-remediation-apply",help="confirm exact owner remediation")
    remediation_apply.add_argument("--confirm",required=True)
    remediation_history=sub.add_parser("memory-owner-remediation-receipt",help="read exact historical remediation effect")
    remediation_history.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("memory-governance-checkpoint-v5",help="capture governance and owner remediation evidence")
    remediation_verify=sub.add_parser("memory-governance-verify-v5",help="compare restored owner remediation evidence")
    remediation_verify.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-governance-checkpoint-v4",help="capture governance and cross-owner review evidence")
    cross_verify=sub.add_parser("memory-governance-verify-v4",help="compare restored governance and cross-owner reviews")
    cross_verify.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-governance-checkpoint-v3",help="capture governance and verified owner effect evidence")
    effect_verify=sub.add_parser("memory-governance-verify-v3",help="compare restored governance and owner effects")
    effect_verify.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-governance-checkpoint-v2",help="capture governance and bundle restoration pin")
    bundle_verify=sub.add_parser("memory-governance-verify-v2",help="compare restored governance and bundles")
    bundle_verify.add_argument("--expected-sha256",required=True)
    sub.add_parser("memory-governance-checkpoint",help="capture independent governance restoration pin")
    governance_verify=sub.add_parser("memory-governance-verify",help="compare restored governance against external digest")
    governance_verify.add_argument("--expected-sha256",required=True)
    sub.add_parser("retention-preview",help="preview exact retention review JSON on stdin (no deletion)")
    retention_apply=sub.add_parser("retention-apply",help="record confirmed review; request remains pending")
    retention_apply.add_argument("--confirm",required=True)
    retention_receipt=sub.add_parser("retention-receipt",help="read exact historical review receipt")
    retention_receipt.add_argument("--request",required=True,type=_uuid)
    sub.add_parser("diagnostic-retention-show",help="read scoped collected-diagnostic policy")
    sub.add_parser("diagnostic-retention-preview",help="preview exact diagnostic policy or live-store erasure JSON")
    diagnostic_apply=sub.add_parser("diagnostic-retention-apply",help="apply explicitly approved diagnostic owner command")
    diagnostic_apply.add_argument("--confirm",required=True)
    diagnostic_receipt=sub.add_parser("diagnostic-retention-receipt",help="read exact historical diagnostic retention receipt")
    diagnostic_receipt.add_argument("--request",required=True,type=_uuid)
    health=sub.add_parser("health",help="read scoped operational metadata even for inactive instance")
    health.add_argument("--limit",type=int,default=50)
    return parser


def main(argv=None,*,env=None,stdin=None,stdout=None,stderr=None):
    env=os.environ if env is None else env
    source=sys.stdin if stdin is None else stdin
    output=sys.stdout if stdout is None else stdout
    errors=sys.stderr if stderr is None else stderr
    try:
        args=build_parser().parse_args(argv)
        uid=_uuid(env.get("PERSONA_ADMIN_USER_ID"))
        iid=_uuid(env.get("PERSONA_ADMIN_INSTANCE_ID"))
        principal=_uuid(env.get("PERSONA_ADMIN_PRINCIPAL_ID"))
        dsn=env.get("PERSONA_ADMIN_DSN")
        if not dsn:
            raise UsageError("missing trusted local configuration")
        import psycopg
        from .admin_configuration import (CHANGE,LocalConfigurationAuthority,
            list_configuration_scopes,read_configuration,preview_configuration,
            apply_configuration,configuration_receipt)
        from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
        authority=LocalConfigurationAuthority(uid,iid,principal)
    except ImportError:
        errors.write("Administration unavailable; install runtime dependencies.\n")
        return 4
    except (ValueError,TypeError,UsageError):
        errors.write("Invalid or missing local administration configuration.\n")
        return 2
    except Exception:
        errors.write("Invalid or missing local administration configuration.\n")
        return 2
    try:
        change=None
        if args.action in ("preview","apply"):
            raw=source.read(262145)
            if len(raw.encode("utf-8"))>262144:
                raise ValueError("configuration exceeds bound")
            change=CHANGE.validate_json(raw)
        elif args.action in ("memory-owner-remediation-preview","memory-owner-remediation-apply"):
            from .memory_owner_remediation_contracts import OwnerRemediationRequest
            raw=source.read(32769)
            if len(raw.encode("utf-8"))>32768:
                raise ValueError("owner remediation command exceeds bound")
            change=OwnerRemediationRequest.model_validate_json(raw)
        elif args.action in ("memory-cross-owner-inventory","memory-cross-owner-review-preview",
                             "memory-cross-owner-review-apply","memory-cross-owner-reconcile"):
            from .memory_cross_owner_contracts import (CrossOwnerInventoryRequest,CrossOwnerReview,
                CrossOwnerReconciliation)
            raw=source.read(131073)
            if len(raw.encode("utf-8"))>131072:
                raise ValueError("cross-owner command exceeds bound")
            contract={"memory-cross-owner-inventory":CrossOwnerInventoryRequest,
                "memory-cross-owner-review-preview":CrossOwnerReview,
                "memory-cross-owner-review-apply":CrossOwnerReview,
                "memory-cross-owner-reconcile":CrossOwnerReconciliation}[args.action]
            change=contract.model_validate_json(raw)
        elif args.action=="memory-disposition-bundle-preview":
            from .memory_disposition_bundle_contracts import DispositionBundleRequest
            raw=source.read(32769)
            if len(raw.encode("utf-8"))>32768:
                raise ValueError("disposition bundle command exceeds bound")
            change=DispositionBundleRequest.model_validate_json(raw)
        elif args.action in ("retention-governance-preview","retention-governance-apply",
                             "memory-owner-disposition-preview","memory-owner-disposition-apply"):
            from .retention_governance_contracts import GOVERNANCE_CHANGE,OwnerDispositionReview
            raw=source.read(32769)
            if len(raw.encode("utf-8"))>32768:
                raise ValueError("retention governance command exceeds bound")
            change=(GOVERNANCE_CHANGE.validate_json(raw) if args.action.startswith("retention-governance-")
                    else OwnerDispositionReview.model_validate_json(raw))
        elif args.action in ("retention-preview","retention-apply"):
            from .retention_contracts import RetentionReview
            raw=source.read(16385)
            if len(raw.encode("utf-8"))>16384:
                raise ValueError("retention review exceeds bound")
            change=RetentionReview.model_validate_json(raw)
        elif args.action=="memory-restore-verify":
            from .memory_restore_contracts import MemoryRestoreCheckpoint
            raw=source.read(32769)
            if len(raw.encode("utf-8"))>32768:
                raise ValueError("Memory restoration checkpoint exceeds bound")
            change=MemoryRestoreCheckpoint.model_validate_json(raw)
        elif args.action=="memory-post-restore-verify":
            from .memory_post_restore_contracts import PostActivationRestoreCheckpoint
            raw=source.read(32769)
            if len(raw.encode("utf-8"))>32768:
                raise ValueError("v2 restoration checkpoint exceeds bound")
            change=PostActivationRestoreCheckpoint.model_validate_json(raw)
        elif args.action=="memory-removal-preview":
            from .memory_removal_contracts import MemoryRemovalPlanRequest
            raw=source.read(16385)
            if len(raw.encode("utf-8"))>16384:
                raise ValueError("Memory removal preview exceeds bound")
            change=MemoryRemovalPlanRequest.model_validate_json(raw)
        elif args.action in ("memory-erasure-prepare-preview","memory-erasure-prepare-apply"):
            from .memory_erasure_preparation_contracts import PrepareMemoryErasure
            raw=source.read(16385)
            if len(raw.encode("utf-8"))>16384:
                raise ValueError("Memory preparation exceeds bound")
            change=PrepareMemoryErasure.model_validate_json(raw)
        elif args.action in ("source-withdrawal-preview","source-withdrawal-apply"):
            from .source_withdrawal_contracts import WithdrawMemorySource
            raw=source.read(16385)
            if len(raw.encode("utf-8"))>16384:
                raise ValueError("source withdrawal command exceeds bound")
            change=WithdrawMemorySource.model_validate_json(raw)
        elif args.action in ("diagnostic-retention-preview","diagnostic-retention-apply"):
            from .diagnostic_retention_contracts import CHANGE as DIAGNOSTIC_CHANGE
            raw=source.read(16385)
            if len(raw.encode("utf-8"))>16384:
                raise ValueError("diagnostic retention command exceeds bound")
            change=DIAGNOSTIC_CHANGE.validate_json(raw)
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                             options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
            # Offline restoration and historical identity reads remain
            # available under the existing trusted local scope.
            if args.action not in ("memory-restore-checkpoint","memory-restore-verify",
                    "memory-post-restore-checkpoint","memory-post-restore-verify",
                    "memory-identity","memory-write-receipt","memory-candidate-history",
                    "memory-journal-history","retention-governance-show","retention-governance-receipt",
                    "memory-owner-disposition-receipt","memory-governance-checkpoint","memory-governance-verify",
                    "memory-disposition-bundle-history","memory-governance-checkpoint-v2","memory-governance-verify-v2",
                    "memory-owner-effect-history","memory-governance-checkpoint-v3","memory-governance-verify-v3",
                    "memory-cross-owner-review-receipt","memory-governance-checkpoint-v4","memory-governance-verify-v4",
                    "memory-owner-remediation-receipt","memory-governance-checkpoint-v5","memory-governance-verify-v5"):
                from .restore_startup import startup_blockers
                if startup_blockers(conn,env=env):
                    errors.write("Restore startup blocked; only offline restoration metadata available.\n")
                    return 4
            if args.action=="scopes":
                result=list_configuration_scopes(conn,authority)
            elif args.action=="show":
                result=read_configuration(conn,authority)
            elif args.action=="preview":
                result=preview_configuration(conn,authority,change)
            elif args.action=="apply":
                result=apply_configuration(conn,authority,change,
                                           confirmed_sha256=args.confirm).model_dump(mode="json")
            elif args.action=="receipt":
                result=configuration_receipt(conn,authority,args.request).model_dump(mode="json")
            elif args.action=="health":
                from .operator_health import read_operator_health
                result=read_operator_health(conn,authority,limit=args.limit)
            elif args.action in ("memory-identity","memory-write-receipt"):
                from .memory_identity import read_memory_identity,read_memory_write_receipt
                result=(read_memory_identity(conn,authority,args.memory) if args.action=="memory-identity"
                        else read_memory_write_receipt(conn,authority,args.memory,args.receipt)).model_dump(mode="json")
            elif args.action=="memory-candidate-history":
                from .memory_audit import read_memory_candidate_decision
                result=read_memory_candidate_decision(conn,authority,args.memory,args.candidate,
                    origin=args.origin).model_dump(mode="json")
            elif args.action=="memory-journal-history":
                from .memory_journal import read_memory_journal_history
                result=read_memory_journal_history(conn,authority,args.memory,args.event,
                    delivery_id=args.delivery).model_dump(mode="json")
            elif args.action=="memory-erasure-plan":
                from .memory_erasure_contracts import MemoryErasurePlanRequest
                from .memory_erasure_planning import preview_memory_erasure_plan
                result=preview_memory_erasure_plan(conn,authority,MemoryErasurePlanRequest(
                    memory_id=args.memory,erasure_request_id=args.request,requested_version=args.version))
            elif args.action=="memory-audit-preview":
                from .memory_erasure_contracts import MemoryErasurePlanRequest
                from .memory_audit import preview_memory_audit
                result=preview_memory_audit(conn,authority,MemoryErasurePlanRequest(
                    memory_id=args.memory,erasure_request_id=args.request,requested_version=args.version))
            elif args.action in ("memory-restore-checkpoint","memory-restore-verify"):
                from .memory_restore import capture_memory_restore_checkpoint,verify_memory_restore_checkpoint
                result=(capture_memory_restore_checkpoint(conn,authority)
                        if args.action=="memory-restore-checkpoint" else
                        verify_memory_restore_checkpoint(conn,authority,change,expected_sha256=args.expected_sha256))
            elif args.action in ("memory-post-restore-checkpoint","memory-post-restore-verify"):
                from .memory_post_restore import capture_post_activation_checkpoint,verify_post_activation_checkpoint
                result=(capture_post_activation_checkpoint(conn,authority)
                        if args.action=="memory-post-restore-checkpoint" else
                        verify_post_activation_checkpoint(conn,authority,change,expected_sha256=args.expected_sha256))
            elif args.action.startswith("retention-governance-"):
                from .retention_governance import (read_effective_governance,preview_governance_change,
                    apply_governance_change,read_governance_receipt)
                if args.action=="retention-governance-show":
                    result=read_effective_governance(conn,authority)
                elif args.action=="retention-governance-preview":
                    result=preview_governance_change(conn,authority,change)
                elif args.action=="retention-governance-apply":
                    result=apply_governance_change(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_governance_receipt(conn,authority,args.request)
            elif args.action.startswith("memory-owner-disposition-"):
                from .memory_owner_disposition import (preview_owner_disposition,apply_owner_disposition,
                    read_owner_disposition)
                if args.action=="memory-owner-disposition-preview":
                    result=preview_owner_disposition(conn,authority,change)
                elif args.action=="memory-owner-disposition-apply":
                    result=apply_owner_disposition(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_owner_disposition(conn,authority,args.request,
                        check_current=args.action=="memory-owner-disposition-check")
            elif args.action=="memory-disposition-bundle-preview":
                from .memory_disposition_bundle import preview_disposition_bundle
                result=preview_disposition_bundle(conn,authority,change)
            elif args.action=="memory-disposition-bundle-history":
                from .memory_disposition_bundle import read_bundle_consumption
                result=read_bundle_consumption(conn,authority,args.request)
            elif args.action.startswith("memory-owner-remediation-"):
                from .memory_owner_remediation import (preview_owner_remediation,apply_owner_remediation,
                    read_owner_remediation_receipt)
                if args.action=="memory-owner-remediation-preview":
                    result=preview_owner_remediation(conn,authority,change)
                elif args.action=="memory-owner-remediation-apply":
                    result=apply_owner_remediation(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_owner_remediation_receipt(conn,authority,args.request)
            elif args.action in ("memory-governance-checkpoint-v5","memory-governance-verify-v5"):
                from .memory_owner_remediation_restore import capture_remediation_checkpoint
                result=capture_remediation_checkpoint(conn,authority,expected_sha256=(
                    args.expected_sha256 if args.action=="memory-governance-verify-v5" else None))
            elif args.action.startswith("memory-cross-owner-"):
                from .memory_cross_owner import (preview_cross_owner_inventory,preview_cross_owner_review,
                    apply_cross_owner_review,read_cross_owner_review,reconcile_cross_owner_reviews)
                if args.action=="memory-cross-owner-inventory":
                    result=preview_cross_owner_inventory(conn,authority,change)
                elif args.action=="memory-cross-owner-review-preview":
                    result=preview_cross_owner_review(conn,authority,change)
                elif args.action=="memory-cross-owner-review-apply":
                    result=apply_cross_owner_review(conn,authority,change,confirmed_sha256=args.confirm)
                elif args.action=="memory-cross-owner-reconcile":
                    result=reconcile_cross_owner_reviews(conn,authority,change)
                else:
                    result=read_cross_owner_review(conn,authority,args.request)
            elif args.action in ("memory-governance-checkpoint-v4","memory-governance-verify-v4"):
                from .memory_cross_owner_restore import capture_cross_owner_checkpoint
                result=capture_cross_owner_checkpoint(conn,authority,expected_sha256=(
                    args.expected_sha256 if args.action=="memory-governance-verify-v4" else None))
            elif args.action=="memory-owner-effect-history":
                from .memory_owner_effects import read_owner_effect_history
                result=read_owner_effect_history(conn,authority,args.request)
            elif args.action in ("memory-governance-checkpoint-v3","memory-governance-verify-v3"):
                from .memory_owner_effect_restore import capture_owner_effect_checkpoint
                result=capture_owner_effect_checkpoint(conn,authority,expected_sha256=(
                    args.expected_sha256 if args.action=="memory-governance-verify-v3" else None))
            elif args.action in ("memory-governance-checkpoint-v2","memory-governance-verify-v2"):
                from .memory_disposition_bundle_restore import capture_bundle_governance_checkpoint
                result=capture_bundle_governance_checkpoint(conn,authority,expected_sha256=(
                    args.expected_sha256 if args.action=="memory-governance-verify-v2" else None))
            elif args.action in ("memory-governance-checkpoint","memory-governance-verify"):
                from .retention_governance_restore import capture_governance_checkpoint
                result=capture_governance_checkpoint(conn,authority,expected_sha256=(
                    args.expected_sha256 if args.action=="memory-governance-verify" else None))
            elif args.action=="memory-removal-preview":
                from .memory_removal import preview_memory_removal_transaction
                result=preview_memory_removal_transaction(conn,authority,change)
            elif args.action.startswith("memory-erasure-prepare-"):
                from .memory_erasure_preparation import (preview_memory_erasure_preparation,
                    apply_memory_erasure_preparation,read_memory_erasure_preparation_receipt)
                if args.action=="memory-erasure-prepare-preview":
                    result=preview_memory_erasure_preparation(conn,authority,change)
                elif args.action=="memory-erasure-prepare-apply":
                    result=apply_memory_erasure_preparation(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_memory_erasure_preparation_receipt(conn,authority,args.request)
            elif args.action.startswith("source-withdrawal-"):
                from .source_withdrawal import preview_source_withdrawal,apply_source_withdrawal,read_source_withdrawal_receipt
                if args.action=="source-withdrawal-preview":
                    result=preview_source_withdrawal(conn,authority,change)
                elif args.action=="source-withdrawal-apply":
                    result=apply_source_withdrawal(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_source_withdrawal_receipt(conn,authority,args.request)
            elif args.action.startswith("diagnostic-retention-"):
                from .diagnostic_retention import (read_diagnostic_retention,preview_diagnostic_retention,
                    apply_diagnostic_retention,read_diagnostic_retention_receipt)
                if args.action=="diagnostic-retention-show":
                    result=read_diagnostic_retention(conn,authority)
                elif args.action=="diagnostic-retention-preview":
                    result=preview_diagnostic_retention(conn,authority,change)
                elif args.action=="diagnostic-retention-apply":
                    result=apply_diagnostic_retention(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_diagnostic_retention_receipt(conn,authority,args.request)
            else:
                from .operator_retention import (list_retention_requests,preview_retention_review,
                    apply_retention_review,read_retention_receipt)
                if args.action=="retention-list":
                    result=list_retention_requests(conn,authority,after=args.after,limit=args.limit)
                elif args.action=="retention-preview":
                    result=preview_retention_review(conn,authority,change)
                elif args.action=="retention-apply":
                    result=apply_retention_review(conn,authority,change,confirmed_sha256=args.confirm)
                else:
                    result=read_retention_receipt(conn,authority,args.request)
        _write(result,"json",output)
        # Preserve structured drift evidence, but an offline restore check
        # must not signal shell success on a mismatch.
        if args.action in ("memory-restore-verify","memory-post-restore-verify",
                           "memory-governance-verify","memory-governance-verify-v2",
                           "memory-governance-verify-v3","memory-governance-verify-v4",
                           "memory-governance-verify-v5") and result.get("checkpoint_matches") is not True:
            return 3
        if args.action=="memory-owner-disposition-check" and result.get("review_matches_current") is not True:
            return 3
        if args.action=="memory-cross-owner-reconcile" and result.get("review_coverage_matches") is not True:
            return 3
        return 0
    except PermissionDenied:
        errors.write("Administration denied or approval/scope unavailable.\n")
        return 3
    except (VersionConflict,IdempotencyConflict):
        errors.write("Configuration revision or request conflict; reload before retrying.\n")
        return 3
    except (ValueError,TypeError,UsageError):
        errors.write("Invalid administrative action or configuration.\n")
        return 2
    except (KeyboardInterrupt,BrokenPipeError):
        return 130
    except Exception:
        errors.write("Administration unavailable. Check runtime and migrations.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
