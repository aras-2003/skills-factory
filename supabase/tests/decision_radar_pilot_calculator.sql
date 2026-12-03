-- Run only against an isolated database after both pilot migrations.
-- All calculator inputs below are synthetic fixtures; no market observation or portfolio record is inserted.
begin;
do $$
declare gates jsonb:='{"pit_verified":true,"scope_verified":true,"profile_verified":true,"universe_verified":true,"consensus_verified":true,"valuation_profile_verified":true,"policy_thesis_verified":true,"portfolio_policy_verified":true}';
 r jsonb; rec record;
begin
 if public.dr_normalize_v01(53,array[40,45,50,55,60]::numeric[])<>65 then raise exception 'PMI interpolation'; end if;
 if public.dr_normalize_v01(35,array[40,45,50,55,60]::numeric[])<>0 then raise exception 'low clamp'; end if;
 if public.dr_normalize_v01(65,array[40,45,50,55,60]::numeric[])<>100 then raise exception 'high clamp'; end if;
 if public.dr_percentile_v01(2,array[1,2,2,3]::numeric[],4)<>50 then raise exception 'percentile tie'; end if;
 if public.dr_percentile_v01(2,array[1,2,2,3]::numeric[],5) is not null then raise exception 'short history'; end if;
 for rec in select * from (values
 ('DR02','{"SAHM":0.35,"PAYROLLS_3M_AVG":100,"CLAIMS_MA4_VS_MIN52W":20,"ISM_MANUFACTURING":50,"NEW_ORDERS_DELTA_3M":0,"CORE_PCE_TARGET_DISTANCE":1,"IP_3M_ANNUALIZED":0,"REAL_GDP_QOQ_SAAR":1}'::jsonb),
 ('DR03','{"UST_REAL_10Y":1,"RESERVES_13W_CHANGE":0,"NFCI":0,"FLOW_PERCENTILE":50}'::jsonb),
 ('DR04','{"SP500_BREADTH_MA200":50,"SP500_BREADTH_MA50":50,"SP500_DISTANCE_MA200":0,"EW_MINUS_CW_RS60":0}'::jsonb),
 ('DR05','{"SECTOR_RS20":0,"SECTOR_RS60":0,"SECTOR_RS20_ACCEL":0,"SECTOR_BREADTH_MA50":50,"SECTOR_EPS_ACCEL_PCT":50}'::jsonb),
 ('DR06','{"REVENUE_YOY":10,"REVENUE_YOY_DELTA":0,"EPS_TTM_YOY":10,"EBIT_MARGIN_TTM_DELTA":0,"FCF_MARGIN":10,"OCF_NET_INCOME":1,"BOOK_TO_BILL":1,"BACKLOG_PERCENTILE":50}'::jsonb),
 ('DR07','{"CONSENSUS_EPS_REV30":0,"CONSENSUS_REVENUE_REV30":0,"GUIDANCE_MID_REV":0,"EPS_SURPRISE":0}'::jsonb),
 ('DR08','{"PE_PERCENTILE":50,"PE_PEER_SIGNED_PREMIUM":0,"FCF_YIELD":5,"PEG_PERCENTILE":50,"VALUATION_ASYMMETRY":1}'::jsonb),
 ('DR09_ENTRY','{"DISTANCE_MA50":0,"MA50_CHANGE20":0,"RS20":0,"SIGNED_RVOL20":0,"MSS_IMPROVEMENT_7D":0,"DR06_ISSUER":50,"DR07_ISSUER":50}'::jsonb),
 ('DR09_EXIT','{"DISTANCE_MA50":0,"MA50_CHANGE20":0,"DR06_ISSUER":50,"DR07_ISSUER":50,"MSS_TODAY":50}'::jsonb),
 ('DR10','{"ISSUER_LIMIT_RATIO":0.75,"SECTOR_LIMIT_RATIO":0.75,"FUNDAMENTAL_RISK_WEIGHT_PCT":50,"DRAWDOWN_PERCENTILE":50,"DOWNSIDE_VOL_PERCENTILE":50,"CASH_SHORTFALL_RATIO":0.75}'::jsonb)
 ) as x(code,inputs) loop
  r:=public.dr_score_v01(rec.code,rec.inputs,gates);
  if r->>'status' is distinct from 'FULL_PILOT' or (r->>'value')::numeric is distinct from 50::numeric or (r->>'coverage')::numeric is distinct from 1::numeric then raise exception 'neutral fixture failed: % %',rec.code,r; end if;
  r:=public.dr_score_v01(rec.code,rec.inputs,'{}'::jsonb);
  if r->>'status' is distinct from 'DATA_GAP' or r->>'value' is not null then raise exception 'unverified gate leaked score: % %',rec.code,r; end if;
  r:=public.dr_score_v01(rec.code,'{}'::jsonb,gates);
  if r->>'value' is not null or r->>'status' is distinct from 'DATA_GAP' then raise exception 'missing input leaked score: % %',rec.code,r; end if;
 end loop;
 r:=public.dr_score_v01('DR03','{"UST_REAL_10Y":1,"RESERVES_13W_CHANGE":0,"NFCI":0}'::jsonb,gates);
 if (r->>'coverage')::numeric<>0.8 or (r->>'lower_bound')::numeric<>40 or (r->>'upper_bound')::numeric<>60 or r->>'value' is not null then raise exception 'missing flow bounds: %',r; end if;
 r:=public.dr_score_v01('DR03','{"UST_REAL_10Y":3,"RESERVES_13W_CHANGE":-10,"NFCI":1}'::jsonb,gates);
 -- 0..20 spans the boundary; cannot claim provisional favorable or unfavorable band.
 if r->>'status' is distinct from 'DATA_GAP' then raise exception 'boundary gate: %',r; end if;
 r:=public.dr_score_v01('DR09_EXIT','{"DISTANCE_MA50":5,"MA50_CHANGE20":2,"DR06_ISSUER":80,"DR07_ISSUER":80,"MSS_TODAY":90}'::jsonb,gates);
 if (r->>'value')::numeric is distinct from 90::numeric then raise exception 'max exit risk: %',r; end if;
 r:=public.dr_score_v01('DR09_EXIT','{"DISTANCE_MA50":5,"MA50_CHANGE20":2,"DR06_ISSUER":80,"DR07_ISSUER":80}'::jsonb,gates);
 if r->>'value' is not null then raise exception 'missing MSS must not produce exit'; end if;
 r:=public.dr_score_v01('DR01','{}'::jsonb,gates);
 if r->>'status' is distinct from 'USE_CANONICAL_MSS' then raise exception 'MSS replacement'; end if;
 if public.dr_scope_median_v01(array[10,20,30,40]::numeric[],5,0.8,true) is distinct from 25::numeric then raise exception 'scope median'; end if;
 if public.dr_scope_median_v01(array[10,20,30,40]::numeric[],5,null,true) is not null then raise exception 'missing weights'; end if;
 if (select count(*) from public.dr_metric_catalog where layer='L0')<>88 then raise exception 'raw catalog incomplete'; end if;
 if (select count(*) from public.dr_metric_catalog where layer='L1')<>67 then raise exception 'technical catalog incomplete'; end if;
 if exists(select 1 from public.dr_source_contracts where storage_status='APPROVED') then raise exception 'unexpected source approval in empty pilot'; end if;
end $$;
rollback;
