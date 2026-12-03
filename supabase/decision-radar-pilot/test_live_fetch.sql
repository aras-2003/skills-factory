-- On-demand isolated TEST runner; never a production migration or scheduler.
-- Run only when the exact BLS, Treasury and G17 source contracts have been reviewed
-- and approved in TEST. No source approvals are created here. 8 HTTP requests:
-- four BLS (unregistered 25/day limit), two Treasury, two G17. No automatic retries.
-- This consolidated runner mirrors executed probes; run its own isolated regression
-- before adoption. All temporary network objects are removed in the transaction.
begin;
set local statement_timeout='90s';
set local http.curlopt_timeout_ms='6000';
set local http.curlopt_connecttimeout_ms='3000';
do $$ begin
 if not exists(select 1 from public.system_config where key='canonical_backend' and value->>'environment'='TEST') then raise exception 'TEST only'; end if;
 if exists(select 1 from pg_extension where extname='http') or exists(select 1 from pg_namespace where nspname='dr_test_net') then raise exception 'temporary network objects already exist; inspect instead'; end if;
end $$;
create schema dr_test_net;
revoke all on schema dr_test_net from public,anon,authenticated,service_role;
create extension http with schema dr_test_net;
do $$
declare s record; h record; nom record; real_y record; fed record; rss record;
 nt timestamptz; rt timestamptz; ft timestamptz;
 ids bigint[]:='{}'; payloads text[]:='{}'; times timestamptz[]:='{}';
 i int; r jsonb; run text; sc public.dr_source_contracts%rowtype;
begin
 if not exists(select 1 from pg_extension e join pg_namespace n on n.oid=e.extnamespace where e.extname='http' and n.nspname='dr_test_net')
 or has_schema_privilege('anon','dr_test_net','USAGE') or has_schema_privilege('authenticated','dr_test_net','USAGE') or has_schema_privilege('service_role','dr_test_net','USAGE') then raise exception 'network schema is not private'; end if;
 run:='DR-TEST-LIVE-'||to_char(clock_timestamp() at time zone 'UTC','YYYYMMDDHH24MISSUS');
 for s in select * from (values
 ('BLS_UNEMPLOYMENT_RATE','LNS14000000'),('BLS_PAYROLLS_LEVEL','CES0000000001'),
 ('BLS_CPI_LEVEL','CUSR0000SA0'),('BLS_CORE_CPI_LEVEL','CUSR0000SA0L1E')) x(metric,series) loop
  select * into strict sc from public.dr_source_contracts where metric_code=s.metric and series_code=s.series and provider='BLS' and access_method='BLS_API_V1_GET'
  and source_url='https://api.bls.gov/publicAPI/v1/timeseries/data/'||s.series and storage_status='APPROVED' and approved_at<=clock_timestamp() and (valid_until is null or valid_until>=clock_timestamp());
  select status,content_type,content into h from dr_test_net.http_get(sc.source_url);
  if h.status<>200 or h.content_type not like 'application/json%' or octet_length(h.content)>1000000 then raise exception 'BLS HTTP/type failure'; end if;
  ids:=array_append(ids,sc.source_contract_id); payloads:=array_append(payloads,h.content); times:=array_append(times,clock_timestamp());
 end loop;
 -- Each fixed Treasury feed must have its approved source mappings before the fetch.
 if (select count(*) from public.dr_source_contracts where provider='US Treasury' and access_method='TREASURY_STATIC_XML_GET' and storage_status='APPROVED'
 and approved_at<=clock_timestamp() and (valid_until is null or valid_until>=clock_timestamp()) and
 ((metric_code,series_code,source_url) in (
 ('UST_3M','BC_3MONTH','https://home.treasury.gov/sites/default/files/interest-rates/yield.xml'),
 ('UST_2Y','BC_2YEAR','https://home.treasury.gov/sites/default/files/interest-rates/yield.xml'),
 ('UST_10Y','BC_10YEAR','https://home.treasury.gov/sites/default/files/interest-rates/yield.xml'),
 ('UST_30Y','BC_30YEAR','https://home.treasury.gov/sites/default/files/interest-rates/yield.xml'),
 ('UST_REAL_10Y','TC_10YEAR','https://home.treasury.gov/sites/default/files/interest-rates/real_yield.xml'))))<>5 then raise exception 'Treasury approval incomplete'; end if;
 select status,content_type,content into nom from dr_test_net.http_get('https://home.treasury.gov/sites/default/files/interest-rates/yield.xml'); nt:=clock_timestamp();
 select status,content_type,content into real_y from dr_test_net.http_get('https://home.treasury.gov/sites/default/files/interest-rates/real_yield.xml'); rt:=clock_timestamp();
 if nom.status<>200 or real_y.status<>200 or nom.content_type not like '%xml%' or real_y.content_type not like '%xml%' then raise exception 'Treasury HTTP/type failure'; end if;
 select * into strict sc from public.dr_source_contracts where metric_code='FED_INDUSTRIAL_PRODUCTION' and provider='Federal Reserve Board' and series_code='G17_TOTAL_IP_SA_2022' and access_method='FED_G17_REVISION_20261124_HTML_RSS'
 and source_url='https://www.federalreserve.gov/releases/g17/revisions/20261124/table1a_rev.htm' and storage_status='APPROVED' and approved_at<=clock_timestamp() and (valid_until is null or valid_until>=clock_timestamp());
 select status,content_type,content into fed from dr_test_net.http_get(sc.source_url);
 select status,content_type,content into rss from dr_test_net.http_get('https://www.federalreserve.gov/feeds/g17.xml'); ft:=clock_timestamp();
 if fed.status<>200 or fed.content_type not like 'text/html%' or rss.status<>200 or rss.content_type not like '%xml%' then raise exception 'Fed HTTP/type failure'; end if;
 insert into public.dr_ingestion_runs(run_id,as_of,calendar_version) values(run,clock_timestamp(),'TEST_LIVE_MANUAL_TRIGGER_NO_CALENDAR_ACTIVATION');
 for i in 1..cardinality(ids) loop
  r:=public.dr_ingest_bls_api_v01(run,ids[i],payloads[i],times[i]);
  insert into public.dr_ingestion_occurrences(run_id,metric_code,scope_key,variant_key,period_key,attempt,status,retrieved_at,watermark,readback_ids,error_detail)
  select run,metric_code,'US','SA','API_SNAPSHOT',1,case when (r->>'unknown_publication')::int=0 and jsonb_array_length(r->'missing_periods')=0 then 'WRITTEN_VERIFIED' else 'WRITTEN_PARTIAL_PIT' end,times[i],r->>'sha256',r->'raw_ids',(r-'raw_ids')::text
  from public.dr_source_contracts where source_contract_id=ids[i];
 end loop;
 for s in select source_contract_id,metric_code from public.dr_source_contracts where provider='US Treasury' and access_method='TREASURY_STATIC_XML_GET' and storage_status='APPROVED' and metric_code in ('UST_3M','UST_2Y','UST_10Y','UST_30Y','UST_REAL_10Y') loop
  r:=public.dr_ingest_treasury_static_v01(run,s.source_contract_id,case when s.metric_code='UST_REAL_10Y' then real_y.content else nom.content end,case when s.metric_code='UST_REAL_10Y' then rt else nt end);
  insert into public.dr_ingestion_occurrences(run_id,metric_code,scope_key,variant_key,period_key,attempt,status,retrieved_at,watermark,readback_ids,error_detail)
  values(run,s.metric_code,'US',case when s.metric_code='UST_REAL_10Y' then 'REAL_PAR_STATIC' else 'NOMINAL_PAR_STATIC' end,'STATIC_XML',1,'WRITTEN_PARTIAL_PIT',case when s.metric_code='UST_REAL_10Y' then rt else nt end,r->>'sha256',r->'raw_ids',(r-'raw_ids')::text);
 end loop;
 r:=public.dr_ingest_fed_g17_revision_v01(run,sc.source_contract_id,fed.content,rss.content,ft);
 insert into public.dr_ingestion_occurrences(run_id,metric_code,scope_key,variant_key,period_key,attempt,status,retrieved_at,watermark,readback_ids,error_detail)
 values(run,'FED_INDUSTRIAL_PRODUCTION','US','SA_2022_100','2026-01..2026-10',1,'WRITTEN_VERIFIED',ft,r->>'sha256',r->'raw_ids',(r-'raw_ids')::text);
 -- Caller must separately snapshot approved calendar expectations before invoking L2.
end $$;
drop extension http;
drop schema dr_test_net;
commit;
