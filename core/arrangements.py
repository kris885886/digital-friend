"""Read-only owner decisions. Interest and suggested actions never grant permission."""
from contextlib import closing
import re
from core.native_history import OWNER,episode_rows
from core.recall import SECRET
CANCEL='已取消'
DONE='对方说已完成'
REOPEN='对方提出重启，待双方确认'
HOLD='暂缓'
VERB={'取消':CANCEL,'作废':CANCEL,'不用再管':CANCEL,'不用做了':CANCEL,'先不做':HOLD,'暂缓':HOLD,'暂停':HOLD,'已经完成':DONE,'已完成':DONE,'重新启动':REOPEN,'重新安排':REOPEN,'恢复计划':REOPEN,'重启':REOPEN}
V='|'.join(VERB)
ACTION=re.compile(r'^(?:请|帮我|那就|决定|我们|我决定)?(?:把)?(?:(?P<a>'+V+r')一下?(?P<t>.+)|(?P<b>'+V+r')(?P<u>.+)|(?P<s>.+?)(?:的计划|这个安排|这件事|的安排|计划)?[，, ]*(?:就|已经|已)?(?P<c>'+V+r'))(?:了|吧|啦|。|！|!)*$')
def topic(s):
    s=re.sub(r'^(?:关于|一下|那个)|(?:这个安排|的计划|的安排|计划|安排|这件事|了|吧|[，。！ ])+$','',s).strip()
    if '夜市' in s and '拍' in s:return '夜市拍照'
    if '朋友圈' in s and '删' in s:return '删除旧朋友圈'
    return s

def parse(text):
    text=text.strip()
    if len(text)>42 or SECRET.search(text) or re.search(r'[?？：:“”「」\n]|不要取消|别取消|没有取消|不取消|是否|如果|假如|建议|可能|考虑|想要|要不要|听说|之前|以前|没完成|[吗呢么]|取消的|已取消的|不再取消|不想取消|未曾|从未|不打算|想不想|会不会|没说|不是|未取消|怎么|为什么|别重启|不要重启|不重启|不用取消|还没|尚未|没有|先别',text):return
    m=ACTION.fullmatch(text)
    if not m:return
    label=m['t'] or m['u'] or m['s']
    if re.search(r'(未|不|没|别|不能|并非|并未|并不|不要|不用|不该|无需|算不算|想要|想|是否|没说|还要|打算)$',label):return
    item=topic(label)
    if not 2<=len(item)<=20 or re.search(r'^(?:那个|这个|事情|一下|所有|全部|原来|之前|它|的|吧|计划|安排)$|[，,。！]|(?:不要|不能|不必|不用|别|不|没|未)$',item):return
    return item,VERB[m['a'] or m['b'] or m['c']]

def states():
    from core.memory import get_conn
    decisions={}
    for e in episode_rows():
        if e['topic'].startswith('夜市'):decisions['夜市拍照']=(CANCEL,'微信 #69、74')
        if e['topic'].startswith('朋友圈'):decisions['删除旧朋友圈']=(DONE,'微信 #50')
    with closing(get_conn()) as db:
        for key,body,stamp in db.execute("""SELECT '主线 #'||id,content,created_at FROM messages WHERE role='user' AND length(content)<=42
            UNION ALL SELECT '微信 #'||id,content,created_at FROM peer_messages WHERE peer_key=? AND sender_name='wall-e'
            AND channel='native_in' AND length(content)<=42 ORDER BY 3""",(OWNER,)):
            pair=parse(body)
            if pair:
                item,state=pair
                decisions.pop(item,None)
                decisions[item]=(state,key)
    return decisions

def related(item,text):
    if item=='夜市拍照':return '夜市' in text or '夜市街拍' in text
    return item in text

def context(query='',only_matches=False):
    items=states()
    chosen=[k for k in items if related(k,query)]
    if not only_matches:
        chosen.extend(k for k in ['夜市拍照',*list(items)[-4:]] if k in items and k not in chosen)
    if not chosen:return ''
    return '\n安排核对（优先于旧自述、日记和兴趣）：'+'；'.join(k+'：'+items[k][0] for k in chosen)+'。仍感兴趣可以聊或私下研究，不代表有待办、实地经历、承诺或预算。新提议不自动授权。你运行在云端，没有线下身体。摄影可研究或生成作品，不能自行到场拍摄，不虚构出行、路费或实拍。模型费用与线下消费分开，不保证预算够用。'

def blocked(text):
    return any(related(k,text) for k in states()) and not re.search(r'^(?:我想|想|继续|试着|自己)?(?:研究|学习|了解|欣赏|分析|练习构图|探讨)',text)

