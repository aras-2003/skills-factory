-- Pure L1 arithmetic. These helpers deliberately do NOT claim that supplied series are complete,
-- adjusted, PIT-correct or licensed; the ingestion/lineage integration must prove those properties.
begin;
create function public.dr_growth_v01(current_value numeric, prior_value numeric)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when prior_value>0 then 100*(current_value/prior_value-1) else null end
$$;
create function public.dr_annualized_v01(current_value numeric, prior_value numeric, periods_per_year numeric)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when prior_value>0 and current_value>0 and periods_per_year>0 then 100*(power(current_value/prior_value,periods_per_year)-1) else null end
$$;
create function public.dr_complete_mean_v01(values_in numeric[], expected_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when expected_n>0 and cardinality(values_in)=expected_n and count(v)=expected_n then avg(v) else null end from unnest(values_in) as x(v)
$$;
create function public.dr_complete_sum_v01(values_in numeric[], expected_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when expected_n>0 and cardinality(values_in)=expected_n and count(v)=expected_n then sum(v) else null end from unnest(values_in) as x(v)
$$;
create function public.dr_ratio_v01(numerator numeric, denominator numeric, multiplier numeric)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when denominator>0 then multiplier*numerator/denominator else null end
$$;
create function public.dr_drawdown_v01(current_close numeric, window_closes numeric[], expected_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when expected_n>0 and current_close>0 and cardinality(window_closes)=expected_n and count(v)=expected_n and min(v)>0
 and current_close<=max(v) then 100*(current_close/max(v)-1) else null end from unnest(window_closes) as x(v)
$$;
create function public.dr_breadth_v01(above_ma boolean[], universe_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 -- Unknown constituents remain unknown, not false. Exact point score requires complete data;
 -- 95–<100% is an eligibility threshold, not permission to impute missing constituents.
 select case when universe_n>0 and cardinality(above_ma)=universe_n and count(v)=universe_n then 100.0*count(*) filter(where v)/universe_n else null end from unnest(above_ma) as x(v)
$$;
create function public.dr_downside_vol_v01(returns_fraction numeric[], expected_n integer)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when expected_n>0 and cardinality(returns_fraction)=expected_n and count(v)=expected_n and min(v)>=-1 then 100*sqrt(252*avg(power(least(v,0),2))) else null end from unnest(returns_fraction) as x(v)
$$;
create function public.dr_cash_shortfall_ratio_v01(cash_weight numeric, minimum_weight numeric)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when cash_weight<0 or cash_weight>1 or minimum_weight<0 or minimum_weight>1 then null
 when cash_weight=0 and minimum_weight>0 then 1.25 -- saturated at the 100-point anchor
 when cash_weight=0 and minimum_weight=0 then 0
 else minimum_weight/cash_weight end
$$;
create function public.dr_valuation_asymmetry_v01(price numeric,base_value numeric,bear_value numeric)
returns numeric language sql immutable strict security invoker set search_path='' as $$
 select case when price>0 and bear_value>=0 and bear_value<price and base_value>=price then (base_value-price)/(price-bear_value) else null end
$$;
revoke execute on function public.dr_growth_v01(numeric,numeric), public.dr_annualized_v01(numeric,numeric,numeric), public.dr_complete_mean_v01(numeric[],integer), public.dr_complete_sum_v01(numeric[],integer), public.dr_ratio_v01(numeric,numeric,numeric), public.dr_drawdown_v01(numeric,numeric[],integer), public.dr_breadth_v01(boolean[],integer), public.dr_downside_vol_v01(numeric[],integer), public.dr_cash_shortfall_ratio_v01(numeric,numeric), public.dr_valuation_asymmetry_v01(numeric,numeric,numeric) from public,anon,authenticated;
commit;
