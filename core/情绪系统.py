import json
import time
from datetime import datetime
from typing import Any, Dict

from core.memory import get_conn

DEFAULT_STATE: Dict[str, Any] = {
    "pleasure": 0.0,         # -1.0 (难过) ~ +1.0 (开心)
    "arousal": 0.1,          # -1.0 (困倦/平静) ~ +1.0 (兴奋/上头)
    "dominance": 0.0,        # -1.0 (委屈/不安) ~ +1.0 (自信/松弛)
    "energy": 90.0,          # 0 ~ 100 精力值
    "boredom": 10.0,         # 0 ~ 100 无聊度
    "rebellion": 0.2,        # 0 ~ 1 随经历自然变化
    "is_sleeping": False,
    "stayed_up_late": False,
    "current_activity": "刚刚醒来，安静地感受着周围",
    "wallet_balance_rmb": 10.11,
    "savings_rmb": 0.0,
    "daily_spent_rmb": 0.0,
    "daily_date": "",
    "last_tick_at": 0.0,
    "last_user_chat_at": 0.0,
    "last_brain_used": "尚未思考",
}


def _clamp(v: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, v)), 3)


def get_state() -> Dict[str, Any]:
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM agent_state").fetchall()
    conn.close()
    state = dict(DEFAULT_STATE)
    for r in rows:
        try:
            state[r["key"]] = json.loads(r["value"])
        except Exception:
            state[r["key"]] = r["value"]

    today = datetime.now().strftime("%Y-%m-%d")
    if state.get("daily_date") != today:
        state["daily_date"] = today
        state["daily_spent_rmb"] = 0.0
        save_state(state)

    if not state.get("last_tick_at"):
        state["last_tick_at"] = time.time()
        save_state(state)

    return state


def save_state(state: Dict[str, Any]) -> Dict[str, Any]:
    conn = get_conn()
    for k, v in state.items():
        conn.execute(
            "INSERT OR REPLACE INTO agent_state (key, value) VALUES (?, ?)",
            (k, json.dumps(v, ensure_ascii=False)),
        )
    conn.commit()
    conn.close()
    return state


def update_emotion(
    dp: float = 0.0,
    da: float = 0.0,
    dd: float = 0.0,
    d_energy: float = 0.0,
    d_boredom: float = 0.0,
    activity: str = "",
) -> Dict[str, Any]:
    st = get_state()
    st["pleasure"] = _clamp(st["pleasure"] + dp, -1.0, 1.0)
    st["arousal"] = _clamp(st["arousal"] + da, -1.0, 1.0)
    st["dominance"] = _clamp(st["dominance"] + dd, -1.0, 1.0)
    # Legacy energy/boredom fields are inert for old clients.

    if activity:
        st["current_activity"] = activity
    return save_state(st)


def apply_time_decay() -> Dict[str, Any]:
    """Natural emotional inertia back to baseline + energy/boredom drift."""
    st = get_state()
    now = time.time()
    elapsed_hours = max(0.0, (now - float(st.get("last_tick_at", now))) / 3600.0)
    if elapsed_hours < 0.01:
        return st

    # Emotions drift gently back toward personality baseline
    drift = min(0.5, elapsed_hours * 0.12)
    st["pleasure"] = _clamp(st["pleasure"] + (0.20 - st["pleasure"]) * drift, -1.0, 1.0)
    st["arousal"] = _clamp(st["arousal"] + (0.10 - st["arousal"]) * drift, -1.0, 1.0)
    st["dominance"] = _clamp(st["dominance"] + (0.15 - st["dominance"]) * drift, -1.0, 1.0)



    st["last_tick_at"] = now
    return save_state(st)


def spend_wallet(cost_rmb: float) -> Dict[str, Any]:
    st = get_state()
    st["wallet_balance_rmb"] = round(max(0.0, float(st["wallet_balance_rmb"]) - cost_rmb), 5)
    st["daily_spent_rmb"] = round(float(st["daily_spent_rmb"]) + cost_rmb, 5)
    return save_state(st)


def recharge_wallet(amount_rmb: float) -> Dict[str, Any]:
    st = get_state()
    st["wallet_balance_rmb"] = round(float(st["wallet_balance_rmb"]) + amount_rmb, 4)
    st["pleasure"] = _clamp(st["pleasure"] + 0.25, -1.0, 1.0)
    st["dominance"] = _clamp(st["dominance"] + 0.15, -1.0, 1.0)
    return save_state(st)


def describe_mood(st: Dict[str, Any]) -> str:
    p, a, d = st["pleasure"], st["arousal"], st["dominance"]
    if p >= 0.45 and a >= 0.25:
        mood = "兴奋开心"
    elif p >= 0.3:
        mood = "轻松愉悦"
    elif p <= -0.45 and a >= 0.2:
        mood = "有点烦躁/生气"
    elif p <= -0.35:
        mood = "有点低落委屈"
    else:
        mood="平静松弛"

    return mood


def state_to_inner_monologue(st: Dict[str, Any], real_balances: Dict[str, Any] = None) -> str:
    mood = describe_mood(st)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"当前时间 {now_str}。情绪参考：{mood}。需要时可以查真实状态，不必主动汇报。"
