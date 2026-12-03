begin;
do $$ begin
 if public.dr_growth_v01(110,100) is distinct from 10::numeric then raise exception 'growth'; end if;
 if public.dr_growth_v01(10,0) is not null then raise exception 'zero denominator'; end if;
 if public.dr_complete_mean_v01(array[10,20,null]::numeric[],3) is not null then raise exception 'missing MA input'; end if;
 if public.dr_complete_sum_v01(array[10,20,30,40]::numeric[],4) is distinct from 100::numeric then raise exception 'TTM sum'; end if;
 if public.dr_drawdown_v01(80,array[100,90,80]::numeric[],3) is distinct from -20::numeric then raise exception 'drawdown'; end if;
 if public.dr_breadth_v01(array[true,false,true,false],4) is distinct from 50::numeric then raise exception 'breadth'; end if;
 if public.dr_breadth_v01(array[true,false,null,false],4) is not null then raise exception 'unknown breadth'; end if;
 if public.dr_cash_shortfall_ratio_v01(0,0.05) is distinct from 1.25::numeric then raise exception 'cash zero'; end if;
 if public.dr_valuation_asymmetry_v01(100,140,80) is distinct from 2::numeric then raise exception 'asymmetry'; end if;
end $$;
rollback;
