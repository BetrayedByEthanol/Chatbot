"""View-specific desktop continuations through the actual CLI adapter."""
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import UUID,uuid4
import pytest

# The real CLI adapter imports database-backed inspection owners even
# when their queries are mocked. Keep the driver-free suite collectable.
pytest.importorskip("psycopg")

from persona_agent.local_admin_core import Inspector,ClientError
from persona_agent.local_admin_ui import AdminWindow
from persona_agent.diagnostic_collection import DiagnosticTailPage


class Variable:
    def __init__(self,value):
        self.value=value
    def get(self):
        return self.value


class InspectionPanel:
    """Exercise the real GUI request/callback without needing a display."""
    inspect=AdminWindow.inspect

    def __init__(self,inspector,view,target=""):
        self.inspector=inspector
        self.inspect_mode=Variable("Metadata")
        self.inspect_view=Variable(view)
        self.inspect_target=Variable(target)
        self.page_query=self.page_cursor=None
        self.diagnostic_query=self.diagnostic_after=None

    def job(self,title,work,*,after,**kwargs):
        self.result=work()
        after(self.result)


@pytest.fixture
def inspector(monkeypatch):
    monkeypatch.setattr("persona_agent.local_admin_core._connect",lambda _:nullcontext(None))
    return Inspector("test-dsn","test-token",uuid4())


def test_diagnostics_continues_and_refreshes_at_tail(inspector,monkeypatch):
    calls=[]
    high=[105]
    def tail(conn,token,instance,*,after,limit,**kwargs):
        assert token==inspector.token and instance==inspector.instance_id and limit==50
        calls.append(after)
        end=min(after+limit,high[0])
        return DiagnosticTailPage(tuple({"collection_sequence":n} for n in range(after+1,end+1)),
                                  end,high[0],end<high[0],0,0)
    monkeypatch.setattr("persona_agent.diagnostic_collection.tail_collected_diagnostics",tail)
    panel=InspectionPanel(inspector,"diagnostics")
    seen=[]
    panel.inspect(False)
    seen.extend(r["collection_sequence"] for r in panel.result["records"])
    while panel.page_cursor is not None:
        panel.inspect(True)
        seen.extend(r["collection_sequence"] for r in panel.result["records"])
    assert seen==list(range(1,106))
    assert calls==[0,50,100]
    assert panel.diagnostic_after==105
    with pytest.raises(ClientError):
        panel.inspect(True)
    panel.inspect(False)
    assert panel.result["records"]==[] and panel.diagnostic_after==105
    high[0]=107
    panel.inspect(False)
    assert [r["collection_sequence"] for r in panel.result["records"]]==[106,107]
    # Navigation clears the current page, not the diagnostic watermark.
    panel.page_query=panel.page_cursor=None
    panel.inspect(False)
    assert calls==[0,50,100,105,105,107]
    assert panel.result["records"]==[]


def test_empty_diagnostic_tail_advances_over_retention_gap(inspector,monkeypatch):
    calls=[]
    def tail(conn,token,instance,*,after,limit,**kwargs):
        calls.append(after)
        return DiagnosticTailPage((),90,90,False,90-after,0)
    monkeypatch.setattr("persona_agent.diagnostic_collection.tail_collected_diagnostics",tail)
    panel=InspectionPanel(inspector,"diagnostics")
    panel.inspect(False)
    assert panel.page_cursor is None and panel.diagnostic_after==90
    panel.inspect(False)
    assert calls==[0,90]


def test_alignment_pages_and_epoch_isolation(inspector,monkeypatch):
    ids=[UUID(int=i) for i in range(1,106)]
    calls=[]
    def alignment(conn,token,instance,epoch,*,limit,after_task):
        assert token==inspector.token and instance==inspector.instance_id and limit==50
        calls.append((epoch,after_task))
        remaining=[task for task in ids if after_task is None or task>after_task]
        page=remaining[:limit]
        return {"records":[{"task_id":task} for task in page],
                "next_after_task":page[-1] if len(remaining)>limit else None,
                "truncated":len(remaining)>limit}
    monkeypatch.setattr("persona_agent.subsystem_inspection.inspect_alignment",alignment)
    panel=InspectionPanel(inspector,"alignment","3")
    panel.inspect(False)
    seen=[r["task_id"] for r in panel.result["records"]]
    panel.inspect_target.value="4"
    with pytest.raises(ClientError):
        panel.inspect(True)
    panel.inspect_target.value="3"
    while panel.page_cursor is not None:
        panel.inspect(True)
        seen.extend(r["task_id"] for r in panel.result["records"])
    assert seen==list(map(str,ids))
    assert calls==[(3,None),(3,ids[49]),(3,ids[99])]
    with pytest.raises(ClientError):
        panel.inspect(True)
    panel.inspect_target.value="4"
    panel.inspect(False)
    assert calls[-1]==(4,None)


def test_diagnostic_watermark_cannot_cross_inspection_scope(inspector,monkeypatch):
    calls=[]
    def tail(conn,token,instance,*,after,limit,**kwargs):
        calls.append((instance,after))
        return DiagnosticTailPage((),50,50,False,50-after,0)
    monkeypatch.setattr("persona_agent.diagnostic_collection.tail_collected_diagnostics",tail)
    panel=InspectionPanel(inspector,"diagnostics")
    panel.inspect(False)
    panel.inspector=Inspector("other-dsn","other-token",uuid4())
    panel.inspect(False)
    assert calls==[(inspector.instance_id,0),(panel.inspector.instance_id,0)]


def test_timestamp_pagination_and_incompatible_cursor_rejection(inspector,monkeypatch):
    from datetime import datetime,timezone
    from persona_agent.inspection_views import PageCursor
    at=datetime.now(timezone.utc)
    cursor=PageCursor(at,uuid4())
    calls=[]
    def state(conn,token,instance,view,*,limit,before):
        calls.append(before)
        return {"records":[],"next_before":cursor if before is None else None,"truncated":before is None}
    monkeypatch.setattr("persona_agent.inspection_views.inspect_state",state)
    panel=InspectionPanel(inspector,"memory")
    panel.inspect(False)
    assert panel.page_cursor==at.isoformat()+"|"+str(cursor.id)
    panel.inspect(True)
    assert calls==[None,cursor] and panel.page_cursor is None
    with pytest.raises(ClientError):
        inspector.read("memory",after=1)
    with pytest.raises(ClientError):
        inspector.read("memory",after_task=uuid4())
    with pytest.raises(ClientError):
        inspector.read("diagnostics",after=True)
    with pytest.raises(ClientError):
        inspector.read("alignment",target="3",after=1)
    with pytest.raises(ClientError):
        inspector.read("memory",private=True,after=1)
