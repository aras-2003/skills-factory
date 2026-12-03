-- ISOLATED TEST DATABASE ONLY. Synthetic values; transaction rolls back.
begin;
do $$
declare src bigint; r jsonb; k int; ts timestamptz:='2025-06-15T00:00:00Z'; n int;
begin
 insert into public.dr_source_contracts(metric_code,provider,series_code,access_method,source_url,storage_status,rights_evidence,approved_at)
 values ('BLS_PAYROLLS_LEVEL','TEST_FIXTURE','TEST_ONLY','TEST_ONLY','https://example.invalid','APPROVED','synthetic isolated test only','2024-01-01') returning source_contract_id into src;
 for k in 0..3 loop
  insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,quality)
  values ('BLS_PAYROLLS_LEVEL','GLOBAL','TEST_SCOPE','SA',('2025-01-01'::date+make_interval(months=>k))::date,('2025-01-01'::date+make_interval(months=>k+1)-interval '1 day')::date,src,1,1000+k*100,'thousands','TEST-'||k,'2025-05-01','2025-05-02','https://example.invalid','VERIFIED');
 end loop;
 r:=public.dr_monthly_macro_metric_v01('PAYROLLS_3M_AVG',src,'TEST_SCOPE','SA',ts,'2025-04-01');
 if r->>'state' is distinct from 'CALCULATED_PILOT' or (r->>'value')::numeric is distinct from 100::numeric or jsonb_array_length(r->'raw_ids')<>4 then raise exception 'monthly payroll window: %',r; end if;
 r:=public.dr_monthly_macro_metric_v01('PAYROLLS_3M_AVG',src,'TEST_SCOPE','SA',ts,'2025-05-01');
 if r->>'state' is distinct from 'DATA_GAP' or r->>'value' is not null then raise exception 'missing month: %',r; end if;
 r:=public.dr_monthly_macro_metric_v01('PAYROLLS_3M_AVG',src,'TEST_SCOPE','SA','2025-05-01T12:00:00Z','2025-04-01');
 if r->>'state' is distinct from 'DATA_GAP' then raise exception 'future retrieval leaked: %',r; end if;
 insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,quality)
 values ('BLS_PAYROLLS_LEVEL','GLOBAL','TEST_SCOPE','SA','2025-04-01','2025-04-30',src,2,1400,'thousands','TEST-REV','2025-06-01','2025-06-02','https://example.invalid','CONFLICTED');
 r:=public.dr_monthly_macro_metric_v01('PAYROLLS_3M_AVG',src,'TEST_SCOPE','SA',ts,'2025-04-01');
 if r->>'state' is distinct from 'DATA_GAP' then raise exception 'conflicted latest revision leaked: %',r; end if;
 update public.dr_source_contracts set storage_status='NEEDS_VALIDATION' where source_contract_id=src;
 select count(*) into n from public.dr_raw_asof_v01('BLS_PAYROLLS_LEVEL','TEST_SCOPE','SA',src,ts);
 if n<>0 then raise exception 'revoked rights leaked'; end if;
end $$;
rollback;
