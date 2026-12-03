begin;
-- Execution snapshot of externally maintained calendar (Notion remains master).
-- This is NOT a second calendar or a new scheduler.
create table public.dr_run_expected_periods (
 run_id text not null references public.dr_ingestion_runs(run_id),
 metric_code text not null references public.dr_metric_catalog(metric_code),
 source_contract_id bigint not null references public.dr_source_contracts(source_contract_id),
 scope_key text not null, variant_key text not null, period_end date not null,
 due_at timestamptz not null, evidence_url text not null, evidence_note text not null,
 primary key(run_id,metric_code,scope_key,variant_key,period_end,source_contract_id),
 check(nullif(evidence_url,'') is not null and nullif(evidence_note,'') is not null)
);
alter table public.dr_run_expected_periods enable row level security;
revoke all on public.dr_run_expected_periods from public,anon,authenticated;
create trigger dr_expected_period_append_only before update or delete on public.dr_run_expected_periods
 for each row execute function public.dr_reject_mutation_v01();

-- Resolve only due, calendar-backed sources from the run's immutable expectation snapshot.
-- Direct legacy SAHM and ISM are deliberately not eligible until their approved exact source adapters exist.
create function public.dr_run_dr02_v01(p_run text)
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
 evidence:=evidence||jsonb_build_object('SAHM',jsonb_build_object('state','LEGACY_ADAPTER_NOT_WIRED'),'ISM_MANUFACTURING',jsonb_build_object('state','LEGACY_ADAPTER_NOT_WIRED'));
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
