"""Explicit, same-UID managed-development recovery; no arbitrary DSN or scope."""
import argparse
import os
import sys
from uuid import UUID

from scripts import dev_db, dev_tasks, dev_sessions, dev_db_config


def main(argv=None):
    parser = argparse.ArgumentParser(description="Re-admit one exact failed managed inference range")
    parser.add_argument("operation_id", type=UUID)
    parser.add_argument("expected_version", type=int)
    parser.add_argument("--confirm", action="store_true", required=True,
                        help="authorize a new admission of this exact failed range")
    args = parser.parse_args(argv)
    from persona_agent.background_inference import FailedInferenceRetry, retry_failed_inference
    from persona_agent.lifecycle import TrustedPlatformActor
    try:
        target = FailedInferenceRetry(args.operation_id, args.expected_version)
        managed = dev_db.ManagedDB()
        profile = dev_tasks.load(managed.profile)
        if not dev_db_config.matches(profile):
            raise dev_sessions.SessionError("managed scope required")
        env = dev_tasks.environment(profile, dict(os.environ), "status")
        with managed.connect() as conn:
            user, instance, _ = dev_sessions._scope(conn, managed, profile, env)
            result = retry_failed_inference(conn, TrustedPlatformActor(
                user_id=user, source_id="background-inference.operator"), instance, target)
        if result is None:
            raise dev_sessions.SessionError("no retry admitted")
        print(result.model_dump_json())
        return 0
    except Exception:
        # Do not echo provider data, private configuration, SQL or a traceback.
        # A staging/transport interruption may have admitted work; inspect
        # the range and its operation receipts before issuing another command.
        print("Retry not confirmed. Inspect the current range and operation; verify managed scope, "
              "Foreground selection, exact version and terminal uncommitted state.", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
