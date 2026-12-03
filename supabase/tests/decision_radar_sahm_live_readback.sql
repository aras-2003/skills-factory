begin;
do $$
declare a public.dr_business_results%rowtype; r jsonb; tid bigint; n int;
begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'TEST only'; end if;
 select * into strict a from public.dr_business_results where run_id='DR-TEST-SAHM-20261203-01' and indicator_code='DR02';
 if a.coverage<>0.4 or a.value is not null or a.status<>'DATA_GAP' or (a.component_detail#>>'{resolved_inputs,SAHM}')::numeric is distinct from 0::numeric then raise exception 'Sahm or coverage mismatch'; end if;
 tid:=(a.component_detail#>>'{evidence,SAHM,tech_id}')::bigint;
 if (select count(*) from public.dr_technical_lineage where tech_id=tid)<>28 then raise exception 'lineage mismatch'; end if;
 if not exists(select 1 from public.dr_technical_observations where tech_id=tid and value=0 and available_at<=a.as_of and method_version='DR-L1-0.1-SAHM-LIVE') then raise exception 'availability mismatch'; end if;
 if (select count(*) from public.dr_raw_observations where variant_key='SA_TABLE_LIVE' and quality='VERIFIED' and published_at is null)<>14 then raise exception 'source snapshot mismatch'; end if;
 r:=public.dr_materialize_sahm_bls_v01(a.run_id);
 if r->>'state'<>'CALCULATED_LIVE_AGREEMENT' or (r->>'tech_id')::bigint<>tid or (r->>'value')::numeric<>0 then raise exception 'Sahm replay mismatch'; end if;
 r:=public.dr_run_dr02_v01(a.run_id);
 if r->>'idempotent_readback' is distinct from 'true' or (r->>'result_id')::bigint<>a.result_id then raise exception 'DR02 replay mismatch'; end if;
 if exists(select 1 from pg_extension where extname='http') or exists(select 1 from pg_namespace where nspname='dr_test_net') then raise exception 'network cleanup missing'; end if;
end $$;
rollback;