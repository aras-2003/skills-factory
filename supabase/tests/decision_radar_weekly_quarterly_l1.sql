-- ISOLATED TEST ONLY; synthetic observations rolled back.
begin;
do $$
declare src bigint; k int; d date; r jsonb; last_end date:='2025-03-29'; retrieved timestamptz:='2025-06-15';
begin
 insert into public.dr_source_contracts(metric_code,provider,series_code,access_method,source_url,storage_status,rights_evidence,approved_at)
 values('DOL_INITIAL_CLAIMS','TEST','TEST','TEST','https://example.invalid','APPROVED','synthetic test only','2024-01-01') returning source_contract_id into src;
 for k in 0..54 loop
  d:=last_end-(54-k)*7;
  insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,quality)
  values('DOL_INITIAL_CLAIMS','GLOBAL','TEST','SA',d-6,d,src,1,case when k>=51 then 120 else 100 end,'persons','TEST-'||k,retrieved-interval '1 day',retrieved,'https://example.invalid','VERIFIED');
 end loop;
 r:=public.dr_period_macro_metric_v01('CLAIMS_MA4_VS_MIN52W',src,'TEST','SA',retrieved,last_end);
 if r->>'state' is distinct from 'CALCULATED_PILOT' or abs((r->>'value')::numeric-20)>0.00001 or jsonb_array_length(r->'raw_ids')<>55 then raise exception 'weekly claims fixture %',r; end if;
 r:=public.dr_period_macro_metric_v01('CLAIMS_MA4_VS_MIN52W',src,'TEST','SA',retrieved,last_end+7);
 if r->>'state' is distinct from 'DATA_GAP' then raise exception 'missing week accepted'; end if;
 insert into public.dr_source_contracts(metric_code,provider,series_code,access_method,source_url,storage_status,rights_evidence,approved_at)
 values('FED_RESERVE_BALANCES','TEST','TEST','TEST','https://example.invalid','APPROVED','synthetic test only','2024-01-01') returning source_contract_id into src;
 for k in 0..13 loop
  d:=last_end-(13-k)*7;
  insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,currency,release_id,published_at,retrieved_at,source_url,quality)
  values('FED_RESERVE_BALANCES','GLOBAL','TEST','WEEKLY',d-6,d,src,1,100+k,'currency','USD','TEST-'||k,retrieved-interval '1 day',retrieved,'https://example.invalid','VERIFIED');
 end loop;
 r:=public.dr_period_macro_metric_v01('RESERVES_13W_CHANGE',src,'TEST','WEEKLY',retrieved,last_end);
 if abs((r->>'value')::numeric-13)>0.00001 or r->>'state' is distinct from 'CALCULATED_PILOT' then raise exception 'reserves fixture %',r; end if;
 insert into public.dr_source_contracts(metric_code,provider,series_code,access_method,source_url,storage_status,rights_evidence,approved_at)
 values('BEA_REAL_GDP','TEST','TEST','TEST','https://example.invalid','APPROVED','synthetic test only','2024-01-01') returning source_contract_id into src;
 insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,currency,release_id,published_at,retrieved_at,source_url,quality) values
 ('BEA_REAL_GDP','GLOBAL','TEST','SAAR','2024-10-01','2024-12-31',src,1,100,'currency','USD','TEST-1',retrieved-interval '1 day',retrieved,'https://example.invalid','VERIFIED'),
 ('BEA_REAL_GDP','GLOBAL','TEST','SAAR','2025-01-01','2025-03-31',src,1,101,'currency','USD','TEST-2',retrieved-interval '1 day',retrieved,'https://example.invalid','VERIFIED');
 r:=public.dr_period_macro_metric_v01('REAL_GDP_QOQ_SAAR',src,'TEST','SAAR',retrieved,'2025-03-31');
 if abs((r->>'value')::numeric-4.060401)>0.00001 or r->>'state' is distinct from 'CALCULATED_PILOT' then raise exception 'GDP fixture %',r; end if;
end $$;
rollback;
