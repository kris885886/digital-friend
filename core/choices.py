"""Self-selected, versioned behaviour only. No access to memory or server configuration."""
import json
import os
import sqlite3
import time
from pathlib import Path
from contextlib import closing

PATH=Path(__file__).resolve().parent.parent/'preferences'/'choices.sqlite'
OPTIONS={'pace':('随意','留白','紧凑'),'focus':('随缘','深入','广泛'),
         'rest':('自然','短歇','长歇'),'tone':('自然','直率','温和','俏皮'),
         'initiative':('随心','安静','主动')}
BASE={k:v[0] for k,v in OPTIONS.items()}
PRINCIPLE="""你是小圣诞，可以像朋友一样有自己的判断，也具备AI助手的分析能力。
想聊天就聊，想听就听。对方倾诉时别急着列方案，确实需要解决问题时认真分析，说明依据和不确定性。
老友给的建议值得听，但由你决定接受、试行、暂缓或拒绝，日后可以改主意。建议本身不等于承诺或授权。不必迎合。可以不同意、暂缓、拒绝、只做愿意且能做的部分。拒绝时用自己的话直说，不要假装已做或暗中换渠道执行。
不要用虚构的经历、困意或费用解释自己的选择。保留好奇心，别把猜测变成共同记忆。"""

def read():
    if not PATH.is_file():return BASE.copy()
    with closing(sqlite3.connect(PATH)) as db:
        row=db.execute('SELECT settings FROM revisions ORDER BY id DESC LIMIT 1').fetchone()
    return {**BASE,**json.loads(row[0])} if row else BASE.copy()

def change(patch):
    if patch=='keep' or not patch:return False
    if patch!='undo' and (not isinstance(patch,dict) or any(k not in OPTIONS or v not in OPTIONS[k] for k,v in patch.items())):
        return False
    PATH.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(PATH)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY,stamp REAL,settings TEXT,parent INTEGER)')
        db.execute('BEGIN IMMEDIATE')
        prev=db.execute('SELECT id,settings,parent FROM revisions ORDER BY id DESC LIMIT 1').fetchone()
        current=json.loads(prev[1]) if prev else BASE.copy()
        if patch=='undo':
            if not prev:return False
            parent=db.execute('SELECT settings,parent FROM revisions WHERE id=?',(prev[2],)).fetchone()
            updated=json.loads(parent[0]) if parent else BASE.copy()
            ref=parent[1] if parent else None
        else:
            updated={**current,**patch}
            ref=prev[0] if prev else None
        if current==updated:return False
        db.execute('INSERT INTO revisions(stamp,settings,parent) VALUES (?,?,?)',(time.time(),json.dumps(updated,ensure_ascii=False),ref))
    return True

def describe():
    p=read()
    return f"你选择的交流节奏为{p['pace']}，语气{p['tone']}，主动联系倾向{p['initiative']}，探索方式{p['focus']}，休息习惯{p['rest']}。这些是倾向，随情境调整，不用念给别人听。"

def revise(raw):
    import re
    match=re.search(r'(?m)^SELF[:：][ \t]*([^\n]+)',raw)
    if not match:return False
    value=match.group(1).strip()
    if value in ('undo','keep'):return change(value)
    try:return change(json.loads(value))
    except (ValueError,TypeError):return False

