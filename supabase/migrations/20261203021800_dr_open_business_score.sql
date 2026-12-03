begin;
-- DR-0.2 is a separate, live-observed pilot. No production or historical PIT activation.
create or replace function public.dr_open_rows_v02(p_run text,p_source_run text,p_metric text,p_variant text,p_scope text,p_count integer,p_last date)
returns setof public.dr_raw_observations language plpgsql stable security invoker set search_path='' as $$
declare ts timestamptz; rr public.dr_raw_observations[]; n int; nd int; latest date; oc int;
begin
 select as_of into strict ts from public.dr_ingestion_runs where run_id=p_run;
 select count(*) into oc from public.dr_ingestion_occurrences where run_id=p_source_run and metric_code=p_metric and variant_key=p_variant and scope_key=p_scope and status in ('WRITTEN_VERIFIED','WRITTEN_VERIFIED_LIVE') and retrieved_at<=ts and retrieved_at>=ts-interval '1 day';
 if oc<>1 then raise exception 'missing or ambiguous receipt: % %',p_metric,p_variant; end if;
 select array_agg(r order by r.period_end),count(*),count(distinct r.period_end),max(r.period_end) into rr,n,nd,latest
 from public.dr_ingestion_occurrences o cross join lateral jsonb_array_elements_text(o.readback_ids) a(id)
 join public.dr_raw_observations r on r.raw_id=a.id::bigint
 join public.dr_source_contracts s on s.source_contract_id=r.source_contract_id
 where o.run_id=p_source_run and o.metric_code=p_metric and o.variant_key=p_variant and o.scope_key=p_scope
 and o.status in ('WRITTEN_VERIFIED','WRITTEN_VERIFIED_LIVE') and r.metric_code=p_metric and r.variant_key=p_variant and r.scope_key=p_scope
 and r.quality='VERIFIED' and r.retrieved_at<=ts and r.retrieved_at>=ts-interval '1 day'
 and s.metric_code=r.metric_code and s.storage_status='APPROVED' and s.approved_at<=r.retrieved_at and (s.valid_until is null or s.valid_until>=ts)
 and (r.published_at is null or r.published_at<=ts);
 if n<>p_count or nd<>p_count or latest is distinct from p_last then raise exception 'invalid source coverage: % % count % dates % latest %',p_metric,p_variant,n,nd,latest; end if;
 return query select (v).* from unnest(rr) v;
end $$;

create or replace function public.dr_open_tech_v02(p_run text,p_code text,p_scope text,p_value numeric,p_ids bigint[])
returns bigint language plpgsql security invoker set search_path='' as $$
declare ts timestamptz; av timestamptz; n int; unit_code text; fp text; tid bigint;
begin
 select as_of into strict ts from public.dr_ingestion_runs where run_id=p_run;
 select unit into strict unit_code from public.dr_metric_catalog where metric_code=p_code and layer='L1' and scope_kind='GLOBAL' and legacy_indicator_code is null;
 if p_code not in ('DOL_CLAIMS_MA4_YOY','M3_DURABLE_SHIPMENTS_BREADTH','M3_ORDERS_GROWTH_3M','TIC_EQUITY_FLOW_PERCENTILE','OFR_FSI_EASE_PERCENTILE') or p_value is null or cardinality(p_ids)<1 then raise exception 'invalid open metric'; end if;
 select count(*),max(r.retrieved_at) into n,av from public.dr_raw_observations r join public.dr_source_contracts s on s.source_contract_id=r.source_contract_id
 where r.raw_id=any(p_ids) and r.quality='VERIFIED' and r.retrieved_at<=ts and r.retrieved_at>=ts-interval '1 day' and s.storage_status='APPROVED' and s.approved_at<=r.retrieved_at and (s.valid_until is null or s.valid_until>=ts);
 if n<>cardinality(p_ids) then raise exception 'lineage unavailable'; end if;
 fp:=md5(p_code||'|'||p_value::text||'|'||array_to_string(p_ids,','));
 insert into public.dr_technical_observations(metric_code,scope_kind,scope_key,variant_key,as_of,available_at,method_version,value,unit,quality,input_fingerprint)
 values(p_code,'GLOBAL',p_scope,'MACRO_OPEN',ts,av,'DR-L1-0.2-OPEN-PILOT',p_value,unit_code,'VERIFIED',fp)
 on conflict(metric_code,scope_key,variant_key,as_of,method_version,input_fingerprint) do nothing returning tech_id into tid;
 if tid is null then select tech_id into strict tid from public.dr_technical_observations where metric_code=p_code and scope_key=p_scope and variant_key='MACRO_OPEN' and as_of=ts and method_version='DR-L1-0.2-OPEN-PILOT' and input_fingerprint=fp; end if;
 insert into public.dr_technical_lineage(tech_id,raw_id) select tid,unnest(p_ids) on conflict do nothing;
 return tid;
end $$;

create or replace function public.dr_run_open_v02(p_run text,p_m3_run text,p_dol_run text,p_tic_run text,p_ofr_run text)
returns jsonb language plpgsql security invoker set search_path='' as $$
declare ts timestamptz; a public.dr_business_results%rowtype; b public.dr_business_results%rowtype;
 x jsonb; y jsonb; d jsonb; c jsonb; items jsonb; v numeric[]; h numeric[]; f numeric[]; hist numeric[]; ids bigint[]; hids bigint[]; fids bigint[]; allids bigint[]:='{}';
 code text; i int; growth numeric; current numeric; refscore numeric; breadth numeric:=0; claim numeric; orders numeric; order_score numeric; flow_ratio numeric; flow_score numeric; ofr_value numeric; ofr_score numeric;
 claim_id bigint; breadth_id bigint; order_id bigint; flow_id bigint; ofr_id bigint; out2 bigint; out3 bigint; total numeric; fingerprint text; components2 jsonb; components3 jsonb; old2 bigint; old3 bigint;
begin
 select as_of into strict ts from public.dr_ingestion_runs where run_id=p_run;
 -- Explicit reviewed-vintage gate, not a generic future-release calendar.
 if ts<'2026-12-03 00:00+00'::timestamptz or ts>='2026-12-03 13:30+00'::timestamptz then raise exception 'reviewed 2026-12-03 pre-release pilot expired; refresh source/calendar profile'; end if;
 if exists(select 1 from public.dr_business_results where run_id=p_run and model_version='DR-0.2-OPEN-PILOT') then
  if (select count(*) from public.dr_business_results where run_id=p_run and model_version='DR-0.2-OPEN-PILOT')<>2 then raise exception 'incomplete prior run'; end if;
  return (select jsonb_agg(jsonb_build_object('result_id',result_id,'indicator',indicator_code,'value',value,'coverage',coverage,'status',status) order by indicator_code) from public.dr_business_results where run_id=p_run and model_version='DR-0.2-OPEN-PILOT');
 end if;
 perform public.dr_run_dr02_v01(p_run);
 perform public.dr_run_dr03_v01(p_run);
 select * into strict a from public.dr_business_results where run_id=p_run and indicator_code='DR02' and model_version='DR-0.1';
 select * into strict b from public.dr_business_results where run_id=p_run and indicator_code='DR03' and model_version='DR-0.1';
 x:=a.component_detail->'resolved_inputs'; y:=b.component_detail->'resolved_inputs';
 if not (x ?& array['SAHM','PAYROLLS_3M_AVG','CORE_PCE_TARGET_DISTANCE','IP_3M_ANNUALIZED','REAL_GDP_QOQ_SAAR']) or not (y ?& array['UST_REAL_10Y','RESERVES_13W_CHANGE']) then raise exception 'baseline missing'; end if;
 -- Same-release year-over-year claims, no fabricated 52-week history.
 select array_agg(value order by period_end),array_agg(raw_id order by period_end) into v,ids from public.dr_open_rows_v02(p_run,p_dol_run,'DOL_CLAIMS_MA4','SA_MA4','US',2,'2026-11-21');
 if v[1]<=0 then raise exception 'claims denominator'; end if;
 claim:=100*(v[2]/v[1]-1); claim_id:=public.dr_open_tech_v02(p_run,'DOL_CLAIMS_MA4_YOY','US',claim,ids);
 -- Fixed 10 disjoint durable industry groups; no double counting of subgroups.
 foreach code in array array['A21SVS','A27SVS','A31SVS','A32SVS','A33SVS','A34SVS','A35SVS','A36SVS','A37SVS','A39SVS'] loop
  select array_agg(value order by period_end),array_agg(raw_id order by period_end) into v,ids from public.dr_open_rows_v02(p_run,p_m3_run,'CENSUS_M3_SHIPMENTS',code,'US',69,'2026-09-30');
  growth:=public.dr_complete_sum_v01(v[67:69],3)-public.dr_complete_sum_v01(v[64:66],3);
  if growth is null then raise exception 'shipment gap'; end if;
  breadth:=breadth+case when growth>0 then 10 when growth=0 then 5 else 0 end;
  allids:=allids||ids[64:69];
 end loop;
 breadth_id:=public.dr_open_tech_v02(p_run,'M3_DURABLE_SHIPMENTS_BREADTH','US',breadth,allids);
 -- Total nominal orders: sign-preserving, historically scaled magnitude, 63 prior 3m comparisons.
 select array_agg(value order by period_end),array_agg(raw_id order by period_end) into v,ids from public.dr_open_rows_v02(p_run,p_m3_run,'CENSUS_M3_ORDERS','AMTMNO','US',69,'2026-09-30');
 hist:='{}'; for i in 6..68 loop
  growth:=public.dr_growth_v01(public.dr_complete_sum_v01(v[i-2:i],3),public.dr_complete_sum_v01(v[i-5:i-3],3)); if growth is null then raise exception 'orders history gap'; end if; hist:=array_append(hist,abs(growth));
 end loop;
 orders:=public.dr_growth_v01(public.dr_complete_sum_v01(v[67:69],3),public.dr_complete_sum_v01(v[64:66],3));
 order_score:=50+sign(orders)*public.dr_percentile_v01(abs(orders),hist,60)/2;
 order_id:=public.dr_open_tech_v02(p_run,'M3_ORDERS_GROWTH_3M','US',orders,ids);
 -- OFR published global financial stress, not US-only NFCI.
 select array_agg(value order by period_end),array_agg(raw_id order by period_end) into v,ids from public.dr_open_rows_v02(p_run,p_ofr_run,'OFR_FSI_GLOBAL','PUBLISHED_SNAPSHOT','GLOBAL',1300,'2026-11-30');
 ofr_value:=v[1300]; ofr_score:=100-public.dr_percentile_v01(ofr_value,v[1:1299],1000);
 ofr_id:=public.dr_open_tech_v02(p_run,'OFR_FSI_EASE_PERCENTILE','GLOBAL',ofr_score,ids);
 -- Same universe cross-border equity net purchases / beginning holdings.
 select array_agg(value order by period_end),array_agg(raw_id order by period_end) into h,hids from public.dr_open_rows_v02(p_run,p_tic_run,'TIC_US_EQUITY_HOLDINGS','SLT_GRAND_TOTAL_99996','US',44,'2026-09-30');
 select array_agg(value order by period_end),array_agg(raw_id order by period_end) into f,fids from public.dr_open_rows_v02(p_run,p_tic_run,'TIC_US_EQUITY_NET_SALES','SLT_GRAND_TOTAL_99996','US',44,'2026-09-30');
 hist:='{}'; for i in 4..43 loop
  if h[i-3]<=0 then raise exception 'invalid TIC denominator'; end if;
  hist:=array_append(hist,100*public.dr_complete_sum_v01(f[i-2:i],3)/h[i-3]);
 end loop;
 if h[41]<=0 then raise exception 'invalid TIC denominator'; end if;
 flow_ratio:=100*public.dr_complete_sum_v01(f[42:44],3)/h[41]; flow_score:=public.dr_percentile_v01(flow_ratio,hist,36);
 flow_id:=public.dr_open_tech_v02(p_run,'TIC_EQUITY_FLOW_PERCENTILE','US',flow_score,hids||fids);
 -- Equal subcomponent weights inside unchanged business domains. Higher is more supportive.
 components2:=jsonb_build_array(
 jsonb_build_object('code','SAHM','group','LABOR','weight',0.10,'value',(x->>'SAHM')::numeric,'score',100-public.dr_normalize_v01((x->>'SAHM')::numeric,array[0,0.2,0.35,0.5,0.8]::numeric[]),'substitute',false),
 jsonb_build_object('code','PAYROLLS_3M_AVG','group','LABOR','weight',0.10,'value',(x->>'PAYROLLS_3M_AVG')::numeric,'score',public.dr_normalize_v01((x->>'PAYROLLS_3M_AVG')::numeric,array[-100,0,100,200,300]::numeric[]),'substitute',false),
 jsonb_build_object('code','DOL_CLAIMS_MA4_YOY','group','LABOR','weight',0.10,'value',claim,'score',100-public.dr_normalize_v01(claim,array[-20,-10,0,10,20]::numeric[]),'substitute',true,'replaces','CLAIMS_MA4_VS_MIN52W','tech_id',claim_id),
 jsonb_build_object('code','M3_DURABLE_SHIPMENTS_BREADTH','group','DEMAND','weight',0.15,'value',breadth,'score',breadth,'substitute',true,'replaces','ISM_MANUFACTURING','tech_id',breadth_id),
 jsonb_build_object('code','M3_ORDERS_GROWTH_3M','group','DEMAND','weight',0.15,'value',orders,'score',order_score,'substitute',true,'replaces','NEW_ORDERS_DELTA_3M','tech_id',order_id,'reference_n',63),
 jsonb_build_object('code','CORE_PCE_TARGET_DISTANCE','group','INFLATION','weight',0.20,'value',(x->>'CORE_PCE_TARGET_DISTANCE')::numeric,'score',100-public.dr_normalize_v01((x->>'CORE_PCE_TARGET_DISTANCE')::numeric,array[0,0.5,1,2,4]::numeric[]),'substitute',false),
 jsonb_build_object('code','IP_3M_ANNUALIZED','group','OUTPUT','weight',0.10,'value',(x->>'IP_3M_ANNUALIZED')::numeric,'score',public.dr_normalize_v01((x->>'IP_3M_ANNUALIZED')::numeric,array[-6,-2,0,2,6]::numeric[]),'substitute',false),
 jsonb_build_object('code','REAL_GDP_QOQ_SAAR','group','OUTPUT','weight',0.10,'value',(x->>'REAL_GDP_QOQ_SAAR')::numeric,'score',public.dr_normalize_v01((x->>'REAL_GDP_QOQ_SAAR')::numeric,array[-3,0,1,3,5]::numeric[]),'substitute',false));
 components3:=jsonb_build_array(
 jsonb_build_object('code','UST_REAL_10Y','group','REAL_YIELD','weight',0.30,'value',(y->>'UST_REAL_10Y')::numeric,'score',100-public.dr_normalize_v01((y->>'UST_REAL_10Y')::numeric,array[-1,0,1,2,3]::numeric[]),'substitute',false),
 jsonb_build_object('code','RESERVES_13W_CHANGE','group','RESERVES','weight',0.25,'value',(y->>'RESERVES_13W_CHANGE')::numeric,'score',public.dr_normalize_v01((y->>'RESERVES_13W_CHANGE')::numeric,array[-10,-5,0,5,10]::numeric[]),'substitute',false),
 jsonb_build_object('code','OFR_FSI_EASE_PERCENTILE','group','FINANCIAL_CONDITIONS','weight',0.25,'value',ofr_value,'score',ofr_score,'substitute',true,'replaces','NFCI','tech_id',ofr_id,'reference_n',1299),
 jsonb_build_object('code','TIC_EQUITY_FLOW_PERCENTILE','group','FLOWS','weight',0.20,'value',flow_ratio,'score',flow_score,'substitute',true,'replaces','FLOW_PERCENTILE','tech_id',flow_id,'reference_n',40));
 foreach code in array array['DR02','DR03'] loop
  items:=case when code='DR02' then components2 else components3 end;
  if exists(select 1 from jsonb_array_elements(items) z where jsonb_typeof(z->'score') is distinct from 'number' or (z->>'score')::numeric not between 0 and 100) then raise exception 'invalid component'; end if;
  if (select sum((z->>'weight')::numeric) from jsonb_array_elements(items) z)<>1 then raise exception 'invalid weights'; end if;
  select sum((z->>'weight')::numeric*(z->>'score')::numeric) into total from jsonb_array_elements(items) z;
  old2:=case when code='DR02' then a.result_id else b.result_id end;
  fingerprint:=md5(items::text||'|'||old2::text||'|'||p_m3_run||'|'||p_dol_run||'|'||p_tic_run||'|'||p_ofr_run);
  insert into public.dr_business_results(run_id,indicator_code,model_version,scope_kind,scope_key,variant_key,as_of,value,lower_bound,upper_bound,coverage,status,input_fingerprint,component_detail)
  values(p_run,code,'DR-0.2-OPEN-PILOT','GLOBAL','US','MACRO_OPEN',ts,total,total,total,1,'FULL_PILOT',fingerprint,
   jsonb_build_object('components',items,'baseline_result_id',old2,'validation_status','UNVALIDATED_PILOT','availability','LIVE_OBSERVED_ONLY_NO_HISTORICAL_PIT','action','NO_AUTOMATIC_ACTION','substitution_weight',case when code='DR02' then 0.40 else 0.45 end,'source_runs',jsonb_build_object('m3',p_m3_run,'dol',p_dol_run,'tic',p_tic_run,'ofr',p_ofr_run)))
  returning result_id into old3;
  insert into public.dr_business_lineage(result_id,tech_id) select old3,tech_id from public.dr_business_lineage where result_id=old2 on conflict do nothing;
  insert into public.dr_business_raw_lineage(result_id,raw_id) select old3,raw_id from public.dr_business_raw_lineage where result_id=old2 on conflict do nothing;
  insert into public.dr_business_lineage(result_id,tech_id) select old3,(z->>'tech_id')::bigint from jsonb_array_elements(items) z where z ? 'tech_id' on conflict do nothing;
 end loop;
 return (select jsonb_agg(jsonb_build_object('result_id',result_id,'indicator',indicator_code,'value',value,'coverage',coverage,'status',status,'detail',component_detail) order by indicator_code) from public.dr_business_results where run_id=p_run and model_version='DR-0.2-OPEN-PILOT');
end $$;
revoke all on function public.dr_open_rows_v02(text,text,text,text,text,integer,date),public.dr_open_tech_v02(text,text,text,numeric,bigint[]),public.dr_run_open_v02(text,text,text,text,text) from public,anon,authenticated,service_role;
commit;