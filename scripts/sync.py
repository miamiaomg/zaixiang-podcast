import argparse, datetime as dt, email.utils, json, pathlib, re, urllib.request, xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr
PID='698e4e7a94ea4ea35faefd63'
BASE='https://www.xiaoyuzhoufm.com'
FEED=pathlib.Path('feed.xml')

def request(url, method='GET', headers=None):
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers=headers or {}), timeout=30)

def page(url):
    with request(url) as r:
        if r.status != 200: raise ValueError('Page unavailable')
        return r.read().decode('utf-8')

def walk(x):
    if isinstance(x,dict):
        yield x
        for v in x.values(): yield from walk(v)
    elif isinstance(x,list):
        for v in x: yield from walk(v)

def metadata(source):
    m=re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',source,re.S)
    if not m: raise ValueError('No structured metadata; stopping')
    return list(walk(json.loads(m.group(1))))

def validate_audio(url,size,mime):
    if not re.fullmatch(r'https://media\.xyzcdn\.net/'+PID+r'/[A-Za-z0-9_-]+\.(m4a|mp3)',url): raise ValueError('Unexpected audio URL')
    with request(url,'HEAD') as r:
        if r.status!=200 or int(r.headers.get('Content-Length','0'))!=size or r.headers.get_content_type()!=mime: raise ValueError('Audio HEAD mismatch')
    with request(url,headers={'Range':'bytes=0-1023'}) as r:
        if r.status!=206 or r.headers.get('Content-Range')!=f'bytes 0-1023/{size}' or len(r.read(1025))!=1024: raise ValueError('Audio range mismatch')

def item(m, check=validate_audio):
    eid=m['eid']; media=m['media']; url=m['enclosure']['url']; size=int(media['size']); mime=media['mimeType']; duration=int(m['duration'])
    if not re.fullmatch('[a-f0-9]{24}',eid) or m['pid']!=PID or m['status']!='NORMAL' or m['payType']!='FREE' or m['isPrivateMedia'] is not False or media['source']['mode']!='PUBLIC' or media['source']['url']!=url: raise ValueError('Not a verified public episode')
    date=dt.datetime.fromisoformat(m['pubDate'].replace('Z','+00:00'))
    if date.tzinfo is None or date>dt.datetime.now(dt.timezone.utc) or not m['title'].strip() or not m['description'].strip() or size<1024 or duration<=0 or mime not in ('audio/mp4','audio/mpeg'): raise ValueError('Invalid episode metadata')
    check(url,size,mime)
    fields=[('title',m['title']),('description',m['description']),('content:encoded',m.get('shownotes') or m['description']),('link',BASE+'/episode/'+eid),('guid',eid),('pubDate',email.utils.format_datetime(date.astimezone(dt.timezone.utc),usegmt=True))]
    lines=['    <item>']
    for tag,val in fields:
        attr=' isPermaLink="false"' if tag=='guid' else ''
        lines.append(f'      <{tag}{attr}>{escape(val)}</{tag}>')
    lines += [f'      <enclosure url={quoteattr(url)} length="{size}" type={quoteattr(mime)} />',f'      <itunes:duration>{duration}</itunes:duration>','      <itunes:explicit>false</itunes:explicit>','      <itunes:episodeType>full</itunes:episodeType>','    </item>']
    return '\n'.join(lines)+'\n',date

def merge(original, records, check=validate_audio):
    channel=ET.fromstring(original).find('channel'); old=channel.findall('item'); ids=[i.findtext('guid') for i in old]
    if not old or len(set(ids))!=len(ids) or None in ids: raise ValueError('Invalid existing feed')
    latest=max(email.utils.parsedate_to_datetime(i.findtext('pubDate')) for i in old)
    new=[]; seen=set(ids)
    for m in records:
        if m['eid'] in seen: continue
        fragment,date=item(m,check)
        if date<=latest: raise ValueError('Unexpected older episode; review manually')
        new.append((date,fragment)); seen.add(m['eid'])
    if not new: return original
    match=re.search(r'(?m)^\s*<item>',original)
    if not match: raise ValueError('Unexpected RSS layout')
    result=original[:match.start()]+''.join(f for _,f in sorted(new,reverse=True))+original[match.start():]
    after=ET.fromstring(result).find('channel').findall('item')
    if len(after)!=len(old)+len(new) or [ET.tostring(i) for i in after[len(new):]]!=[ET.tostring(i) for i in old]: raise ValueError('Existing episode changed')
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument('--episode'); p.add_argument('--apply',action='store_true'); a=p.parse_args()
    original=FEED.read_text(); existing={i.findtext('guid') for i in ET.fromstring(original).find('channel').findall('item')}
    if a.episode:
        if not re.fullmatch('[a-f0-9]{24}',a.episode): raise ValueError('Invalid episode ID')
        ids=[a.episode]
    else:
        source=page(BASE+'/podcast/'+PID); data=metadata(source)
        ids=list(dict.fromkeys(re.findall(r'/episode/([a-f0-9]{24})',source)+[x['eid'] for x in data if x.get('pid')==PID and isinstance(x.get('eid'),str)]))
        if not existing.intersection(ids): raise ValueError('No known episodes in source; stopping')
    records=[]
    for eid in ids:
        if eid in existing: continue
        if not re.fullmatch('[a-f0-9]{24}',eid): raise ValueError('Invalid ID')
        candidates=[x for x in metadata(page(BASE+'/episode/'+eid)) if x.get('eid')==eid and x.get('pid')==PID and 'media' in x]
        if not candidates: raise ValueError('Missing episode metadata')
        records.append(candidates[0])
    result=merge(original,records)
    print(f'{len(records)} new episodes; '+('apply' if a.apply else 'dry run'))
    if a.apply and result!=original:
        tmp=FEED.with_suffix('.tmp'); tmp.write_text(result); tmp.replace(FEED)
if __name__=='__main__': main()
