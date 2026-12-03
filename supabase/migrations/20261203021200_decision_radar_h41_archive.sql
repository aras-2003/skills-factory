begin;
-- Dated H.4.1 archive + reviewed official calendar. Table 1 weekly average, not Wednesday spot.
-- published_at is the official scheduled release time corroborated by the dated archive, not a measured HTTP timestamp.
create function public.dr_ingest_h41_archive_v01(p_run text,p_source bigint,p_release date,p_week_end date,p_html text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; dt text; cell text; avgcell text; labelcell text; r text[]; val numeric; pub timestamptz; prev public.dr_raw_observations%rowtype; rid bigint; h text; url text; cal text;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.metric_code<>'FED_RESERVE_BALANCES' or s.provider<>'Federal Reserve Board' or s.series_code<>'H41_TABLE1_RESERVE_BALANCES_WEEK_AVERAGE' or s.access_method<>'FED_H41_DATED_ARCHIVE_HTML'
 or s.source_url<>'https://www.federalreserve.gov/releases/h41/' or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'unapproved H41 source'; end if;
 if p_release not in ('2026-08-27','2026-09-03','2026-09-10','2026-09-17','2026-09-24','2026-10-01','2026-10-08','2026-10-15','2026-10-22','2026-10-29','2026-11-05','2026-11-12','2026-11-19','2026-11-27') or extract(isodow from p_week_end)<>3 or p_release-p_week_end not in (1,2) then raise exception 'release not in reviewed official calendar'; end if;
 pub:=(p_release+time '16:30') at time zone 'America/New_York';
 if pub>p_retrieved or p_html is null or octet_length(p_html)>15000000 then raise exception 'future or missing/large archive'; end if;
 url:='https://www.federalreserve.gov/releases/h41/'||to_char(p_release,'YYYYMMDD')||'/';
 cal:='https://www.federalreserve.gov/newsevents/'||to_char(p_release,'YYYY')||'-'||lower(to_char(p_release,'FMMonth'))||'.htm';
 r:=regexp_match(p_html,'Release Date:[[:space:]]*([A-Za-z]+ [0-9]{1,2}, [0-9]{4})');
 if r is null or to_date(r[1],'Month DD, YYYY')<>p_release then raise exception 'archive release date mismatch'; end if;
 avgcell:=split_part(split_part(p_html,'id="t2h1c2"',2),'</td>',1);
 if strpos(avgcell,'Averages of daily figures')=0 then raise exception 'week-average header missing'; end if;
 cell:=split_part(split_part(p_html,'id="t2h2c1"',2),'</td>',1);
 r:=regexp_match(cell,'([A-Z][a-z]{2} [0-9]{1,2}, [0-9]{4})');
 if strpos(cell,'Week ended')=0 or r is null or to_date(r[1],'Mon DD, YYYY')<>p_week_end then raise exception 'week-end mismatch'; end if;
 -- IDs are anchored to the actual row label, allowing table row shifts.
 select regexp_match(z,'id="(t2r[0-9]+)c1"') into r from unnest(string_to_array(p_html,'</td>')) z where strpos(z,'Reserve balances with Federal Reserve Banks')>0 and z~'id="t2r[0-9]+c1"' limit 1;
 if r is null then raise exception 'reserve balance row missing'; end if;
 labelcell:=split_part(split_part(p_html,'id="'||r[1]||'c1"',2),'</td>',1);
 if strpos(labelcell,'Reserve balances with Federal Reserve Banks')=0 then raise exception 'reserve label mismatch'; end if;
 cell:=split_part(split_part(p_html,'id="'||r[1]||'c2"',2),'</td>',1);
 if strpos(cell,'t2h1c2')=0 or strpos(cell,'t2h2c1')=0 then raise exception 'wrong column'; end if;
 r:=regexp_match(cell,'>([0-9]{1,3}(?:,[0-9]{3})+)</span>');
 if r is null then raise exception 'reserve value missing'; end if;
 val:=replace(r[1],',','')::numeric*1000000; -- source reports millions USD
 if val not between 100000000000 and 10000000000000 then raise exception 'reserve balance QA range'; end if;
 h:=encode(sha256(convert_to(p_html,'UTF8')),'hex');
 select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key='WEEK_AVG_USD' and period_end=p_week_end order by revision desc limit 1;
 if found then
  if prev.value is distinct from val or prev.published_at is distinct from pub then raise exception 'conflicting archive vintage'; end if;
  rid:=prev.raw_id;
 else
  insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,currency,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
  values(s.metric_code,'GLOBAL','US','WEEK_AVG_USD',p_week_end-6,p_week_end,p_source,1,val,'currency','USD','H41-'||to_char(p_release,'YYYYMMDD'),pub,p_retrieved,url,h,'VERIFIED',
  jsonb_build_object('publication_time_status','OFFICIAL_CALENDAR_AND_DATED_ARCHIVE','publication_evidence_url',cal,'table','Table 1: reserve balances with Federal Reserve Banks, weekly average','source_unit','millions USD','scale_factor',1000000,'source_vintage','DATED_ARCHIVE'))
  returning raw_id into rid;
 end if;
 return jsonb_build_object('raw_id',rid,'value',val,'period_end',p_week_end,'published_at',pub,'sha256',h);
end $$;
revoke execute on function public.dr_ingest_h41_archive_v01(text,bigint,date,date,text,timestamptz) from public,anon,authenticated;
commit;