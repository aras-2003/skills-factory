begin;
insert into public.dr_metric_catalog(metric_code,layer,scope_kind,unit,cadence,source_hint,required_for,dependency_codes)
values('SAHM_BLS_LIVE','L1','GLOBAL','percentage_points','MONTHLY','BLS national CPS current vintage; historical table and API agreement','DR02','BLS_UNEMPLOYMENT_RATE');

-- One BLS table snapshot, exact equality with the separately fetched API vintage.
-- No invented publication timestamps; available_at for this L1 is observed/retrieved time.
create function public.dr_ingest_bls_cps_table_v01(p_run text,p_source bigint,p_html text,p_retrieved timestamptz,p_last_month date)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; api public.dr_source_contracts%rowtype; a public.dr_raw_observations%rowtype; prev public.dr_raw_observations%rowtype; h text; row_text text; cell text; v text; d date; e date; y int; m int; j int; k int; rid bigint; ids bigint[]:='{}'; api_ids bigint[]:='{}'; missing date[]:='{}'; release text;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.metric_code<>'BLS_UNEMPLOYMENT_RATE' or s.provider<>'BLS' or s.series_code<>'LNS14000000' or s.access_method<>'BLS_CPS_TABLE_API_AGREEMENT' or s.source_url<>'https://www.bls.gov/regions/mid-atlantic/data/xg-tables/ro3fx9584.htm' or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'source approval'; end if;
 select * into strict api from public.dr_source_contracts where metric_code=s.metric_code and provider='BLS' and series_code=s.series_code and access_method='BLS_API_V1_GET' and storage_status='APPROVED' and approved_at<=p_retrieved and (valid_until is null or valid_until>=p_retrieved);
 if p_last_month<>'2026-10-31' or p_html is null or octet_length(p_html)>2000000 or strpos(p_html,'Data unavailable due to the 2025 lapse in appropriations')=0 then raise exception 'reviewed period/HTML expected'; end if;
 h:=encode(sha256(convert_to(p_html,'UTF8')),'hex'); release:='CPS-TABLE:'||h;
 for j in 0..14 loop
  d:=(date_trunc('month',p_last_month::timestamp)-make_interval(months=>14-j))::date; e:=(d+interval '1 month - 1 day')::date;
  y:=extract(year from d); m:=extract(month from d);
  row_text:=split_part(split_part(p_html,'id="ro3fx958402.r.4.'||(y-2024)||'"',2),'</tr>',1);
  cell:=split_part(split_part(row_text,'ro3fx958402.h.2.'||(m+1)||'"',2),'</td>',1);
  if row_text='' or cell='' then raise exception 'table cell missing %',d; end if;
  v:=btrim(regexp_replace(regexp_replace(cell,'<span class="footnoteRefs">.*?</span>','','g'),'<[^>]+>','','g'),' >'||chr(10)||chr(13)||chr(9));
  if d='2025-10-01' then
   if v<>'-' or exists(select 1 from public.dr_raw_observations where source_contract_id=api.source_contract_id and period_start=d and retrieved_at<=p_retrieved) then raise exception 'shutdown gap inconsistent'; end if;
   missing:=array_append(missing,d); continue;
  end if;
  if v!~'^[0-9]+[.][0-9]$' then raise exception 'invalid CPS table value % %',d,v; end if;
  select * into a from public.dr_raw_observations where source_contract_id=api.source_contract_id and metric_code=s.metric_code and scope_key='US' and variant_key='SA' and period_start=d and retrieved_at<=p_retrieved and retrieved_at>=p_retrieved-interval '1 day' order by revision desc limit 1;
  if not found or a.value is distinct from v::numeric or a.quality in ('CONFLICTED','REJECTED') then raise exception 'CPS API and table do not agree %',d; end if;
  select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key='SA_TABLE_LIVE' and period_start=d order by revision desc limit 1;
  if found and prev.release_id=release and prev.value=v::numeric and (prev.metadata->>'api_raw_id')::bigint=a.raw_id then rid:=prev.raw_id;
  else
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values(s.metric_code,'GLOBAL','US','SA_TABLE_LIVE',d,e,p_source,coalesce(prev.revision,0)+1,v::numeric,'percent',release,null,p_retrieved,s.source_url,h,'VERIFIED',
   jsonb_build_object('availability_basis','OBSERVED_AT','api_raw_id',a.raw_id,'publication_time_status','UNKNOWN_HISTORICAL_VINTAGE','source_agreement','BLS_API_AND_CPS_TABLE','known_missing_month','2025-10-01','attribution','BLS.gov cannot vouch for the data or analyses derived from these data after the data have been retrieved from BLS.gov.'))
   returning raw_id into rid;
  end if;
  ids:=array_append(ids,rid); api_ids:=array_append(api_ids,a.raw_id);
 end loop;
 if cardinality(ids)<>14 or missing<>array['2025-10-01'::date] then raise exception 'CPS history incomplete'; end if;
 return jsonb_build_object('raw_ids',ids,'api_raw_ids',api_ids,'missing_periods',missing,'sha256',h,'period_end',p_last_month);
end $$;

create function public.dr_materialize_sahm_bls_v01(p_run text)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; e record; n int; rows_n int; ids bigint[]; api_ids bigint[]; dates date[]; vals numeric[]; latest numeric; min_strict numeric; min_partial numeric; i int; j int; av numeric; available timestamptz; tid bigint; rid bigint; fp text; r numeric; last_month date; missing_count int;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or rr.as_of>now() then raise exception 'invalid run'; end if;
 select count(*) into n from public.dr_run_expected_periods p join public.dr_source_contracts s using(source_contract_id)
 where p.run_id=p_run and p.metric_code='BLS_UNEMPLOYMENT_RATE' and p.scope_key='US' and p.variant_key='SA_TABLE_LIVE' and p.due_at<=rr.as_of and s.access_method='BLS_CPS_TABLE_API_AGREEMENT' and s.storage_status='APPROVED' and s.approved_at<=rr.as_of and (s.valid_until is null or s.valid_until>=rr.as_of);
 if n<>1 then return jsonb_build_object('state','NO_UNAMBIGUOUS_LIVE_CPS_EXPECTATION'); end if;
 select p.* into e from public.dr_run_expected_periods p join public.dr_source_contracts s using(source_contract_id) where p.run_id=p_run and p.metric_code='BLS_UNEMPLOYMENT_RATE' and p.scope_key='US' and p.variant_key='SA_TABLE_LIVE' and p.due_at<=rr.as_of and s.access_method='BLS_CPS_TABLE_API_AGREEMENT' and s.storage_status='APPROVED' and s.approved_at<=rr.as_of and (s.valid_until is null or s.valid_until>=rr.as_of);
 last_month:=e.period_end;
 if last_month<>'2026-10-31' or (rr.as_of at time zone 'UTC')::date-last_month>50 then return jsonb_build_object('state','STALE_OR_UNREVIEWED_CPS_PERIOD'); end if;
 with months as (select (date_trunc('month',last_month::timestamp)-make_interval(months=>14-k))::date d from generate_series(0,14) k),
 latest_rows as (select distinct on(period_start) * from public.dr_raw_observations where source_contract_id=e.source_contract_id and metric_code='BLS_UNEMPLOYMENT_RATE' and scope_key='US' and variant_key='SA_TABLE_LIVE' and retrieved_at<=rr.as_of order by period_start,revision desc),
 checked as (select m.d,r.raw_id,r.value,r.retrieved_at,a.raw_id api_raw_id from months m left join latest_rows r on r.period_start=m.d left join public.dr_raw_observations a on a.raw_id=(r.metadata->>'api_raw_id')::bigint and a.period_start=r.period_start and a.value=r.value and a.retrieved_at<=r.retrieved_at and a.quality not in ('CONFLICTED','REJECTED') join lateral (select 1 where r.raw_id is null or (r.quality='VERIFIED' and r.metadata->>'availability_basis'='OBSERVED_AT' and a.raw_id is not null)) z on true)
 select count(*),array_agg(d order by d),array_agg(value order by d),array_agg(raw_id order by d) filter(where raw_id is not null),array_agg(api_raw_id order by d) filter(where api_raw_id is not null),max(retrieved_at),count(*) filter(where value is null)
 into rows_n,dates,vals,ids,api_ids,available,missing_count from checked;
 if rows_n<>15 or cardinality(ids)<>14 or cardinality(api_ids)<>14 or missing_count<>1 or dates[3]<>'2025-10-01' or vals[3] is not null or available is null or available>rr.as_of or available<rr.as_of-interval '1 day' then return jsonb_build_object('state','DATA_GAP','reason','CPS_VINTAGE_OR_COVERAGE'); end if;
 select avg(v) into latest from unnest(vals[13:15]) v;
 for i in 1..12 loop
  select avg(v) into av from unnest(vals[i:i+2]) v;
  if (select count(v) from unnest(vals[i:i+2]) v)=3 then min_strict:=least(min_strict,av); end if;
  if (select count(v) from unnest(vals[i:i+2]) v)>=2 then min_partial:=least(min_partial,av); end if;
 end loop;
 if min_strict is null or min_partial is null or round(latest-min_strict,2) is distinct from round(latest-min_partial,2) then return jsonb_build_object('state','DATA_GAP','reason','MISSING_MONTH_CHANGES_SAHM'); end if;
 r:=round(latest-min_strict,2); fp:=md5(concat_ws('|','SAHM_BLS_LIVE','DR-L1-0.1-SAHM-LIVE',ids::text,api_ids::text));
 insert into public.dr_technical_observations(metric_code,scope_kind,scope_key,variant_key,as_of,available_at,method_version,value,unit,quality,input_fingerprint)
 values('SAHM_BLS_LIVE','GLOBAL','US','SA_TABLE_LIVE',rr.as_of,available,'DR-L1-0.1-SAHM-LIVE',r,'percentage_points','VERIFIED',fp)
 on conflict(metric_code,scope_key,variant_key,as_of,method_version,input_fingerprint) do nothing returning tech_id into tid;
 if tid is null then select tech_id into strict tid from public.dr_technical_observations where metric_code='SAHM_BLS_LIVE' and scope_key='US' and variant_key='SA_TABLE_LIVE' and as_of=rr.as_of and method_version='DR-L1-0.1-SAHM-LIVE' and input_fingerprint=fp; end if;
 foreach rid in array ids||api_ids loop insert into public.dr_technical_lineage(tech_id,raw_id) values(tid,rid) on conflict do nothing; end loop;
 if (select count(*) from public.dr_technical_lineage where tech_id=tid)<>28 then raise exception 'Sahm lineage mismatch'; end if;
 return jsonb_build_object('state','CALCULATED_LIVE_AGREEMENT','value',r,'tech_id',tid,'current_avg',latest,'previous_12m_min_complete',min_strict,'previous_12m_min_available',min_partial,'raw_ids',ids,'api_raw_ids',api_ids,'available_at',available,'period_end',last_month,'known_gap','2025-10','method_version','DR-L1-0.1-SAHM-LIVE','backtest_before_observed_at',false);
end $$;
revoke execute on function public.dr_ingest_bls_cps_table_v01(text,bigint,text,timestamptz,date),public.dr_materialize_sahm_bls_v01(text) from public,anon,authenticated;
create or replace function public.dr_run_dr02_v01(p_run text)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; x record; e record; n integer; calc jsonb; vals jsonb:='{}';
 evidence jsonb:='{}'; ids bigint[]:='{}'; id bigint; derived_id bigint; fp text; result bigint; scored jsonb; norm numeric; existing public.dr_business_results%rowtype;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or rr.as_of>now() then raise exception 'unknown/future run'; end if;
 select * into existing from public.dr_business_results where run_id=p_run and indicator_code='DR02' and model_version='DR-0.1' and scope_kind='GLOBAL' and scope_key='US' and variant_key='MACRO';
 if found then
  return jsonb_build_object('result_id',existing.result_id,'status',existing.status,'coverage',existing.coverage,'value',existing.value,'lower_bound',existing.lower_bound,'upper_bound',existing.upper_bound,'component_detail',existing.component_detail,'idempotent_readback',true);
 end if;
 for x in select * from (values
 ('PAYROLLS_3M_AVG','BLS_PAYROLLS_LEVEL','PAYROLLS_3M_AVG'),
 ('CLAIMS_MA4_VS_MIN52W','DOL_INITIAL_CLAIMS','CLAIMS_MA4_VS_MIN52W'),
 ('NEW_ORDERS_DELTA_3M','ISM_NEW_ORDERS','NEW_ORDERS_DELTA_3M'),
 ('CORE_PCE_3M_ANNUALIZED','BEA_CORE_PCE_PRICE_INDEX','CORE_PCE_TARGET_DISTANCE'),
 ('IP_3M_ANNUALIZED','FED_INDUSTRIAL_PRODUCTION','IP_3M_ANNUALIZED'),
 ('REAL_GDP_QOQ_SAAR','BEA_REAL_GDP','REAL_GDP_QOQ_SAAR')
 ) as m(tech_code,raw_code,input_code) loop
  select count(*) into n from public.dr_run_expected_periods a
  where a.run_id=p_run and a.metric_code=x.raw_code and a.scope_key='US' and a.due_at<=rr.as_of
  and a.period_end=(select max(b.period_end) from public.dr_run_expected_periods b where b.run_id=p_run and b.metric_code=x.raw_code and b.scope_key='US' and b.due_at<=rr.as_of);
  if n<>1 then evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state',case when n=0 then 'NO_DUE_PERIOD' else 'AMBIGUOUS_SOURCE' end)); continue; end if;
  select a.*,s.storage_status,s.approved_at,s.valid_until,s.metric_code source_metric
  into e from public.dr_run_expected_periods a join public.dr_source_contracts s using(source_contract_id)
  where a.run_id=p_run and a.metric_code=x.raw_code and a.scope_key='US' and a.due_at<=rr.as_of
  order by a.period_end desc limit 1;
  if e.storage_status<>'APPROVED' or e.source_metric<>x.raw_code or e.approved_at>rr.as_of or (e.valid_until is not null and e.valid_until<rr.as_of) then
   evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state','SOURCE_NOT_APPROVED')); continue;
  end if;
  calc:=public.dr_materialize_macro_v01(p_run,x.tech_code,e.source_contract_id,'US',e.variant_key,e.period_end);
  if calc->>'state'<>'CALCULATED_PILOT' or calc->>'tech_id' is null or calc->>'period_end' is distinct from e.period_end::text then
   evidence:=evidence||jsonb_build_object(x.input_code,calc||jsonb_build_object('expected_period_end',e.period_end)); continue;
  end if;
  id:=(calc->>'tech_id')::bigint;
  -- Derived target distance has its own L1 observation and parent provenance.
  if x.input_code='CORE_PCE_TARGET_DISTANCE' then
   norm:=abs((calc->>'value')::numeric-2);
   fp:=md5(concat_ws('|','CORE_PCE_TARGET_DISTANCE','DR-L1-0.1',id));
   insert into public.dr_technical_observations(metric_code,scope_kind,scope_key,variant_key,as_of,available_at,method_version,value,unit,quality,input_fingerprint)
   select 'CORE_PCE_TARGET_DISTANCE','GLOBAL','US',variant_key,as_of,available_at,'DR-L1-0.1',norm,'percentage_points','VERIFIED',fp from public.dr_technical_observations where tech_id=id
   on conflict(metric_code,scope_key,variant_key,as_of,method_version,input_fingerprint) do nothing returning tech_id into derived_id;
   if derived_id is null then select tech_id into strict derived_id from public.dr_technical_observations where metric_code='CORE_PCE_TARGET_DISTANCE' and scope_key='US' and variant_key=e.variant_key and as_of=rr.as_of and input_fingerprint=fp and method_version='DR-L1-0.1'; end if;
   insert into public.dr_technical_lineage(tech_id,parent_tech_id) values(derived_id,id) on conflict do nothing;
   calc:=calc||jsonb_build_object('parent_tech_id',id,'tech_id',derived_id,'value',norm,'metric_code',x.input_code);
   id:=derived_id;
  end if;
  vals:=vals||jsonb_build_object(x.input_code,(calc->>'value')::numeric);
  ids:=array_append(ids,id);
  evidence:=evidence||jsonb_build_object(x.input_code,calc||jsonb_build_object('expected_period_end',e.period_end,'calendar_evidence',e.evidence_url));
 end loop;
 calc:=public.dr_materialize_sahm_bls_v01(p_run);
 evidence:=evidence||jsonb_build_object('SAHM',calc,'ISM_MANUFACTURING',jsonb_build_object('state','SOURCE_PERMISSION_REQUIRED'));
 if calc->>'state'='CALCULATED_LIVE_AGREEMENT' then
  vals:=vals||jsonb_build_object('SAHM',(calc->>'value')::numeric); ids:=array_append(ids,(calc->>'tech_id')::bigint);
 end if;
 -- Gates apply only to the independently resolved inputs above. Missing groups remain missing.
 scored:=public.dr_score_v01('DR02',vals,'{"pit_verified":true,"scope_verified":true,"profile_verified":true}'::jsonb);
 fp:=md5(concat_ws('|',p_run,'DR02','DR-0.1',vals::text,evidence::text));
 insert into public.dr_business_results(run_id,indicator_code,model_version,scope_kind,scope_key,variant_key,as_of,value,lower_bound,upper_bound,coverage,status,input_fingerprint,component_detail)
 values(p_run,'DR02','DR-0.1','GLOBAL','US','MACRO',rr.as_of,(scored->>'value')::numeric,(scored->>'lower_bound')::numeric,(scored->>'upper_bound')::numeric,(scored->>'coverage')::numeric,scored->>'status',fp,
 jsonb_build_object('score',scored,'resolved_inputs',vals,'evidence',evidence))
 returning result_id into result;
 foreach id in array ids loop
  insert into public.dr_business_lineage(result_id,tech_id) values(result,id) on conflict do nothing;
 end loop;
 if (select count(*) from public.dr_business_lineage where result_id=result)<>cardinality(ids) then raise exception 'business lineage mismatch'; end if;
 return scored||jsonb_build_object('result_id',result,'resolved_inputs',vals,'evidence',evidence,'lineage_count',cardinality(ids));
end $$;
revoke execute on function public.dr_run_dr02_v01(text) from public,anon,authenticated;
commit;
