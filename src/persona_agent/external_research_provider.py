"""Crossref bibliographic metadata adapter (fixed HTTPS endpoint).

Only the explicitly approved query is transmitted. No arbitrary URL, redirects,
full-text fetching, ambient cookies, credentials, conversation or profile data.
"""
import http.client
import json
from urllib.parse import urlencode

from .external_research_contracts import ResearchReference,MAX_RESULTS

HOST="api.crossref.org"
MAX_BODY_BYTES=256_000
TIMEOUT_SECONDS=10


def decode_crossref(payload:bytes):
    if len(payload)>MAX_BODY_BYTES:
        raise ValueError("provider response exceeds budget")
    data=json.loads(payload)
    if not isinstance(data,dict) or data.get("status")!="ok" or data.get("message-type")!="work-list":
        raise ValueError("invalid Crossref envelope")
    message=data.get("message")
    if not isinstance(message,dict):
        raise ValueError("invalid Crossref message")
    items=message.get("items")
    if not isinstance(items,list) or len(items)>MAX_RESULTS:
        raise ValueError("invalid Crossref item budget")
    result=[]
    seen=set()
    for item in items:
        if not isinstance(item,dict):
            raise ValueError("invalid Crossref item")
        titles=item.get("title")
        if not isinstance(titles,list) or not titles or not isinstance(titles[0],str):
            # Incomplete bibliographic metadata is not a usable reference.
            continue
        published=item.get("published") or {}
        parts=published.get("date-parts",[]) if isinstance(published,dict) else []
        year=parts[0][0] if isinstance(parts,list) and parts and isinstance(parts[0],list) and parts[0] else None
        try:
            row=ResearchReference(doi=item.get("DOI"),title=" ".join(titles[0].split()),
                publication_year=year,work_type=item.get("type"))
        except (ValueError,TypeError):
            continue
        if row.doi not in seen:
            seen.add(row.doi)
            result.append(row)
    return tuple(result)


def search_crossref(query:str,*,connection_factory=http.client.HTTPSConnection):
    """No connection exists while a database transaction is held by the caller."""
    if not isinstance(query,str) or not 2<=len(query)<=100 or not query.strip() or any(
        ord(c)<32 or ord(c)==127 for c in query
    ):
        raise ValueError("invalid approved query")
    path="/works?"+urlencode({"query.bibliographic":query,"rows":MAX_RESULTS,
                               "select":"DOI,title,type,published"})
    conn=connection_factory(HOST,timeout=TIMEOUT_SECONDS)
    try:
        conn.request("GET",path,headers={"Accept":"application/json",
                     "User-Agent":"PersistentPersonaAgent/0.1 (bibliographic research)"})
        response=conn.getresponse()
        # Explicitly no redirect following or decompression of arbitrary data.
        if response.status!=200:
            raise ValueError("Crossref request unsuccessful")
        if response.getheader("Content-Type","").split(";")[0].strip().lower()!="application/json":
            raise ValueError("Crossref result is not JSON")
        if response.getheader("Content-Encoding","identity").lower()!="identity":
            raise ValueError("unsupported provider content encoding")
        return decode_crossref(response.read(MAX_BODY_BYTES+1))
    finally:
        conn.close()
