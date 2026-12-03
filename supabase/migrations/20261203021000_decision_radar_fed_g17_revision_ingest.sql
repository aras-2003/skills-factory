begin;
-- Explicit 2026 G.17 annual-revision archive parser. Exact basis and RSS release receipt.
-- A future revision or markup change requires a reviewed profile, not a silent fallback.
create function public.dr_ingest_fed_g17_revision_v01(p_run text,p_source bigint,p_html text,p_rss text,p_retrieved timestamptz)
returns jsonb language plpgsql volatile security invoker set search_path='' as $$
declare rr public.dr_ingestion_runs%rowtype; s public.dr_source_contracts%rowtype; segment text; row_text text;
 headers text[]; cells text[]; a text[]; pub timestamptz; pub_count int; y int; m int; d date; val numeric;
 h text; rss_hash text; prev public.dr_raw_observations%rowtype; rid bigint; ids bigint[]:='{}'; inserted int:=0; reused int:=0; n int;
begin
 select * into rr from public.dr_ingestion_runs where run_id=p_run;
 if not found or p_retrieved is null or p_retrieved>rr.as_of or p_retrieved>clock_timestamp() then raise exception 'invalid run/retrieval time'; end if;
 select * into s from public.dr_source_contracts where source_contract_id=p_source for update;
 if not found or s.provider<>'Federal Reserve Board' or s.metric_code<>'FED_INDUSTRIAL_PRODUCTION' or s.series_code<>'G17_TOTAL_IP_SA_2022'
 or s.access_method<>'FED_G17_REVISION_20261124_HTML_RSS' or s.source_url<>'https://www.federalreserve.gov/releases/g17/revisions/20261124/table1a_rev.htm'
 or s.storage_status<>'APPROVED' or s.approved_at>p_retrieved or (s.valid_until is not null and s.valid_until<p_retrieved) then raise exception 'exact G17 source not approved'; end if;
 if p_html is null or p_rss is null or octet_length(p_html)>1000000 or octet_length(p_rss)>2000000 or p_rss~*'<!DOCTYPE|<!ENTITY' then raise exception 'invalid payload size or RSS'; end if;
 select count(*),max(x.pub::timestamptz) into pub_count,pub
 from xmltable(xmlnamespaces('http://www.w3.org/1999/02/22-rdf-syntax-ns#' as rdf,'http://purl.org/rss/1.0/' as r,'http://purl.org/dc/elements/1.1/' as dc),
 '/rdf:RDF/r:item' passing xmlparse(document ltrim(p_rss,chr(65279)))
 columns title text path 'r:title',pub text path 'dc:date',link text path 'r:link',description text path 'r:description') x
 where x.title='G.17 Annual Revision Released' and x.pub like '2026-11-24T%' and x.description like '%20261124/DefaultRev.htm%';
 if pub_count<>1 or pub is distinct from '2026-11-24 12:00:00-05'::timestamptz or pub>p_retrieved then raise exception 'missing or conflicting RSS release receipt'; end if;
 if strpos(p_html,'IP&nbsp;(2022=100)')=0 then raise exception '2022 base marker missing'; end if;
 segment:=split_part(p_html,'IP&nbsp;(2022=100)',2);
 headers:=regexp_match(segment,'<th headers=" hdr62 " id=(hdr[0-9]+)>2026</th>');
 if headers is null then raise exception 'expected 2026 index-level header missing'; end if;
 row_text:=split_part(split_part(segment,'<th headers=" hdr62 " id='||headers[1]||'>2026</th>',2),'</tr>',1);
 select array_agg(x[2] order by x[1]::int) into cells from regexp_matches(row_text,'<td headers=" hdr([0-9]+) hdr62 '||headers[1]||'">([^<]*)</td>','g') x;
 if cardinality(cells) is distinct from 17 or cells[11]<>'&nbsp;' or cells[12]<>'&nbsp;' then raise exception 'unexpected monthly/quarterly table shape'; end if;
 h:=encode(sha256(convert_to(p_html,'UTF8')),'hex'); rss_hash:=encode(sha256(convert_to(p_rss,'UTF8')),'hex');
 for m in 1..10 loop
  if cells[m]!~'^[0-9]+([.][0-9]+)?$' then raise exception 'non-numeric IP value'; end if;
  val:=cells[m]::numeric;
  if val not between 50 and 200 then raise exception 'IP QA range'; end if;
  d:=make_date(2026,m,1);
  select * into prev from public.dr_raw_observations where source_contract_id=p_source and metric_code='FED_INDUSTRIAL_PRODUCTION' and scope_key='US' and variant_key='SA_2022_100' and period_start=d order by revision desc limit 1;
  if found then
   if prev.value is distinct from val or prev.published_at is distinct from pub then raise exception 'conflicting immutable archive vintage'; end if;
   rid:=prev.raw_id; reused:=reused+1;
  else
   insert into public.dr_raw_observations(metric_code,scope_kind,scope_key,variant_key,period_start,period_end,source_contract_id,revision,value,unit,release_id,published_at,retrieved_at,source_url,payload_sha256,quality,metadata)
   values('FED_INDUSTRIAL_PRODUCTION','GLOBAL','US','SA_2022_100',d,(d+interval '1 month - 1 day')::date,p_source,1,val,'index_points','G17-ANNUAL-REVISION-20261124',pub,p_retrieved,s.source_url,h,'VERIFIED',
   jsonb_build_object('basis_year',2022,'seasonally_adjusted',true,'archive_table','1A total IP','publication_evidence_url','https://www.federalreserve.gov/feeds/g17.xml','publication_evidence_sha256',rss_hash,'publication_time_status','OFFICIAL_RSS_RELEASE','source_series_code',s.series_code))
   returning raw_id into rid; inserted:=inserted+1;
  end if;
  ids:=array_append(ids,rid);
 end loop;
 select count(*) into n from public.dr_raw_observations where source_contract_id=p_source and raw_id=any(ids);
 if n<>10 then raise exception 'G17 readback mismatch'; end if;
 return jsonb_build_object('metric_code','FED_INDUSTRIAL_PRODUCTION','inserted',inserted,'reused',reused,'readback_count',n,'verified_pit',n,'raw_ids',to_jsonb(ids),'sha256',h,'rss_sha256',rss_hash,'published_at',pub);
end $$;
revoke execute on function public.dr_ingest_fed_g17_revision_v01(text,bigint,text,text,timestamptz) from public,anon,authenticated;
commit;
