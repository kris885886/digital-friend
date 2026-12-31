"""Spending feedback and per-task accounting. Never persist tool arguments or results."""
import json,re,sqlite3,time,logging
from contextlib import closing
from pathlib import Path
from datetime import datetime,timezone,timedelta
PATH=Path(__file__).resolve().parent.parent/'preferences'/'economy.sqlite'
TZ=timezone(timedelta(hours=8))
def connect():
    PATH.parent.mkdir(exist_ok=True)
    db=sqlite3.connect(PATH,timeout=2)
    db.execute('CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,stamp REAL,kind TEXT,data TEXT)')
    db.execute('CREATE INDEX IF NOT EXISTS by_kind ON ledger(kind,id)')
    return db

def record(kind,data):
    try:
        with closing(connect()) as db,db:
            db.execute('INSERT INTO ledger(stamp,kind,data) VALUES(?,?,?)',(time.time(),kind,json.dumps(data,ensure_ascii=False)))
    except (OSError,sqlite3.Error):
        logging.warning('Optional spending log unavailable')

def last(kind):
    if not PATH.exists():return {}
    try:
        with closing(connect()) as db:
            r=db.execute('SELECT data FROM ledger WHERE kind=? ORDER BY id DESC LIMIT 1',(kind,)).fetchone()
            return json.loads(r[0]) if r else {}
    except (ValueError,sqlite3.Error,OSError):return {}

def report(summary=False):
    from core.memory import get_conn
    from core.config import load_config
    now=datetime.now(TZ)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    with closing(get_conn()) as db:
        spent,wx,prior=db.execute("""SELECT SUM(CASE WHEN created_at>=? THEN cost_rmb ELSE 0 END),
          SUM(CASE WHEN created_at>=? AND task_type LIKE 'wechat%' THEN cost_rmb ELSE 0 END),
          SUM(CASE WHEN created_at<? THEN cost_rmb ELSE 0 END) FROM usage_log WHERE created_at>=?""",
          (start,start,start,start-86400)).fetchone()
    plan=last('plan')
    budget=float(load_config().get('daily_budget_rmb',10))
    if summary:return dict(spent=round(spent or 0,5),wx=round(wx or 0,5),budget=budget)
    target=budget*plan.get('percent',100)/100
    task=last('wechat')
    info=f"北京时间{now:%H:%M} 账本估算今日¥{spent or 0:.3f}，其中微信¥{wx or 0:.3f}。昨日记录¥{prior or 0:.3f}。日预算¥{budget:g}，参考目标¥{target:.2f}，{plan.get('mode','均衡')}。"
    if task:
        info+=f"上次微信工具任务{len(task['rounds'])}轮，输入{sum(task['rounds'])} Token，估计¥{task['cost']:.4f}。"
    return info

def prompt():
    return '\n'+report()+last('plan').get('reason','')+'\n按进展、体验与开销自己权衡，可推迟低价值重复探索，必要时深入，不牺牲核实、聊天或承诺。可在NOTE前另写 PLAN: {"percent":80,"mode":"均衡","reason":"取舍理由"}。percent是日预算参考比例1到100，模式节约/均衡/详读决定旧工具长输出保留量，不改变账户、权限、模型或硬上限。建议可接受、试行、暂缓、拒绝或改主意。\n'

def adopt(raw):
    from core.perspective import safe
    m=re.search(r'(?m)^PLAN[:：][ \t]*(\{[^\n]+\})[ \t]*$',raw)
    if not m:return
    try:d=json.loads(m[1])
    except ValueError:return
    if not isinstance(d,dict) or set(d)!={'percent','mode','reason'}:return
    if type(d['percent'])!=int or not 1<=d['percent']<=100 or d['mode'] not in ('均衡','节约','详读') or not safe(d['reason']):return
    if d!=last('plan'):record('plan',d)

SCHEMA={'type':'function','function':{'name':'review_output','description':'按编号取回本任务较早工具的完整结果，不重复执行。','parameters':{'type':'object','properties':{'number':{'type':'integer'}},'required':['number']}}}
class Buffer:
    def __init__(self):
        self.data={}
        self.limit={'节约':240,'均衡':540,'详读':1800}.get(last('plan').get('mode'),540)
    def compact(self,msgs):
        # Only previous rounds. The latest batch and requested re-reads stay intact.
        start=max((i for i,m in enumerate(msgs) if m.get('tool_calls')),default=0)
        allowed={tc.get('id') for m in msgs[:start] for tc in m.get('tool_calls',[])
                 if tc.get('function',{}).get('name') in ('run_command','read_file','fetch_web_page','list_files','get_system_info')}
        for i,m in enumerate(msgs[:start]):
            if m.get('role')!='tool' or m.get('tool_call_id') not in allowed or i in self.data:continue
            s=m['content']
            if isinstance(s,str) and len(s)>self.limit+100:
                self.data[i]=s
                m['content']=s[:self.limit//2]+f'\n[省略中段，review_output(number={i})可取回，勿重跑]\n'+s[-self.limit//2:]
    def restore(self,args):
        try:
            i=json.loads(args)['number']
            if type(i)==int and i in self.data:return self.data[i]
        except (ValueError,TypeError,KeyError):pass
        return '当前任务无此编号'

