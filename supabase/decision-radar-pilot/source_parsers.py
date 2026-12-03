"""Pure parsers for reviewed Treasury/BLS source profiles.
No network call, database write, publication timestamp inference or source approval here.
A runtime may retrieve payloads only after independently checking approved source contracts
and due calendar. Outputs must be QA'd and deduplicated against the canonical DB before insert.
"""
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import xml.etree.ElementTree as ET

TREASURY = {"BC_3MONTH":"UST_3M","BC_2YEAR":"UST_2Y","BC_10YEAR":"UST_10Y","BC_30YEAR":"UST_30Y","TC_10YEAR":"UST_REAL_10Y"}
BLS = {"LNS14000000":("BLS_UNEMPLOYMENT_RATE","percent"),"CES0000000001":("BLS_PAYROLLS_LEVEL","thousands"),"CUSR0000SA0":("BLS_CPI_LEVEL","index_points"),"CUSR0000SA0L1E":("BLS_CORE_CPI_LEVEL","index_points")}
TREASURY_BASE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
BLS_ENDPOINT = "https://api.bls.gov/publicAPI/v1/timeseries/data/"

def _retrieved_at(value):
    dt = datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None:
        raise ValueError("retrieval timestamp needs timezone")
    return dt.astimezone(timezone.utc)

def _decimal(value):
    try:
        d=Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid numeric field") from exc
    if not d.is_finite():
        raise ValueError("nonfinite data")
    return d

def _record(metric, series, variant, unit, value, start, end, retrieved, provider, method, url, sha):
    return {"metric_code":metric,"source_series_code":series,"scope_kind":"GLOBAL","scope_key":"US","variant_key":variant,"unit":unit,
            "value":str(value),"period_start":start.isoformat(),"period_end":end.isoformat(),
            "retrieved_at":retrieved.isoformat(),"published_at":None,"quality":"UNVERIFIED","publication_time_status":"NOT_VERIFIED",
            "source_provider":provider,"access_method":method,"source_url":url,"payload_sha256":sha,
            "revision_status":"REQUIRES_CANONICAL_DEDUP","release_id":None}

def parse_treasury_xml(payload: bytes, month: str, kind: str, retrieved_at: str, allowed_series: set[str]):
    if not re.fullmatch(r"[0-9]{6}",month):
        raise ValueError("expected YYYYMM")
    year,mon=int(month[:4]),int(month[4:])
    date(year,mon,1)
    if kind not in ("nominal","real"):
        raise ValueError("unknown yield curve")
    allowed=set(allowed_series)
    valid={"TC_10YEAR"} if kind=="real" else set(TREASURY)-{"TC_10YEAR"}
    if not allowed or not allowed<=valid:
        raise ValueError("explicit series allowlist required")
    if len(payload)>5_000_000 or b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper():
        raise ValueError("unsafe or excessive XML")
    retrieved=_retrieved_at(retrieved_at)
    root=ET.fromstring(payload)
    if root.tag.split("}")[-1]!="feed":
        raise ValueError("unexpected Treasury XML root")
    dataset="daily_treasury_real_yield_curve" if kind=="real" else "daily_treasury_yield_curve"
    url=f"{TREASURY_BASE}?data={dataset}&field_tdr_date_value_month={month}"
    sha=hashlib.sha256(payload).hexdigest()
    result=[]
    seen=set()
    for entry in root:
        if entry.tag.split("}")[-1]!="entry":
            continue
        props=[n for n in entry.iter() if n.tag.split("}")[-1]=="properties"]
        if len(props)!=1:
            raise ValueError("unexpected Treasury properties")
        fields={n.tag.split("}")[-1]:n.text for n in props[0]}
        d=date.fromisoformat(fields["NEW_DATE"][:10])
        if d.strftime("%Y%m")!=month or d>retrieved.date():
            raise ValueError("unexpected or future observation")
        for series in sorted(allowed):
            value=fields.get(series)
            if value is None or value.strip()=="":
                continue
            key=(d,series)
            if key in seen:
                raise ValueError("duplicate Treasury observation")
            seen.add(key)
            val=_decimal(value)
            if not Decimal("-20")<=val<=Decimal("50"):
                raise ValueError("yield QA range")
            result.append(_record(TREASURY[series],series,"REAL_PAR" if kind=="real" else "NOMINAL_PAR","percent",val,d,d,retrieved,
                                  "US Treasury","TREASURY_XML_MONTH_GET",url,sha))
    if not result:
        raise ValueError("no eligible Treasury rows")
    return result

def parse_bls_json(payload: bytes, retrieved_at: str, allowed_series: set[str]):
    allowed=set(allowed_series)
    if not allowed or not allowed<=set(BLS):
        raise ValueError("explicit BLS series allowlist required")
    if len(payload)>5_000_000:
        raise ValueError("excessive BLS payload")
    retrieved=_retrieved_at(retrieved_at)
    data=json.loads(payload)
    if data.get("status")!="REQUEST_SUCCEEDED":
        raise ValueError("BLS request did not succeed")
    sha=hashlib.sha256(payload).hexdigest()
    result=[]
    seen=set()
    for series in data["Results"]["series"]:
        sid=series["seriesID"]
        if sid not in allowed:
            raise ValueError("unexpected BLS series")
        code,unit=BLS[sid]
        for row in series["data"]:
            period=row["period"]
            if period=="M13":
                continue # annual average, not a month
            if not re.fullmatch(r"M(0[1-9]|1[0-2])",period):
                raise ValueError("unknown BLS period")
            yr,mo=int(row["year"]),int(period[1:])
            start=date(yr,mo,1)
            end=date(yr,mo,monthrange(yr,mo)[1])
            if end>retrieved.date():
                raise ValueError("future/incomplete monthly period")
            key=(sid,start)
            if key in seen:
                raise ValueError("duplicate BLS observation")
            seen.add(key)
            if row["value"] in ("-","",None):
                continue
            val=_decimal(row["value"])
            if val<0 or (unit=="percent" and val>100):
                raise ValueError("BLS value QA")
            rec=_record(code,sid,"SA",unit,val,start,end,retrieved,"BLS","BLS_PUBLIC_API_V1_POST",BLS_ENDPOINT,sha)
            rec["footnotes"]=row.get("footnotes",[])
            result.append(rec)
    if not result:
        raise ValueError("no eligible BLS rows")
    return result
