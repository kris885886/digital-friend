"""Read-only ranking over memories and original utterances. No vector service or migration."""
import math
import re
import time
from collections import Counter
from datetime import datetime
from difflib import SequenceMatcher

OWNER_KEYS=('', 'owner','wx:wall-e')
NOISE=re.compile(r'红点|未读|没[有啥]*新消息|安全提醒|登录验证|设备.{0,4}限制|系统通知|扫码登录|清[掉空]通知')
PREFERENCE=re.compile(r'我(?:现在|最|一直|更|不再|不)?(?:喜欢|讨厌|想要|希望|不想|不喜欢|叫|住在)|以后|记住|改成|别再|不再|不用再|其实我|现在改|纠正')
SECRET=re.compile(r'验证码|密码|口令|密钥|api[ _-]?key|token[:=]|sk-[A-Za-z0-9_-]{10,}',re.I)
SKIP={'记得','还记','得我','什么','怎么','你说','我说','我们','之前','没有','这个','那个','你还','一下','的吗','是不是','你们','当时','关于','事情','知道','你是','说过','过的','的话','一个','聊天','微信','以后','你的','我的','那里','哪个','在哪','时候','昨天','今天','已经','现在','最近','还是','就是','喜欢','可以','你想','一下','一下子','一下吗','一下吧'}
def terms(text):
    out=set()
    for part in re.findall(r'[一-鿿]+|[a-z0-9]+',text.lower()):
        if part.isascii():
            if len(part)>1: out.add(part)
        else:
            out.update(part[i:i+n] for n in (2,3) for i in range(len(part)-n+1))
    return out-SKIP

def normalize(text):
    return re.sub(r'[\W_]+','',text.lower())

def sources(conn,peer):
    owner=peer in OWNER_KEYS
    if owner:
        sql="SELECT * FROM memories WHERE coalesce(peer_key,'') IN ('','owner','wx:wall-e')"
        rows=conn.execute(sql)
    else:
        rows=conn.execute('SELECT * FROM memories WHERE peer_key=?',(peer,))
    for r in rows:
        d=dict(r)
        if d.get('category') in ('noise','trivial'): continue
        content=d['content']
        match=re.search(r'说：「(.*?)」，我回了',content,re.S)
        d['evidence']=match.group(1) if match else content
        d['origin']='对话摘要' if match else '记忆摘要'
        yield d
    if not owner: return
    from core.native_history import evidence,live_rows
    outgoing=((f"self-{r['seq']}",'小圣诞自述·未经核实',r['body'],r['created_at'])
              for r in live_rows(conn) if r['side']=='self' and not SECRET.search(r['body']))
    from itertools import chain
    for key,origin,line,stamp in chain(evidence(),outgoing):
        yield dict(id=key,content=line,evidence=line,origin=origin,category='chat',importance=7,
                   emotion_intensity=.25,access_count=0,archived=0,created_at=stamp,last_accessed_at=stamp,
                   peer_key='wx:wall-e',channel='native_archive')
    for sql,origin in [
        ("SELECT id,content,created_at FROM messages WHERE role='user'",'主线原话'),
        ("SELECT id,content,created_at FROM peer_messages WHERE peer_key='wx:wall-e' AND sender_name='wall-e' AND channel IN ('wechat_visual','native_in')",'微信识读')]:
        for r in conn.execute(sql):
            line=r['content'].strip()
            if len(line)<2 or re.match(r'^wall-e\s*[:：]',line): continue
            yield dict(id=f"{origin}-{r['id']}",content=line,evidence=line,origin=origin,
                       category='chat',importance=7 if PREFERENCE.search(line) else 5,
                       emotion_intensity=.25,access_count=0,archived=0,created_at=r['created_at'],
                       last_accessed_at=r['created_at'],peer_key='owner',channel=origin)

def search(conn,query,limit,peer,retention):
    now=time.time()
    q=terms(query)
    clean=normalize(query)
    if len(clean)<2 or limit<=0:return [],[]
    explicit_noise=bool(NOISE.search(query))
    docs=[]
    freq=Counter()
    for item in sources(conn,peer):
        line=item['evidence']
        if SECRET.search(item['content']): continue
        if item['origin']=='主线原话' and now-item['created_at']<60 and normalize(line)==clean:
            continue
        hits=terms(line)&q
        exact=clean in normalize(line)
        if not hits and not exact:continue
        freq.update(hits)
        docs.append((item,hits,exact))
    ranked=[]
    for item,hits,exact in docs:
        line=item['evidence']
        raw=item['origin'] in ('主线原话','微信识读') or '转录·wall-e' in item['origin']
        noisy=NOISE.search(line) and not explicit_noise
        if noisy and not raw and not exact and len(hits)<3:continue
        if not exact and len(hits)==1 and len(q)>4 and item["origin"]!="关系核对·非原话" and len(next(iter(hits)))<3 and not re.search(r'\d',next(iter(hits))):
            continue
        overlap=len(hits)/max(1,len(q))
        strength=sum((1.4 if len(t)>2 else 1)/math.sqrt(freq[t]) for t in hits)
        age=max(0,now-item['created_at'])/86400
        vivid=retention(item['last_accessed_at'],item['importance'],item['emotion_intensity'],min(4,item['access_count']),now,item['category'])
        score=2.6*overlap+math.log1p(strength)+2.5*exact+(.8 if raw else 0)+.23*vivid+.035*item['importance']+.6/(1+age/14)
        if item['origin']=='关系核对·非原话' and (len(hits)>=2 or exact or len(q)<=2 or hits & {'头像','夜市','雪夜','街拍','视频','昵称','插画','删除'}):
            score+=4.5
        if '转录·小圣诞' in item['origin']:score+=.45
        if PREFERENCE.search(line): score+=.4
        if raw and re.search(r'改成|改叫|不再|现在更|纠正|之前说错|以后叫',line):
            score+=.75
        if noisy:score-=1.55
        if not exact and score<1.68:continue
        item.update(rank_score=round(score,4),retention=vivid,relevance=round(overlap,4))
        ranked.append(item)
    ranked.sort(key=lambda a:(a['rank_score'],a['created_at']),reverse=True)
    active,cold,used=[],[],[]
    for d in ranked:
        group=cold if d['archived'] else active
        if len(group)>=(1 if d['archived'] else limit):continue
        key=normalize(d['evidence'])[:240]
        if not key or any(key in k or k in key or SequenceMatcher(None,key,k).ratio()>.76 for k in used):continue
        if d['archived'] and d['relevance']<.25: continue
        used.append(key)
        group.append(d)
    return active,cold

def render(items):
    lines=[]
    for d in sorted(items,key=lambda x:x['created_at']):
        when=datetime.fromtimestamp(d['created_at']).strftime('%Y-%m-%d %H:%M')
        lines.append(f"{when} {d['origin']} {d['evidence'][:170]}")
    return '\n'.join(lines) or '没有找到可靠依据，不要猜。'

