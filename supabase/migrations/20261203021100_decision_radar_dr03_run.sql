begin;
-- DR03 may directly consume L0. Only eligible raw IDs are scored lineage;
-- non-eligible observed values are stored separately as diagnostic evidence.
create table public.dr_business_raw_lineage (
 result_id bigint not null references public.dr_business_results(result_id),
 raw_id bigint not null references public.dr_raw_observations(raw_id),
 primary key(result_id,raw_id)
);
alter table public.dr_business_raw_lineage enable row level security;
revoke all on public.dr_business_raw_lineage from public,anon,authenticated;
create trigger dr_business_raw_append_only before update or delete on public.dr_business_raw_lineage
 for each row execute function public.dr_reject_mutation_v01();

create function public.dr_run_dr03_v01(p_run text)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; x record; e record; n int; raw public.dr_raw_observations%rowtype; diag public.dr_raw_observations%rowtype;
 calc jsonb; vals jsonb:='{}'; evidence jsonb:='{}'; tids bigint[]:='{}'; rids bigint[]:='{}'; id bigint; fp text; result bigint; scored jsonb; existing public.dr_business_results%rowtype;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or rr.as_of>now() then raise exception 'unknown/future run'; end if;
 select * into existing from public.dr_business_results where run_id=p_run and indicator_code='DR03' and model_version='DR-0.1' and scope_kind='GLOBAL' and scope_key='US' and variant_key='MACRO';
 if found then
  return jsonb_build_object('result_id',existing.result_id,'status',existing.status,'coverage',existing.coverage,'value',existing.value,'lower_bound',existing.lower_bound,'upper_bound',existing.upper_bound,'component_detail',existing.component_detail,'idempotent_readback',true);
 end if;
 for x in select * from (values
 ('UST_REAL_10Y','UST_REAL_10Y',5),('NFCI','NFCI',14),('RESERVES_13W_CHANGE','FED_RESERVE_BALANCES',18)
 ) m(input_code,raw_code,max_age) loop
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
  if (rr.as_of at time zone 'UTC')::date-e.period_end>x.max_age or e.period_end>(rr.as_of at time zone 'UTC')::date then
   evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state','STALE_OR_FUTURE_PERIOD')); continue;
  end if;
  if x.input_code='RESERVES_13W_CHANGE' then
   calc:=public.dr_materialize_macro_v01(p_run,x.input_code,e.source_contract_id,'US',e.variant_key,e.period_end);
   evidence:=evidence||jsonb_build_object(x.input_code,calc||jsonb_build_object('calendar_evidence',e.evidence_url,'expected_period_end',e.period_end));
   if calc->>'state'='CALCULATED_PILOT' and calc->>'tech_id' is not null and calc->>'period_end'=e.period_end::text then
    vals:=vals||jsonb_build_object(x.input_code,(calc->>'value')::numeric); tids:=array_append(tids,(calc->>'tech_id')::bigint);
   end if;
  else
   select * into raw from public.dr_raw_asof_v01(x.raw_code,'US',e.variant_key,e.source_contract_id,rr.as_of) a where a.period_end=e.period_end;
   if found then
    vals:=vals||jsonb_build_object(x.input_code,raw.value); rids:=array_append(rids,raw.raw_id);
    evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state','VERIFIED_PIT','value',raw.value,'raw_id',raw.raw_id,'period_end',raw.period_end,'published_at',raw.published_at,'calendar_evidence',e.evidence_url));
   else
    select * into diag from public.dr_raw_observations a where a.metric_code=x.raw_code and a.scope_key='US' and a.variant_key=e.variant_key and a.source_contract_id=e.source_contract_id and a.period_end=e.period_end and a.retrieved_at<=rr.as_of order by a.revision desc limit 1;
    if found then
     evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state','RAW_NOT_PIT_ELIGIBLE','diagnostic_raw_id',diag.raw_id,'diagnostic_value',diag.value,'quality',diag.quality,'published_at',diag.published_at,'retrieved_at',diag.retrieved_at,'expected_period_end',e.period_end));
    else evidence:=evidence||jsonb_build_object(x.input_code,jsonb_build_object('state','MISSING_RAW','expected_period_end',e.period_end)); end if;
   end if;
  end if;
 end loop;
 evidence:=evidence||jsonb_build_object('FLOW_PERCENTILE',jsonb_build_object('state','LEGACY_FLOW_HISTORY_NOT_WIRED'));
 scored:=public.dr_score_v01('DR03',vals,'{"pit_verified":true,"scope_verified":true,"profile_verified":true}'::jsonb);
 fp:=md5(concat_ws('|',p_run,'DR03','DR-0.1',vals::text,evidence::text));
 insert into public.dr_business_results(run_id,indicator_code,model_version,scope_kind,scope_key,variant_key,as_of,value,lower_bound,upper_bound,coverage,status,input_fingerprint,component_detail)
 values(p_run,'DR03','DR-0.1','GLOBAL','US','MACRO',rr.as_of,(scored->>'value')::numeric,(scored->>'lower_bound')::numeric,(scored->>'upper_bound')::numeric,(scored->>'coverage')::numeric,scored->>'status',fp,
 jsonb_build_object('score',scored,'resolved_inputs',vals,'evidence',evidence))
 returning result_id into result;
 foreach id in array tids loop insert into public.dr_business_lineage(result_id,tech_id) values(result,id) on conflict do nothing; end loop;
 foreach id in array rids loop insert into public.dr_business_raw_lineage(result_id,raw_id) values(result,id) on conflict do nothing; end loop;
 if (select count(*) from public.dr_business_lineage where result_id=result)<>cardinality(tids) or (select count(*) from public.dr_business_raw_lineage where result_id=result)<>cardinality(rids) then raise exception 'lineage mismatch'; end if;
 return scored||jsonb_build_object('result_id',result,'resolved_inputs',vals,'evidence',evidence,'technical_lineage_count',cardinality(tids),'raw_lineage_count',cardinality(rids));
end $$;
revoke execute on function public.dr_run_dr03_v01(text) from public,anon,authenticated;
commit;
