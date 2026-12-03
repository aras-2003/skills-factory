-- Integration evidence for the 2026-12-03 TEST pilot. Never run against production.
begin;
do $$
declare rid text:='DR-TEST-OPEN-FULL-20261203-01'; b record; recomputed numeric; n int; w numeric; failure boolean:=false; result jsonb; before_count int; after_count int; actual_links int; expected_links int;
begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'test only'; end if;
 if (select count(*) from public.dr_business_results where run_id=rid and model_version='DR-0.2-OPEN-PILOT')<>2 then raise exception 'two complete results required'; end if;
 for b in select * from public.dr_business_results where run_id=rid and model_version='DR-0.2-OPEN-PILOT' loop
  select count(*),sum((z->>'weight')::numeric),sum((z->>'weight')::numeric*(z->>'score')::numeric) into n,w,recomputed from jsonb_array_elements(b.component_detail->'components') z;
  if b.coverage<>1 or b.status<>'FULL_PILOT' or b.value is distinct from recomputed or w<>1 or n<>(case when b.indicator_code='DR02' then 8 else 4 end) then raise exception 'score recomputation failed'; end if;
  select (select count(*) from public.dr_business_lineage l where l.result_id=b.result_id)+(select count(*) from public.dr_business_raw_lineage l where l.result_id=b.result_id) into actual_links;
  expected_links:=case when b.indicator_code='DR02' then 8 else 4 end;
  if actual_links<>expected_links then raise exception 'lineage count mismatch'; end if;
  if b.component_detail->>'validation_status'<>'UNVALIDATED_PILOT' or b.component_detail->>'action'<>'NO_AUTOMATIC_ACTION' then raise exception 'unsafe pilot status'; end if;
 end loop;
 if (select count(*) from public.dr_business_results where run_id=rid and model_version='DR-0.1' and status='DATA_GAP' and value is null)<>2 then raise exception 'baseline changed'; end if;
 if (select count(*) from public.dr_technical_observations where as_of=(select as_of from public.dr_ingestion_runs where run_id=rid) and method_version='DR-L1-0.2-OPEN-PILOT')<>5 then raise exception 'open technical values missing'; end if;
 if exists(select 1 from public.dr_technical_observations t left join public.dr_technical_lineage l on l.tech_id=t.tech_id left join public.dr_raw_observations r on r.raw_id=l.raw_id left join public.dr_source_contracts s on s.source_contract_id=r.source_contract_id where t.as_of=(select as_of from public.dr_ingestion_runs where run_id=rid) and t.method_version='DR-L1-0.2-OPEN-PILOT' and (r.raw_id is null or r.quality<>'VERIFIED' or r.retrieved_at>t.as_of or s.storage_status<>'APPROVED')) then raise exception 'source lineage invalid'; end if;
 select count(*) into before_count from public.dr_business_results;
 result:=public.dr_run_open_v02(rid,'DR-TEST-OPEN-M3-20261203-01','DR-TEST-OPEN-DOL-20261203-01','DR-TEST-OPEN-TIC-20261203-01','DR-TEST-OFR-CANDIDATE-20261203-01');
 select count(*) into after_count from public.dr_business_results;
 if before_count<>after_count or jsonb_array_length(result)<>2 then raise exception 'idempotency failed'; end if;
 -- Fail closed on missing source receipt, with nested transaction rollback.
 insert into public.dr_ingestion_runs(run_id,as_of,calendar_version) values('DR-TEST-OPEN-NEGATIVE-20261203-01',now(),'TEST_NEGATIVE');
 insert into public.dr_run_expected_periods(run_id,metric_code,source_contract_id,scope_key,variant_key,period_end,due_at,evidence_url,evidence_note)
 select 'DR-TEST-OPEN-NEGATIVE-20261203-01',metric_code,source_contract_id,scope_key,variant_key,period_end,due_at,evidence_url,evidence_note from public.dr_run_expected_periods where run_id=rid;
 begin
  perform public.dr_run_open_v02('DR-TEST-OPEN-NEGATIVE-20261203-01','NONEXISTENT_RECEIPT','DR-TEST-OPEN-DOL-20261203-01','DR-TEST-OPEN-TIC-20261203-01','DR-TEST-OFR-CANDIDATE-20261203-01');
 exception when others then
  if sqlerrm like 'missing or ambiguous receipt:%' then failure:=true; else raise; end if;
 end;
 if not failure or exists(select 1 from public.dr_business_results where run_id='DR-TEST-OPEN-NEGATIVE-20261203-01' and model_version='DR-0.2-OPEN-PILOT') then raise exception 'missing source accepted'; end if;
 if exists(select 1 from pg_extension where extname='http') or exists(select 1 from pg_namespace where nspname='dr_test_net') then raise exception 'network cleanup missing'; end if;
end $$;
select 'PASS' as regression_status,'coverage, independent weighted recomputation, lineage, baseline isolation, idempotency, missing source fail-closed, cleanup' as checks;
rollback;