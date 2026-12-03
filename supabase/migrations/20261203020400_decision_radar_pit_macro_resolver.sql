-- Conservative point-in-time selection for new scoped raw observations.
-- Current rights registry must permit use; never promote an approval from another metric.
begin;
create function public.dr_raw_asof_v01(p_metric text,p_scope text,p_variant text,p_source bigint,p_asof timestamptz)
returns setof public.dr_raw_observations
language sql stable security invoker set search_path='' as $$
 with candidate as (
  select r.* from public.dr_raw_observations r
  join public.dr_source_contracts s on s.source_contract_id=r.source_contract_id and s.metric_code=r.metric_code
  where r.metric_code=p_metric and r.scope_key=p_scope and r.variant_key=p_variant
  and r.source_contract_id=p_source
  and s.storage_status='APPROVED' and s.approved_at<=r.retrieved_at
  and (s.valid_until is null or s.valid_until>=greatest(p_asof,r.retrieved_at))
  and r.retrieved_at<=p_asof and (r.published_at is null or r.published_at<=p_asof)
 ), latest as (
  select distinct on (period_start,period_end) * from candidate
  order by period_start,period_end,revision desc,retrieved_at desc,raw_id desc
 )
 select * from latest where quality='VERIFIED' and published_at is not null
 order by period_end,period_start
$$;

-- Consecutive monthly source history. Never use a convenient earlier period to fill gaps.
create function public.dr_monthly_window_v01(p_metric text,p_scope text,p_variant text,p_source bigint,p_asof timestamptz,p_last_month date,p_n integer)
returns jsonb language sql stable security invoker set search_path='' as $$
 with months as (
  select (date_trunc('month',p_last_month::timestamp)-make_interval(months=>n))::date month_start
  from generate_series(0,p_n-1) n where p_n between 1 and 120
 ), r as (
  select a.* from public.dr_raw_asof_v01(p_metric,p_scope,p_variant,p_source,p_asof) a
  where a.period_start=date_trunc('month',a.period_start::timestamp)::date
  and a.period_end=(a.period_start+interval '1 month - 1 day')::date
 ), joined as (
  select m.month_start,r.raw_id,r.value,r.unit,r.currency,r.published_at
  from months m left join r on r.period_start=m.month_start
 )
 select jsonb_build_object('state',case when p_n between 1 and 120 and count(raw_id)=p_n
 and count(*)=p_n and count(distinct unit)=1 and count(distinct coalesce(currency,''))=1 then 'COMPLETE' else 'DATA_GAP' end,
 'values',coalesce(jsonb_agg(value order by month_start),'[]'::jsonb),
 'raw_ids',coalesce(jsonb_agg(raw_id order by month_start),'[]'::jsonb),
 'published_at',max(published_at),'expected',p_n,'observed',count(raw_id))
 from joined
$$;

-- DR02 labor payroll growth, Core PCE and production, derived from validated monthly levels.
-- The result carries raw IDs, not user-provided verification booleans. A calculation receipt is
-- not yet the whole DR02 input resolver (claims, PMI, New Orders, GDP and Sahm still need wiring).
create function public.dr_monthly_macro_metric_v01(p_code text,p_source bigint,p_scope text,p_variant text,p_asof timestamptz,p_last_month date)
returns jsonb language plpgsql stable security invoker set search_path='' as $$
declare raw_code text; w jsonb; vals numeric[]; v numeric;
begin
 raw_code:=case p_code when 'PAYROLLS_3M_AVG' then 'BLS_PAYROLLS_LEVEL'
 when 'CORE_PCE_3M_ANNUALIZED' then 'BEA_CORE_PCE_PRICE_INDEX'
 when 'IP_3M_ANNUALIZED' then 'FED_INDUSTRIAL_PRODUCTION'
 when 'NEW_ORDERS_DELTA_3M' then 'ISM_NEW_ORDERS' else null end;
 if raw_code is null then raise exception 'unsupported macro metric'; end if;
 w:=public.dr_monthly_window_v01(raw_code,p_scope,p_variant,p_source,p_asof,p_last_month,case when p_code='NEW_ORDERS_DELTA_3M' then 6 else 4 end);
 if w->>'state'<>'COMPLETE' then return w||jsonb_build_object('metric_code',p_code,'value',null); end if;
 select array_agg(value::numeric order by ord) into vals from jsonb_array_elements_text(w->'values') with ordinality as x(value,ord);
 v:=case p_code when 'PAYROLLS_3M_AVG' then (vals[4]-vals[1])/3
 when 'NEW_ORDERS_DELTA_3M' then (vals[4]+vals[5]+vals[6]-vals[1]-vals[2]-vals[3])/3
 else public.dr_annualized_v01(vals[4],vals[1],4) end;
 return jsonb_build_object('metric_code',p_code,'state',case when v is null then 'DATA_GAP' else 'CALCULATED_PILOT' end,
 'value',v,'method_version','DR-L1-0.1','raw_ids',w->'raw_ids','published_at',w->'published_at','as_of',p_asof,'period_end',(date_trunc('month',p_last_month::timestamp)+interval '1 month - 1 day')::date);
end $$;

revoke execute on function public.dr_raw_asof_v01(text,text,text,bigint,timestamptz),
 public.dr_monthly_window_v01(text,text,text,bigint,timestamptz,date,integer),
 public.dr_monthly_macro_metric_v01(text,bigint,text,text,timestamptz,date)
 from public,anon,authenticated;
commit;
