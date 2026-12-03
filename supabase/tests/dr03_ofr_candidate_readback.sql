begin;
do $$
declare t public.dr_technical_observations%rowtype; n int; v numeric; expected numeric;
begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'TEST only'; end if;
 select * into strict t from public.dr_technical_observations where metric_code='OFR_FSI_EASE_PERCENTILE' and variant_key='OPEN_DATA_CANDIDATE' and method_version='DR-0.2-OPEN-CANDIDATE';
 select count(*) into n from public.dr_technical_lineage l join public.dr_raw_observations r using(raw_id) where l.tech_id=t.tech_id and r.metric_code='OFR_FSI_GLOBAL' and r.retrieved_at<=t.available_at and r.published_at is null and r.quality='VERIFIED';
 if n<>1300 then raise exception 'OFR lineage incomplete'; end if;
 select r.value into strict v from public.dr_raw_observations r join public.dr_technical_lineage l using(raw_id) where l.tech_id=t.tech_id and r.period_end='2026-11-30';
 if v<>-1.659 then raise exception 'OFR readback mismatch'; end if;
 select 100*(1-(count(*) filter(where r.value<v)+0.5*count(*) filter(where r.value=v))/count(*)::numeric) into expected from public.dr_raw_observations r join public.dr_technical_lineage l using(raw_id) where l.tech_id=t.tech_id and r.period_end<'2026-11-30';
 if abs(expected-t.value)>0.00000001 or t.available_at>t.as_of then raise exception 'OFR percentile mismatch'; end if;
 if exists(select 1 from public.dr_business_lineage l join public.dr_business_results b using(result_id) where l.tech_id=t.tech_id and b.model_version='DR-0.1') then raise exception 'candidate leaked into canonical score'; end if;
 if exists(select 1 from pg_extension where extname='http') or exists(select 1 from pg_namespace where nspname='dr_test_net') then raise exception 'network cleanup missing'; end if;
end $$;
rollback;