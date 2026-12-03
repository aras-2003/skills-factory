-- ISOLATED TEST ONLY; synthetic fixtures rolled back.
begin;
do $$
declare src bigint; d date:=(now() at time zone 'UTC')::date; u text; r record; a uuid; b uuid; inst uuid; p uuid; c uuid;
begin
 insert into public.market_source_candidates(indicator_code,provider,source_url,access_cost_pln,access_type,automation_status,methodology_quality,automation_quality,restriction_note,checked_on)
 values('UST_10Y_3M','US Treasury official XML','https://home.treasury.gov/treasury-daily-interest-rate-xml-feed',0,'OPEN_DATA','APPROVED',10,10,'synthetic test only',d-40) returning candidate_id into src;
 u:='https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value_month=';
 insert into public.market_observations(indicator_code,observation_date,observed_value,source_provider,source_url,source_series_code,published_at,retrieved_at,quality_status,metadata)
 values('UST_10Y_3M',d-30,0.5,'US Treasury official XML',u||to_char(d-30,'YYYYMM'),'TREASURY_PAR_YIELD_10Y_MINUS_3M',now()-interval '30 days',now()-interval '29 days','VERIFIED',jsonb_build_object('source_candidate_id',src,'method','TREASURY_XML_MONTH_GET'));
 select * into r from public.market_mss_preview_v1;
 if r.coverage<>0 or r.conditional_score is not null then raise exception 'stale accepted'; end if;
 insert into public.market_observations(indicator_code,observation_date,observed_value,source_provider,source_url,source_series_code,published_at,retrieved_at,quality_status,metadata)
 values('UST_10Y_3M',d,0.5,'US Treasury official XML',u||to_char(d,'YYYYMM'),'TREASURY_PAR_YIELD_10Y_MINUS_3M',now()-interval '2 hours',now()-interval '1 hour','VERIFIED',jsonb_build_object('source_candidate_id',src,'method','TREASURY_XML_MONTH_GET'));
 select * into r from public.market_mss_preview_v1;
 if r.coverage<>0.05 or r.conditional_score is not null then raise exception 'fresh approval not counted or undercoverage score leaked: %',r; end if;
 insert into public.market_observations(indicator_code,observation_date,observed_value,source_provider,source_url,source_series_code,published_at,retrieved_at,revision_number,quality_status,metadata)
 values('UST_10Y_3M',d,0.6,'US Treasury official XML',u||to_char(d,'YYYYMM'),'TREASURY_PAR_YIELD_10Y_MINUS_3M',null,now(),2,'VERIFIED',jsonb_build_object('source_candidate_id',src,'method','TREASURY_XML_MONTH_GET'));
 select * into r from public.market_mss_preview_v1;
 if r.coverage<>0 then raise exception 'unknown latest vintage publication time leaked'; end if;
 insert into public.accounts(provider) values('TEST_ACCOUNT_A') returning account_id into a;
 insert into public.accounts(provider) values('TEST_ACCOUNT_B') returning account_id into b;
 insert into public.instruments(name,ticker) values('TEST_FIXTURE','TEST_ONLY') returning instrument_id into inst;
 insert into public.portfolio_snapshots(as_of_date) values(now()-interval '1 day') returning snapshot_id into p;
 insert into public.position_snapshots(snapshot_id,account_id,instrument_id,market_value,portfolio_weight,currency) values(p,a,inst,100,null,'PLN');
 select * into r from public.portfolio_position_changes where instrument_id=inst;
 if r.observed_state is distinct from 'DATA_GAP' then raise exception 'missing prior snapshot treated as new'; end if;
 insert into public.portfolio_snapshots(as_of_date) values(now()) returning snapshot_id into c;
 insert into public.position_snapshots(snapshot_id,account_id,instrument_id,market_value,portfolio_weight,currency) values(c,a,inst,110,null,'PLN'),(c,b,inst,50,null,'USD');
 select * into r from public.portfolio_position_changes where instrument_id=inst;
 if r.market_value_change is not null or r.current_market_value is not null or r.weight_change is not null or r.observed_state is distinct from 'DATA_GAP' then raise exception 'NULL/currency regression: %',r; end if;
 delete from public.position_snapshots where snapshot_id=c and account_id=b;
 update public.position_snapshots set portfolio_weight=0.1 where snapshot_id=p and instrument_id=inst;
 update public.position_snapshots set portfolio_weight=0.11 where snapshot_id=c and instrument_id=inst;
 select * into r from public.portfolio_position_changes where instrument_id=inst;
 if r.market_value_change is distinct from 10::numeric or r.weight_change is distinct from 0.01::numeric or r.observed_state is distinct from 'WEIGHT_UP' then raise exception 'valid comparison broken: %',r; end if;
end $$;
rollback;
