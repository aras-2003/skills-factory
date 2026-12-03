begin;
-- Static XML reports are a different method from the retired monthly Atom URL.
-- Preserve numeric source values exactly; missing publication timestamp blocks PIT scoring.
create function public.dr_ingest_treasury_static_v01(p_run text,p_source bigint,p_payload text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; doc xml; x record; prev public.dr_raw_observations%rowtype;
 typ text; variant text; expected_url text; dt date; val numeric; seen date[]:='{}'; ids bigint[]:='{}';
 missing jsonb:='[]'; hash text; rid bigint; inserted int:=0; reused int:=0; n int;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.provider<>'US Treasury' or s.access_method<>'TREASURY_STATIC_XML_GET' or s.storage_status<>'APPROVED'
 or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'source not approved'; end if;
 if s.metric_code='UST_REAL_10Y' and s.series_code='TC_10YEAR' then
  typ:='REAL'; variant:='REAL_PAR_STATIC'; expected_url:='https://home.treasury.gov/sites/default/files/interest-rates/real_yield.xml';
 elsif (s.metric_code,s.series_code) in (('UST_3M','BC_3MONTH'),('UST_2Y','BC_2YEAR'),('UST_10Y','BC_10YEAR'),('UST_30Y','BC_30YEAR')) then
  typ:='NOMINAL'; variant:='NOMINAL_PAR_STATIC'; expected_url:='https://home.treasury.gov/sites/default/files/interest-rates/yield.xml';
 else raise exception 'unsupported Treasury series'; end if;
 if s.source_url is distinct from expected_url or p_payload is null or octet_length(p_payload)>1000000
 or p_payload~*'<!DOCTYPE|<!ENTITY' then raise exception 'invalid exact source or unsafe XML'; end if;
 doc:=xmlparse(document p_payload);
 hash:=encode(sha256(convert_to(p_payload,'UTF8')),'hex');
 for x in
  select date_text,case s.series_code when 'BC_3MONTH' then y3m when 'BC_2YEAR' then y2y when 'BC_10YEAR' then y10y when 'BC_30YEAR' then y30y end val_text
  from xmltable('/QR_BC_CM/LIST_G_WEEK_OF_MONTH/G_WEEK_OF_MONTH/LIST_G_NEW_DATE/G_NEW_DATE' passing doc columns
   date_text text path 'BID_CURVE_DATE',y3m text path 'LIST_G_BC_CAT/G_BC_CAT/BC_3MONTH',y2y text path 'LIST_G_BC_CAT/G_BC_CAT/BC_2YEAR',y10y text path 'LIST_G_BC_CAT/G_BC_CAT/BC_10YEAR',y30y text path 'LIST_G_BC_CAT/G_BC_CAT/BC_30YEAR') where typ='NOMINAL'
  union all
  select date_text,y10y from xmltable('/QR_TIPS_R-EBB/LIST_G_NEW_DATE/G_NEW_DATE' passing doc columns date_text text path 'TIPS_CURVE_DATE',y10y text path 'LIST_G_TC_5YEAR/G_TC_5YEAR/TC_10YEAR') where typ='REAL'
 loop
  if coalesce(x.date_text,'') !~ '^[0-9]{2}-[A-Z]{3}-[0-9]{2}$' then raise exception 'invalid Treasury date'; end if;
  dt:=to_date(x.date_text,'DD-MON-YY');
  if to_char(dt,'DD-MON-YY')<>x.date_text or dt>(p_retrieved at time zone 'UTC')::date
  or dt<(p_retrieved at time zone 'UTC')::date-62 or dt=any(seen) then raise exception 'future, duplicate or stale static Treasury date'; end if;
  seen:=array_append(seen,dt);
  if nullif(btrim(x.val_text),'') is null then missing:=missing||jsonb_build_array(dt); continue; end if;
  if btrim(x.val_text) !~ '^-?[0-9]+([.][0-9]+)?$' then raise exception 'invalid Treasury numeric value'; end if;
  val:=btrim(x.val_text)::numeric;
  if val not between -20 and 50 then raise exception 'Treasury QA range'; end if;
  select a.* into prev from public.dr_raw_observations a where a.source_contract_id=p_source and a.metric_code=s.metric_code and a.scope_key='US' and a.variant_key=variant and a.period_start=dt order by revision desc limit 1;
  if found and prev.retrieved_at>p_retrieved then raise exception 'out-of-order retrieval'; end if;
  if found and prev.value=val and prev.quality='UNVERIFIED' and prev.published_at is null then rid:=prev.raw_id; reused:=reused+1;
  else
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values(s.metric_code,'GLOBAL','US',variant,dt,dt,p_source,coalesce(prev.revision,0)+1,val,'percent','STATIC-XML:'||hash,null,p_retrieved,expected_url,hash,'UNVERIFIED',
   jsonb_build_object('series_code',s.series_code,'publication_time_status','UNKNOWN_STATIC_XML_VINTAGE','source_format',typ||'_STATIC_XML','source_citation','US Treasury official daily XML; exact numeric source value'))
   returning raw_id into rid; inserted:=inserted+1;
  end if;
  ids:=array_append(ids,rid);
 end loop;
 if cardinality(ids)=0 then raise exception 'no numeric Treasury observations'; end if;
 select count(*) into n from public.dr_raw_observations where raw_id=any(ids) and source_contract_id=p_source;
 if n<>cardinality(ids) then raise exception 'Treasury readback mismatch'; end if;
 return jsonb_build_object('metric_code',s.metric_code,'inserted',inserted,'reused',reused,'readback_count',n,'verified_pit',0,'unknown_publication',n,'missing_dates',missing,'raw_ids',to_jsonb(ids),'sha256',hash);
end $$;
revoke execute on function public.dr_ingest_treasury_static_v01(text,bigint,text,timestamptz) from public,anon,authenticated;
commit;
