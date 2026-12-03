begin;
-- Pure BLS response ingestion; fetching remains in the controlled runner.
-- One approved exact series per response; current API snapshot != historical release vintage.
create function public.dr_ingest_bls_api_v01(p_run text,p_source bigint,p_payload text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; doc jsonb; ser jsonb; j jsonb;
 m text; u text; start_date date; end_date date; val numeric; seen date[]:='{}'; missing jsonb:='[]';
 hash text; pub timestamptz; ar public.dr_raw_observations%rowtype; prior public.dr_raw_observations%rowtype;
 rid bigint; revision_num integer; state text; ids bigint[]:='{}'; inserted integer:=0; reused integer:=0; verified integer:=0; n integer;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() or p_retrieved is null then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.provider<>'BLS' or s.access_method<>'BLS_API_V1_GET' or s.storage_status<>'APPROVED'
 or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved)
 or s.source_url is distinct from 'https://api.bls.gov/publicAPI/v1/timeseries/data/'||s.series_code then raise exception 'source not approved for exact API method'; end if;
 m:=s.metric_code;
 if m='BLS_PAYROLLS_LEVEL' and s.series_code='CES0000000001' then u:='thousands';
 elsif m='BLS_UNEMPLOYMENT_RATE' and s.series_code='LNS14000000' then u:='percent';
 elsif m='BLS_CPI_LEVEL' and s.series_code='CUSR0000SA0' then u:='index_points';
 elsif m='BLS_CORE_CPI_LEVEL' and s.series_code='CUSR0000SA0L1E' then u:='index_points';
 else raise exception 'unsupported BLS series mapping'; end if;
 if p_payload is null or octet_length(p_payload)>1000000 then raise exception 'payload missing or too large'; end if;
 doc:=p_payload::jsonb;
 if doc->>'status' is distinct from 'REQUEST_SUCCEEDED' or jsonb_typeof(doc#>'{Results,series}') is distinct from 'array' or jsonb_array_length(doc#>'{Results,series}')<>1 then raise exception 'BLS response failed/ambiguous'; end if;
 ser:=doc#>'{Results,series,0}';
 if ser->>'seriesID' is distinct from s.series_code or jsonb_typeof(ser->'data') is distinct from 'array' or jsonb_array_length(ser->'data') not between 1 and 36 then raise exception 'wrong series or size'; end if;
 hash:=encode(sha256(convert_to(p_payload,'UTF8')),'hex');
 for j in select value from jsonb_array_elements(ser->'data') loop
  if j->>'period'='M13' then continue; end if;
  if coalesce(j->>'year','') !~ '^[0-9]{4}$' or coalesce(j->>'period','') !~ '^M(0[1-9]|1[0-2])$' then raise exception 'invalid BLS period'; end if;
  start_date:=make_date((j->>'year')::int,substring(j->>'period' from 2)::int,1);
  end_date:=(start_date+interval '1 month - 1 day')::date;
  if end_date>(p_retrieved at time zone 'UTC')::date or start_date=any(seen) then raise exception 'future or duplicate month'; end if;
  seen:=array_append(seen,start_date);
  if coalesce(j->>'value','') in ('','-') then
   missing:=missing||jsonb_build_array(jsonb_build_object('period',start_date,'footnotes',j->'footnotes')); continue;
  end if;
  if coalesce(j->>'value','') !~ '^[0-9]+([.][0-9]+)?$' then raise exception 'invalid BLS value'; end if;
  val:=(j->>'value')::numeric;
  if (u='percent' and val not between 0 and 100) or (u='thousands' and val not between 0 and 1000000) or (u='index_points' and val not between 0.000001 and 1000000) then raise exception 'BLS range check'; end if;
  -- Match the latest verified manual release available at retrieval, not an earlier convenient vintage.
  select a.* into ar from public.dr_raw_observations a join public.dr_source_contracts c using(source_contract_id)
  where a.metric_code=m and a.scope_key='US' and a.variant_key='SA' and a.period_start=start_date and a.retrieved_at<=p_retrieved
  and c.provider='BLS' and c.series_code=s.series_code and c.access_method='BLS_ARCHIVE_MANUAL_REVIEW' and c.storage_status='APPROVED'
  order by a.published_at desc nulls first,a.revision desc,a.raw_id desc limit 1;
  pub:=null; state:='UNVERIFIED';
  if found and ar.value=val and ar.quality='VERIFIED' and ar.published_at is not null and ar.published_at<=p_retrieved then pub:=ar.published_at; state:='VERIFIED'; end if;
  select a.* into prior from public.dr_raw_observations a where a.source_contract_id=p_source and a.metric_code=m and a.scope_key='US' and a.variant_key='SA' and a.period_start=start_date order by revision desc limit 1;
  if found and prior.retrieved_at>p_retrieved then raise exception 'out-of-order API retrieval'; end if;
  if found and prior.value=val and prior.published_at is not distinct from pub and prior.quality=state then rid:=prior.raw_id; reused:=reused+1;
  else
   revision_num:=coalesce(prior.revision,0)+1;
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values(m,'GLOBAL','US','SA',start_date,end_date,p_source,revision_num,val,u,'API-SNAPSHOT:'||hash,pub,p_retrieved,s.source_url,hash,state,
   jsonb_build_object('series_code',s.series_code,'footnotes',j->'footnotes','publication_time_status',case when pub is null then 'UNKNOWN_API_VINTAGE' else 'MATCHED_REVIEWED_ARCHIVE' end,
   'archive_raw_id',case when pub is not null then ar.raw_id end,'source_citation','BLS; API v1; retrieved at recorded UTC timestamp','bls_attribution','BLS.gov cannot vouch for the data or analyses derived from these data after the data have been retrieved from BLS.gov.'))
   returning raw_id into rid; inserted:=inserted+1;
  end if;
  ids:=array_append(ids,rid); if state='VERIFIED' then verified:=verified+1; end if;
 end loop;
 if cardinality(ids)=0 then raise exception 'no numeric BLS observations'; end if;
 select count(*) into n from public.dr_raw_observations where raw_id=any(ids) and source_contract_id=p_source;
 if n<>cardinality(ids) then raise exception 'readback mismatch'; end if;
 return jsonb_build_object('source',s.series_code,'inserted',inserted,'reused',reused,'readback_count',n,'verified_pit',verified,'unknown_publication',n-verified,'missing_periods',missing,'raw_ids',to_jsonb(ids),'sha256',hash);
end $$;
revoke execute on function public.dr_ingest_bls_api_v01(text,bigint,text,timestamptz) from public,anon,authenticated;
commit;
