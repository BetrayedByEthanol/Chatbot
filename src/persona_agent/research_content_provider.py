"""Fixed Europe PMC JATS source retrieval.

Only the approved PMCID leaves this adapter. Strict reusable-license and
identity allowlists, bounded XML, no redirect, entity expansion or arbitrary URL.
The returned source consists of normalized excerpts, not a whole article.
"""
import hashlib
import http.client
import re
import xml.etree.ElementTree as ET

from .external_research_contracts import ResearchReference
from .research_synthesis_contracts import LicensedSource,SourcePassage,LICENSES,MAX_PASSAGES,MAX_SOURCE_CHARS

HOST="www.ebi.ac.uk"
MAX_XML_BYTES=1_000_000
TIMEOUT_SECONDS=15
_PMC=re.compile(r"PMC[0-9]{1,12}")
# Standard external PUBLIC/SYSTEM declaration only. ElementTree never loads
# external DTDs. Drop that declaration; reject all internal subsets/entities.
_EXTERNAL_DTD=re.compile(r'<!DOCTYPE\s+article\s+(?:PUBLIC\s+"[^"<>\[\]]*"\s+"[^"<>\[\]]*"|SYSTEM\s+"[^"<>\[\]]*")\s*>')
_XLINK="{http://www.w3.org/1999/xlink}href"
_SKIP={"fig","table-wrap","boxed-text","disp-quote","attrib","supplementary-material",
       "media","graphic","inline-graphic","license","permissions","copyright-statement"}


def _text(node):
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())


def _paragraphs(parent,section="Body",depth=0):
    if depth>20:
        raise ValueError("article section nesting exceeds budget")
    for node in parent:
        if node.tag=="sec":
            if node.find("permissions") is not None:
                continue  # article-level license need not cover third-party sections
            heading=_text(node.find("title")) or section
            yield from _paragraphs(node,heading[:120].strip(),depth+1)
        elif node.tag=="p" and not any(x.tag in _SKIP for x in node.iter()):
            value=_text(node)
            if len(value)>=20:
                yield section,value


def decode_article(body:bytes,*,doi:str,pmcid:str):
    if (not _PMC.fullmatch(pmcid) or len(body)>MAX_XML_BYTES):
        raise ValueError("invalid source identity or XML budget")
    raw=body.decode("utf-8-sig")
    raw=_EXTERNAL_DTD.sub("",raw,count=1)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)",raw,re.I):
        raise ValueError("unsupported XML declaration")
    root=ET.fromstring(raw)
    if root.tag=="article":
        article=root
    elif root.tag=="article-set" and len(root.findall("article"))==1:
        article=root.find("article")
    else:
        raise ValueError("expected one JATS article")
    meta=article.find("./front/article-meta")
    if meta is None:
        raise ValueError("article identity missing")
    ids=meta.findall("article-id")
    dois=[_text(x).lower() for x in ids if x.get("pub-id-type")=="doi"]
    pmcs=[_text(x) for x in ids if x.get("pub-id-type") in ("pmc","pmcid")]
    pmcs=[x if x.startswith("PMC") else "PMC"+x for x in pmcs]
    if dois!=[ResearchReference.doi_shape(doi)] or pmcs!=[pmcid]:
        raise ValueError("retrieved article does not match approved DOI/PMCID")
    if any("retract" in (x.get("related-article-type") or "").lower()
           for x in meta.findall(".//related-article")):
        raise ValueError("known retraction marker")
    licenses=meta.findall("./permissions/license")
    if len(licenses)!=1:
        raise ValueError("explicit supported article license required")
    link=licenses[0].get(_XLINK,"")
    if link.startswith("http://creativecommons.org/"):
        link="https://"+link[len("http://"):]
    if link not in LICENSES:
        raise ValueError("unsupported reuse license")
    authors=[]
    for contrib in meta.findall("./contrib-group/contrib"):
        if contrib.get("contrib-type")!="author":
            continue
        name=" ".join(filter(None,(_text(contrib.find("name/given-names")),
                                   _text(contrib.find("name/surname")))))
        name=name or _text(contrib.find("collab"))
        if name:
            authors.append(name)
    if not authors:
        raise ValueError("article attribution unavailable")
    body_node=article.find("body")
    if body_node is None:
        raise ValueError("article body unavailable")
    passages=[]
    used=0
    truncated=False
    for section,value in _paragraphs(body_node):
        remaining=MAX_SOURCE_CHARS-used
        if len(passages)>=MAX_PASSAGES or remaining<20:
            truncated=True
            break
        excerpt=value[:min(600,remaining)].rstrip()
        truncated=truncated or len(excerpt)<len(value)
        if len(excerpt)<20:
            truncated=True
            continue
        passages.append(SourcePassage(ordinal=len(passages)+1,section=section,text=excerpt))
        used+=len(excerpt)
    copyright_notice=_text(meta.find("./permissions/copyright-statement"))
    if not copyright_notice:
        copyright_notice=" ".join(filter(None,(_text(meta.find("./permissions/copyright-year")),
                                               _text(meta.find("./permissions/copyright-holder")))))
    return LicensedSource(doi=doi,pmcid=pmcid,title=_text(meta.find("title-group/article-title")),
        authors="; ".join(authors),copyright_notice=copyright_notice or None,
        license_url=link,article_type=article.get("article-type"),
        passages=tuple(passages),truncated=truncated,xml_sha256=hashlib.sha256(body).hexdigest())


def fetch_licensed_article(doi,pmcid,*,connection_factory=http.client.HTTPSConnection):
    if not _PMC.fullmatch(pmcid):
        raise ValueError("invalid PMCID")
    ResearchReference.doi_shape(doi)
    path=f"/europepmc/webservices/rest/{pmcid}/fullTextXML"
    conn=connection_factory(HOST,timeout=TIMEOUT_SECONDS)
    try:
        conn.request("GET",path,headers={"Accept":"application/xml,text/xml",
                     "User-Agent":"PersistentPersonaAgent/0.1 (licensed source research)"})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError("source content unavailable")
        if response.getheader("Content-Type","").split(";")[0].strip().lower() not in ("application/xml","text/xml"):
            raise ValueError("source is not XML")
        if response.getheader("Content-Encoding","identity").lower()!="identity":
            raise ValueError("unsupported source content encoding")
        return decode_article(response.read(MAX_XML_BYTES+1),doi=doi,pmcid=pmcid)
    finally:
        conn.close()
