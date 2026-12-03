begin;
-- H.15 explicitly reports Treasury inflation-indexed constant-maturity 10Y.
-- Publication timestamp = scheduled 16:15 ET of dated Fed release (not exact first Treasury publication).
create function public.dr_ingest_h15_real10_v01(p_run text,p_source bigint,p_release date,p_html text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; rel text[]; hdr text[]; item text[]; i int; d date; val numeric; pub timestamptz; segment text; row_text text; h text; prev public.dr_raw_observations%rowtype; rid bigint; ids bigint[]:='{}'; latest date;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.metric_code<>'UST_REAL_10Y' or s.provider<>'Federal Reserve Board' or s.series_code<>'H15_REAL_CMT10'
 or s.access_method<>'FED_H15_DATED_CURRENT_HTML' or s.source_url<>'https://www.federalreserve.gov/releases/h15/' or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'unapproved H15 source'; end if;
 if extract(isodow from p_release)>5 or p_html is null or octet_length(p_html)>2000000 or strpos(p_html,'4:15pm')=0 then raise exception 'invalid H15 release evidence'; end if;
 rel:=regexp_match(p_html,'Release date: ([A-Za-z]+ [0-9]{1,2}, [0-9]{4})');
 if rel is null or to_date(rel[1],'Month DD, YYYY')<>p_release then raise exception 'release date mismatch'; end if;
 pub:=(p_release+time '16:15') at time zone 'America/New_York';
 if pub>p_retrieved then raise exception 'release not yet due'; end if;
 segment:=split_part(split_part(p_html,'>Inflation indexed ',2),'>Inflation-indexed long-term average',1);
 if segment='' then raise exception 'real yield section missing'; end if;
 row_text:=split_part(split_part(segment,'>10-year</th>',2),'</tr>',1);
 if row_text='' then raise exception 'real ten-year row missing'; end if;
 h:=encode(sha256(convert_to(p_html,'UTF8')),'hex');
 for i in 1..5 loop
  hdr:=regexp_match(p_html,'id="col'||i||'" class="colhead">([0-9]{4})<br>([A-Z][a-z]{2})<br>([0-9]{1,2})([*]?)</th>');
  if hdr is null then raise exception 'column date missing'; end if;
  d:=to_date(hdr[1]||' '||hdr[2]||' '||hdr[3],'YYYY Mon DD');
  item:=regexp_match(row_text,' col'||i||'"[^>]*>&nbsp;([0-9.-]*)&nbsp;</td>');
  if item is null or item[1]='' then continue; end if;
  if hdr[4]='*' or d>p_release or d<p_release-14 then raise exception 'invalid dated market observation'; end if;
  val:=item[1]::numeric;
  if val not between -20 and 30 then raise exception 'real yield range'; end if;
  select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key='REAL_CMT_H15' and period_end=d and release_id='H15-'||to_char(p_release,'YYYYMMDD') order by revision desc limit 1;
  if found then
   if prev.value is distinct from val or prev.published_at is distinct from pub then raise exception 'conflicting release'; end if;
   rid:=prev.raw_id;
  else
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values(s.metric_code,'GLOBAL','US','REAL_CMT_H15',d,d,p_source,1+(select coalesce(max(revision),0) from public.dr_raw_observations where source_contract_id=p_source and metric_code=s.metric_code and scope_key='US' and variant_key='REAL_CMT_H15' and period_end=d),val,'percent','H15-'||to_char(p_release,'YYYYMMDD'),pub,p_retrieved,s.source_url,h,'VERIFIED',
   jsonb_build_object('publication_time_status','OFFICIAL_SCHEDULED_TIME_AND_DATED_RELEASE','publication_evidence_url','https://www.federalreserve.gov/data/releaseschedule.htm','source_precision_decimals',2,'source_table','H15 Inflation indexed 10-year','release_date',p_release))
   returning raw_id into rid;
  end if;
  ids:=array_append(ids,rid); latest:=greatest(latest,d);
 end loop;
 if cardinality(ids)=0 then raise exception 'no real observations'; end if;
 return jsonb_build_object('raw_ids',ids,'latest_period',latest,'published_at',pub,'sha256',h);
end $$;
revoke execute on function public.dr_ingest_h15_real10_v01(text,bigint,date,text,timestamptz) from public,anon,authenticated;
commit;