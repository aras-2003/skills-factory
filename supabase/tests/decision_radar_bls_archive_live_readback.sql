-- Readback/regression against the manually curated official BLS archive pilot.
-- Run only against the isolated TEST environment after manual source approval and ingestion.
-- No synthetic data or production approvals. Real public values are source-attributed.
begin;
do $$
declare src bigint; rr public.dr_ingestion_runs%rowtype; a bigint; first_id bigint; n int; r jsonb; blocked boolean:=false;
begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'TEST only'; end if;
 select * into strict rr from public.dr_ingestion_runs where run_id='DR-TEST-BLS-ARCHIVES-20261203-01';
 select source_contract_id into strict src from public.dr_source_contracts where metric_code='BLS_PAYROLLS_LEVEL' and access_method='BLS_ARCHIVE_MANUAL_REVIEW';
 select raw_id into strict first_id from public.dr_raw_observations where source_contract_id=src and period_start='2026-10-01' and release_id='USDL-26-1632';
 a:=public.dr_ingest_bls_archive_v01(src,'2026-10-01',159293,'USDL-26-1632','2026-11-06 08:30:00-05','https://www.bls.gov/news.release/archives/empsit_11062026.htm',now());
 if a<>first_id then raise exception 'raw dedup failed'; end if;
 begin
  perform public.dr_ingest_bls_archive_v01(src,'2026-10-01',159294,'USDL-26-1632','2026-11-06 08:30:00-05','https://www.bls.gov/news.release/archives/empsit_11062026.htm',now());
 exception when raise_exception then blocked:=true; end;
 if not blocked then raise exception 'same-vintage conflict not rejected'; end if;
 r:=public.dr_run_dr02_v01(rr.run_id);
 if r->>'idempotent_readback' is distinct from 'true' or r->>'status' is distinct from 'DATA_GAP' or r->>'value' is not null then raise exception 'business dedup/readback failed'; end if;
 select count(*) into n from public.dr_raw_observations where source_contract_id=src;
 if n<>6 then raise exception 'duplicate source row inserted'; end if;
 select count(*) into n from public.dr_raw_asof_v01('BLS_PAYROLLS_LEVEL','US','SA',src,rr.as_of-interval '1 second');
 if n<>0 then raise exception 'future retrieval leaked to historical run'; end if;
 r:=public.dr_materialize_macro_v01(rr.run_id,'PAYROLLS_3M_AVG',src,'US','SA','2026-11-30');
 if r->>'state' is distinct from 'DATA_GAP' then raise exception 'future month incorrectly counted'; end if;
 r:=public.dr_materialize_macro_v01(rr.run_id,'PAYROLLS_3M_AVG',src,'US','SA','2026-10-31');
 if (r->>'value')::numeric is distinct from 137::numeric or (r->>'lineage_count')::int is distinct from 4 then raise exception 'raw-to-L1 payroll mismatch: %',r; end if;
 if not exists(select 1 from public.dr_business_results b join public.dr_business_lineage l using(result_id) where b.run_id=rr.run_id and l.tech_id=(r->>'tech_id')::bigint) then raise exception 'missing L2 to L1 lineage'; end if;
end $$;
rollback;
