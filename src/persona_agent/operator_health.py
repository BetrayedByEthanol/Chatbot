"""Trusted local scoped health snapshot, including inactive instances."""
from psycopg.rows import dict_row
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operational_admin import _scoped_health

def read_operator_health(connection,authority,*,limit=50):
    require_idle(connection)
    _authority(authority)
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid health limit")
    uid,iid=authority.user_id,authority.instance_id
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        _scope(cur,uid,iid)
        cur.execute("""SELECT mode,generation FROM persona_selection WHERE user_id=%s AND instance_id=%s""",(uid,iid))
        selection=cur.fetchone()
        result=_scoped_health(cur,authority,limit,mode=selection["mode"] if selection else "INACTIVE",
                              generation=selection["generation"] if selection else None)
        return {**result,"type":"trusted_operator_health","user_id":str(uid),
                "global_pool_usage":"NOT_AUTHORIZED_BY_SCOPE",
                "execution_authorized":False,"selection_changed":False}
