begin;
-- Separate OPEN candidate only; never substituted for NFCI in DR-0.1.
insert into public.dr_metric_catalog(metric_code,layer,scope_kind,unit,cadence,source_hint,required_for,dependency_codes)
values('OFR_FSI_GLOBAL','L0','GLOBAL','index_points','DAILY','OFR public published aggregate index','DR03_OPEN_CANDIDATE',''),
('OFR_FSI_EASE_PERCENTILE','L1','GLOBAL','score','DAILY','Inverted empirical percentile, latest 5-year published snapshot','DR03_OPEN_CANDIDATE','OFR_FSI_GLOBAL');
create function public.dr_ingest_ofr_fsi_candidate_v01(p_run text,p_source bigint,p_csv text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; h text; d date; latest date; x record; ids bigint[]:='{}'; rid bigint; v numeric; prev public.dr_raw_observations%rowtype; tid bigint; sc numeric; nn int; fp text; start_d date;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run or time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.metric_code<>'OFR_FSI_GLOBAL' or s.provider<>'OFR' or s.series_code<>'OFR FSI' or s.access_method<>'OFR_PUBLISHED_AGGREGATE_CSV' or s.source_url<>'https://www.financialresearch.gov/financial-stress-index/data/fsi.csv' or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'source approval'; end if;
 if p_csv is null or octet_length(p_csv)>2000000 or split_part(replace(p_csv,chr(13),''),chr(10),1) not like 'Date,OFR FSI,%' then raise exception 'unexpected CSV'; end if;
 h:=encode(sha256(convert_to(p_csv,'UTF8')),'hex');
 select max(split_part(z,',',1)::date) into latest from unnest(string_to_array(replace(p_csv,chr(13),''),chr(10))) z where z ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2},';
 if latest is null or latest>(p_retrieved at time zone 'UTC')::date or (p_retrieved at time zone 'UTC')::date-latest>7 then raise exception 'stale or future OFR snapshot'; end if;
 start_d:=(latest-interval '5 years')::date;
 for x in select split_part(z,',',1)::date dt,split_part(z,',',2)::numeric val from unnest(string_to_array(replace(p_csv,chr(13),''),chr(10))) z where z~'^[0-9]{4}-[0-9]{2}-[0-9]{2},-?[0-9]+([.][0-9]+)?,'
 and split_part(z,',',1)::date>=start_d order by dt loop
 d:=x.dt; v:=x.val;
 if v not between -30 and 100 then raise exception 'OFR range'; end if;
 select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='GLOBAL' and variant_key='PUBLISHED_SNAPSHOT' and period_start=d order by revision desc limit 1;
 if found and prev.release_id='OFR:'||h and prev.value=v then rid:=prev.raw_id;
 else insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
 values(s.metric_code,'GLOBAL','GLOBAL','PUBLISHED_SNAPSHOT',d,d,p_source,coalesce(prev.revision,0)+1,v,'index_points','OFR:'||h,null,p_retrieved,s.source_url,h,'VERIFIED',jsonb_build_object('availability_basis','OBSERVED_AT','candidate_only',true,'historical_vintages_not_verified',true,'citation','Office of Financial Research, OFR Financial Stress Index'))
 returning raw_id into rid; end if;
 ids:=array_append(ids,rid);
 end loop;
 if cardinality(ids)<1000 or cardinality(ids)<>(select count(distinct period_start) from public.dr_raw_observations where raw_id=any(ids)) then raise exception 'insufficient or duplicate history'; end if;
 select value into strict v from public.dr_raw_observations where raw_id=any(ids) and period_start=latest;
 select count(*),100*(1-(count(*) filter(where value<v)+0.5*count(*) filter(where value=v))/count(*)::numeric) into nn,sc from public.dr_raw_observations where raw_id=any(ids) and period_start<latest;
 if nn<1000 then raise exception 'reference history incomplete'; end if;
 fp:=md5(concat_ws('|','OFR_FSI_EASE_PERCENTILE','DR-0.2-OPEN-CANDIDATE',h,ids::text));
 insert into public.dr_technical_observations(metric_code,scope_kind,scope_key,variant_key,as_of,available_at,method_version,value,unit,quality,input_fingerprint)
 values('OFR_FSI_EASE_PERCENTILE','GLOBAL','GLOBAL','OPEN_DATA_CANDIDATE',rr.as_of,p_retrieved,'DR-0.2-OPEN-CANDIDATE',sc,'score','VERIFIED',fp)
 on conflict(metric_code,scope_key,variant_key,as_of,method_version,input_fingerprint) do nothing returning tech_id into tid;
 if tid is null then select tech_id into strict tid from public.dr_technical_observations where metric_code='OFR_FSI_EASE_PERCENTILE' and scope_key='GLOBAL' and variant_key='OPEN_DATA_CANDIDATE' and as_of=rr.as_of and input_fingerprint=fp; end if;
 insert into public.dr_technical_lineage(tech_id,raw_id) select tid,unnest(ids) on conflict do nothing;
 return jsonb_build_object('state','OPEN_CANDIDATE_ONLY','latest_period',latest,'fsi',v,'ease_percentile',sc,'reference_count',nn,'raw_count',cardinality(ids),'raw_ids',ids,'tech_id',tid,'sha256',h,'available_at',p_retrieved);
end $$;
revoke execute on function public.dr_ingest_ofr_fsi_candidate_v01(text,bigint,text,timestamptz) from public,anon,authenticated;
commit;