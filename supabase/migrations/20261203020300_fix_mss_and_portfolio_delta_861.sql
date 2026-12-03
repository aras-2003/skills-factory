-- Fix #861 conservatively, preserve legacy interfaces and model weights.
-- Existing source candidates do not identify a runtime method fingerprint. Until the
-- exact provider/URL/series/method is evidenced, an observation is not eligible.
begin;
create or replace view public.market_mss_preview_v1 with (security_invoker=true) as
with active_model as (
 select model_id,model_code,model_version,definition from public.market_score_models where model_code='MSS' and is_active
), inputs as (
 select m.model_id,m.model_code,m.model_version,j.value->>'code' indicator_code,(j.value->>'weight')::numeric weight,j.value->'points' thresholds
 from active_model m cross join lateral jsonb_array_elements(m.definition->'inputs') j(value)
), latest_vintage as (
 select distinct on (o.indicator_code,o.source_provider,o.observation_date) o.*
 from public.market_observations o
 where o.observation_date <= (now() at time zone 'UTC')::date and o.retrieved_at<=now()
 and (o.published_at is null or o.published_at<=now())
 order by o.indicator_code,o.source_provider,o.observation_date,o.revision_number desc,o.retrieved_at desc,o.observation_id desc
), latest_date as (
 select indicator_code,max(observation_date) observation_date from latest_vintage group by indicator_code
), eligible as (
 select o.* from latest_vintage o join latest_date d using(indicator_code,observation_date)
 join public.market_indicators k using(indicator_code)
 where k.is_enabled and o.quality_status='VERIFIED' and o.published_at is not null
 and o.observation_date >= (now() at time zone 'UTC')::date-k.max_age_days
 and exists (
 select 1 from public.market_source_candidates c
 where c.indicator_code=o.indicator_code and c.automation_status='APPROVED'
 and c.access_cost_pln=0 and c.provider=o.source_provider
 and c.checked_on<= (o.retrieved_at at time zone 'UTC')::date
 and o.metadata->>'source_candidate_id'=c.candidate_id::text
 -- The existing Treasury candidate registers a documentation URL, not a literal feed URL.
 -- Explicitly support only its already-approved XML profile, not the historical HTML/FRED method.
 and (
 (c.indicator_code='UST_10Y_3M' and c.provider='US Treasury official XML'
 and c.source_url='https://home.treasury.gov/treasury-daily-interest-rate-xml-feed'
 and o.source_series_code='TREASURY_PAR_YIELD_10Y_MINUS_3M'
 and o.source_url ~ '^https://home[.]treasury[.]gov/resource-center/data-chart-center/interest-rates/pages/xml[?]data=daily_treasury_yield_curve&field_tdr_date_value_month=[0-9]{6}
 )
), nonconflicted as (
 select indicator_code from eligible group by indicator_code having count(distinct observed_value)=1
), picked as (
 select distinct on (e.indicator_code) e.* from eligible e join nonconflicted n using(indicator_code)
 order by e.indicator_code,e.revision_number desc,e.retrieved_at desc,e.observation_id desc
), scored as (
 select i.*, case when o.observation_id is not null then public.market_piecewise_score_v1(o.observed_value,i.thresholds) end normalized_score
 from inputs i left join picked o using(indicator_code)
), sums as (
 select model_id,model_code,model_version,coalesce(sum(weight) filter(where normalized_score is not null),0) cov,
 coalesce(sum(weight*normalized_score),0) known from scored group by 1,2,3
)
select model_id,model_code,model_version,current_timestamp computed_at,round(cov,5) coverage,
 round(known,2) known_points,round(known,2) lower_bound,round(known+100*(1-cov),2) upper_bound,
 case when cov=1 then 'FULL' when cov>=0.8 then 'PROVISIONAL' else 'INSUFFICIENT' end score_status,
 case when cov>=0.8 then round(known/nullif(cov,0),2) end conditional_score
from sums;
revoke all on public.market_mss_preview_v1 from public,anon,authenticated;

create or replace view public.portfolio_position_changes with (security_invoker=true) as
with pair as (select * from public.latest_valid_snapshot_pair),
 agg as (
 select ps.snapshot_id,ps.instrument_id,
 case when count(ps.market_value)=count(*) and count(ps.currency)=count(*) and count(distinct ps.currency)=1 then sum(ps.market_value) end market_value,
 case when count(ps.currency)=count(*) and count(distinct ps.currency)=1 then min(ps.currency) end currency,
 case when count(ps.portfolio_weight)=count(*) then sum(ps.portfolio_weight) end portfolio_weight
 from public.position_snapshots ps join pair p on ps.snapshot_id in (p.current_snapshot_id,p.prior_snapshot_id)
 group by ps.snapshot_id,ps.instrument_id
 ), cur as (select a.* from agg a join pair p on a.snapshot_id=p.current_snapshot_id),
 prev as (select a.* from agg a join pair p on a.snapshot_id=p.prior_snapshot_id),
 combined as (
 select coalesce(c.instrument_id,pr.instrument_id) instrument_id,
 c.instrument_id cur_id,pr.instrument_id prior_id, c.market_value current_market_value,pr.market_value prior_market_value,
 c.currency cur_currency,pr.currency prior_currency,c.portfolio_weight current_weight,pr.portfolio_weight prior_weight
 from cur c full join prev pr on c.instrument_id=pr.instrument_id
 )
select p.current_snapshot_id,p.current_as_of_date,p.prior_snapshot_id,p.prior_as_of_date,a.instrument_id,i.ticker,i.name,
 a.prior_market_value,a.current_market_value,
 case when a.cur_currency=a.prior_currency then a.current_market_value-a.prior_market_value end market_value_change,
 a.prior_weight,a.current_weight,a.current_weight-a.prior_weight weight_change,
 case
 when p.current_snapshot_id is null or p.prior_snapshot_id is null then 'DATA_GAP'
 when a.prior_id is null then 'NEW'
 when a.cur_id is null then 'EXITED'
 when a.cur_currency is null or a.prior_currency is null or a.cur_currency<>a.prior_currency
 or a.current_market_value is null or a.prior_market_value is null or a.current_weight is null or a.prior_weight is null then 'DATA_GAP'
 when abs(a.current_weight-a.prior_weight)<0.000001 and abs(a.current_market_value-a.prior_market_value)<0.01 then 'UNCHANGED'
 when a.current_weight>a.prior_weight then 'WEIGHT_UP'
 when a.current_weight<a.prior_weight then 'WEIGHT_DOWN'
 else 'VALUE_CHANGED' end observed_state
from pair p cross join combined a join public.instruments i on i.instrument_id=a.instrument_id;
revoke all on public.portfolio_position_changes from public,anon,authenticated;
-- No MSS persistence, no mutation of positions, and no new permissions.
commit;

 and o.metadata->>'method'='TREASURY_XML_MONTH_GET')
 -- Other candidates require a versioned exact source/method registry before they are eligible.
 )
 )
), nonconflicted as (
 select indicator_code from eligible group by indicator_code having count(distinct observed_value)=1
), picked as (
 select distinct on (e.indicator_code) e.* from eligible e join nonconflicted n using(indicator_code)
 order by e.indicator_code,e.revision_number desc,e.retrieved_at desc,e.observation_id desc
), scored as (
 select i.*, case when o.observation_id is not null then public.market_piecewise_score_v1(o.observed_value,i.thresholds) end normalized_score
 from inputs i left join picked o using(indicator_code)
), sums as (
 select model_id,model_code,model_version,coalesce(sum(weight) filter(where normalized_score is not null),0) cov,
 coalesce(sum(weight*normalized_score),0) known from scored group by 1,2,3
)
select model_id,model_code,model_version,current_timestamp computed_at,round(cov,5) coverage,
 round(known,2) known_points,round(known,2) lower_bound,round(known+100*(1-cov),2) upper_bound,
 case when cov=1 then 'FULL' when cov>=0.8 then 'PROVISIONAL' else 'INSUFFICIENT' end score_status,
 case when cov>=0.8 then round(known/nullif(cov,0),2) end conditional_score
from sums;
revoke all on public.market_mss_preview_v1 from public,anon,authenticated;

create or replace view public.portfolio_position_changes with (security_invoker=true) as
with pair as (select * from public.latest_valid_snapshot_pair),
 agg as (
 select ps.snapshot_id,ps.instrument_id,
 case when count(ps.market_value)=count(*) and count(ps.currency)=count(*) and count(distinct ps.currency)=1 then sum(ps.market_value) end market_value,
 case when count(ps.currency)=count(*) and count(distinct ps.currency)=1 then min(ps.currency) end currency,
 case when count(ps.portfolio_weight)=count(*) then sum(ps.portfolio_weight) end portfolio_weight
 from public.position_snapshots ps join pair p on ps.snapshot_id in (p.current_snapshot_id,p.prior_snapshot_id)
 group by ps.snapshot_id,ps.instrument_id
 ), cur as (select a.* from agg a join pair p on a.snapshot_id=p.current_snapshot_id),
 prev as (select a.* from agg a join pair p on a.snapshot_id=p.prior_snapshot_id),
 combined as (
 select coalesce(c.instrument_id,pr.instrument_id) instrument_id,
 c.instrument_id cur_id,pr.instrument_id prior_id, c.market_value current_market_value,pr.market_value prior_market_value,
 c.currency cur_currency,pr.currency prior_currency,c.portfolio_weight current_weight,pr.portfolio_weight prior_weight
 from cur c full join prev pr on c.instrument_id=pr.instrument_id
 )
select p.current_snapshot_id,p.current_as_of_date,p.prior_snapshot_id,p.prior_as_of_date,a.instrument_id,i.ticker,i.name,
 a.prior_market_value,a.current_market_value,
 case when a.cur_currency=a.prior_currency then a.current_market_value-a.prior_market_value end market_value_change,
 a.prior_weight,a.current_weight,a.current_weight-a.prior_weight weight_change,
 case
 when p.current_snapshot_id is null or p.prior_snapshot_id is null then 'DATA_GAP'
 when a.prior_id is null then 'NEW'
 when a.cur_id is null then 'EXITED'
 when a.cur_currency is null or a.prior_currency is null or a.cur_currency<>a.prior_currency
 or a.current_market_value is null or a.prior_market_value is null or a.current_weight is null or a.prior_weight is null then 'DATA_GAP'
 when abs(a.current_weight-a.prior_weight)<0.000001 and abs(a.current_market_value-a.prior_market_value)<0.01 then 'UNCHANGED'
 when a.current_weight>a.prior_weight then 'WEIGHT_UP'
 when a.current_weight<a.prior_weight then 'WEIGHT_DOWN'
 else 'VALUE_CHANGED' end observed_state
from pair p cross join combined a join public.instruments i on i.instrument_id=a.instrument_id;
revoke all on public.portfolio_position_changes from public,anon,authenticated;
-- No MSS persistence, no mutation of positions, and no new permissions.
commit;
