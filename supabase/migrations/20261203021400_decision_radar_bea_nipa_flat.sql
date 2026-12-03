begin;
-- Exact primary-source BEA NIPA flat-file vintage. No FRED, no reconstruction from rounded rates.
-- HTTP Last-Modified is a conservative file-version timestamp, checked against official release time.
create function public.dr_ingest_bea_nipa_20261125_v01(p_run text,p_source bigint,p_content text,p_last_modified timestamptz,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; variant text; pat text; x text[]; d date; e date; val numeric; scale numeric; u text; curr text; h text; n int; rid bigint; ids bigint[]:='{}'; latest date; prev public.dr_raw_observations%rowtype; check_rate numeric; lv numeric; bv numeric;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.provider<>'BEA' or s.access_method<>'BEA_NIPA_FLAT_20261125' or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'unapproved BEA source'; end if;
 if s.metric_code='BEA_CORE_PCE_PRICE_INDEX' and s.series_code='DPCCRG' and s.source_url='https://apps.bea.gov/national/Release/TXT/NipaDataM.txt' then
 variant:='NIPA_2017_100_SA'; pat:='(^|\n)DPCCRG,2026M(0[789]|10),"([0-9.]+)"'; scale:=1; u:='index_points'; curr:=null; n:=4;
 elsif s.metric_code='BEA_REAL_GDP' and s.series_code='A191RX' and s.source_url='https://apps.bea.gov/national/Release/TXT/NipaDataQ.txt' then
 variant:='NIPA_CHAINED_2017_USD_SAAR'; pat:='(^|\n)A191RX,2026Q([123]),"([0-9,]+)"'; scale:=1000000; u:='currency'; curr:='USD'; n:=3;
 else raise exception 'wrong BEA series mapping'; end if;
 if p_last_modified is null or p_last_modified<'2026-11-25 13:30:00+00'::timestamptz or p_last_modified>'2026-11-25 13:35:00+00'::timestamptz or p_last_modified>p_retrieved then raise exception 'unverified BEA file vintage'; end if;
 if p_content is null or octet_length(p_content)>100000000 or left(p_content,24) not like '%SeriesCode,Period,Value%' then raise exception 'invalid BEA file'; end if;
 h:=encode(sha256(convert_to(p_content,'UTF8')),'hex');
 for x in select regexp_matches(p_content,pat,'g') loop
 if scale=1 then d:=make_date(2026,x[2]::int,1); e:=(d+interval '1 month -1 day')::date;
 else d:=make_date(2026,(x[2]::int-1)*3+1,1); e:=(d+interval '3 months -1 day')::date; end if;
 val:=replace(x[3],',','')::numeric*scale;
 if val<=0 then raise exception 'invalid BEA level'; end if;
 select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key=variant and period_end=e and release_id='BEA-20261125' order by revision desc limit 1;
 if found then
 if prev.value is distinct from val or prev.published_at is distinct from p_last_modified then raise exception 'conflicting BEA vintage'; end if; rid:=prev.raw_id;
 else
 insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,currency,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
 values(s.metric_code,'GLOBAL','US',variant,d,e,p_source,1,val,u,curr,'BEA-20261125',p_last_modified,p_retrieved,s.source_url,h,'VERIFIED',
 jsonb_build_object('source_series',s.series_code,'publication_time_status','OFFICIAL_RELEASE_AND_HTTP_LAST_MODIFIED','official_release_time','2026-11-25T13:30:00Z','file_last_modified',p_last_modified,'scale_factor',scale,'base_year',2017,'source_table',case when scale=1 then 'NIPA 2.8.4 line 6' else 'NIPA 1.1.6 line 1' end))
 returning raw_id into rid;
 end if;
 ids:=array_append(ids,rid); latest:=greatest(latest,e);
 end loop;
 if cardinality(ids)<>n or (select count(distinct period_end) from public.dr_raw_observations where raw_id=any(ids))<>n then raise exception 'BEA history incomplete or duplicate'; end if;
 select value into lv from public.dr_raw_observations where raw_id=any(ids) and period_end=latest;
 select value into bv from public.dr_raw_observations where raw_id=any(ids) and period_end=(select max(period_end) from public.dr_raw_observations where raw_id=any(ids) and period_end<latest);
 -- Independent cross-check against the BEA published rounded GDP q/q and PCE m/m.
 check_rate:=case when scale=1 then (lv/bv-1)*100 else (power(lv/bv,4)-1)*100 end;
 if round(check_rate,1)<>(case when scale=1 then 0.3 else 4.3 end) then raise exception 'BEA published-rate cross-check failed'; end if;
 return jsonb_build_object('raw_ids',ids,'latest_period',latest,'variant',variant,'published_at',p_last_modified,'sha256',h,'published_rate_crosscheck',round(check_rate,1));
end $$;
revoke execute on function public.dr_ingest_bea_nipa_20261125_v01(text,bigint,text,timestamptz,timestamptz) from public,anon,authenticated;
commit;