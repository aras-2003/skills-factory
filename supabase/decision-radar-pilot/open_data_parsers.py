"""Pure parsers for reviewed public M3 and TIC snapshots.
Input bytes are fetched separately under approved source contracts.
No network writes, credentials or automatic source approval here.
"""
import csv
import io
import re
import hashlib
from zipfile import ZipFile
from xml.etree import ElementTree as ET

M3_SHIPMENTS = ('AMTMVS','A21SVS','A27SVS','A31SVS','A32SVS','A33SVS','A34SVS','A35SVS','A36SVS','A37SVS','A39SVS')
M3_ORDERS = ('AMTMNO',)
NS = {'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}

def m3_xlsx(payload: bytes, kind: str, start_year=2021, end_year=2026, end_month=9):
    codes = M3_SHIPMENTS if kind == 'shipments' else M3_ORDERS if kind == 'orders' else ()
    if not codes or len(payload)>5_000_000: raise ValueError('invalid source profile')
    with ZipFile(io.BytesIO(payload)) as z:
        def xml(name):
            info=z.getinfo(name)
            if info.file_size>15_000_000: raise ValueError('oversized XML member')
            raw=z.read(info)
            if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper(): raise ValueError('unsafe XML')
            return ET.fromstring(raw)
        ss=[''.join(t.text or '' for t in s.findall('.//m:t',NS)) for s in xml('xl/sharedStrings.xml').findall('m:si',NS)]
        rows={c:[] for c in codes}
        for row in xml('xl/worksheets/sheet1.xml').findall('.//m:row',NS):
            values={}
            for c in row.findall('m:c',NS):
                v=c.find('m:v',NS)
                if v is None or v.text is None: continue
                col=re.sub(r'[0-9]','',c.attrib['r'])
                values[col]=ss[int(v.text)] if c.attrib.get('t')=='s' else v.text
            code=values.get('A')
            if code not in rows or not str(values.get('B','')).isdigit(): continue
            year=int(values['B'])
            if not start_year<=year<=end_year: continue
            for month in range(1,(end_month if year==end_year else 12)+1):
                col=chr(66+month)
                raw=values.get(col,'')
                if not raw.isdigit() or int(raw)<=0: raise ValueError(f'invalid M3 cell {code} {year} {col}')
                rows[code].append({'period':f'{year:04d}-{month:02d}-01','value':int(raw),'locator':f'{code},{year},{col}'})
        expected=(end_year-start_year)*12+end_month
        for code,data in rows.items():
            data.sort(key=lambda x:x['period'])
            if len(data)!=expected or len({x['period'] for x in data})!=expected: raise ValueError(f'coverage {code}')
        return {'sha256':hashlib.sha256(payload).hexdigest(),'rows':rows}

def tic_slt1(payload: bytes, start='2023-02', end='2026-09'):
    if len(payload)>5_000_000: raise ValueError('oversized TIC file')
    lines=list(csv.reader(io.StringIO(payload.decode('utf-8-sig')),delimiter='\t'))
    header=next((x for x in lines if x[:3]==['country','country_code','date']),None)
    if not header or header[14:16]!=['for_lt_eqty_pos','for_lt_eqty_net']: raise ValueError('unexpected TIC schema')
    result={'for_lt_eqty_pos':[],'for_lt_eqty_net':[]}
    for row in lines:
        if len(row)<16 or row[:2]!=['Grand Total','99996'] or not start<=row[2]<=end: continue
        if not re.fullmatch(r'\d{4}-\d{2}',row[2]): raise ValueError('bad date')
        for code,idx in [('for_lt_eqty_pos',14),('for_lt_eqty_net',15)]:
            if not re.fullmatch(r'-?\d+',row[idx]): raise ValueError('bad TIC value')
            result[code].append({'period':row[2]+'-01','value':int(row[idx]),'locator':'Grand Total 99996 '+code})
    for code,rows in result.items():
        rows.sort(key=lambda x:x['period'])
        y0,m0=map(int,start.split('-')); y1,m1=map(int,end.split('-'))
        expected=(y1-y0)*12+m1-m0+1
        if len(rows)!=expected or len({r['period'] for r in rows})!=expected: raise ValueError(f'coverage {code}')
    return {'sha256':hashlib.sha256(payload).hexdigest(),'rows':result}
