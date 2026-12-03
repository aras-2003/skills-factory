-- Pure L2 pilot calculator: no database write; no source approval or claim of PIT validation.
-- Upstream must construct verified L1 inputs with matching scope, fiscal basis, lineage, freshness and rights.
-- A true gate in this pure function is NOT a source-validation receipt. Do not expose directly to scheduler until
-- integration independently verifies lineage, freshness, profile, universe and policy in SQL.
begin;
create function public.dr_normalize_v01(x numeric, anchors numeric[])
returns numeric language plpgsql immutable strict security invoker set search_path='' as $$
declare i int;
begin
 if array_length(anchors,1) is distinct from 5 then raise exception 'expected five anchors'; end if;
 for i in 1..4 loop
  if anchors[i] is null or anchors[i+1] is null or anchors[i]>=anchors[i+1] then raise exception 'anchors must increase'; end if;
 end loop;
 if x<=anchors[1] then return 0; end if;
 if x>=anchors[5] then return 100; end if;
 for i in 1..4 loop
  if x<=anchors[i+1] then return 25*(i-1)+25*(x-anchors[i])/(anchors[i+1]-anchors[i]); end if;
 end loop;
 return null;
end $$;
create function public.dr_percentile_v01(x numeric, history numeric[], min_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when min_n>0 and count(v)>=min_n then 100.0*(count(v) filter(where v<x)+0.5*count(v) filter(where v=x))/count(v) else null end
 from unnest(history) as h(v)
$$;
create function public.dr_score_v01(p_dr text,p_inputs jsonb,p_gates jsonb)
returns jsonb language plpgsql immutable security invoker set search_path='' as $$
declare defs jsonb; g jsonb; c jsonb; k text; mode text; val numeric; ns numeric; a numeric[];
 group_sum numeric; group_count int; group_ok boolean; critical_ok boolean:=true; cov numeric:=0; known numeric:=0; hi numeric;
 detail jsonb:='[]'; gs numeric; w numeric; status text; full_value numeric; trend numeric; fundamentals numeric; mss numeric;
 required_gate text;
begin
 if p_dr='DR01' then return jsonb_build_object('status','USE_CANONICAL_MSS','value',null); end if;
 if p_dr='DR09_EXIT' then
  -- Same trend/fundamental grouping as entry; all three domains required, no averaging away warnings.
  if not coalesce(p_gates @> '{"pit_verified":true,"scope_verified":true,"profile_verified":true,"policy_thesis_verified":true}',false) then
   return jsonb_build_object('status','DATA_GAP','value',null,'lower_bound',0,'upper_bound',100,'coverage',0); end if;
  if not coalesce(jsonb_typeof(p_inputs->'DISTANCE_MA50')='number' and jsonb_typeof(p_inputs->'MA50_CHANGE20')='number' and jsonb_typeof(p_inputs->'DR06_ISSUER')='number' and jsonb_typeof(p_inputs->'DR07_ISSUER')='number' and jsonb_typeof(p_inputs->'MSS_TODAY')='number',false) then
   return jsonb_build_object('status','DATA_GAP','value',null,'lower_bound',0,'upper_bound',100,'coverage',0); end if;
  trend:=(public.dr_normalize_v01((p_inputs->>'DISTANCE_MA50')::numeric,array[-10,-5,0,5,10]::numeric[])+public.dr_normalize_v01((p_inputs->>'MA50_CHANGE20')::numeric,array[-5,-2,0,2,5]::numeric[]))/2;
  fundamentals:=((p_inputs->>'DR06_ISSUER')::numeric+(p_inputs->>'DR07_ISSUER')::numeric)/2; mss:=(p_inputs->>'MSS_TODAY')::numeric;
  if (p_inputs->>'DR06_ISSUER')::numeric not between 0 and 100 or (p_inputs->>'DR07_ISSUER')::numeric not between 0 and 100 or mss not between 0 and 100 then
   return jsonb_build_object('status','DATA_GAP','value',null,'lower_bound',0,'upper_bound',100,'coverage',0); end if;
  full_value:=greatest(100-trend,100-fundamentals,mss);
  return jsonb_build_object('status','FULL_PILOT','value',full_value,'lower_bound',full_value,'upper_bound',full_value,'coverage',1,'components',jsonb_build_object('trend_risk',100-trend,'fundamental_risk',100-fundamentals,'mss',mss),'action','NO_AUTOMATIC_ACTION');
 end if;
 defs:=case p_dr
 when 'DR02' then '[{"name":"LABOR","w":0.3,"critical":true,"components":[["SAHM","INV",[0,0.2,0.35,0.5,0.8]],["PAYROLLS_3M_AVG","N",[-100,0,100,200,300]],["CLAIMS_MA4_VS_MIN52W","INV",[0,10,20,30,50]]]},{"name":"DEMAND","w":0.3,"critical":true,"components":[["ISM_MANUFACTURING","N",[40,45,50,55,60]],["NEW_ORDERS_DELTA_3M","N",[-6,-3,0,3,6]]]},{"name":"INFLATION","w":0.2,"critical":false,"components":[["CORE_PCE_TARGET_DISTANCE","INV",[0,0.5,1,2,4]]]},{"name":"OUTPUT","w":0.2,"critical":false,"components":[["IP_3M_ANNUALIZED","N",[-6,-2,0,2,6]],["REAL_GDP_QOQ_SAAR","N",[-3,0,1,3,5]]]}]'::jsonb
when 'DR03' then '[{"name":"REAL_YIELD","w":0.3,"critical":true,"components":[["UST_REAL_10Y","INV",[-1,0,1,2,3]]]},{"name":"RESERVES","w":0.25,"critical":true,"components":[["RESERVES_13W_CHANGE","N",[-10,-5,0,5,10]]]},{"name":"FINANCIAL_CONDITIONS","w":0.25,"critical":false,"components":[["NFCI","INV",[-1,-0.5,0,0.5,1]]]},{"name":"FLOWS","w":0.2,"critical":false,"components":[["FLOW_PERCENTILE","DIRECT",[]]]}]'::jsonb
when 'DR04' then '[{"name":"BREADTH200","w":0.35,"critical":true,"components":[["SP500_BREADTH_MA200","DIRECT",[]]]},{"name":"BREADTH50","w":0.25,"critical":true,"components":[["SP500_BREADTH_MA50","DIRECT",[]]]},{"name":"INDEX_TREND","w":0.25,"critical":true,"components":[["SP500_DISTANCE_MA200","N",[-15,-5,0,5,15]]]},{"name":"EQUAL_WEIGHT","w":0.15,"critical":false,"components":[["EW_MINUS_CW_RS60","N",[-10,-5,0,5,10]]]}]'::jsonb
when 'DR05' then '[{"name":"RS20","w":0.25,"critical":true,"components":[["SECTOR_RS20","N",[-10,-5,0,5,10]]]},{"name":"RS60","w":0.25,"critical":true,"components":[["SECTOR_RS60","N",[-15,-5,0,5,15]]]},{"name":"ACCEL","w":0.2,"critical":false,"components":[["SECTOR_RS20_ACCEL","N",[-6,-3,0,3,6]]]},{"name":"BREADTH","w":0.15,"critical":false,"components":[["SECTOR_BREADTH_MA50","DIRECT",[]]]},{"name":"EPS","w":0.15,"critical":false,"components":[["SECTOR_EPS_ACCEL_PCT","DIRECT",[]]]}]'::jsonb
when 'DR06' then '[{"name":"REVENUE","w":0.25,"critical":true,"components":[["REVENUE_YOY","N",[-20,0,10,20,40]],["REVENUE_YOY_DELTA","N",[-10,-5,0,5,10]]]},{"name":"EPS","w":0.2,"critical":false,"components":[["EPS_TTM_YOY","N",[-30,0,10,20,40]]]},{"name":"MARGIN","w":0.2,"critical":true,"components":[["EBIT_MARGIN_TTM_DELTA","N",[-5,-2,0,2,5]]]},{"name":"CASH","w":0.2,"critical":true,"components":[["FCF_MARGIN","N",[-10,0,10,20,30]],["OCF_NET_INCOME","N",[0.3,0.7,1,1.3,1.6]]]},{"name":"ORDERS","w":0.15,"critical":false,"components":[["BOOK_TO_BILL","N",[0.7,0.9,1,1.1,1.3]],["BACKLOG_PERCENTILE","DIRECT",[]]]}]'::jsonb
when 'DR07' then '[{"name":"EPS_REVISION","w":0.3,"critical":true,"components":[["CONSENSUS_EPS_REV30","N",[-10,-5,0,5,10]]]},{"name":"REVENUE_REVISION","w":0.2,"critical":true,"components":[["CONSENSUS_REVENUE_REV30","N",[-10,-5,0,5,10]]]},{"name":"GUIDANCE","w":0.3,"critical":false,"components":[["GUIDANCE_MID_REV","N",[-6,-3,0,3,6]]]},{"name":"SURPRISE","w":0.2,"critical":true,"components":[["EPS_SURPRISE","N",[-10,-5,0,5,10]]]}]'::jsonb
when 'DR08' then '[{"name":"HISTORY","w":0.25,"critical":true,"components":[["PE_PERCENTILE","INV_DIRECT",[]]]},{"name":"PEERS","w":0.2,"critical":true,"components":[["PE_PEER_SIGNED_PREMIUM","INV",[-40,-20,0,20,40]]]},{"name":"CASH_YIELD","w":0.2,"critical":true,"components":[["FCF_YIELD","N",[0,2,5,8,12]]]},{"name":"PEG","w":0.2,"critical":false,"components":[["PEG_PERCENTILE","INV_DIRECT",[]]]},{"name":"ASYMMETRY","w":0.15,"critical":true,"components":[["VALUATION_ASYMMETRY","N",[0,0.5,1,2,3]]]}]'::jsonb
when 'DR09_ENTRY' then '[{"name":"TREND","w":0.25,"critical":true,"components":[["DISTANCE_MA50","N",[-10,-5,0,5,10]],["MA50_CHANGE20","N",[-5,-2,0,2,5]]]},{"name":"MOMENTUM","w":0.2,"critical":false,"components":[["RS20","N",[-10,-5,0,5,10]]]},{"name":"VOLUME","w":0.15,"critical":false,"components":[["SIGNED_RVOL20","N",[-2,-1,0,1,2]]]},{"name":"RISK_IMPROVEMENT","w":0.2,"critical":false,"components":[["MSS_IMPROVEMENT_7D","N",[-20,-10,0,10,20]]]},{"name":"FUNDAMENTALS","w":0.2,"critical":true,"components":[["DR06_ISSUER","DIRECT",[]],["DR07_ISSUER","DIRECT",[]]]}]'::jsonb
when 'DR10' then '[{"name":"ISSUER","w":0.25,"critical":true,"components":[["ISSUER_LIMIT_RATIO","N",[0.25,0.5,0.75,1,1.25]]]},{"name":"SECTOR","w":0.25,"critical":true,"components":[["SECTOR_LIMIT_RATIO","N",[0.25,0.5,0.75,1,1.25]]]},{"name":"FUNDAMENTAL_RISK","w":0.2,"critical":false,"components":[["FUNDAMENTAL_RISK_WEIGHT_PCT","DIRECT",[]]]},{"name":"NAV","w":0.15,"critical":true,"components":[["DRAWDOWN_PERCENTILE","DIRECT",[]],["DOWNSIDE_VOL_PERCENTILE","DIRECT",[]]]},{"name":"CASH","w":0.15,"critical":true,"components":[["CASH_SHORTFALL_RATIO","N",[0.25,0.5,0.75,1,1.25]]]}]'::jsonb
 else null end;
 if defs is null then raise exception 'unknown DR code: %',p_dr; end if;
 -- Fail closed on absent gate JSON or non-true values.
 if not coalesce(p_gates @> '{"pit_verified":true,"scope_verified":true,"profile_verified":true}',false) then
  return jsonb_build_object('status','DATA_GAP','value',null,'coverage',0,'lower_bound',0,'upper_bound',100,'reason','unverified point-in-time/scope/profile'); end if;
 required_gate:=case p_dr when 'DR05' then 'universe_verified' when 'DR07' then 'consensus_verified' when 'DR08' then 'valuation_profile_verified' when 'DR09_ENTRY' then 'policy_thesis_verified' when 'DR10' then 'portfolio_policy_verified' else null end;
 if required_gate is not null and not coalesce(p_gates @> jsonb_build_object(required_gate,true),false) then
  return jsonb_build_object('status','DATA_GAP','value',null,'coverage',0,'lower_bound',0,'upper_bound',100,'reason',required_gate); end if;
 for g in select value from jsonb_array_elements(defs) loop
  group_sum:=0; group_count:=0; group_ok:=true; w:=(g->>'w')::numeric;
  for c in select value from jsonb_array_elements(g->'components') loop
   k:=c->>0; mode:=c->>1;
   if jsonb_typeof(p_inputs->k) is distinct from 'number' then group_ok:=false; continue; end if;
   val:=(p_inputs->>k)::numeric;
   if mode in ('DIRECT','INV_DIRECT') then
    if val not between 0 and 100 then group_ok:=false; continue; end if;
    ns:=case when mode='DIRECT' then val else 100-val end;
   else
    select array_agg(value::numeric order by ord) into a from jsonb_array_elements_text(c->2) with ordinality as x(value,ord);
    ns:=public.dr_normalize_v01(val,a);
    if mode='INV' then ns:=100-ns; end if;
   end if;
   group_sum:=group_sum+ns; group_count:=group_count+1;
  end loop;
  if group_ok and group_count=jsonb_array_length(g->'components') then
   gs:=group_sum/group_count; cov:=cov+w; known:=known+w*gs;
   detail:=detail||jsonb_build_array(jsonb_build_object('group',g->>'name','weight',w,'score',gs,'contribution',w*gs));
  else
   if (g->>'critical')::boolean then critical_ok:=false; end if;
   detail:=detail||jsonb_build_array(jsonb_build_object('group',g->>'name','weight',w,'score',null,'state','MISSING_GROUP'));
  end if;
 end loop;
 hi:=known+100*(1-cov);
 if cov=1 and critical_ok then status:='FULL_PILOT'; full_value:=known;
 elsif cov>=0.8 and critical_ok and least(4,floor(known/20))=least(4,floor(hi/20)) then status:='PROVISIONAL';
 else status:='DATA_GAP'; end if;
 return jsonb_build_object('status',status,'value',full_value,'coverage',cov,'lower_bound',known,'upper_bound',hi,'components',detail,'action','NO_AUTOMATIC_ACTION');
end $$;
-- Safe portfolio/watchlist aggregation only on fully comparable issuer results. Exposure numerator and
-- denominator must be independently reconciled; do not aggregate ETF as issuer.
create function public.dr_scope_median_v01(scores numeric[], eligible_count integer, weighted_coverage numeric, is_portfolio boolean)
returns numeric language sql immutable security invoker set search_path='' as $$
 select case when eligible_count>0 and count(s)::numeric/eligible_count>=0.8 and count(s)<=eligible_count
  and (not is_portfolio or weighted_coverage between 0.8 and 1)
  and bool_and(s between 0 and 100) then percentile_cont(0.5) within group(order by s)::numeric else null end
 from unnest(scores) as x(s)
$$;
revoke execute on function public.dr_normalize_v01(numeric,numeric[]),public.dr_percentile_v01(numeric,numeric[],integer),public.dr_score_v01(text,jsonb,jsonb),public.dr_scope_median_v01(numeric[],integer,numeric,boolean) from public,anon,authenticated;
commit;
