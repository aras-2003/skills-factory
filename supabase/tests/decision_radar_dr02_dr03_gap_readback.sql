-- Isolated TEST; fixtures are real-source runs dated 2026-12-03.
-- Read-only assertions and idempotent readback. No historical publication times inferred.
begin;
do $$
declare a public.dr_business_results%rowtype; b public.dr_business_results%rowtype; r jsonb; n int; v numeric;
begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'TEST only'; end if;
 select * into strict a from public.dr_business_results where run_id='DR-TEST-BEA-H41-H15-20261203-01' and indicator_code='DR02';
 select * into strict b from public.dr_business_results where run_id=a.run_id and indicator_code='DR03';
 if a.coverage<>0.4 or b.coverage<>0.55 or a.status<>'DATA_GAP' or b.status<>'DATA_GAP' or a.value is not null or b.value is not null then raise exception 'incorrect coverage or fail-closed behavior'; end if;
 if abs((a.component_detail#>>'{resolved_inputs,REAL_GDP_QOQ_SAAR}')::numeric-4.281933367573494)>0.000001 then raise exception 'GDP mismatch'; end if;
 if abs((a.component_detail#>>'{resolved_inputs,CORE_PCE_TARGET_DISTANCE}')::numeric-1.62574592957939)>0.000001 then raise exception 'PCE mismatch'; end if;
 if (b.component_detail#>>'{resolved_inputs,UST_REAL_10Y}')::numeric<>2.88 or abs((b.component_detail#>>'{resolved_inputs,RESERVES_13W_CHANGE}')::numeric-1.3241657253355288)>0.000001 then raise exception 'liquidity inputs mismatch'; end if;
 if (select count(*) from public.dr_business_lineage where result_id=a.result_id)<>4 or (select count(*) from public.dr_business_lineage where result_id=b.result_id)<>1 or (select count(*) from public.dr_business_raw_lineage where result_id=b.result_id)<>1 then raise exception 'lineage mismatch'; end if;
 if jsonb_array_length(b.component_detail#>'{evidence,RESERVES_13W_CHANGE,raw_ids}')<>14 or jsonb_array_length(a.component_detail#>'{evidence,CORE_PCE_TARGET_DISTANCE,raw_ids}')<>4 or jsonb_array_length(a.component_detail#>'{evidence,REAL_GDP_QOQ_SAAR,raw_ids}')<>2 then raise exception 'source-window lineage mismatch'; end if;
 if (select count(*) from public.dr_raw_observations where raw_id between 242 and 259 and quality='VERIFIED')<>18 or (select count(*) from public.dr_raw_observations where raw_id between 264 and 270 and quality='VERIFIED')<>7 then raise exception 'real source rows missing'; end if;
 r:=public.dr_run_dr02_v01(a.run_id);
 if r->>'idempotent_readback' is distinct from 'true' or (r->>'result_id')::bigint<>a.result_id then raise exception 'DR02 rerun mismatch'; end if;
 r:=public.dr_run_dr03_v01(a.run_id);
 if r->>'idempotent_readback' is distinct from 'true' or (r->>'result_id')::bigint<>b.result_id then raise exception 'DR03 rerun mismatch'; end if;
 if exists(select 1 from pg_extension where extname='http') or exists(select 1 from pg_namespace where nspname='dr_test_net') then raise exception 'temporary network capability not cleaned up'; end if;
end $$;
rollback;