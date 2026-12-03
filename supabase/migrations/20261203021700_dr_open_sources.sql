begin;
insert into public.dr_metric_catalog(metric_code,layer,scope_kind,unit,cadence,source_hint,required_for,dependency_codes) values
('CENSUS_M3_SHIPMENTS','L0','GLOBAL','currency','MONTHLY','Census M3 official seasonally adjusted historical workbook','DR02_OPEN',''),
('CENSUS_M3_ORDERS','L0','GLOBAL','currency','MONTHLY','Census M3 official seasonally adjusted historical workbook','DR02_OPEN',''),
('DOL_CLAIMS_MA4','L0','GLOBAL','persons','WEEKLY','DOL official weekly report, initial claims SA 4-week MA','DR02_OPEN',''),
('TIC_US_EQUITY_NET_SALES','L0','GLOBAL','currency','MONTHLY','Treasury SLT table 1 Grand Total, US corporate equity net sales to foreign residents','DR03_OPEN',''),
('TIC_US_EQUITY_HOLDINGS','L0','GLOBAL','currency','MONTHLY','Treasury SLT table 1 Grand Total, foreign holdings US corporate equity','DR03_OPEN',''),
('DOL_CLAIMS_MA4_YOY','L1','GLOBAL','percent','WEEKLY','Same-vintage comparable week year over year','DR02_OPEN','DOL_CLAIMS_MA4'),
('M3_DURABLE_SHIPMENTS_BREADTH','L1','GLOBAL','score','MONTHLY','10 nonoverlapping durable industry groups: 3m average vs previous 3m','DR02_OPEN','CENSUS_M3_SHIPMENTS'),
('M3_ORDERS_GROWTH_3M','L1','GLOBAL','percent','MONTHLY','Total manufacturing orders, 3m mean vs previous 3m','DR02_OPEN','CENSUS_M3_ORDERS'),
('TIC_EQUITY_FLOW_PERCENTILE','L1','GLOBAL','score','MONTHLY','3m foreign net US equity purchases / holdings at start, percentile in consistent SLT era','DR03_OPEN','TIC_US_EQUITY_NET_SALES,TIC_US_EQUITY_HOLDINGS');

-- Reviewed-source receipt loader. Does not grant rights or assert historical publication.
-- Each call is tied to an exact allowlisted series/URL, explicit snapshot period and payload hash.
create function public.dr_ingest_open_rows_v02(p_run text,p_source bigint,p_rows jsonb,p_sha text,p_retrieved timestamptz,p_release text)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; j jsonb; d date; e date; val numeric; unit_code text; cur text; var text; rid bigint; ids bigint[]:='{}'; seen date[]:='{}'; prev public.dr_raw_observations%rowtype; expected int; url text; cadence text; pub timestamptz; factor numeric:=1; start_d date; latest date;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'source approval'; end if;
 if s.provider='Census' and s.access_method='CENSUS_M3_XLSX_FULL_SNAPSHOT' and s.metric_code='CENSUS_M3_SHIPMENTS' and s.series_code in ('AMTMVS','A21SVS','A27SVS','A31SVS','A32SVS','A33SVS','A34SVS','A35SVS','A36SVS','A37SVS','A39SVS') and s.source_url='https://www.census.gov/manufacturing/m3/prel/historical_data/histshts/naics/naicsvsp.xlsx' then
 expected:=69; start_d:='2021-01-01'; latest:='2026-09-30'; unit_code:='currency'; cur:='USD'; cadence:='MONTHLY'; factor:=1000000; var:=s.series_code;
 elsif s.provider='Census' and s.access_method='CENSUS_M3_XLSX_FULL_SNAPSHOT' and s.metric_code='CENSUS_M3_ORDERS' and s.series_code='AMTMNO' and s.source_url='https://www.census.gov/manufacturing/m3/prel/historical_data/histshts/naics/naicsnop.xlsx' then
 expected:=69; start_d:='2021-01-01'; latest:='2026-09-30'; unit_code:='currency'; cur:='USD'; cadence:='MONTHLY'; factor:=1000000; var:=s.series_code;
 elsif s.provider='US Treasury' and s.access_method='TREASURY_TIC_SLT1_TSV' and ((s.metric_code='TIC_US_EQUITY_NET_SALES' and s.series_code='for_lt_eqty_net') or (s.metric_code='TIC_US_EQUITY_HOLDINGS' and s.series_code='for_lt_eqty_pos')) and s.source_url='https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents/slt_table1.txt' then
 expected:=44; start_d:='2023-02-01'; latest:='2026-09-30'; unit_code:='currency'; cur:='USD'; cadence:='MONTHLY'; factor:=1000000; var:='SLT_GRAND_TOTAL_99996';
 elsif s.provider='DOL' and s.access_method='DOL_DATED_REPORT_MANUAL_REVIEW' and s.metric_code='DOL_CLAIMS_MA4' and s.series_code='INITIAL_CLAIMS_SA_MA4' and s.source_url='https://oui.doleta.gov/press/2026/112526.pdf' then
 expected:=2; start_d:='2025-11-22'; latest:='2026-11-21'; unit_code:='persons'; cur:=null; cadence:='WEEKLY'; var:='SA_MA4'; pub:='2026-11-25 08:30:00-05'::timestamptz;
 else raise exception 'unreviewed source profile'; end if;
 if jsonb_typeof(p_rows) is distinct from 'array' or jsonb_array_length(p_rows)<>expected or nullif(p_release,'') is null then raise exception 'unexpected source coverage'; end if;
 if cadence='MONTHLY' and coalesce(p_sha,'')!~'^[a-f0-9]{64}$' then raise exception 'payload digest required'; end if;
 if pub>p_retrieved then raise exception 'publication after retrieval'; end if;
 for j in select value from jsonb_array_elements(p_rows) loop
  d:=(j->>'period')::date; val:=(j->>'value')::numeric*factor;
  if d is null or val is null or d=any(seen) or d<start_d then raise exception 'missing or duplicated source period'; end if;
  if cadence='MONTHLY' then
   if d<>date_trunc('month',d::timestamp)::date then raise exception 'month start expected'; end if;
   e:=(d+interval '1 month - 1 day')::date;
  else
   e:=d; d:=e-6;
   if e not in ('2025-11-22','2026-11-21') then raise exception 'wrong comparable claims week'; end if;
  end if;
  if e>latest or e>(p_retrieved at time zone 'UTC')::date or (s.metric_code<>'TIC_US_EQUITY_NET_SALES' and val<=0) or abs(val)>100000000000000 then raise exception 'value/date QA'; end if;
  seen:=array_append(seen,case when cadence='MONTHLY' then d else e end);
  select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key=var and period_end=e order by revision desc limit 1;
  if found and prev.release_id=p_release and prev.value=val and prev.payload_sha256 is not distinct from p_sha then rid:=prev.raw_id;
  else
   if found and prev.release_id=p_release then raise exception 'conflicting same-vintage value'; end if;
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,currency,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values(s.metric_code,'GLOBAL','US',var,d,e,p_source,coalesce(prev.revision,0)+1,val,unit_code,cur,p_release,pub,p_retrieved,s.source_url,p_sha,'VERIFIED',
   jsonb_build_object('availability_basis',case when pub is null then 'OBSERVED_AT' else 'DATED_RELEASE' end,'series_code',s.series_code,'source_scale',factor,'profile','DR-0.2-OPEN-PILOT','source_locator',j->>'locator','reviewed_source_period_end',latest))
   returning raw_id into rid;
  end if;
  ids:=array_append(ids,rid);
 end loop;
 if cardinality(ids)<>expected or (select max(period_end) from public.dr_raw_observations where raw_id=any(ids))<>latest then raise exception 'source coverage mismatch'; end if;
 return jsonb_build_object('raw_ids',ids,'count',expected,'variant',var,'period_end',latest,'sha256',p_sha,'available_at',p_retrieved);
end $$;
revoke execute on function public.dr_ingest_open_rows_v02(text,bigint,jsonb,text,timestamptz,text) from public,anon,authenticated;
commit;