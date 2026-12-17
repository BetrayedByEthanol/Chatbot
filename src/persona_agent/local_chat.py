"""Interactive local conversation client. No database or provider credentials."""
import argparse
import getpass
import json
import os
import sys
import unicodedata
import warnings
from uuid import UUID,uuid4

from .local_transport import application_request,runtime_directory,LocalUnavailable


def safe_text(value):
    # Terminal escapes, C1 controls and bidi overrides are not display text.
    return "".join(ch if ch in ("\n","\t") or unicodedata.category(ch) not in ("Cc","Cf")
                   else "\\u%04x"%ord(ch) for ch in str(value))


class ChatClient:
    def __init__(self,send,write,confirm,*,adopt_successor=None,manual_ack=False):
        from .local_admin_core import LifecycleClient
        self.send=send
        self.write=write
        self.confirm=confirm
        self.pending_message=None
        self.manual_ack=manual_ack
        self.adopt_successor=adopt_successor
        self.lifecycle=LifecycleClient(send)

    def _lifecycle_outcome(self,result):
        from .local_admin_core import LifecycleClient
        self._render(result.receipt)
        if result.credential is not None:
            if self.adopt_successor is None:
                self.write("Switch committed. Use trusted credential recovery before chatting.\n")
                return
            # Explicit confirmed switch authorizes adoption, never print the
            # new bearer or transfer it into the old client's request state.
            self.adopt_successor(result.credential)
            self.lifecycle=LifecycleClient(self.send)
            self.write("Connected with the new persona credential.\n")
        elif result.receipt.get("reconnect_required"):
            self.write("Switch already committed; successor secret is not retrievable. Reconnect using trusted provisioning.\n")
        elif result.receipt.get("status")=="COMMITTED":
            self.lifecycle.discard()

    def _lifecycle_command(self,line):
        from .local_admin_core import ClientError
        try:
            if line=="/personas":
                self._render(self.lifecycle.list())
            elif line.startswith("/personas "):
                self._render(self.lifecycle.list(after_instance=line.split(" ",1)[1]))
            elif line=="/lifecycle-receipt" or line.startswith("/lifecycle-receipt "):
                self._render(self.lifecycle.receipt(line.split(" ",1)[1] if " " in line else None))
            elif line=="/lifecycle-discard":
                if self.confirm("Discard only the local lifecycle draft? [y/N] "):
                    self.lifecycle.discard()
            else:
                if self.pending_message is not None:
                    self.write("Resolve the uncertain message before changing lifecycle.\n")
                    return
                if line=="/lifecycle-preview":
                    self._render(self.lifecycle.preview())
                    return
                if line=="/lifecycle-retry":
                    p=self.lifecycle._pending()
                    self._render(json.loads(p.review_json))
                    if self.confirm("Approve this exact lifecycle request again? [y/N] "):
                        self._lifecycle_outcome(self.lifecycle.approve(confirmed=True))
                    return
                action={"/depart":"DEPART","/return":"RETURN"}.get(line,"SWITCH")
                target=conversation=None
                if action=="SWITCH":
                    if self.adopt_successor is None:
                        raise ClientError("This client cannot adopt a new credential.")
                    parts=line.split()
                    if len(parts) not in (2,3) or parts[0]!="/switch":
                        raise ClientError("Use /switch INSTANCE_UUID [CONVERSATION_UUID].")
                    target=parts[1]
                    conversation=parts[2] if len(parts)==3 else None
                if self.lifecycle.pending is not None:
                    raise ClientError("Read or discard the existing lifecycle draft first.")
                state=self.lifecycle.list()
                if state.get("type")!="lifecycle_list":
                    self._render(state)
                    return
                result=self.lifecycle.prepare(action,target,conversation)
                self._render(result)
                if self.lifecycle.pending.digest and self.confirm("Approve this exact lifecycle transition? [y/N] "):
                    self._lifecycle_outcome(self.lifecycle.approve(confirmed=True))
        except (OSError,ValueError,LocalUnavailable,ClientError):
            self.write("Lifecycle request unavailable or invalid; inspect the exact receipt before retrying.\n")


    def _render(self,result):
        if result.get("type")=="reply":
            self.write("Persona: "+safe_text(result["text"])+"\n")
            if result.get("delivery_status")=="GENERATED":
                # The writer must return only after successful display/flush.
                # This is delivery evidence, not proof the human read it.
                if not self.manual_ack or self.confirm("Acknowledge this displayed response? [y/N] "):
                    response_id=result["response_id"]
                    try:
                        ack=self.send({"action":"ack","response_id":response_id})
                    except (OSError,ValueError,LocalUnavailable):
                        self.write("Delivery acknowledgment uncertain. Use /ack "+safe_text(response_id)+" to recover.\n")
                        return
                    if self.manual_ack or ack.get("type")!="ack":
                        self.write(safe_text(json.dumps(ack))+"\n")
                    if ack.get("type")!="ack":
                        self.write("Delivery not confirmed. Use /ack "+safe_text(response_id)+" to recover.\n")
            return
        self.write(safe_text(json.dumps(result,ensure_ascii=False,indent=2))+"\n")

    def execute(self,line):
        if line in ("/quit","/exit"):
            return False
        if line=="/help":
            self.write("/status, /presence, /resume TURN_UUID, /ack RESPONSE_UUID, /retry, /forget-pending, /quit\n")
            self.write("/personas [AFTER_UUID], /switch INSTANCE_UUID [CONVERSATION_UUID], /depart, /return, /lifecycle-receipt [REQUEST_UUID], /lifecycle-preview, /lifecycle-retry, /lifecycle-discard\n")
            return True
        if line in ("/personas","/depart","/return","/lifecycle-preview","/lifecycle-retry","/lifecycle-receipt","/lifecycle-discard") or line.startswith(("/personas ","/switch ","/lifecycle-receipt ")):
            self._lifecycle_command(line)
            return True
        if line=="/status":
            request={"action":"status"}
        elif line=="/presence":
            if not self.confirm("Record explicit primary activity? [y/N] "):
                return True
            request={"action":"presence","idempotency_key":str(uuid4())}
        elif line.startswith("/resume ") or line.startswith("/ack "):
            cmd,_,value=line.partition(" ")
            try:
                target=str(UUID(value.strip()))
            except ValueError:
                self.write("Expected a valid UUID.\n")
                return True
            request={"action":"resume","turn_id":target} if cmd=="/resume" else {"action":"ack","response_id":target}
            if cmd=="/ack" and not self.confirm("Acknowledge this response as delivered? [y/N] "):
                return True
        elif line=="/forget-pending":
            if self.pending_message is not None and self.confirm(
                    "Forget the local retry key? This does not cancel or erase a committed message. [y/N] "):
                self.pending_message=None
            return True
        elif line=="/retry":
            if self.pending_message is None:
                self.write("No uncertain message submission in this client. Use /status or /resume.\n")
                return True
            request=self.pending_message
        elif line.startswith("/"):
            self.write("Unknown command. Use /help.\n")
            return True
        elif not line.strip():
            return True
        else:
            if self.lifecycle.pending is not None:
                self.write("Resolve the pending lifecycle request before sending a new message. Use /lifecycle-receipt or /lifecycle-discard.\n")
                return True
            if self.pending_message is not None:
                self.write("Prior submission may have committed. Use /retry or /status before sending new text.\n")
                return True
            request={"action":"message","text":line,"idempotency_key":str(uuid4())}
            self.pending_message=request
        try:
            result=self.send(request)
            if request["action"]=="message":
                # Retain exactly the same idempotency key on uncertain failure.
                if result.get("type")=="reply" or result.get("code") in ("INVALID_REQUEST","NOT_AUTHORIZED","CONFLICT"):
                    self.pending_message=None
            self._render(result)
        except (OSError,ValueError,LocalUnavailable):
            self.write("Local request unavailable; outcome may have committed. Use /status, /resume or /retry.\n")
        return True


def main(argv=None):
    parser=argparse.ArgumentParser(description="Authenticated local persona conversation")
    parser.add_argument("--runtime-dir")
    parser.add_argument("--manual-ack",action="store_true",help="explicit delivery confirmation for diagnostic testing")
    args=parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.stderr.write("Chat requires a private interactive terminal.\n")
        return 2
    try:
        directory=runtime_directory(args.runtime_dir)
        token=os.environ.get("PERSONA_APPLICATION_TOKEN")
        if not token:
            with warnings.catch_warnings():
                warnings.simplefilter("error",getpass.GetPassWarning)
                token=getpass.getpass("Application credential: ")
        def send(request):
            return application_request(directory,token,request)
        def write(value):
            sys.stdout.write(value)
            sys.stdout.flush()
        def confirm(prompt):
            return input(prompt).strip().lower()=="y"
        def adopt(credential):
            nonlocal token
            token=credential.token
        client=ChatClient(send,write,confirm,adopt_successor=adopt,manual_ack=args.manual_ack)
        write("Local persona chat. /help for commands; /quit closes only this client.\n")
        while client.execute(input("You: ")):
            pass
        return 0
    except (KeyboardInterrupt,EOFError):
        return 130
    except (OSError,ValueError,LocalUnavailable,getpass.GetPassWarning):
        sys.stderr.write("Local conversation unavailable. Check runtime and credential.\n")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
