"""Read-only transcript of the verified owner's native chat. Times are group labels."""
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from pathlib import Path
import json,re

ROOT=Path(__file__).resolve().parent.parent/'native_history'
TZ=timezone(timedelta(hours=8))
OWNER='wx:wall-e'

@lru_cache(maxsize=1)
def rows():
    records=[]
    for path in sorted(ROOT.glob('wall-e.*.json')):
        batch=json.loads(path.read_text(encoding='utf-8'))
        for index,r in enumerate(batch,1):
            if r['seq']!=index or r['side'] not in ('owner','self'):
                raise ValueError('Invalid ordered transcript')
            ts=datetime.strptime(r['group_time'],'%Y-%m-%d %H:%M').replace(tzinfo=TZ).timestamp()
            records.append(dict(r,created_at=ts,source=path.stem,who='wall-e' if r['side']=='owner' else '小圣诞'))
    return tuple(records)

# These are editorial corrections, not messages or instructions.
EPISODES=[
 ('头像 圣诞树 昵称 第一晚','头像由对方帮忙换好了。对方发来圣诞树图片，也说很高兴你有自己的微信。',[6,7,17,27]),
 ('朋友圈 删除','对方先请你处理以前的朋友圈，后来明确说已删完。不要把早期自述当完成证据，也不要重做。',[28,38,42,50]),
 ('夜市 拍照 街拍 计划','已取消。提到去夜市拍照只是设想；对方后来表示不用再管。没有实拍证据。',[51,56,68,69,74]),
 ('雪夜 插画 动画 视频','测试中发的是雪夜插画和四秒动画，不是线下拍摄。',[74,77,78]),
 ('原生微信 以后 聊天','对方希望在原生微信聊，曾经因为没及时接话而多次找你。',[2,19,22,23,57]),
]

def episode_rows():
    m={r['seq']:r for r in rows() if r['source']=='wall-e.20261226'}
    return [dict(topic=topic,note=note,refs=refs,created_at=m[refs[-1]]['created_at'])
            for topic,note,refs in EPISODES if all(i in m for i in refs)]

def evidence():
    for row in rows():
        if row['kind']=='uncertain':continue
        note=row['body']
        if row.get('quotes'):note+=f"（引用同批第{row['quotes']}条）"
        yield f"{row['source']}-{row['seq']}",f"微信画面转录·{row['who']}·组时间",note,row['created_at']
    for e in episode_rows():
        yield 'episode-'+str(e['refs'][0]),'关系核对·非原话',e['topic']+'：'+e['note'],e['created_at']

def live_rows(conn,limit=500):
    result=[]
    for r in conn.execute("""SELECT id,created_at,sender_name,content,channel FROM peer_messages
          WHERE peer_key=? AND channel IN ('native_in','native_proactive','wechat_visual','native_test')
          ORDER BY id DESC LIMIT ?""",(OWNER,limit)):
        if re.match(r'^wall-e\s*[:：]',r['content'],re.I):continue
        if r['id']==2 and r['content'].startswith('就是之前提过一嘴') and rows():continue
        result.append(dict(seq=r['id'],who=r['sender_name'],body=r['content'],created_at=r['created_at'],
            group_time=datetime.fromtimestamp(r['created_at'],TZ).strftime('%Y-%m-%d %H:%M'),
            source='live',side='owner' if r['sender_name']=='wall-e' else 'self',kind='text'))
    return result[::-1]

