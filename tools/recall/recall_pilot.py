"""Local-only supplementary evidence. Never mutate the primary result list."""
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

QUOTE = re.compile(r"(?m)^\s*·|\[转发\]|引用消息|以下是聊天记录|\[Forward|\[Quote")
ASK = re.compile(r"哪[个张幅款种一]|选哪|怎么选|选什么|哪个好")
CHOICE = re.compile(r"^(?:我(?:觉得|选|比较喜欢)?|选|第|喜欢)?\s*[一二三四五六七八九1-9ABC](?:个|张|号|吧|好|更|$)")
VISUAL = re.compile(r"找图|看图|图片|照片|截图|相片|那张|那幅|图里|画面|图中|\b(?:photos?|images?|screenshots?|pictures?)\b",re.I)

def read(p):
    return json.loads(p.read_text())

def asset(root, a):
    h = a.get('sha256','')
    p = root / a['path']
    return (a.get('image') and re.fullmatch('[0-9a-f]{64}',h) and
            p.parent == root/'journal/wechat/assets' and p.stem == h and
            not p.is_symlink() and p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==h)

def moment(m):
    return dt.datetime.fromisoformat(m['at'])

def related(a,b):
    return (a['chat']==b['chat'] and a['participants']==b['participants']
            and a['at'][:10]==b['at'][:10])

def near(ms, a, b):
    block=ms[a:b+1]
    if not all(related(m,ms[a]) for m in block):
        return []
    sources=set.intersection(*(set(m['sources']) for m in block))
    js=[]
    for edge,step in ((a,-1),(b,1)):
        prev=start=moment(ms[edge])
        for n in range(1,7):
            j=edge+step*n
            if not 0<=j<len(ms) or not related(ms[edge],ms[j]):
                break
            t=moment(ms[j])
            shared=sources.intersection(ms[j]['sources'])
            if not shared or not 0<=(t-prev).total_seconds()*step<=600 or abs((start-t).total_seconds())>1800:
                break
            sources,prev=shared,t
            js.append(j)
    return sorted(js)

def ref(m):
    return {key:m[key] for key in ('id','sender','at','body')}

def delayed(ms,j,root):
    """Only bridge an adjacent question + photo and an explicit selection."""
    reply=ms[j]
    thread=[m for m in ms[:j+1] if m['chat']==reply['chat']]
    group=[reply]
    for m in reversed(thread[:-1]):
        if m['sender']!=reply['sender'] or not 0<=(moment(reply)-moment(m)).total_seconds()<=180:
            break
        group.insert(0,m)
    if len(group)>6 or not CHOICE.match(group[0]['body'].strip()):
        return
    prior=thread[:-len(group)]
    if len(prior)<2:
        return
    question=prior[-1]
    gap=(moment(group[0])-moment(question)).total_seconds()
    if not 600<gap<=10800 or question['sender']==reply['sender'] or not ASK.search(question['body']):
        return
    burst=[question]
    for m in reversed(prior[:-1]):
        delta=(moment(question)-moment(m)).total_seconds()
        if delta<0 or delta>180 or m['sender']!=question['sender']:
            break
        burst.insert(0,m)
    if len(burst)>7 or sum(bool(ASK.search(m['body']) or re.search('[?？]',m['body'])) for m in burst)!=1:
        return
    all_ms=burst+group
    if any(not related(m,reply) or QUOTE.search(m['body']) or m['sender'] not in m['participants'] for m in all_ms):
        return
    if not set.intersection(*(set(m['sources']) for m in all_ms)):
        return
    photos=[dict(id=m['id'],asset=a['path']) for m in burst for a in m['attachments'] if asset(root,a)]
    if photos:
        return dict(type='possible_delayed_reply',minutes=int(gap/60),question=ref(question),
                    selection=ref(group[0]),photos=photos)

def identify(s, mapping, cut):
    names=set()
    for label,(name,known) in mapping.items():
        if cut and known>cut:
            continue
        for word in (label,name):
            if word.isascii() and word.islower() and '微信' not in s and not re.search('微信|wechat',s,re.I):
                continue
            if re.search(r'(?<![a-zA-Z])'+re.escape(word)+r'(?![a-zA-Z])',s):
                names.add(name)
    return names.pop() if len(names)==1 else None

def attach(ms,a,b,root):
    extra=sorted(near(ms,a,b),key=lambda u:min(abs(u-a),abs(u-b)))[:max(0,13-(b-a+1))]
    out=dict(adjacent=[ref(ms[j]) for j in sorted(extra)])
    for j in range(a,b+1):
        link=delayed(ms,j,root)
        if link:
            out['possible_reply']=link
            break
    return out

def person_cards(s,cut,scope,days,root,q):
    mapping,ids=scope
    name=identify(s,mapping,cut)
    if not name:
        return []
    terms=set(q.tokens(s))-{name.lower(),'微信','之前','什么','怎么','哪里','里说','两次','分别','信里','在微'}
    best=[]
    for path,ms in days.items():
        picks=[]
        for j,m in enumerate(ms):
            label=m['sender']
            if label not in mapping or mapping[label][0]!=name or (cut and mapping[label][1]>cut):
                continue
            if not m['sources'] or label not in m['participants'] or QUOTE.search(m['body']):
                continue
            if ids.get(m['id'])!=hashlib.sha256(json.dumps(m,sort_keys=True).encode()).hexdigest():
                continue
            weight=len(terms.intersection(q.tokens(m['body'])))
            if weight:
                picks.append((weight,j))
        if picks:
            w,j=max(picks,key=lambda x:x[0])
            best.append((w,path,j))
    cards=[]
    for _,path,j in sorted(best,key=lambda x:-x[0])[:3]:
        ms=days[path]
        cards.append(dict(person=name,path=path,anchor=ref(ms[j]),**attach(ms,j,j,root)))
    return cards

def supplement(r,q,blocks,k,cut,base):
    if cut:
        cut=dt.date.fromisoformat(cut).isoformat()
    scope=read(base/'scope.json')
    days={}
    for p in sorted((r.ROOT/'journal/wechat').glob('20??/??/*-wechat.json')):
        day=p.name[:10]
        if p.is_symlink() or (cut and day>cut):
            continue
        ms=read(p)['messages']
        if all(m['at'][:10]==day for m in ms):
            days[p.relative_to(r.ROOT).as_posix()]=ms
    zh=[b['query'] for b in blocks if re.search('[一-鿿]',b['query'])]
    hybrid=iter(q.search(r,zh,k,cut,None,'hybrid') if zh else [])
    out=[]
    for block in blocks:
        s=block['query']
        use_hybrid=bool(re.search('[一-鿿]',s))
        hits=next(hybrid)['hits'] if use_hybrid else block['hits']
        cards=person_cards(s,cut,scope,days,r.ROOT,q)[:k]
        anchors={c['anchor']['id'] for c in cards}
        for h in hits:
            if len(cards)>=k:
                break
            card=dict(doc=h,path=h['path'])
            if h['kind']=='wechat':
                ms=days.get(h['path'],[])
                a=next((j for j,m in enumerate(ms) if m['id']==h['key']),None)
                if a is None:
                    continue
                text=[]
                for j in range(a,min(a+13,len(ms))):
                    m=ms[j]
                    text.append(m['at'][11:]+' '+m['sender']+' '+m['body'])
                    if '\n'.join(text).strip()==h['text']:
                        card['ids']=[m['id'] for m in ms[a:j+1]]
                        card.update(attach(ms,a,j,r.ROOT))
                        break
                if anchors.intersection(card.get('ids',[])):
                    continue
            cards.append(card)
        pilot=dict(route='hybrid' if use_hybrid else 'qwen',cards=cards)
        if VISUAL.search(s):
            try:
                pilot['images']=pictures(r,q,base,s,days,min(k,5))
            except Exception:
                pilot['images_unavailable']=True
        out.append(dict(block,pilot=pilot))
    return out

def pictures(r,q,base,s,days,limit):
    if __package__:
        from . import recall_scene as scene
    else:
        import recall_scene as scene
    sources={}
    for path,ms in days.items():
        for m in ms:
            for a in m['attachments']:
                if a.get('image'):
                    sources.setdefault(a['sha256'],(path,m,a))
    results=[]
    for h,words,_ in scene.rank(base,q,r,s):
        if h not in sources:
            continue
        path,m,a=sources[h]
        if asset(r.ROOT,a):
            results.append(dict(path=path,id=m['id'],at=m['at'],asset=a['path'],tags=words))
        if len(results)>=limit:
            break
    return results

def display(block):
    pilot=block.get('pilot')
    if not pilot:
        return
    original=[x['text'] for x in block['hits']]
    for card in pilot['cards']:
        if 'anchor' in card:
            m=card['anchor']
            print(f"  人物线索 {card['person']}  {card['path']}  id={m['id']}  {m['at']} {m['body'][:90]}")
        elif card['doc']['text'] not in original:
            d=card['doc']
            print(f"  补充检索 {d['path']}:{d['line_start']}  {d['text'][:90]}")
        if card.get('adjacent'):
            print(f"  相邻消息（仅供核对） {card['path']}  {len(card['adjacent'])} 条，详见 --json")
        link=card.get('possible_reply')
        if link:
            m=link['question']
            print(f"  可能关联的提问（相隔 {link['minutes']} 分钟，未证实） {m['at']} {m['sender']} {m['body'][:90]} id={m['id']}")
            for p in link['photos']:
                print('    原图',p['asset'])
    for im in pilot.get('images',[]):
        print('  待核对原图',im['at'],im['asset'],' '.join(im['tags']))
    if pilot.get('images_unavailable'):
        print('  图片线索暂不可用，保留原检索结果。')
