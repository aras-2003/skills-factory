begin;
-- Strict weekly/quarterly period resolver. Expected end date comes from verified source calendar;
-- the caller cannot move it backwards to silently disguise missing releases.
create function public.dr_period_window_v01(p_metric text,p_scope text,p_variant text,p_source bigint,p_asof timestamptz,p_last_end date,p_n integer,p_cadence text)
returns jsonb language sql stable security invoker set search_path='' as $$
 with periods as (
 select case when p_cadence='WEEKLY' then p_last_end-n*7
             when p_cadence='QUARTERLY' then (date_trunc('quarter',p_last_end::timestamp)-make_interval(months=>3*n)+interval '3 months - 1 day')::date end period_end
 from generate_series(0,p_n-1) n
 where p_n between 1 and 120 and p_cadence in ('WEEKLY','QUARTERLY')
 ), a as (
 select * from public.dr_raw_asof_v01(p_metric,p_scope,p_variant,p_source,p_asof)
 ), j as (
 select p.period_end,a.raw_id,a.value,a.unit,a.currency,a.published_at
 from periods p left join a on a.period_end=p.period_end
 )
 select jsonb_build_object('state',case when p_n between 1 and 120 and count(raw_id)=p_n and count(*)=p_n
 and count(distinct unit)=1 and count(distinct coalesce(currency,''))=1 then 'COMPLETE' else 'DATA_GAP' end,
 'values',coalesce(jsonb_agg(value order by period_end),'[]'::jsonb),
 'raw_ids',coalesce(jsonb_agg(raw_id order by period_end),'[]'::jsonb),
 'published_at',max(published_at),'expected',p_n,'observed',count(raw_id))
 from j
$$;
create function public.dr_period_macro_metric_v01(p_code text,p_source bigint,p_scope text,p_variant text,p_asof timestamptz,p_last_end date)
returns jsonb language plpgsql stable security invoker set search_path='' as $$
declare raw_code text; cadence text; n integer; w jsonb; vals numeric[]; v numeric; cur_ma numeric; min_ma numeric;
begin
 case p_code
 when 'CLAIMS_MA4_VS_MIN52W' then raw_code:='DOL_INITIAL_CLAIMS'; cadence:='WEEKLY'; n:=55;
 when 'RESERVES_13W_CHANGE' then raw_code:='FED_RESERVE_BALANCES'; cadence:='WEEKLY'; n:=14;
 when 'REAL_GDP_QOQ_SAAR' then raw_code:='BEA_REAL_GDP'; cadence:='QUARTERLY'; n:=2;
 else raise exception 'unsupported macro metric';
 end case;
 if cadence='QUARTERLY' and p_last_end<>(date_trunc('quarter',p_last_end::timestamp)+interval '3 months - 1 day')::date then raise exception 'expected quarter end'; end if;
 w:=public.dr_period_window_v01(raw_code,p_scope,p_variant,p_source,p_asof,p_last_end,n,cadence);
 if w->>'state'<>'COMPLETE' then return w||jsonb_build_object('metric_code',p_code,'value',null); end if;
 select array_agg(value::numeric order by ord) into vals from jsonb_array_elements_text(w->'values') with ordinality as x(value,ord);
 if p_code='CLAIMS_MA4_VS_MIN52W' then
   -- 52 complete rolling 4-week means require 55 weekly observations.
   cur_ma:=public.dr_complete_mean_v01(vals[52:55],4);
   select min(public.dr_complete_mean_v01(vals[i:i+3],4)) into min_ma from generate_series(1,52) i;
   v:=public.dr_growth_v01(cur_ma,min_ma);
 elsif p_code='RESERVES_13W_CHANGE' then v:=public.dr_growth_v01(vals[14],vals[1]);
 else v:=public.dr_annualized_v01(vals[2],vals[1],4);
 end if;
 return jsonb_build_object('metric_code',p_code,'state',case when v is null then 'DATA_GAP' else 'CALCULATED_PILOT' end,'value',v,
 'method_version','DR-L1-0.1','raw_ids',w->'raw_ids','published_at',w->'published_at','as_of',p_asof,'period_end',p_last_end);
end $$;
revoke execute on function public.dr_period_window_v01(text,text,text,bigint,timestamptz,date,integer,text),
 public.dr_period_macro_metric_v01(text,bigint,text,text,timestamptz,date) from public,anon,authenticated;
commit;
