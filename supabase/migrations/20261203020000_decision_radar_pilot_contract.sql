-- Additive pilot contract. Review and test in isolated PostgreSQL before deployment.
-- Existing global market_observations and MSS remain canonical and unchanged.
begin;
create table public.dr_metric_catalog (
 metric_code text primary key, layer text not null check (layer in ('L0','L1')),
 scope_kind text not null, unit text not null, cadence text not null,
 source_hint text, required_for text not null, legacy_indicator_code text references public.market_indicators(indicator_code),
 dependency_codes text not null default '', unique(metric_code, scope_kind),
 check ((layer='L0' and source_hint is not null) or (layer='L1' and dependency_codes<>'')) 
);
insert into public.dr_metric_catalog(metric_code,layer,scope_kind,unit,cadence,source_hint,required_for,legacy_indicator_code,dependency_codes) values
('HY_OAS','L0','GLOBAL','percent','DAILY','FRED / ICE BAMLH0A0HYM2','DR01','HY_OAS',''),
('IG_OAS','L0','GLOBAL','percent','DAILY','FRED / ICE BAMLC0A0CM','DR01','IG_OAS',''),
('VIX_SPOT','L0','GLOBAL','index_points','DAILY','Cboe / FRED VIXCLS','DR01','VIX_SPOT',''),
('SP500_CLOSE','L0','GLOBAL','index_points','DAILY','S&P DJI / FRED SP500','DR01,DR04','SP500_CLOSE',''),
('NASDAQ100_CLOSE','L0','GLOBAL','index_points','DAILY','Nasdaq','CONTEXT','NASDAQ100_CLOSE',''),
('SOX_CLOSE','L0','GLOBAL','index_points','DAILY','Nasdaq','CONTEXT','SOX_CLOSE',''),
('SAHM','L0','GLOBAL','percentage_points','MONTHLY','FRED SAHMREALTIME','DR01,DR02','SAHM',''),
('ISM_MANUFACTURING','L0','GLOBAL','index_points','MONTHLY','ISM','DR01,DR02','ISM_MANUFACTURING',''),
('ISM_NEW_ORDERS','L0','GLOBAL','index_points','MONTHLY','ISM','DR02',null,''),
('ISM_EMPLOYMENT','L0','GLOBAL','index_points','MONTHLY','ISM','CONTEXT',null,''),
('ISM_PRICES','L0','GLOBAL','index_points','MONTHLY','ISM','CONTEXT',null,''),
('UST_3M','L0','GLOBAL','percent','DAILY','US Treasury par yield XML','DR01',null,''),
('UST_2Y','L0','GLOBAL','percent','DAILY','US Treasury par yield XML','CONTEXT',null,''),
('UST_10Y','L0','GLOBAL','percent','DAILY','US Treasury par yield XML','DR01',null,''),
('UST_30Y','L0','GLOBAL','percent','DAILY','US Treasury par yield XML','CONTEXT',null,''),
('UST_REAL_10Y','L0','GLOBAL','percent','DAILY','US Treasury real yield XML','DR03',null,''),
('BLS_UNEMPLOYMENT_RATE','L0','GLOBAL','percent','MONTHLY','BLS LNS14000000','DR01,DR02',null,''),
('BLS_PAYROLLS_LEVEL','L0','GLOBAL','thousands','MONTHLY','BLS CES0000000001','DR02',null,''),
('BLS_CPI_LEVEL','L0','GLOBAL','index_points','MONTHLY','BLS CPI all items; seasonally adjusted variant','CONTEXT',null,''),
('BLS_CORE_CPI_LEVEL','L0','GLOBAL','index_points','MONTHLY','BLS core CPI; seasonally adjusted variant','CONTEXT',null,''),
('BLS_PPI_LEVEL','L0','GLOBAL','index_points','MONTHLY','BLS PPI','CONTEXT',null,''),
('DOL_INITIAL_CLAIMS','L0','GLOBAL','persons','WEEKLY','US Department of Labor; SA','DR02',null,''),
('BEA_PCE_PRICE_INDEX','L0','GLOBAL','index_points','MONTHLY','BEA PCE price index','CONTEXT',null,''),
('BEA_CORE_PCE_PRICE_INDEX','L0','GLOBAL','index_points','MONTHLY','BEA core PCE price index; SA','DR02',null,''),
('BEA_REAL_GDP','L0','GLOBAL','currency','QUARTERLY','BEA real GDP SAAR level; chained dollars','DR02',null,''),
('FED_INDUSTRIAL_PRODUCTION','L0','GLOBAL','index_points','MONTHLY','Fed G.17; SA','DR02',null,''),
('FED_RESERVE_BALANCES','L0','GLOBAL','currency','WEEKLY','Fed H.4.1; reserve balances consistent series','DR03',null,''),
('FED_POLICY_RATE','L0','GLOBAL','percent','DAILY','Federal Reserve','CONTEXT',null,''),
('FED_BALANCE_SHEET','L0','GLOBAL','currency','WEEKLY','Federal Reserve H.4.1','CONTEXT',null,''),
('NFCI','L0','GLOBAL','index_points','WEEKLY','Chicago Fed NFCI','DR03',null,''),
('EBP','L0','GLOBAL','percentage_points','MONTHLY','Federal Reserve Excess Bond Premium','CONTEXT',null,''),
('BBB_OAS','L0','GLOBAL','percent','DAILY','ICE / FRED','CONTEXT',null,''),
('BB_OAS','L0','GLOBAL','percent','DAILY','ICE / FRED','CONTEXT',null,''),
('CCC_OAS','L0','GLOBAL','percent','DAILY','ICE / FRED','CONTEXT',null,''),
('EQUITY_FUND_NET_FLOW','L0','GLOBAL','currency','WEEKLY','ICI consistent US equity fund universe','DR01,DR03',null,''),
('EQUITY_FUND_AUM','L0','GLOBAL','currency','MONTHLY','ICI matching US equity fund universe','DR01,DR03',null,''),
('EQUITY_ETF_NET_FLOW','L0','GLOBAL','currency','WEEKLY','ICI equity ETF universe; research only','CONTEXT',null,''),
('EQUITY_ETF_AUM','L0','GLOBAL','currency','MONTHLY','ICI matching equity ETF universe; research only','CONTEXT',null,''),
('SP500_EQUAL_WEIGHT_TR','L0','GLOBAL','index_points','DAILY','S&P DJI licensed total return','DR04',null,''),
('SP500_CAP_WEIGHT_TR','L0','GLOBAL','index_points','DAILY','S&P DJI licensed total return','DR04,DR05,DR09',null,''),
('FX_RATE','L0','CURRENCY_PAIR','rate','DAILY','NBP table A / authorized broker context','DR10',null,''),
('OPEN','L0','INSTRUMENT','currency','DAILY','Exchange / authorized adjusted OHLCV','DR04,DR05,DR09',null,''),
('HIGH','L0','INSTRUMENT','currency','DAILY','Exchange / authorized adjusted OHLCV','DR04,DR05,DR09',null,''),
('LOW','L0','INSTRUMENT','currency','DAILY','Exchange / authorized adjusted OHLCV','DR04,DR05,DR09',null,''),
('CLOSE','L0','INSTRUMENT','currency','DAILY','Exchange / authorized adjusted OHLCV','DR04,DR05,DR08,DR09',null,''),
('VOLUME','L0','INSTRUMENT','shares','DAILY','Exchange / authorized OHLCV; adjustment metadata','DR09',null,''),
('TOTAL_RETURN_INDEX','L0','INSTRUMENT','index_points','DAILY','Authorized total return price history','DR05,DR09',null,''),
('SECTOR_TOTAL_RETURN_INDEX','L0','SECTOR','index_points','DAILY','Licensed fixed GICS basket total return USD','DR05',null,''),
('UNIVERSE_MEMBERSHIP','L0','UNIVERSE_MEMBER','boolean','EVENT','PIT index/sector membership; explicit 0/1','DR04,DR05',null,''),
('ETF_HOLDING_WEIGHT','L0','FUND_CONSTITUENT','fraction','EVENT','ETF issuer dated holdings','DR06,DR07,DR08,DR09,DR10',null,''),
('ETF_NAV','L0','INSTRUMENT','currency','DAILY','ETF issuer NAV','CONTEXT',null,''),
('ETF_AUM','L0','INSTRUMENT','currency','DAILY','ETF issuer AUM','CONTEXT',null,''),
('ETF_TER','L0','INSTRUMENT','percent','EVENT','ETF issuer KID','CONTEXT',null,''),
('ETF_NET_FLOW','L0','INSTRUMENT','currency','DAILY','Authorized fund flow feed','CONTEXT',null,''),
('REVENUE','L0','INSTRUMENT','currency','QUARTERLY','SEC EDGAR / ESPI / issuer IR','DR05,DR06,DR07',null,''),
('EPS','L0','INSTRUMENT','currency_per_share','QUARTERLY','SEC / IR; GAAP vs adjusted variant','DR05,DR06,DR07,DR08',null,''),
('EBIT','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','DR06',null,''),
('EBITDA','L0','INSTRUMENT','currency','QUARTERLY','Issuer IR; adjusted distinct variant','CONTEXT',null,''),
('NET_INCOME','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','DR06',null,''),
('OCF','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR; discrete quarter','DR06,DR08',null,''),
('CASH_CAPEX','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR; positive cash outflow','DR06,DR08',null,''),
('BOOKINGS','L0','INSTRUMENT','currency','QUARTERLY','Issuer IR; consistent orders definition','DR06',null,''),
('BILLINGS','L0','INSTRUMENT','currency','QUARTERLY','Issuer IR; consistent billings definition','DR06',null,''),
('BACKLOG','L0','INSTRUMENT','currency','QUARTERLY','Issuer IR','DR06',null,''),
('SHARES_OUTSTANDING','L0','INSTRUMENT','shares','EVENT','SEC / exchange; dated actual shares','DR08',null,''),
('DILUTED_WEIGHTED_SHARES','L0','INSTRUMENT','shares','QUARTERLY','SEC / IR','CONTEXT',null,''),
('TOTAL_DEBT','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('CASH_EQUIVALENTS','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('INTEREST_EXPENSE','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('SBC','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('INVENTORY','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('EQUITY','L0','INSTRUMENT','currency','QUARTERLY','SEC / IR','CONTEXT',null,''),
('INVESTED_CAPITAL','L0','INSTRUMENT','currency','QUARTERLY','Versioned filing-based definition','CONTEXT',null,''),
('GUIDANCE_LOW','L0','INSTRUMENT','variant_unit','EVENT','Issuer IR; fiscal period, metric and basis variants','DR07',null,''),
('GUIDANCE_HIGH','L0','INSTRUMENT','variant_unit','EVENT','Issuer IR; fiscal period, metric and basis variants','DR07',null,''),
('CONSENSUS_EPS','L0','INSTRUMENT','currency_per_share','EVENT','Licensed timestamped consensus; FY/quarter and GAAP basis','DR07,DR08',null,''),
('CONSENSUS_REVENUE','L0','INSTRUMENT','currency','EVENT','Licensed timestamped consensus; FY/quarter','DR07',null,''),
('CONSENSUS_EBITDA','L0','INSTRUMENT','currency','EVENT','Licensed timestamped consensus','CONTEXT',null,''),
('CONSENSUS_FCF','L0','INSTRUMENT','currency','EVENT','Licensed timestamped consensus','CONTEXT',null,''),
('SCENARIO_BASE_FAIR_VALUE','L0','INSTRUMENT','currency','EVENT','Approved versioned valuation model; not market feed','DR08',null,''),
('SCENARIO_BEAR_FAIR_VALUE','L0','INSTRUMENT','currency','EVENT','Approved versioned valuation model; not market feed','DR08',null,''),
('PEER_MEMBERSHIP','L0','UNIVERSE_MEMBER','boolean','EVENT','Approved comparable peer set PIT','DR08',null,''),
('PORTFOLIO_UNIT_NAV','L0','PORTFOLIO','currency_per_unit','DAILY','Reconciled unitized NAV; not broker price guess','DR10',null,''),
('PORTFOLIO_POSITION_VALUE','L0','PORTFOLIO_POSITION','currency','EVENT','Existing position_snapshots; reconciled valuation adapter','DR10',null,''),
('PORTFOLIO_CASH','L0','PORTFOLIO','currency','EVENT','Existing reconciled snapshots; base currency only','DR10',null,''),
('ISSUER_LIMIT','L0','PORTFOLIO','fraction','EVENT','Existing current_policy; dated issuer limit variant','DR10',null,''),
('SECTOR_LIMIT','L0','PORTFOLIO','fraction','EVENT','Existing current_policy; dated sector limit variant','DR10',null,''),
('MIN_CASH','L0','PORTFOLIO','fraction','EVENT','Existing current_policy; approved minimum cash weight','DR10',null,''),
('SP500_DRAWDOWN','L1','GLOBAL','percent','DAILY',null,'DR01','SP500_DRAWDOWN','SP500_CLOSE'),
('SP500_MA200','L1','GLOBAL','index_points','DAILY',null,'DR04','SP500_MA200','SP500_CLOSE'),
('SP500_MA50','L1','GLOBAL','index_points','DAILY',null,'CONTEXT','SP500_MA50','SP500_CLOSE'),
('SP500_BREADTH_MA200','L1','GLOBAL','percent','DAILY',null,'DR01,DR04','SP500_BREADTH_MA200','CLOSE,UNIVERSE_MEMBERSHIP'),
('SP500_BREADTH_MA50','L1','GLOBAL','percent','DAILY',null,'DR04','SP500_BREADTH_MA50','CLOSE,UNIVERSE_MEMBERSHIP'),
('UST_10Y_3M','L1','GLOBAL','percentage_points','DAILY',null,'DR01','UST_10Y_3M','UST_10Y,UST_3M'),
('EQUITY_FLOWS_4W_AUM','L1','GLOBAL','percent','WEEKLY',null,'DR01,DR03','EQUITY_FLOWS_4W_AUM','EQUITY_FUND_NET_FLOW,EQUITY_FUND_AUM'),
('EQUITY_ETF_FLOWS_4W_AUM','L1','GLOBAL','percent','WEEKLY',null,'CONTEXT','EQUITY_ETF_FLOWS_4W_AUM','EQUITY_ETF_NET_FLOW,EQUITY_ETF_AUM'),
('PAYROLLS_3M_AVG','L1','GLOBAL','thousands','MONTHLY',null,'DR02',null,'BLS_PAYROLLS_LEVEL'),
('CLAIMS_MA4_VS_MIN52W','L1','GLOBAL','percent','WEEKLY',null,'DR02',null,'DOL_INITIAL_CLAIMS'),
('NEW_ORDERS_DELTA_3M','L1','GLOBAL','index_points','MONTHLY',null,'DR02',null,'ISM_NEW_ORDERS'),
('CORE_PCE_3M_ANNUALIZED','L1','GLOBAL','percent','MONTHLY',null,'DR02',null,'BEA_CORE_PCE_PRICE_INDEX'),
('CORE_PCE_TARGET_DISTANCE','L1','GLOBAL','percentage_points','MONTHLY',null,'DR02',null,'CORE_PCE_3M_ANNUALIZED'),
('IP_3M_ANNUALIZED','L1','GLOBAL','percent','MONTHLY',null,'DR02',null,'FED_INDUSTRIAL_PRODUCTION'),
('REAL_GDP_QOQ_SAAR','L1','GLOBAL','percent','QUARTERLY',null,'DR02',null,'BEA_REAL_GDP'),
('RESERVES_13W_CHANGE','L1','GLOBAL','percent','WEEKLY',null,'DR03',null,'FED_RESERVE_BALANCES'),
('FLOW_PERCENTILE','L1','GLOBAL','score','WEEKLY',null,'DR03',null,'EQUITY_FLOWS_4W_AUM'),
('SP500_DISTANCE_MA200','L1','GLOBAL','percent','DAILY',null,'DR04',null,'SP500_CLOSE,SP500_MA200'),
('EW_MINUS_CW_RS60','L1','GLOBAL','percentage_points','DAILY',null,'DR04',null,'SP500_EQUAL_WEIGHT_TR,SP500_CAP_WEIGHT_TR'),
('SECTOR_RS20','L1','SECTOR','percentage_points','DAILY',null,'DR05',null,'SECTOR_TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('SECTOR_RS60','L1','SECTOR','percentage_points','DAILY',null,'DR05',null,'SECTOR_TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('SECTOR_RS20_ACCEL','L1','SECTOR','percentage_points','DAILY',null,'DR05',null,'SECTOR_RS20'),
('SECTOR_BREADTH_MA50','L1','SECTOR','percent','DAILY',null,'DR05',null,'CLOSE,UNIVERSE_MEMBERSHIP'),
('SECTOR_EPS_ACCEL_PCT','L1','SECTOR','percent','EVENT',null,'DR05',null,'EPS,UNIVERSE_MEMBERSHIP'),
('REVENUE_YOY','L1','INSTRUMENT','percent','QUARTERLY',null,'DR06',null,'REVENUE'),
('REVENUE_YOY_DELTA','L1','INSTRUMENT','percentage_points','QUARTERLY',null,'DR06',null,'REVENUE_YOY'),
('EPS_TTM_YOY','L1','INSTRUMENT','percent','QUARTERLY',null,'DR06',null,'EPS'),
('EBIT_MARGIN_TTM_DELTA','L1','INSTRUMENT','percentage_points','QUARTERLY',null,'DR06',null,'EBIT,REVENUE'),
('FCF','L1','INSTRUMENT','currency','QUARTERLY',null,'DR06,DR08',null,'OCF,CASH_CAPEX'),
('FCF_MARGIN','L1','INSTRUMENT','percent','QUARTERLY',null,'DR06',null,'FCF,REVENUE'),
('OCF_NET_INCOME','L1','INSTRUMENT','ratio','QUARTERLY',null,'DR06',null,'OCF,NET_INCOME'),
('BOOK_TO_BILL','L1','INSTRUMENT','ratio','QUARTERLY',null,'DR06',null,'BOOKINGS,BILLINGS'),
('BACKLOG_REVENUE_TTM','L1','INSTRUMENT','ratio','QUARTERLY',null,'DR06',null,'BACKLOG,REVENUE'),
('BACKLOG_PERCENTILE','L1','INSTRUMENT','score','QUARTERLY',null,'DR06',null,'BACKLOG_REVENUE_TTM'),
('CONSENSUS_EPS_REV30','L1','INSTRUMENT','percent','EVENT',null,'DR07',null,'CONSENSUS_EPS'),
('CONSENSUS_REVENUE_REV30','L1','INSTRUMENT','percent','EVENT',null,'DR07',null,'CONSENSUS_REVENUE'),
('GUIDANCE_MID_REV','L1','INSTRUMENT','percent','EVENT',null,'DR07',null,'GUIDANCE_LOW,GUIDANCE_HIGH'),
('EPS_SURPRISE','L1','INSTRUMENT','percent','EVENT',null,'DR07',null,'EPS,CONSENSUS_EPS'),
('PE_TTM','L1','INSTRUMENT','ratio','DAILY',null,'DR08',null,'CLOSE,EPS'),
('PE_PERCENTILE','L1','INSTRUMENT','score','DAILY',null,'DR08',null,'PE_TTM'),
('PE_PEER_SIGNED_PREMIUM','L1','INSTRUMENT','percent','DAILY',null,'DR08',null,'PE_TTM,PEER_MEMBERSHIP'),
('FCF_YIELD','L1','INSTRUMENT','percent','DAILY',null,'DR08',null,'FCF,CLOSE,SHARES_OUTSTANDING'),
('PEG_FORWARD','L1','INSTRUMENT','ratio','DAILY',null,'DR08',null,'CLOSE,CONSENSUS_EPS'),
('PEG_PERCENTILE','L1','INSTRUMENT','score','DAILY',null,'DR08',null,'PEG_FORWARD'),
('VALUATION_ASYMMETRY','L1','INSTRUMENT','ratio','EVENT',null,'DR08',null,'SCENARIO_BASE_FAIR_VALUE,SCENARIO_BEAR_FAIR_VALUE,CLOSE'),
('MA50','L1','INSTRUMENT','currency','DAILY',null,'DR09',null,'CLOSE'),
('MA200','L1','INSTRUMENT','currency','DAILY',null,'CONTEXT',null,'CLOSE'),
('RSI14','L1','INSTRUMENT','index_points','DAILY',null,'CONTEXT',null,'CLOSE'),
('DISTANCE_MA50','L1','INSTRUMENT','percent','DAILY',null,'DR09',null,'CLOSE,MA50'),
('MA50_CHANGE20','L1','INSTRUMENT','percent','DAILY',null,'DR09',null,'MA50'),
('RS20','L1','INSTRUMENT','percentage_points','DAILY',null,'DR09',null,'TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('RS5','L1','INSTRUMENT','percentage_points','DAILY',null,'CONTEXT',null,'TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('RS60','L1','INSTRUMENT','percentage_points','DAILY',null,'CONTEXT',null,'TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('RS252','L1','INSTRUMENT','percentage_points','DAILY',null,'CONTEXT',null,'TOTAL_RETURN_INDEX,SP500_CAP_WEIGHT_TR'),
('SIGNED_RVOL20','L1','INSTRUMENT','ratio','DAILY',null,'DR09',null,'CLOSE,VOLUME'),
('MSS_IMPROVEMENT_7D','L1','GLOBAL','score_delta','DAILY',null,'DR09',null,'MSS:canonical_history'),
('MSS_TODAY','L1','GLOBAL','score','DAILY',null,'DR09',null,'MSS:canonical_history'),
('DR06_ISSUER','L1','INSTRUMENT','score','EVENT',null,'DR09,DR10',null,'DR06:business_result'),
('DR07_ISSUER','L1','INSTRUMENT','score','EVENT',null,'DR09',null,'DR07:business_result'),
('ISSUER_LIMIT_RATIO','L1','PORTFOLIO','ratio','EVENT',null,'DR10',null,'PORTFOLIO_POSITION_VALUE,ETF_HOLDING_WEIGHT,ISSUER_LIMIT,FX_RATE'),
('SECTOR_LIMIT_RATIO','L1','PORTFOLIO','ratio','EVENT',null,'DR10',null,'PORTFOLIO_POSITION_VALUE,ETF_HOLDING_WEIGHT,UNIVERSE_MEMBERSHIP,SECTOR_LIMIT,FX_RATE'),
('FUNDAMENTAL_RISK_WEIGHT_PCT','L1','PORTFOLIO','percent','EVENT',null,'DR10',null,'DR06_ISSUER,PORTFOLIO_POSITION_VALUE,ETF_HOLDING_WEIGHT,FX_RATE'),
('NAV_DRAWDOWN','L1','PORTFOLIO','percent','DAILY',null,'DR10',null,'PORTFOLIO_UNIT_NAV'),
('DOWNSIDE_VOL','L1','PORTFOLIO','percent','DAILY',null,'DR10',null,'PORTFOLIO_UNIT_NAV'),
('DRAWDOWN_PERCENTILE','L1','PORTFOLIO','score','DAILY',null,'DR10',null,'NAV_DRAWDOWN'),
('DOWNSIDE_VOL_PERCENTILE','L1','PORTFOLIO','score','DAILY',null,'DR10',null,'DOWNSIDE_VOL'),
('CASH_SHORTFALL_RATIO','L1','PORTFOLIO','ratio','EVENT',null,'DR10',null,'PORTFOLIO_CASH,PORTFOLIO_POSITION_VALUE,MIN_CASH,FX_RATE');
-- Candidate hints are not rights. Explicit source/method/storage contract is required before ingest.
create table public.dr_source_contracts (
 source_contract_id bigint generated always as identity primary key,
 metric_code text not null references public.dr_metric_catalog(metric_code),
 provider text not null, series_code text not null, access_method text not null,
 source_url text not null, storage_status text not null default 'NEEDS_VALIDATION'
 check(storage_status in ('NEEDS_VALIDATION','NEEDS_PERMISSION','BLOCKED_TERMS','APPROVED')),
 rights_evidence text, approved_at timestamptz, valid_until timestamptz,
 unique(metric_code,provider,series_code,access_method),
 check(storage_status<>'APPROVED' or (nullif(rights_evidence,'') is not null and approved_at is not null))
);
create table public.dr_ingestion_runs (
 run_id text primary key, as_of timestamptz not null, started_at timestamptz not null default now(), calendar_version text not null
);
create table public.dr_ingestion_occurrences (
 occurrence_id bigint generated always as identity primary key, run_id text not null references public.dr_ingestion_runs(run_id),
 metric_code text not null references public.dr_metric_catalog(metric_code), scope_key text not null, variant_key text not null,
 period_key text not null, attempt integer not null check(attempt between 1 and 3), status text not null,
 retrieved_at timestamptz, watermark text, readback_ids jsonb, error_detail text,
 unique(run_id,metric_code,scope_key,variant_key,period_key,attempt)
);
create table public.dr_raw_observations (
 raw_id bigint generated always as identity primary key, metric_code text not null,
 scope_kind text not null, scope_key text not null, variant_key text not null, period_start date not null, period_end date not null,
 source_contract_id bigint not null references public.dr_source_contracts(source_contract_id),
 revision integer not null check(revision>=1), value numeric not null, unit text not null, currency text,
 release_id text not null, published_at timestamptz, retrieved_at timestamptz not null default now(),
 source_url text not null, payload_ref text, payload_sha256 text, quality text not null check(quality in ('VERIFIED','UNVERIFIED','CONFLICTED','REJECTED')),
 metadata jsonb not null default '{}'::jsonb,
 foreign key(metric_code,scope_kind) references public.dr_metric_catalog(metric_code,scope_kind),
 unique(metric_code,scope_key,variant_key,period_start,period_end,source_contract_id,revision),
 check(period_end>=period_start), check(published_at is null or published_at<=retrieved_at),
 check(nullif(scope_key,'') is not null and nullif(variant_key,'') is not null)
);
create function public.dr_raw_guard_v01() returns trigger language plpgsql security invoker set search_path='' as $$
begin
 if not exists (select 1 from public.dr_metric_catalog m where m.metric_code=new.metric_code and m.layer='L0' and m.legacy_indicator_code is null and (m.unit=new.unit or (m.unit='variant_unit' and new.unit in ('currency','currency_per_share','percent','percentage_points','ratio','index_points','shares')))) then
  raise exception 'invalid raw metric/unit or existing legacy canonical series';
 end if;
 if not exists (select 1 from public.dr_source_contracts s where s.source_contract_id=new.source_contract_id and s.metric_code=new.metric_code and s.storage_status='APPROVED' and s.approved_at<=new.retrieved_at and (s.valid_until is null or s.valid_until>=new.retrieved_at)) then
  raise exception 'source storage right not approved';
 end if;
 if new.period_end > (new.retrieved_at at time zone 'UTC')::date and new.metric_code not in ('CONSENSUS_EPS','CONSENSUS_REVENUE','CONSENSUS_EBITDA','CONSENSUS_FCF','GUIDANCE_LOW','GUIDANCE_HIGH','SCENARIO_BASE_FAIR_VALUE','SCENARIO_BEAR_FAIR_VALUE') then raise exception 'future actual period'; end if;
 -- A future fiscal period is valid only for a dated expectation, never an actual.
 if new.unit in ('currency','currency_per_share','currency_per_unit') and nullif(new.currency,'') is null then raise exception 'currency required'; end if;
 return new;
end $$;
create trigger dr_raw_guard before insert on public.dr_raw_observations for each row execute function public.dr_raw_guard_v01();
create table public.dr_technical_observations (
 tech_id bigint generated always as identity primary key, metric_code text not null, scope_kind text not null, scope_key text not null,
 variant_key text not null, as_of timestamptz not null, available_at timestamptz not null, method_version text not null,
 value numeric not null, unit text not null, quality text not null check(quality in ('VERIFIED','UNVERIFIED','CONFLICTED','REJECTED')),
 input_fingerprint text not null, calculated_at timestamptz not null default now(),
 foreign key(metric_code,scope_kind) references public.dr_metric_catalog(metric_code,scope_kind),
 unique(metric_code,scope_key,variant_key,as_of,method_version,input_fingerprint),
 check(available_at<=as_of)
);
create function public.dr_technical_guard_v01() returns trigger language plpgsql security invoker set search_path='' as $$
begin
 if not exists (select 1 from public.dr_metric_catalog m where m.metric_code=new.metric_code and m.layer='L1' and m.legacy_indicator_code is null and m.unit=new.unit) then
  raise exception 'invalid technical metric/unit or existing legacy canonical series';
 end if;
 return new;
end $$;
create trigger dr_technical_guard before insert on public.dr_technical_observations for each row execute function public.dr_technical_guard_v01();
create table public.dr_technical_lineage (
 lineage_id bigint generated always as identity primary key, tech_id bigint not null references public.dr_technical_observations(tech_id),
 raw_id bigint references public.dr_raw_observations(raw_id), legacy_observation_id bigint references public.market_observations(observation_id),
 parent_tech_id bigint references public.dr_technical_observations(tech_id),
 check(num_nonnulls(raw_id,legacy_observation_id,parent_tech_id)=1),
 check(parent_tech_id is null or parent_tech_id<tech_id),
 unique nulls not distinct(tech_id,raw_id,legacy_observation_id,parent_tech_id)
);
create table public.dr_business_results (
 result_id bigint generated always as identity primary key, run_id text not null references public.dr_ingestion_runs(run_id),
 indicator_code text not null check(indicator_code in ('DR02','DR03','DR04','DR05','DR06','DR07','DR08','DR09_ENTRY','DR09_EXIT','DR10')),
 model_version text not null, scope_kind text not null, scope_key text not null, variant_key text not null,
 as_of timestamptz not null, value numeric check(value between 0 and 100), lower_bound numeric not null check(lower_bound between 0 and 100),
 upper_bound numeric not null check(upper_bound between 0 and 100), coverage numeric not null check(coverage between 0 and 1),
 status text not null check(status in ('FULL_PILOT','PROVISIONAL','DATA_GAP','NOT_IMPLEMENTED')),
 input_fingerprint text not null, component_detail jsonb not null, calculated_at timestamptz not null default now(),
 unique(run_id,indicator_code,model_version,scope_kind,scope_key,variant_key),
 check(lower_bound<=upper_bound), check(value is null or (coverage=1 and status='FULL_PILOT' and value=lower_bound and value=upper_bound))
);
create table public.dr_business_lineage (
 result_id bigint not null references public.dr_business_results(result_id), tech_id bigint not null references public.dr_technical_observations(tech_id),
 primary key(result_id,tech_id)
);
-- Block accidental public API access and historical mutations.
do $$
declare t text;
begin
 foreach t in array array['dr_metric_catalog','dr_source_contracts','dr_ingestion_runs','dr_ingestion_occurrences','dr_raw_observations','dr_technical_observations','dr_technical_lineage','dr_business_results','dr_business_lineage'] loop
  execute format('alter table public.%I enable row level security',t);
  execute format('revoke all on table public.%I from public, anon, authenticated',t);
 end loop;
end $$;
create function public.dr_reject_mutation_v01() returns trigger language plpgsql security invoker set search_path='' as $$ begin raise exception 'append-only record'; end $$;
do $$ declare t text; begin
 foreach t in array array['dr_ingestion_runs','dr_ingestion_occurrences','dr_raw_observations','dr_technical_observations','dr_technical_lineage','dr_business_results','dr_business_lineage'] loop
  execute format('create trigger dr_append_only before update or delete on public.%I for each row execute function public.dr_reject_mutation_v01()',t);
 end loop;
end $$;
revoke execute on function public.dr_raw_guard_v01(),public.dr_technical_guard_v01() from public,anon,authenticated;
revoke execute on function public.dr_reject_mutation_v01() from public,anon,authenticated;
-- No activation, approval, data ingestion, MSS writes, scheduler changes or historical data changes in this migration.
commit;
