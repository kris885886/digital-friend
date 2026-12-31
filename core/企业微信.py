"""
Official Enterprise WeChat (WeCom / 企业微信) integration.
Supports:
  - Callback URL verification (GET /api/wecom/callback)
  - Encrypted XML message receiving & decryption (POST /api/wecom/callback)
  - Proactive text messaging to your WeChat via WeCom self-built app API
"""
import base64
import hashlib
import struct
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, Optional, Tuple

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from core.config import load_config, save_config

_TOKEN_CACHE: Dict[str, Any] = {"token": "", "expires_at": 0.0, "key": ""}


def _get_wecom_cfg() -> Dict[str, Any]:
    return load_config().get("wecom") or {}


def is_wecom_configured(cfg: Optional[Dict[str, Any]] = None) -> bool:
    wc = (cfg or _get_wecom_cfg())
    return bool(
        wc.get("enabled")
        and (wc.get("corp_id") or "").strip()
        and (wc.get("agent_id") or "").strip()
        and (wc.get("secret") or "").strip()
    )


def verify_signature(token: str, timestamp: str, nonce: str, msg_encrypt: str, msg_signature: str) -> bool:
    items = sorted([token, timestamp, nonce, msg_encrypt])
    sha1 = hashlib.sha1("".join(items).encode("utf-8")).hexdigest()
    return sha1 == msg_signature


def _decode_aes_key(encoding_aes_key: str) -> bytes:
    key_str = encoding_aes_key.strip()
    # WeCom EncodingAESKey is 43 base64 chars without padding '='
    pad = "=" * ((4 - len(key_str) % 4) % 4)
    raw = base64.b64decode(key_str + pad)
    if len(raw) != 32:
        raise ValueError(f"EncodingAESKey 解码长度异常（期望 32 字节，实际 {len(raw)} 字节）")
    return raw


def decrypt_message(encoding_aes_key: str, msg_encrypt: str, expected_corp_id: str = "") -> str:
    aes_key = _decode_aes_key(encoding_aes_key)
    iv = aes_key[:16]
    cipher_bytes = base64.b64decode(msg_encrypt)
    cipher = Cipher(algorithms.AES(aes_key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    plain_padded = decryptor.update(cipher_bytes) + decryptor.finalize()

    # Remove PKCS#7 padding (32-byte block size)
    pad_len = plain_padded[-1]
    if pad_len < 1 or pad_len > 32:
        raise ValueError("Invalid PKCS#7 padding")
    content = plain_padded[:-pad_len]

    # Format: 16-byte random + 4-byte msg_len (big-endian) + msg + corp_id
    if len(content) < 20:
        raise ValueError("Decrypted payload too short")
    msg_len = struct.unpack(">I", content[16:20])[0]
    msg_bytes = content[20 : 20 + msg_len]
    corp_id = content[20 + msg_len :].decode("utf-8", errors="ignore").strip()

    if expected_corp_id and corp_id and corp_id != expected_corp_id.strip():
        raise ValueError(f"CorpID mismatch: got {corp_id}, expected {expected_corp_id}")
    return msg_bytes.decode("utf-8")


def parse_encrypted_xml(xml_text: str) -> str:
    root = ET.fromstring(xml_text)
    encrypt = root.findtext("Encrypt")
    if not encrypt:
        raise ValueError("Missing <Encrypt> element in XML")
    return encrypt.strip()


def parse_decrypted_message(xml_text: str) -> Dict[str, str]:
    root = ET.fromstring(xml_text)
    return {
        "msg_type": (root.findtext("MsgType") or "").strip(),
        "from_user": (root.findtext("FromUserName") or "").strip(),
        "to_user": (root.findtext("ToUserName") or "").strip(),
        "content": (root.findtext("Content") or "").strip(),
        "msg_id": (root.findtext("MsgId") or "").strip(),
        "event": (root.findtext("Event") or "").strip(),
    }


def remember_user_id_if_empty(user_id: str) -> None:
    if not user_id:
        return
    cfg = load_config()
    wc = cfg.setdefault("wecom", {})
    if not (wc.get("default_user_id") or "").strip():
        wc["default_user_id"] = user_id.strip()
        save_config(cfg)


async def get_access_token(force: bool = False) -> str:
    wc = _get_wecom_cfg()
    corp_id = (wc.get("corp_id") or "").strip()
    secret = (wc.get("secret") or "").strip()
    if not corp_id or not secret:
        raise ValueError("尚未配置企业微信 corp_id 或 secret")

    cache_key = f"{corp_id}:{secret[:8]}"
    now = time.time()
    if not force and _TOKEN_CACHE["key"] == cache_key and _TOKEN_CACHE["token"] and now < _TOKEN_CACHE["expires_at"]:
        return _TOKEN_CACHE["token"]

    url = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.get(url, params={"corpid": corp_id, "corpsecret": secret})
        r.raise_for_status()
        data = r.json()

    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"获取 access_token 失败: {data.get('errmsg')} (errcode={data.get('errcode')})")

    token = data["access_token"]
    expires_in = int(data.get("expires_in", 7200))
    _TOKEN_CACHE["token"] = token
    _TOKEN_CACHE["expires_at"] = now + max(60, expires_in - 180)
    _TOKEN_CACHE["key"] = cache_key
    return token


def _split_text_chunks(text: str, max_bytes: int = 1800) -> list:
    chunks = []
    current = ""
    for ch in text:
        if len((current + ch).encode("utf-8")) > max_bytes:
            if current:
                chunks.append(current)
            current = ch
        else:
            current += ch
    if current:
        chunks.append(current)
    return chunks or [text]


async def send_text_message(content: str, to_user: Optional[str] = None) -> Tuple[bool, str]:
    wc = _get_wecom_cfg()
    if not is_wecom_configured(wc):
        return False, "企业微信尚未启用或缺少必填参数"

    target = (to_user or wc.get("default_user_id") or "").strip()
    if not target:
        return False, "尚未填写接收人的企业微信 UserID（也可先在企业微信里给她发一句话自动绑定）"

    agent_id_str = str(wc.get("agent_id") or "").strip()
    if not agent_id_str.isdigit():
        return False, "AgentId 必须是数字"
    agent_id = int(agent_id_str)

    try:
        token = await get_access_token()
        url = "https://qyapi.weixin.qq.com/cgi-bin/message/send"
        async with httpx.AsyncClient(timeout=15.0) as client:
            for chunk in _split_text_chunks(content):
                payload = {
                    "touser": target,
                    "msgtype": "text",
                    "agentid": agent_id,
                    "text": {"content": chunk},
                    "safe": 0,
                }
                r = await client.post(url, params={"access_token": token}, json=payload)
                r.raise_for_status()
                data = r.json()
                # Refresh token once if expired
                if data.get("errcode") in (40014, 42001):
                    token = await get_access_token(force=True)
                    r = await client.post(url, params={"access_token": token}, json=payload)
                    r.raise_for_status()
                    data = r.json()
                if data.get("errcode", 0) != 0:
                    return False, f"{data.get('errmsg')} (errcode={data.get('errcode')})"
        return True, "ok"
    except Exception as exc:
        return False, str(exc)


async def push_proactive_to_wecom(text: str) -> None:
    """Fire-and-forget helper called from life.py when the AI initiates a message or help alert."""
    wc = _get_wecom_cfg()
    if not is_wecom_configured(wc) or not (wc.get("default_user_id") or "").strip():
        return
    ok, msg = await send_text_message(text)
    if not ok:
        print(f"[WeCom Push Warning] {msg}")
