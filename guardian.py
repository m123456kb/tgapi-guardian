"""guardian.py — 反登录守护核心：新设备登录监测、Flood/2FA 保护与处置

TG Guardian Monitor — merged into the tgapi panel (v0.8.18)
Author: TG https://t.me/ziixiix
- v0.6.0-panel.1: MERGED into the tgapi code panel process (step 1). The
  guardian logic now runs as a module inside the panel, on the panel's own
  Telegram sessions (one session per account, one watcher). The standalone
  monitor's env/KV session handling is GONE: no SESSION_STRING, no KV
  session restore, no session-string upload to the Worker (red line — panel
  sessions live in the panel's volume, that IS the persistence). All Worker
  and Bot API HTTP goes through GuardianBackend (guardian_backend.py); this
  file contains no urllib / api.telegram.org usage. The disconnect watchdog
  no longer exits the process (that would kill the panel too) — a dead
  account is disabled + alerted and re-resolved on later cycles. Temp
  clients (freeze / 2FA flood / probe / onboard) use temp session files
  under sessions/_guardian_tmp and are deleted after use. Onboarding a new
  account finishes by copying its temp session file into a panel session
  file (never by uploading the session string).
- v0.5.33: 提交防丢竞态修复 + 登录全程提速（配合 Worker v1.4.39）——Worker 不再在 /pending 下发时抹除验证码/二级密码（监控有多个探针式 /pending 读法会丢弃载荷：_onboard_item、_qr_still_active、启动与换号同步，探针读会把没人处理的提交烧掉），改由消费性回报在 /onboard-status 落地时清除；监控端给每次提交记内存标记（记录 key + submit_seq + 密钥本身），同一提交最多试一次，重复下发不会重复登录；回报带上所处理快照的 submit_seq，Worker 据此区分当前提交的裁定与迟到的旧回报，旧回报不再覆盖新提交（修 2026-12-07 凌晨实测：迟到的 code_sent 回报把已提交的验证码和密码整条覆盖，登录静默丢失）。SMS 添加流程从主循环拆出专用任务 run_onboard_worker：唤醒事件直达、活跃流程（记录创建 15 分钟内）每 1 秒轮询、空闲 120 秒，不再排在会话检查周期后面；发码/提交的唤醒指令路径不变，仍是立即执行。
- v0.5.32: 一次性表单登录提速（配合 Worker v1.4.38）——添加页面改成接码面板式静态表单：验证码和二级密码一次提交，记录带密码时监控端在同一次处理里直接试二级密码（对了当场完成，不再先报 awaiting_2fa 等第二轮提交）；提交唤醒带 onboard_submit 指令点名记录，监控端按指令重试读 /pending（最多 4 次、每次隔 2 秒）直到看见 code_received/password_received 立刻处理，不再被 KV 同步延迟拖到下一轮 120 秒轮询；添加流程进行中（记录创建 15 分钟内）主循环改每 5 秒轮询兜底，空闲时仍是 120 秒。
- v0.5.31: Mini App 扫码登录——添加账号改走机器人里的 Mini App 页面（配合 Worker v1.4.34）：添加记录带 via="miniapp" 时，扫码二维码不再发聊天照片，改把 PNG 经 /onboard-status 回报给 Worker、由页面显示（聊天不刷屏，二维码只出现在页面里）；唤醒指令本身不带记录字段，扫码任务开始前先用一次 /pending 读确认 via。短信验证码流程和旧记录（无 via）行为不变。
- v0.5.30: 修待确认设备记录挂死——监控端处理完设备决定（放行/自动注销）从不回写 Worker，暂停期间没处理的记录在会话消失或监控重启重建基线后与本地名单脱节，KV 里永远停在待确认、/status 一直显示（2026-11-28 主账号 3 条 11-25/26 的记录卡了 3 天）。新增 POST /device-decision 回写：决定执行完立刻回写，check_once 丢弃已消失的待确认时回写 gone，每轮轮询再对账兜底（KV 还挂 pending 但本地名单没有的：已在基线→allow、否则→gone；记录太新或本地状态为空时跳过）。配合 Worker v1.4.32。
- v0.5.29: 修恢复保护后积压告警瞬间齐发（2026-11-27 恢复保护后主账号连跑两次 Flood、触发次数第 3/4 次叠加、恢复估算被抬到 6 小时）：暂停期间沉默计时冻结——恢复保护时给暂停前积压的验证码/新设备告警重新计满沉默窗口（rebase_at），不再一恢复就按超时自动触发Flood保护/注销；同一账号 10 分钟内已触发过 Flood 的，后续自动触发Flood保护合并跳过，不再叠加触发次数。手动点的按钮不受影响。Worker 不变。
- v0.5.28: 短信登录唤醒带指令——点「短信登录」后唤醒消息直接带 onboard_code 指令，监控端收到就发验证码，不再等 KV 同步到 /pending（修 2026-11-24 点短信登录后验证码一直没发、发 /code 被拒的问题）；/code 接受 pending_send 状态的记录，/code 和 /2fa 提交后也立刻唤醒监控端。配合 Worker v1.4.30。
- v0.5.27: 扫码登录唤醒带指令——点「扫码登录」后唤醒消息直接带 onboard_qr 指令，监控端收到就启动扫码任务发二维码，不再等 KV 同步到 /pending（修 2026-11-23 点扫码后唤醒轮询读到旧状态、二维码一直没发的问题）；停止按钮、/stop_qr、/cancel_add 带 onboard_qr_stop 指令，扫码任务立刻停。配合 Worker v1.4.29。
- v0.5.26: 修扫码登录点「停止扫码登录」后还继续发二维码——唤醒消息到达时立刻跑一次添加账号检查（不再只等主循环下一轮），扫码循环每发一张新二维码前先确认添加记录还在（记录没了/被取消就立刻停）；配合 Worker v1.4.26 的 /stop_qr 文字指令。
- v0.5.25: 扫码登录添加账号——/add_account 可选短信登录或扫码登录（扫码需两个设备，二维码 30 秒有效、过期自动刷新最多 10 次，照片下有「停止扫码登录」按钮）；扫码在后台任务里跑，不挡主循环；扫错账号自动退出。
- v0.5.24: 暂停保护：/pause_guard [账号] [分钟] 暂停自动注销/自动触发Flood保护/持续Flood触发（告警照常发、按钮手动点照常生效），/resume_guard 恢复；pause_until 存在 Worker 设置里随 /pending 下发（-1=一直暂停，毫秒时间戳=到点自动恢复并提醒「保护已恢复」）。
- v0.5.22: 会话失效自愈——connect 遇到 AuthKeyDuplicated（同一会话在两个 IP 同时使用被 Telegram 作废）不再崩溃循环，改成告警「会话失效」等主人 /remove_account + /add_account 重新登录；心跳顺带把当前会话的 StringSession 存到 Worker KV，启动时优先用 KV 里的会话恢复（无状态部署重启不丢会话，环境变量只作种子）。
- v0.5.23: 修重新登录被死会话挡住——/add_account 时若账号还挂着一个未授权的旧会话（比如已被作废的种子会话），先把它丢弃再建全新会话发验证码，不再拿死会话去请求验证码报 AuthKeyDuplicated。
- v0.5.6: “二级密码保护”全部改称 Flood保护。
- v0.5.7: /check_flood 手动检查 Flood（探测验证码通道）；捕获的验证码消息记为已读，补轮询不再重复告警；Flood 结果时间改用新加坡时间显示。
- v0.5.10: 收到验证码提醒后 5 分钟内每 3 秒检查一次新会话，之后恢复 5 分钟一次；注销/允许的结果提醒改成和新设备提醒一样的干净格式（设备 · 应用 / 地点 / 创建时间），不再贴原始字段。
- v0.5.11: 冻结用的临时会话在冻结完就退出登录，不再留在设备列表里当新设备提醒，也不再触发面板记录的误删；免验证码路径每次输错前都重新取一次密码参数（修 Invalid SRP ID 中断）。
- v0.5.12: 误报修正：要新验证码时若已处二级密码洪水（PHONE_PASSWORD_FLOOD），报已触发而不是失败；免验证码路径取密码参数时遇洪水也认作已触发；验证码请求洪水和二级密码洪水两种错误分开报。
- v0.5.13: 2FA 进行中提示改成“正在处理，过程中如果再收到验证码消息，忽略即可”；恢复时间估算由 24 小时改成 1 小时（多次实测都约 1 小时恢复）。
- v0.5.20: 断线自愈——每轮先查连接状态，断了就重连；某账号连续 30 分钟跑不通就退出进程，让平台重启容器（修 2026-11-20 11:21 断线后进程活着但一直重试、保护停了约 4 小时的问题）。
- v0.5.21: 修持续Flood保护上报少 event_id 导致 Worker /code-freeze 返回 403（触发没记录、循环不重排、触发一次就卡住）；循环模式下触发提醒不再显示预计恢复时间，只提醒下次保护时间。
- v0.5.18: 主账号换号码后自动跟随——/change_phone 迁完 Worker 记录后，监控端每轮用 get_me() 核对实际号码，发现 Worker 列表里已是新号码就自动把主账号改记到新号码（会话文件不变，devices.json 状态一并迁移），不用再改 PHONE 环境变量、不用手动重启。
- v0.5.17: /check_flood 手动探测不再看有没有记录——有手动指令就发一次验证码实测；探测能分清“确实还在洪水里”（FloodWait / PHONE_PASSWORD_FLOOD / PHONE_NUMBER_FLOOD）和“探测失败”，并把结果（flood_active、wait_seconds）报给 Worker，让面板按实测更新。
- v0.5.16: 持续Flood保护加循环/次数模式：定时器到时间后按模式重排（循环一直触发，次数模式触发 N 次后停），重排后按新时间再触发；结果提醒里写下次触发时间和剩余次数；/rename_account 改名后监控端从账号列表同步新名字。
- v0.5.15: 持续Flood保护：/sustain_flood_on [分钟] 开启一次性定时触发（默认 30 分钟，最长 1440 分钟），/sustain_flood_off 关闭，默认关；到时间监控端自动触发一次 Flood 保护并上报结果，触发后定时器自动清除。
- v0.5.14: 轮询改成 120 秒（唤醒消息直接带决定，轮询只是兜底；设置 2 分钟内生效）；恢复时间估算改按 24 小时内触发次数（前 3 次 1 小时，第 4 次 6 小时，第 5 次起 24 小时），用 Worker 在 /code-freeze 返回的估算，拿不到时才用本地 1 小时。
- v0.5.9: 唤醒消息里直接带指令（Worker v1.4.11）：点按钮后监控端收到唤醒消息就立刻执行决定（注销/冻结），不用等 KV 同步到 /pending；KV 记录仍是准绳，/pending 兜底且幂等。
- v0.5.8: 点按钮即时唤醒（机器人发唤醒消息，监控端收到后立刻轮询，不用等 30 秒）；有决定（同意/注销/自动注销）后立刻上传设备快照，不用等每小时心跳；已结束会话连续两次检查都不在才从基线清除，不再每个周期重复上报。
- v0.5.5: 文案精简：提醒、结果、状态里的啰嗦句子全部改短（Flood保护：已触发；不再显示二级密码输错次数）。
- v0.5.4: code detection no longer needs a Chinese/English keyword — any
  777000 message with 5-6 digits counts (the handler is already restricted
  to sender 777000). Added poll_777000: every session check also reads the
  latest 777000 messages, so a code the event stream missed is still caught
  within one 5-minute cycle.
- v0.5.3: freeze records carry explicit triggered flags. A protection that
  did not trigger (e.g. the account has no 2FA, so the wrong-2FA path cannot
  run) no longer records a bogus 24h recovery time, and the Worker no longer
  displays it as triggered.
- v0.5.2: display only — every phone number the owner sees carries "+".
  Internal keys stay digits-only (see v0.5.1).
- v0.5.1: phones are normalized to digits-only everywhere. v0.5.0 keyed the
  main account by the raw PHONE env ("+167...") while the Worker lists
  phones digits-only ("167..."), so ensure_clients treated the main
  account as a second, unknown account, created a phantom unauthorized
  client and sent a false "session invalid" alert. Fixed by normalizing
  every phone at every boundary (env, Worker payloads, state file keys).
- Logs in as the user's own Telegram account(s) (Telethon / MTProto).
- MULTI-ACCOUNT (v0.5.0): one process watches several Telegram accounts
  that all belong to the same owner. Each account has its own
  TelegramClient, its own session file (tg_guardian_<phone>.session;
  the original account keeps the legacy tg_guardian.session), its own
  baseline/pending state (devices.json keyed by phone), and its own
  per-account settings read from the Worker. All accounts share one
  API_ID / API_HASH (those identify the app, not the account).
- New accounts are added from the bot's Mini App page (Worker
  v1.4.34), no server change needed:
    /add_account                 -> web_app button opens the page;
                                    the page submits phone / code /
                                    2FA password over HTTPS, and the
                                    monitor finishes the login from
                                    the same onboard records.
  QR login needs two devices (one shows the QR, one scans); each QR is
  valid 30 s and auto-refreshes (max 10 refreshes).
  The monitor polls the Worker's /pending once every 2 minutes and gets ALL
  accounts' data (decisions, onboard requests, settings) in that one
  call, so 5 accounts still cost ~720 requests/day. The code / 2FA
  password arrive via /pending and stay on the record until the
  monitor's consuming report clears them (v0.5.33); the monitor
  keeps them in memory only, never logs them, and attempts each
  exact submission exactly once.
- Polls each account's authorized sessions every 5 min.
- New device flow (v0.2): report the new session to the Worker (/sync),
  the Worker alerts the owner with ✅ 是我本人 / ⛔ 踢掉 buttons.
  The monitor polls the Worker's /pending decisions every 120 s:
    - owner taps 是我本人 -> session is added to the trusted baseline
    - owner taps 踢掉      -> session is revoked immediately
    - no reply in 10 min  -> session is revoked automatically
  The monitor's own session is in the trusted baseline and is never revoked.
- v0.3: also listens for Telegram's own 777000 login-code messages in
  real time. A half-finished login (correct code, wrong 2FA password)
  never becomes an authorized session, so session polling cannot see it —
  but the code message arrives the moment the code is requested, so the
  monitor alerts immediately. The alert and the logs NEVER include the
  code digits themselves.
- v0.4: code alerts go through the Worker (/code-alert) with ✅ 同意 /
  ⛔ 拒绝 buttons. If the owner taps 拒绝, the monitor tries to freeze
  code delivery: a separate throwaway client requests ONE code and enters
  a deliberately wrong code 5 times against it, aiming to trigger
  Telegram's wrong-code limit (account can't receive/send codes for ~1h;
  recovery time is recorded as an estimate). The freeze never touches
  the monitor's own session, and the throwaway session file is deleted
  after. While a freeze runs, code alerts are suppressed for 15 min
  because the freeze itself generates a code message.
- v0.4.1: fixed a repeat-freeze bug — save_state() used to replace the whole
  state file, wiping "code_processed", so a denied code event was frozen
  again on every 120 s poll. State saves now merge, and frozen event ids
  are also kept in memory for the process lifetime.
- v0.4.3: hourly heartbeat — once an hour the monitor uploads a heartbeat
  and the current device snapshot to the Worker (/heartbeat), so /status
  shows the monitor is alive and /devices shows the snapshot. 2 KV writes
  per hour = 48/day, far under the free 1,000/day limit. Also: a code
  request with no owner reply in 10 min is auto-frozen, same as the
  new-device auto-revoke.
- v0.4.4: fixed the heartbeat crash — upload_heartbeat used VERSION but
  no VERSION constant existed (NameError), so the hourly heartbeat never
  uploaded. The constant is defined now.
- v0.4.5: heartbeat now sends structured device info (device/platform/
  app/country/region/created/active/current) so the Worker can render the
  snapshot as short readable lines instead of the raw pipe-separated
  dump.
- v0.4.8: the 2FA protection now tries a no-code path FIRST, using the
  monitor's own already-authorized session (no tdata needed, no fresh
  code requested): it calls account.GetPassword + auth.CheckPassword
  with a deliberately wrong 2FA password 5 times. Whether Telegram
  counts those attempts toward the login flood is NOT verified — the
  only verified trigger is the login flow — so if the no-code path does
  not return an explicit flood, the monitor falls back to the login-flow
  path (fresh code entered correctly, then wrong 2FA 5 times). The
  result alert says which path ran. The uploaded tdata bundle is NOT
  used: it is a live login key, and the monitor already holds its own
  authorized session that can do everything an authorized session can
  do, so copying the tdata to the server would add risk and no
  capability. Never upload a tdata bundle anywhere.
- v0.4.8 also: auto times are no longer hardcoded — the monitor reads
  auto_code_after / auto_revoke_after (seconds) and alerts_enabled from
  the Worker's /pending response on every poll (settings live in Worker
  KV, changed with /set_guard and /set_revoke; env vars remain the
  fallback defaults). Alert texts use the configured minutes instead
  of fixed "5 分钟" / "10 分钟".
- 2026-12-09: the wrong-code freeze ("冻结验证码", deny_code /
  run_freeze) is REMOVED at the owner's request: it polls verification
  codes (sends a code request and enters wrong codes), which the owner
  heard is unsafe. Code decisions are now two-way: ✅ 同意 (allow) /
  🔒 拒绝·Flood保护 (deny_2fa, the 2FA / Flood protection only).
  No reply in 5 min auto-runs the 2FA protection ONLY. The /code-freeze
  report mode is always "2fa".
- v0.4.6: 2FA protection -- a throwaway client requests ONE fresh code,
  the monitor captures that code from its own 777000 message (in
  memory only, never logged, never sent anywhere), enters it
  correctly to reach the 2FA step, then enters a deliberately wrong
  2FA password 5 times to trigger PHONE_PASSWORD_FLOOD (recovery time estimated by trigger count in 24h: 1st-3rd 1h, 4th 6h, 5th+ 24h).
  If the code is somehow accepted without 2FA, the throwaway client
  logs out immediately and aborts.
  It also locks the owner out of new-device logins for the same period;
  already-logged-in sessions are unaffected.
- KV writes happen only on new-device events (via the Worker), never on
  every poll, so the Cloudflare free KV write limit is not a problem.

Env vars (set on the panel service at cutover; see CUTOVER.md):
  WORKER_URL, BOT_TOKEN, OWNER_ID — the GuardianBackend's Worker / bot
    credentials (the guardian never touches D1 / KV directly).
  API_ID, API_HASH — fallback API credentials for throwaway clients;
    guarded accounts use their panel-stored credentials instead.
  PHONE            main account's phone; also the seed account
  CHECK_INTERVAL   seconds between session checks, default 300
  POLL_INTERVAL    seconds between decision polls, default 120
  AUTO_REVOKE_AFTER seconds of silence before auto-revoke, default 600
  AUTO_CODE_AFTER  seconds of silence before auto code protection, default 300
  AUTO_RESET_AFTER seconds before auto-cancel of a 2FA password-reset
                   request (777000 inline button), default 300; 0 = at once
  STATE_FILE       snapshot file, default sessions/guardian_devices.json
  (There is NO SESSION_STRING handling in the merged build: guarded
  accounts use the panel's own session files, never env/KV strings,
  and no session string is ever sent to the Worker.)
"""
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import inspect
import shutil
import time
from datetime import datetime, timedelta, timezone

import segno

import tg_proxy
from guardian_backend import backend_from_env
from telethon import TelegramClient, events
from telethon import password as pwd_mod
from telethon.errors import (
    AuthKeyDuplicatedError,
    AuthTokenExpiredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberFloodError,
    PhonePasswordFloodError,
    SessionPasswordNeededError,
)
from telethon.tl.functions.account import (
    GetAuthorizationsRequest,
    GetPasswordRequest,
    ResetAuthorizationRequest,
)
try:
    # 官方让登录验证码失效的接口（Layer 225）；旧版 Telethon 没有时降级。
    from telethon.tl.functions.account import InvalidateSignInCodesRequest
except Exception:  # noqa: BLE001
    InvalidateSignInCodesRequest = None
try:
    # 官方取消 2FA 密码重置的接口（account.declinePasswordReset）；
    # 777000 的取消按钮不一定是 callback 型（实测解析不到），
    # 直接调接口最可靠，按钮点击只作兜底。
    from telethon.tl.functions.account import DeclinePasswordResetRequest
except Exception:  # noqa: BLE001
    DeclinePasswordResetRequest = None
from telethon.tl.functions.auth import CheckPasswordRequest

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("tg-guardian-mtproto")


VERSION = "v0.8.18"

def norm_phone(p) -> str:
    """Digits-only phone. The Worker normalizes phones to digits-only,
    but the PHONE env var may carry a "+" — keys must match everywhere
    (ACCOUNTS, state file, Worker payloads) or one account looks like two."""
    return re.sub(r"\D", "", str(p or ""))


def display_phone(p) -> str:
    """Display only: every number the owner sees carries "+"."""
    d = norm_phone(p)
    return "+" + d if d else str(p or "")


# Panel-provided configuration (step 1). The guardian reads the Worker URL,
# bot token and owner id from the environment (set on the panel service at
# cutover; see CUTOVER.md). API credentials come per-account from the panel
# (see _creds). There is intentionally NO SESSION_STRING handling here:
# guarded accounts use the panel's own session files, never env/KV strings.
API_ID = os.environ.get("API_ID", "").strip()   # fallback only (see _creds)
API_HASH = os.environ.get("API_HASH", "").strip()  # fallback only (see _creds)
PHONE = norm_phone(os.environ.get("PHONE", ""))

# The single narrow interface to the outside world (step-2 seam): every
# Worker and Bot API call in this file goes through BACKEND. Nothing else
# in this file performs HTTP.
BACKEND = backend_from_env()

# --- Panel-injected hooks (set by main.py at startup) --------------------
# CLIENT_PROVIDER: async callable(phone) -> TelegramClient | None.
#   Resolves the panel's already-connected client for that phone.
# CREDENTIALS_PROVIDER: callable(phone) -> (api_id, api_hash).
#   Per-account API credentials from the panel account's stored meta.
# ONBOARD_SAVE: callable(phone, name, tmp_session_base, api_id, api_hash, device)
#   -> account_id | None. Creates the panel meta + account id for a newly
#   onboarded account after its temp session file is copied into place.
# REMOVE_PANEL_ACCOUNT: callable(phone) -> None. Deletes the panel account
#   (session file + meta) for a phone the Worker says was removed.
# PANEL_ACCOUNT_ID: callable(phone) -> account_id | None (for tab links).
CLIENT_PROVIDER = None
CREDENTIALS_PROVIDER = None
DEVICE_PROVIDER = None  # callable(pool) -> device dict | None
ONBOARD_SAVE = None
REMOVE_PANEL_ACCOUNT = None
PANEL_ACCOUNT_ID = None
# PRE_ONBOARD_CLEANUP: async callable(phone) -> int. Before a fresh
# login code is requested for a phone, log out + delete every old
# panel session/meta for it (owner rule 2026-12-29: 点发送验证码先把
# 旧会话注销清理干净再登录). Returns how many were cleaned.
PRE_ONBOARD_CLEANUP = None
# Hard cap on the pre-send cleanup: it runs under
# _ONBOARD_LOCK, so a hung log_out there used to wedge
# every later onboard flow with no log line at all.
PRE_ONBOARD_CLEANUP_TIMEOUT = 20


async def _maybe_await(value):
    """Await a panel-hook result if it is awaitable, else return it
    as-is (hooks may be sync or async)."""
    if inspect.isawaitable(value):
        return await value
    return value


def _creds(phone):
    """API credentials for throwaway / onboarding temp clients: the panel
    account's own stored credentials first, env fallback second."""
    if CREDENTIALS_PROVIDER is not None:
        try:
            api_id, api_hash = CREDENTIALS_PROVIDER(phone)
            if api_id and api_hash:
                return int(api_id), str(api_hash)
        except Exception:
            pass
    return int(API_ID), API_HASH


async def _panel_client(phone):
    """The panel's live client for this phone, or None."""
    if CLIENT_PROVIDER is None:
        return None
    try:
        return await asyncio.wait_for(CLIENT_PROVIDER(phone), timeout=25)
    except asyncio.TimeoutError:
        log.warning("[%s] Panel client lookup timed out; will retry next cycle.", phone)
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] Panel client lookup failed: %s", phone, exc)
        return None
CHECK_INTERVAL = int(os.environ.get("CHECK_INTERVAL", "60") or 60)
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "5") or 5)
# While an add-account flow is in flight the main loop polls at this
# cadence instead of POLL_INTERVAL (v0.5.32), so a code / password the
# owner submits is picked up within seconds even when its wake-up was
# missed or the first /pending read was stale. Scoped to fresh records
# (ONBOARD_FAST_WINDOW) so an abandoned flow cannot burn quota all day.
ONBOARD_POLL_INTERVAL = int(os.environ.get("ONBOARD_POLL_INTERVAL", "2") or 2)
ONBOARD_FAST_WINDOW = 15 * 60  # seconds after record creation
# The onboard_submit wake-up directive re-reads /pending this many
# times (a short delay between reads) until the named record shows
# up in a submitted state - KV propagation insurance (v0.5.32).
SUBMIT_FETCH_TRIES = 4
SUBMIT_FETCH_DELAY = 2  # seconds between the directive's re-reads
# The dedicated onboard worker (v0.5.33) polls /pending at this
# cadence while an add-account flow is active (the
# _has_active_onboard window); idle it polls at POLL_INTERVAL.
# Only ever runs during live flows, so the request volume stays
# bounded by the 15-minute window per flow.
ONBOARD_ACTIVE_INTERVAL = 1  # seconds
# Watchdog (v0.5.20): if an account has no successful cycle for this long,
# exit so the hosting platform restarts the container with fresh clients.
DISCONNECT_EXIT_AFTER = int(os.environ.get("DISCONNECT_EXIT_AFTER", "1800") or 1800)  # merged build: per-account DISABLE threshold, never a process exit
FAST_CHECK_INTERVAL = 3    # seconds between session checks while a code was just requested
FAST_CHECK_WINDOW = 300    # seconds of fast checking after a code alert
AUTO_REVOKE_AFTER = int(os.environ.get("AUTO_REVOKE_AFTER", "600") or 600)
AUTO_CODE_AFTER = int(os.environ.get("AUTO_CODE_AFTER", "300") or 300)
AUTO_RESET_AFTER = int(os.environ.get("AUTO_RESET_AFTER", "300") or 300)
RECONCILE_GRACE_SECONDS = 180  # KV device records younger than this stay with check_once/process_pending (v0.5.30)
HEARTBEAT_INTERVAL = int(os.environ.get("HEARTBEAT_INTERVAL", "60") or 60)
_GUARDIAN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
STATE_FILE = os.environ.get(
    "STATE_FILE", os.path.join(_GUARDIAN_DIR, "guardian_devices.json"))
# Temp session files for throwaway / onboarding clients (never panel
# accounts): created here, deleted after use.
TMP_SESSION_DIR = os.path.join(_GUARDIAN_DIR, "_guardian_tmp")


def _tmp_session_base(kind, phone):
    """Session-file base (no .session suffix) for a temp client."""
    os.makedirs(TMP_SESSION_DIR, exist_ok=True)
    return os.path.join(TMP_SESSION_DIR, f"{kind}_{phone}")


def _remove_tmp_session(base):
    """Delete a temp session file (+ journal) if it exists."""
    for suffix in (".session", ".session-journal",
                   ".session-wal", ".session-shm"):
        try:
            if os.path.exists(base + suffix):
                os.remove(base + suffix)
        except OSError:
            pass
FREEZE_SUPPRESS_SECONDS = 900  # 15 min (2FA flood also generates code messages)

# 2FA protection (v0.4.6): a throwaway client requests ONE fresh code, the
# monitor captures that code from its own 777000 message (in memory only,
# never logged, never sent to the Worker or the bot), enters it correctly
# to reach the 2FA step, then enters a deliberately wrong 2FA password 5
# times. WRONG_2FA_PASSWORD must never be the user's real 2FA password.
WRONG_2FA_PASSWORD = "tg-guardian-wrong-2fa-00000"
TWOFA_MAX_ATTEMPTS = 5
TWOFA_CODE_WAIT_SECONDS = 90

# 官方定义：5-7 位数字，可夹带或尾随任意个 "-"（截图/转发时客户端
# 应提取后调 account.invalidateSignInCodes，提取时去掉 "-"）。
_CODE_RE = re.compile(r"(?<!\d)(?:\d-*){5,7}(?!\d)")


def _extract_login_codes(text: str) -> list:
    """Extract login codes from a 777000 message (official definition:
    5-7 decimal digits, optionally interleaved/followed by "-").
    Digits are returned to the caller only — never logged or stored."""
    out = []
    for m in _CODE_RE.finditer(text or ""):
        code = m.group(0).replace("-", "")
        if 5 <= len(code) <= 7 and code not in out:
            out.append(code)
    return out


def _looks_like_login_code(text: str) -> bool:
    """True if a 777000 message is a login-code delivery. The code digits
    are never logged or forwarded anywhere. The handler is already
    restricted to sender 777000 (Telegram's own login-code account), so a
    5-7 digit code is enough — requiring a Chinese/English keyword used
    to silently reject code messages in other languages (v0.5.4)."""
    if not text:
        return False
    return bool(_extract_login_codes(text))


# 2FA 密码重置请求:777000 服务消息带 inline 拒绝/取消按钮,7 天内
# 不取消就能无原密码改二级密码。检测只认重置语义 + 还没被取消;
# 按钮数据在点击时从原消息现读,不存。
_RESET_MARKERS = (
    "request to reset password",
    "reset your telegram password",
    "reset your password",
    "2-step verification password",
    "重置二级密码",
    "重置密码",
)
_RESET_DONE_MARKERS = ("request canceled", "request cancelled",
                       "请求已取消", "已取消请求")


def _looks_like_reset_request(text: str) -> bool:
    low = (text or "").lower()
    if any(m in low for m in _RESET_DONE_MARKERS):
        return False
    return any(m in low for m in _RESET_MARKERS)


def _is_no_reset_in_progress(exc) -> bool:
    """True if declinePasswordReset says no reset is in progress —
    the owner already cancelled it manually (or it expired), so the
    pending record should close instead of retrying forever
    (2026-12-29: manual cancel left the local pending retrying)."""
    blob = " ".join(str(getattr(exc, attr, "") or "")
                    for attr in ("message", "error_message", "code"))
    blob = (blob + " " + str(exc)).lower()
    return ("no password reset is in progress" in blob
            or "password reset is not in progress" in blob
            or "reset_not_in_progress" in blob
            or "no reset in progress" in blob)


async def _reset_still_pending(acct) -> bool:
    """Authoritative check before the poll creates a pending record:
    account.getPassword carries pending_reset_date while a reset is
    in progress. A cancelled message can keep its original text (no
    "Request Canceled" edit), so text alone cannot tell. Returns
    False only on a definite "no pending reset"; any failure falls
    back to True so a real request is never missed."""
    if acct.client is None:
        return True
    try:
        pwd = await acct.client(GetPasswordRequest())
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] reset pending check failed: %s",
                    acct.phone, exc)
        return True
    if not hasattr(pwd, "pending_reset_date"):
        return True
    return bool(getattr(pwd, "pending_reset_date"))


def _reset_request_info(text: str) -> dict:
    """Location/Device lines of the reset service message (display only)."""
    info = {"location": "", "device": ""}
    for line in (text or "").splitlines():
        line = line.strip()
        if line.lower().startswith("location:"):
            info["location"] = line.split(":", 1)[1].strip()
        elif line.lower().startswith("device:"):
            info["device"] = line.split(":", 1)[1].strip()
    return info


def _reset_buttons(msg):
    """All inline buttons of a message, normalized to dicts.

    Sources, in order: Telethon's msg.buttons wrapper, then the raw
    reply_markup rows (the wrapper can miss buttons whose type it does
    not know). Each entry: {text, data, url, kind} where kind is the
    button class name. Newer TL schemas nest the payload under
    button.type (InlineButtonTypeCallback.data / ...Url.url), older
    ones carry .data/.url directly — read both. Button data/url values
    are used transiently for the click only, never logged or stored.
    """
    raw = []
    rows = getattr(msg, "buttons", None) or []
    for row in rows:
        if isinstance(row, (list, tuple)):
            raw.extend(row)
        elif row is not None:
            raw.append(row)
    if not raw:
        markup = getattr(msg, "reply_markup", None)
        for row in getattr(markup, "rows", None) or []:
            raw.extend(getattr(row, "buttons", None) or [])
    buttons = []
    for b in raw:
        if b is None:
            continue
        inner = getattr(b, "button", None) or b
        btype = getattr(inner, "type", None)
        data = getattr(b, "data", None) or getattr(inner, "data", None) \
            or getattr(btype, "data", None)
        url = getattr(b, "url", None) or getattr(inner, "url", None) \
            or getattr(btype, "url", None)
        buttons.append({
            "text": str(getattr(b, "text", "") or getattr(inner, "text", "")
                        or ""),
            "data": data,
            "url": url,
            "kind": type(inner).__name__,
        })
    return buttons


def _describe_reset_buttons(buttons) -> str:
    """Button structure for logs: text + class + payload kind only.
    Never the callback data or URL (may carry a token)."""
    if not buttons:
        return "none"
    parts = []
    for b in buttons:
        payload = "callback" if b.get("data") else \
            "url" if b.get("url") else "plain"
        parts.append("%r:%s:%s" % (b.get("text", ""), b.get("kind", "?"),
                                   payload))
    return ", ".join(parts)


def _reset_cancel_button(msg):
    """The cancel/decline inline button of a reset message, or None.

    Any button type counts (callback or url): a cancel-worded text
    wins, a lone button is next, then the first actionable button
    that does not read as allow/confirm. Returns the normalized dict
    from _reset_buttons."""
    buttons = _reset_buttons(msg)
    if not buttons:
        return None
    for b in buttons:
        t = b["text"].lower()
        if any(w in t for w in ("cancel", "decline", "reject",
                                "取消", "拒绝", "❌", "⛔")):
            return b
    if len(buttons) == 1:
        return buttons[0]
    for b in buttons:
        t = b["text"].lower()
        if (b.get("data") or b.get("url")) and not any(
                w in t for w in ("allow", "confirm", "yes", "同意", "确认")):
            return b
    return None


class Acct:
    """Per-account runtime state. One instance per monitored Telegram
    account; the main (seed) account keeps the legacy session file."""

    def __init__(self, phone: str, name: str = ""):
        self.phone = phone
        self.name = "" if name == "主账号" else (name or "")
        # TGID that started onboarding this account (0 = owner);
        # handed to the panel meta as added_by on _finish_onboard.
        self.added_by = 0
        self.client = None  # TelegramClient once connected
        self.authorized = False
        # Temp session base for onboarding (a brand-new account has no
        # panel session yet). Guarded accounts never use this — they use
        # the panel's client (see _panel_client).
        self.session_name = _tmp_session_base("onboard", phone)
        # Message ids of 777000 code messages already alerted on (dedupe).
        self.seen_code_messages = set()
        # 777000 密码重置请求消息去重 + 取消失败重试退避。
        self.seen_reset_messages = set()
        self.reset_done = set()
        self.reset_retry_at = {}
        self.reset_inflight = set()
        # 取消失败只告警一次/请求,后续 60 秒重试静默(防刷屏)。
        self.reset_fail_alerted = set()
        # Code alerts are ignored until this epoch time — set while a
        # freeze runs, because the freeze itself requests codes.
        self.suppress_until = 0.0
        # Flood 执行窗口：期间自产的验证码/新设备不告警（hash 差集标记）
        self.flood_depth = 0
        self.flood_started_at = 0.0
        self.flood_window_until = 0.0
        self.flood_baseline_hashes = set()
        self.flood_self_hashes = set()
        self.flood_inflight_events = set()
        self.flood_doing_alerted_at = 0.0
        self._flood_lock = None
        # Code events already frozen in this process lifetime (in-memory
        # backstop: even if the state file is lost, a deny is never
        # frozen twice per run).
        self.freeze_done = set()
        # 2FA-protection code capture (in memory only, never logged).
        self.capture_active = False
        self.captured_code = None
        # Onboarding: phone_code_hash of the code the monitor requested
        # for /add_account, and the client being authorized.
        self.onboard_code_hash = None
        # Which onboard record (created_at digits) the code was
        # requested for (v0.5.28), so the poll path never sends a
        # second code for the same record.
        self.onboard_code_record = None
        self.onboard_last_send_at = 0.0  # 同一账号 60 秒内不重复发验证码
        # Submissions already attempted (v0.5.33): (record key,
        # submit_seq, secret) markers. GET /pending no longer
        # strips secrets on hand-out, so the same code / password
        # can be handed out again; each exact submission is
        # attempted at most once, and the Worker's consuming
        # report moves the record on. Memory only, never logged
        # (the tuple holds the secret itself, for comparison).
        self.onboard_code_used = None
        self.onboard_password_used = None
        # Verified 2FA from this onboard flow (memory only, never
        # logged): handed to ONBOARD_SAVE for meta password_2fa.
        self.onboard_password_verified = ""
        # Record key of the onboard flow currently being driven and
        # of the last one that finished: a stale /pending snapshot
        # (fetched before _finish_onboard cleared the record) must
        # never re-drive a finished record - it re-sent a login code
        # and dropped the freshly adopted panel client (2026-12-29).
        self.onboard_current_record = None
        self.onboard_done_record = None
        # Record key whose pre-send cleanup already ran (once per flow).
        self.precleaned_record = None
        # Onboard self-alert window: our own login generates a 777000
        # code + a new session, and preclean may leave a pre-existing
        # session that is not in the baseline. Code events are
        # suppressed only up to the number of codes WE sent in the
        # window (a second code is external and alerts); sessions
        # created before the window are pre-existing, not new devices.
        self.onboard_started_at = 0.0
        self.onboard_finished_at = 0.0
        self.onboard_self_code_sends = 0
        self.onboard_self_code_suppressed = 0
        # 交接后 panel client 未授权时保留临时会话文件,ensure 重试时
        # 用它重新 save+收养,而不是只对着死面板会话空转。
        self.onboard_tmp_retained = False
        self.adopt_retry_count = 0
        self.adopt_retry_log_at = 0.0
        self.adopt_next_at = 0.0
        self.device_pool_used = ""  # pool the live onboard client was built with
        # submit_seq of the record snapshot being processed, so
        # report_onboard can name the submission a verdict is for.
        self.onboard_submit_seq = None
        self.onboard_client = None
        # QR onboarding (v0.5.25): the background QR-login task, the
        # 2FA password handed over by process_onboard (memory only),
        # and which onboard record (created_at) the task was started
        # for, so a finished task is not restarted for the same record.
        self.qr_task = None
        self.qr_password = None
        self.qr_task_record = None
        self.qr_stopped_record = None  # record key a stop order killed (v0.5.27); never restarted
        # Mini App QR (v0.5.31): True when the onboard record came
        # from the Mini App page (via="miniapp") — QR PNGs then go
        # to the Worker for the page instead of as chat photos.
        self.qr_via_miniapp = False
        self.last_check = 0.0
        self.last_heartbeat = 0.0
        self.last_ok = time.time()  # last successful cycle (disconnect watchdog)
        # Sustained Flood protection: the one-shot timer record from
        # GET /pending, and whether it already fired this round.
        self.sustain = None
        self.sustain_fired = False
        # The trigger_at last seen: a changed value means the Worker
        # rescheduled the timer (loop / count mode), so it may fire
        # again for the new round.
        self.sustain_trigger_at = None
        # Pause (v0.5.24): whether protection was paused on the last
        # poll, so a timed pause expiring can be announced once.
        self.was_paused = False
        # Pause (v0.5.29): the resume-rebase consumer's own view of
        # the paused state, kept separate from was_paused (which
        # belongs to check_pause_expiry's announcement logic).
        self.was_paused_rebase = False

    @property
    def label(self) -> str:
        tail = self.phone[-4:] if self.phone else "????"
        name = "" if self.name == "主账号" else self.name
        return f"{name}（尾号 {tail}）" if name else f"尾号 {tail}"


ACCOUNTS: dict = {}  # phone -> Acct


def send_bot_alert(text: str, acct: Acct = None) -> None:
    """Send a message via the TG Guardian Bot (Bot API, no MTProto needed).
    With several accounts the alert names the account it belongs to.
    Thin delegate: the HTTP lives in GuardianBackend."""
    label = acct.label if acct is not None and len(ACCOUNTS) > 1 else None
    BACKEND.send_bot_alert(text, label=label,
                           phone=acct.phone if acct is not None else None)


def _account_added_by(phone: str) -> int:
    """added_by from the panel meta for a phone (0 = owner/legacy)."""
    try:
        for name in os.listdir(_GUARDIAN_DIR):
            if not name.endswith(".meta.json"):
                continue
            try:
                with open(os.path.join(_GUARDIAN_DIR, name), "r",
                          encoding="utf-8") as fh:
                    meta = json.load(fh)
            except Exception:
                continue
            digits = "".join(ch for ch in str(meta.get("phone", "") or "")
                             if ch.isdigit())
            if digits and digits == "".join(
                    ch for ch in str(phone or "") if ch.isdigit()):
                try:
                    return int(meta.get("added_by") or 0)
                except (TypeError, ValueError):
                    return 0
    except Exception:
        pass
    return 0


def _push_sub_visible(sub, phone: str) -> bool:
    """授权 scope check for one push subscription vs an account:
    owner/password (tgid 0 or OWNER_ID) and "all"-scope subscribers
    hear everything; "own"-scope only accounts they added. Legacy
    subscriptions without a tgid count as the owner's."""
    try:
        tgid = int((sub or {}).get("tgid") or 0)
    except (TypeError, ValueError):
        tgid = 0
    if not tgid:
        return True
    owner = ""
    try:
        if BACKEND is not None and getattr(BACKEND, "bot", None) is not None:
            owner = BACKEND.bot.owner_id or ""
    except Exception:
        owner = ""
    if not owner:
        owner = os.environ.get("OWNER_ID", "") or ""
    try:
        if tgid == int(str(owner).strip()):
            return True
    except (TypeError, ValueError):
        pass
    scope = None
    try:
        with open(os.path.join(_GUARDIAN_DIR, "panel_admins.json"), "r",
                  encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        data = []
    if isinstance(data, list):
        for value in data:
            entry_scope = "all"
            if isinstance(value, dict):
                entry_scope = str(value.get("scope", "own") or "own").lower()
                if entry_scope not in ("own", "all"):
                    entry_scope = "own"
                value = value.get("tgid")
            try:
                if int(value) == tgid:
                    scope = entry_scope
                    break
            except (TypeError, ValueError):
                continue
    if scope == "all":
        return True
    if scope != "own":
        return False
    return _account_added_by(phone) == tgid


def send_push_alert(kind: str, acct: Acct = None) -> None:
    """Phone push mirroring the bot alert for the three event classes
    (new code / new device / flood trigger). Bodies are fixed strings
    that never contain a code, a 2FA password, or a session string;
    the panel's 777000 handler covers panel-only accounts the same way.
    Never raises."""
    bodies = {
        "code": "收到新的登录验证码，请打开面板查看",
        "device": "发现新设备登录待确认，请打开面板查看",
        "flood": "Flood 保护已触发，请打开面板查看",
        "reset": "有人正在请求重置二级密码，请打开面板查看",
    }
    body = bodies.get(kind)
    if not body:
        return
    label = acct.label if acct is not None else ""
    text = f"{label}：{body}" if label else body
    try:
        import push as push_mod
        phone = acct.phone if acct is not None else ""
        push_mod.send_push(
            "TG守护", text, tag="guard-" + kind, url="/admin/guard",
            _filter=(lambda sub, ph=phone: _push_sub_visible(sub, ph))
            if phone else None)
    except Exception:
        pass


def per_account(data: dict, phone: str) -> dict:
    """Per-account slice of a /pending response, with a legacy fallback
    for an older Worker that returns top-level pending/code_events/
    settings for the single account."""
    per = data.get("per_account") or {}
    if isinstance(per, dict) and phone in per:
        return per[phone]
    return {
        "pending": data.get("pending", []),
        "code_events": data.get("code_events", []),
        "reset_events": data.get("reset_events", []),
        "settings": data.get("settings", {}),
    }


def report_onboard(phone: str, state: str, detail: str = "") -> None:
    """Report add-account progress; the Worker messages the owner.
    Carries the submit_seq of the record snapshot this report is
    based on (v0.5.33), so the Worker can tell a verdict on the
    current submission from a stale report that predates it."""
    acct = ACCOUNTS.get(phone)
    seq = getattr(acct, "onboard_submit_seq", None) if acct is not None else None
    BACKEND.report_onboard(phone, state, detail, submit_seq=seq)


def report_onboard_qr(phone: str, png: bytes) -> None:
    """Mini App QR (v0.5.31): hand the QR PNG to the Worker (base64
    in the /onboard-status body); the Worker parks it for the Mini
    App page. Chat-flow QR records keep getting chat photos via
    send_qr_photo instead."""
    BACKEND.report_onboard_qr(phone, png)

def report_code_alert(acct: Acct, event_id: int) -> bool:
    """Report a login-code request to the Worker; the Worker sends the owner
    an alert with ✅ 同意 / 🔒 拒绝·Flood保护
    buttons. Returns True if accepted."""
    return BACKEND.report_code_alert(acct.phone, event_id)


def report_reset_alert(acct: Acct, event_id: int, info: dict = None) -> bool:
    """Report a 2FA password-reset request; the backend stores it and
    alerts with 同意 / 立刻取消 buttons."""
    fn = getattr(BACKEND, "report_reset_alert", None)
    if fn is None:
        log.error("BACKEND missing report_reset_alert (guardian_backend.py out of sync)")
        return False
    return fn(acct.phone, event_id, info or {})


def alert_reset_request(acct: Acct, event_id: int, info: dict = None) -> None:
    """Shared alert path for a detected password-reset request
    (real-time handler + poll backup). Emergency countdown 0 cancels
    at once via an immediate process_reset_events pass."""
    log.warning("Password-reset requested for %s. Alerting owner.", acct.phone)
    send_push_alert("reset", acct)
    reported = report_reset_alert(acct, event_id, info)
    try:
        refresh_pending()
    except Exception:
        pass
    try:
        asyncio.get_running_loop().create_task(_emergency_reset_check(acct))
    except RuntimeError:
        pass
    if reported:
        return
    send_bot_alert(
        "⚠️ TG Guardian：有人正在请求重置二级密码（2FA）！\n\n"
        "7 天内不取消，对方就能不用原密码改掉二级密码。"
        "不是你本人就去 Telegram 里点那条消息的拒绝按钮。",
        acct,
    )


# Fast session check after a login-code request (v0.5.10): a code alert
# means a new session may appear within minutes, so check every 3 s for
# 5 min instead of waiting for the next 5-min cycle, then revert.
FAST_CHECK_UNTIL = 0.0


def fast_check_active() -> bool:
    return time.time() < FAST_CHECK_UNTIL


def alert_code_request(acct: Acct, event_id: int) -> None:
    """Shared alert path for a detected login-code request (used by the
    real-time handler and by the poll_777000 backup): Worker button alert
    first, plain direct alert as fallback."""
    global FAST_CHECK_UNTIL
    # A code was just requested: a new session may appear within minutes.
    FAST_CHECK_UNTIL = time.time() + FAST_CHECK_WINDOW
    log.warning("Login code requested for %s (code not logged). Alerting owner.", acct.phone)
    send_push_alert("code", acct)
    log.info("Fast session check for the next %d s (code requested).", FAST_CHECK_WINDOW)
    reported = report_code_alert(acct, event_id)
    # Refresh the snapshot at once: the panel shows the code within
    # ~1 s (its 1 s poll) instead of waiting for the next loop cycle.
    try:
        refresh_pending()
    except Exception:
        pass
    # 紧急状态（倒计时 0）：不等下一轮轮询，立刻按默认处理执行。
    # process_code_events 内部会再核对倒计时/暂停，非紧急时是空转。
    try:
        asyncio.get_running_loop().create_task(_emergency_code_check(acct))
    except RuntimeError:
        pass
    if reported:
        return  # Worker sent the button alert; nothing more to do here
    send_bot_alert(
        "⚠️ TG Guardian：有人正在请求登录验证码！\n\n"
        "不是你本人就不要把验证码告诉任何人，也不要输入它。",
        acct,
    )


WAKEUP = asyncio.Event()
WAKEUP_MARKER = "⚡ TG Guardian：正在唤醒监控端"
# Direct decisions (v0.5.9): the Worker may carry the owner's decision in
# the wake-up message itself — second line "kind:phone:id:ts" — so the
# monitor acts in seconds instead of waiting up to ~120 s for the KV write
# to propagate to the /pending read. The handler only enqueues; the main
# loop executes, so a direct decision can never race the poll path.
# The KV record is still the source of truth and the /pending poll is the
# backstop; the shared apply_* helpers dedupe, so a decision is never
# executed twice.
DIRECT_QUEUE: list = []
# Serializes process_onboard (v0.5.26): the dedicated onboard
# worker task runs it on its own cadence (v0.5.33), and the
# wake-up handler also runs it immediately on fresh data, so a
# tapped stop/cancel halts the QR task within seconds even while
# anything else is mid-cycle.
_ONBOARD_LOCK = asyncio.Lock()
# Wake event for the onboard worker (v0.5.33), created lazily in
# the running loop: _run_onboard_check sets it on every wake-up,
# so the worker drops its idle cadence and fetches at once.
_ONBOARD_WAKE = {"event": None}


def _onboard_wake_event() -> asyncio.Event:
    ev = _ONBOARD_WAKE["event"]
    if ev is None:
        ev = asyncio.Event()
        _ONBOARD_WAKE["event"] = ev
    return ev
# Onboard orders (v0.5.27/v0.5.28) ride the same wake-up: "onboard_qr"
# starts the QR task, "onboard_qr_stop" cancels it, "onboard_code"
# sends the SMS code - no /pending wait. Since v0.5.32 the page's
# code / password submits carry "onboard_submit" naming the record,
# so the monitor fetches that exact record at once (with re-reads
# while the KV write propagates) instead of polling stale data.
DIRECT_KINDS = {
    "allow": "device",
    "revoke": "device",
    "code_allow": "code",
    "code_deny_2fa": "code",
    "code_deny_invalidate": "code",
    "code_deny": "code",
    "reset_allow": "reset",
    "reset_cancel": "reset",
    "onboard_qr": "onboard",
    "onboard_qr_stop": "onboard",
    "onboard_code": "onboard",
    "onboard_submit": "onboard",
}
DIRECT_MAX_AGE = 120  # seconds: ignore a directive older than this (stale delivery)


def parse_directive(text: str):
    """Parse a wake-up message carrying a decision: the second line is
    "kind:phone:id:ts". Returns (kind, phone, id) or None when the message
    carries no (valid, fresh) directive — the plain wake-up then just
    triggers the normal /pending poll."""
    lines = (text or "").split("\n")
    if len(lines) < 2:
        return None
    parts = lines[1].strip().split(":")
    if len(parts) != 4:
        return None
    kind, phone, ident, ts = parts
    if kind not in DIRECT_KINDS or not phone.isdigit() or not ident:
        return None
    try:
        age = time.time() - int(ts)
    except ValueError:
        return None
    if age < 0 or age > DIRECT_MAX_AGE:
        return None
    return (kind, phone, ident)


async def execute_directive(kind: str, phone: str, ident: str, data: dict | None = None) -> bool:
    """Run one decision straight from the wake-up message, without
    waiting for it to show up in /pending. The KV record is still the
    source of truth: when the same decision arrives via /pending later,
    the shared apply_* helpers find the item already handled and do
    nothing. Returns True if the directive was applied (or was already
    applied); False leaves it to the /pending poll."""
    if kind in ("onboard_qr", "onboard_code"):
        # Mini App 设备类型在 onboard 记录里；唤醒路径先于 process_onboard
        # 建临时 client，必须先把 device_pool 读到 acct 上，否则选了
        # macOS 也会用默认档案登录（2026-12-29 实测）。
        _acct0 = ACCOUNTS.get(phone)
        if _acct0 is None:
            _acct0 = Acct(phone, "")
            ACCOUNTS[phone] = _acct0
        for _o in (data or {}).get("onboard", []) or []:
            if norm_phone(_o.get("phone", "")) == norm_phone(phone):
                _acct0.onboard_device_pool = str(_o.get("device_pool") or "")
                break
    if kind == "onboard_qr":
        # QR start order carried by the wake-up (v0.5.27): start the
        # QR task now instead of waiting for the KV write to reach
        # /pending. ident is the record's created_at digits - the
        # same key _ensure_qr_task derives from the /pending item -
        # so the poll path will not start it twice.
        acct = ACCOUNTS.get(phone)
        if acct is None:
            acct = Acct(phone, "")
            ACCOUNTS[phone] = acct
        _ensure_qr_task(acct, {"created_at": ident})
        log.info("[%s] QR onboarding started from the wake-up message.", phone)
        return True
    if kind == "onboard_qr_stop":
        # Stop order (v0.5.27): cancel the QR task at once and mark
        # its record stopped, so a stale /pending read that still
        # shows the record cannot restart it.
        acct = ACCOUNTS.get(phone)
        if acct is not None:
            if acct.qr_task_record:
                acct.qr_stopped_record = acct.qr_task_record
            task = getattr(acct, "qr_task", None)
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                log.info("[%s] QR onboarding stopped from the wake-up message.", phone)
        return True
    if kind == "onboard_code":
        # SMS start order carried by the wake-up (v0.5.28): request
        # the login code now instead of waiting for the KV write to
        # reach /pending (the same gap the QR fix closed in v0.5.27).
        # ident is the record's created_at digits - the same key the
        # poll path derives from the /pending item - so a second
        # request for the same record never invalidates the first code.
        acct = ACCOUNTS.get(phone)
        if acct is None:
            acct = Acct(phone, "")
            ACCOUNTS[phone] = acct
        log.info("[%s] SMS code order received from the wake-up message.", phone)
        async with _ONBOARD_LOCK:
            if ident and ident == getattr(acct, "onboard_done_record", None):
                log.info("[%s] SMS code order for a finished record, skipping.", phone)
                return True
            acct.onboard_current_record = ident
            if acct.onboard_code_record == ident and acct.onboard_code_hash:
                log.info("[%s] SMS code already requested for this record, skipping.", phone)
                return True
            if time.time() - getattr(acct, "onboard_last_send_at", 0) < 60 \
                    and getattr(acct, "precleaned_record", None) == ident:
                log.info("[%s] SMS code sent <60s ago, skipping duplicate send.", phone)
                return True
            # 点发送验证码:先注销清理旧会话再登录(每流程一次)。
            acct = await _preclean_before_send(acct, ident)
            try:
                await _ensure_onboard_client(acct)
                if await acct.client.is_user_authorized():
                    await _finish_onboard(acct)
                    return True
                sent = await acct.client.send_code_request(phone)
                _note_onboard_code_sent(acct)
                acct.onboard_code_hash = sent.phone_code_hash
                acct.onboard_last_send_at = time.time()
                acct.onboard_code_record = ident
            except FloodWaitError as exc:
                log.warning("[%s] Onboard: flood wait %s s on code request.", phone, exc.seconds)
                report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] Onboard: code request failed: %s", phone, exc)
                report_onboard(phone, "send_failed", str(exc))
                return True
            acct.onboard_submit_seq = None  # pre-submission snapshot: the report carries no seq
            report_onboard(phone, "code_sent")
            log.info("[%s] SMS code requested from the wake-up message.", phone)
        return True
    if kind == "onboard_submit":
        # Submit order carried by the wake-up (v0.5.32): the page's
        # code / password submit names its record (ident is the
        # record's created_at digits). Fetch /pending until that
        # record shows up in a submitted state - the first read can
        # beat the KV write's propagation and still show the
        # pre-submit state - then run process_onboard on it at
        # once. Previously the submit sent a bare wake-up: one stale
        # read and the code sat in code_received until the next
        # 120 s poll (live test 2026-12-07: 2-3 minutes).
        async with _ONBOARD_LOCK:
            for attempt in range(SUBMIT_FETCH_TRIES):
                data = BACKEND.fetch_pending()
                item = None
                for o in (data or {}).get("onboard", []) or []:
                    if norm_phone(o.get("phone", "")) == norm_phone(phone):
                        item = o
                        break
                if item is not None:
                    st = item.get("state")
                    if st in ("code_received", "password_received"):
                        await process_onboard(data)
                        log.info("[%s] Submit order processed from the wake-up message.", phone)
                        return True
                    if st == "cancelled":
                        return True  # flow cancelled after the submit; nothing to consume
                    # Any other state is a pre-submit one for one of
                    # the two submits (code_sent / code_invalid /
                    # pending_send before a code submit, awaiting_2fa /
                    # password_invalid before a password submit): the
                    # write has not propagated to this read yet - keep
                    # re-reading. (If the wake-up onboard check already
                    # consumed the submit, the retries just expire and
                    # the fast poll remains the backstop.)
                if attempt + 1 < SUBMIT_FETCH_TRIES:
                    await asyncio.sleep(SUBMIT_FETCH_DELAY)
        log.info("[%s] Submit order: record not visible yet, leaving it to the poll.", phone)
        return True
    acct = ACCOUNTS.get(phone)
    if acct is None or not acct.authorized or acct.client is None:
        log.warning("[%s] Direct %s %s: account not ready, leaving it to the /pending poll.", phone, kind, ident)
        return False
    try:
        if kind in ("allow", "revoke"):
            done = await apply_device_decision(acct, ident, kind)
        elif kind in ("reset_allow", "reset_cancel"):
            per = per_account(data or {}, phone)
            done = await apply_reset_decision(
                acct, ident, "allow" if kind == "reset_allow" else "cancel",
                auto_reset_after=settings_from(per)["auto_reset_after"])
        elif kind == "code_allow":
            done = mark_code_allowed(acct, ident)
        else:
            # Code protections only run for an event the Worker still
            # lists for this account; a tap on an expired alert is
            # ignored here (the Worker already told the owner).
            per = per_account(data or {}, phone)
            known_ids = {str(ev.get("id", "")) for ev in per.get("code_events", [])}
            if data and ident not in known_ids and ident not in acct.freeze_done:
                log.warning("[%s] Direct %s %s: unknown code event, skipping.", phone, kind, ident)
                return True
            if kind not in ("code_deny_2fa", "code_deny", "code_deny_code",
                            "code_deny_invalidate"):
                return False
            done = await apply_code_decision(
                acct, ident,
                action="invalidate" if kind == "code_deny_invalidate" else "flood",
                settings=settings_from(per))
    except Exception as exc:  # noqa: BLE001 - a failed direct run must not kill the loop; the poll retries it
        log.warning("[%s] Direct %s %s failed, leaving it to the /pending poll: %s", phone, kind, ident, exc)
        return False
    if done:
        log.info("[%s] Direct %s %s applied from the wake-up message.", phone, kind, ident)
    else:
        log.info("[%s] Direct %s %s already handled, nothing to do.", phone, kind, ident)
    return True


# An ended session is dropped from the baseline only after it is missing
# from this many consecutive checks: a single missing cycle could be a
# transient list glitch, and dropping it at once would make it look like
# a brand-new device (and alert) if it came back. Two in a row is a real
# end. Without this, an ended session was logged "ended/removed" on
# every cycle forever, because it was never removed from `known`.
GONE_GRACE_CYCLES = 2
_GONE_COUNT: dict[str, dict[str, int]] = {}


def make_wakeup_handler(bot_id: int):
    """Watch for the Worker's wake-up message: after the owner taps a
    decision button, the Worker sends the owner a short message from the
    bot; this handler fires immediately and ends the poll sleep early,
    so the decision is processed within seconds instead of at the next
    120 s poll. Only messages FROM the bot with the marker count — the
    bot's other messages (alerts, results) never wake the loop. Since
    v0.5.9 the wake-up may also carry the decision itself (second line
    "kind:phone:id:ts"); the handler only enqueues it — the main loop
    executes it, so it can never race the poll path. Since v0.5.26 the
    handler also schedules an immediate onboard check (process_onboard
    on fresh data, serialized by _ONBOARD_LOCK) so a tapped stop/cancel
    halts the QR task within seconds.
    """
    async def on_wakeup(event) -> None:
        text = event.raw_text or ""
        if event.sender_id == bot_id and text.startswith(WAKEUP_MARKER):
            directive = parse_directive(text)
            if directive is not None:
                DIRECT_QUEUE.append(directive)
                log.info("Wake-up with direct decision received: %s %s %s.", *directive)
            WAKEUP.set()
            asyncio.create_task(_run_onboard_check())
            log.info("Wake-up received, polling /pending now.")
    return on_wakeup


ONBOARD_SELF_GRACE_SECONDS = 600


def _begin_onboard_window(acct: Acct) -> None:
    now = time.time()
    if not acct.onboard_started_at or (
            acct.onboard_finished_at
            and acct.onboard_finished_at >= acct.onboard_started_at):
        acct.onboard_started_at = now
        acct.onboard_finished_at = 0.0
        acct.onboard_self_code_sends = 0
        acct.onboard_self_code_suppressed = 0


def _note_onboard_code_sent(acct: Acct) -> None:
    _begin_onboard_window(acct)
    acct.onboard_self_code_sends += 1


def _consume_onboard_self_code(acct: Acct, msg_ts=None) -> bool:
    """True if this 777000 code is one we requested during onboard.

    Quota = codes we sent this window, so an external request in the
    same window (one code more than we sent) still alerts. The
    message must date from the window (60 s clock slack); after
    finish, only messages dated up to finish+60 s count, however
    late the poll discovers them."""
    started = getattr(acct, "onboard_started_at", 0.0)
    if not started:
        return False
    if acct.onboard_self_code_suppressed >= acct.onboard_self_code_sends:
        return False
    finished = getattr(acct, "onboard_finished_at", 0.0)
    now = time.time()
    if finished and now > finished + ONBOARD_SELF_GRACE_SECONDS:
        return False
    ts = msg_ts if msg_ts is not None else now
    if ts < started - 60:
        return False
    if finished and ts > finished + 60:
        return False
    acct.onboard_self_code_suppressed += 1
    log.info("[%s] Onboard self code suppressed (no alert).", acct.phone)
    return True


def _is_onboard_preexisting_device(acct: Acct, auth) -> bool:
    """Session created before this onboard window started = it was
    already there (preclean leftover / not in a stale baseline), not
    a new-device login. Sessions created during the window are NOT
    covered: our own is current (excluded in check_once), any other
    is external and must alert."""
    started = getattr(acct, "onboard_started_at", 0.0)
    if not started:
        return False
    finished = getattr(acct, "onboard_finished_at", 0.0)
    if finished and time.time() > finished + ONBOARD_SELF_GRACE_SECONDS:
        return False
    created = getattr(auth, "date_created", None)
    try:
        return created is not None and created.timestamp() < started - 60
    except Exception:
        return False


def note_panel_login_window(phone: str, code_sent: bool = False,
                            finished: bool = False) -> None:
    """Panel /admin/send_code + /admin/verify drive their own login
    outside process_onboard; mark the same self-alert window on the
    guardian entry so adoption does not re-alert our own code/device."""
    phone = norm_phone(phone)
    if not phone:
        return
    acct = ACCOUNTS.get(phone)
    if acct is None:
        acct = Acct(phone, "")
        ACCOUNTS[phone] = acct
    _begin_onboard_window(acct)
    if code_sent:
        acct.onboard_self_code_sends += 1
    if finished:
        acct.onboard_finished_at = time.time()


def make_code_handler(acct: Acct):
    """Real-time handler for Telegram's own login-code messages (777000),
    bound to one account's client.

    Fires the moment a code is requested, long before a session exists —
    this is what catches half-finished logins (correct code, wrong 2FA
    password) that session polling can never see.
    """

    async def on_code_message(event) -> None:
        try:
            text = (event.raw_text or "") if hasattr(event, "raw_text") else ""
            # Capture for the 2FA protection FIRST, before the suppress check:
            # the protection's own fresh code arrives as a 777000 message while
            # alerts are suppressed. The digits live in memory only, are never
            # logged, and are cleared after one use.
            if acct.capture_active and _looks_like_login_code(text):
                codes = _extract_login_codes(text)
                if codes:
                    acct.captured_code = codes[0]
                # Mark it seen: the backup poll must never re-alert on a
                # code the monitor requested itself (2FA flow / flood probe).
                msg_id = getattr(event, "id", None)
                if msg_id is not None:
                    acct.seen_code_messages.add(msg_id)
                return
            # 密码重置请求先于 Flood 抑制检查:Flood 自产的是验证码,
            # 不会产生重置请求,抑制窗口里也不能吞掉它。
            if _looks_like_reset_request(text):
                msg_id = getattr(event, "id", None)
                if msg_id is not None:
                    if msg_id in acct.seen_reset_messages:
                        return
                    acct.seen_reset_messages.add(msg_id)
                    if len(acct.seen_reset_messages) > 50:
                        acct.seen_reset_messages.clear()
                alert_reset_request(
                    acct, msg_id if msg_id is not None else int(time.time()),
                    _reset_request_info(text))
                return
            if time.time() < acct.suppress_until:
                return  # code messages generated by our own freeze, ignore them
            msg_id = getattr(event, "id", None)
            if msg_id is not None and msg_id in acct.seen_code_messages:
                return
            if _looks_like_login_code(text):
                _d = getattr(event, "date", None)
                _ts = _d.timestamp() if _d is not None else None
                if _consume_onboard_self_code(acct, _ts):
                    if msg_id is not None:
                        acct.seen_code_messages.add(msg_id)
                    return
            if msg_id is not None:
                if msg_id in acct.seen_code_messages:
                    return
                acct.seen_code_messages.add(msg_id)
                if len(acct.seen_code_messages) > 50:
                    acct.seen_code_messages.clear()
            if not _looks_like_login_code(text):
                # A 777000 message with no code digits: log only its id,
                # never its text, so a missed code leaves a trace.
                log.info("[%s] 777000 message without a code (id=%s), ignored.", acct.phone, msg_id)
                return
            alert_code_request(acct, msg_id if msg_id is not None else int(time.time()))
        except Exception as exc:  # noqa: BLE001 - handler must never kill the monitor
            log.warning("Code-message handler failed for %s: %s", acct.phone, exc)

    return on_code_message


def describe(auth) -> str:
    parts = [
        f"hash={auth.hash}",
        f"device={auth.device_model or '?'}",
        f"platform={auth.platform or '?'}",
        f"system={auth.system_version or '?'}",
        f"app={auth.app_name or '?'} {auth.app_version or ''}".strip(),
        f"ip={auth.ip or '?'}",
        f"country={auth.country or '?'}",
        f"region={auth.region or '?'}",
        f"current={auth.current}",
        f"created={auth.date_created}",
        f"active={auth.date_active}",
    ]
    return " | ".join(parts)


def _parse_session_desc(desc: str) -> dict:
    """Parse a stored session desc string ('k=v | k=v ...', as built by
    describe()) back into structured fields for the 反登录 tab. Returns
    {} when the string is not in that form (older/custom descs render
    as a single line instead)."""
    if not isinstance(desc, str) or " | " not in desc:
        return {}
    fields = {}
    for part in desc.split(" | "):
        if "=" not in part:
            return {}
        key, _, value = part.partition("=")
        fields[key.strip()] = value.strip()
    if "device" not in fields:
        return {}
    fields["current"] = str(fields.get("current", "")).lower() == "true"
    return fields


def _snapshot_sessions(sessions) -> list:
    """Trusted baseline for the tab: one structured dict per session.

    The baseline stores describe() strings; parse them back into fields
    (device / app / place / current / active) so the tab renders like
    Telegram's Devices screen instead of the raw dump. Unparsable
    entries keep only hash + desc and render as a single line.
    Sorted: this device first, then most recently active first.
    """
    if not isinstance(sessions, dict):
        return []
    out = []
    for h, desc in sessions.items():
        item = {"hash": str(h), "desc": desc if isinstance(desc, str) else str(desc)}
        item.update(_parse_session_desc(item["desc"]))
        out.append(item)

    def _sort_key(item):
        try:
            active = datetime.fromisoformat(str(item.get("active", "")).replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError):
            active = 0.0
        return (0 if item.get("current") else 1, -active)

    out.sort(key=_sort_key)
    return out


def tidy_session(info: dict) -> str:
    """One session in the same tidy form as the Worker's new-device
    alert: device · app / place / IP / 创建 MM-DD HH:MM (SGT). Falls
    back to the stored raw desc for pending items created by an older
    version that did not store the structured fields."""
    if not info.get("device") and not info.get("app") and not info.get("country"):
        return info.get("desc") or "?"
    device = info.get("device") or "?"
    app = info.get("app") or "?"
    place = " ".join(x for x in (info.get("country"), info.get("region")) if x and x != "?")
    lines = [f"{device} · {app}"]
    if place:
        lines.append(place)
    ip = info.get("ip")
    if ip and ip != "?":
        lines.append(f"IP {ip}")
    created = _sgt_short(info.get("created") or "")
    if created:
        lines.append(f"创建 {created}")
    return "\n".join(lines)


def fingerprint(auths) -> str:
    blob = "\n".join(sorted(describe(a) for a in auths))
    return hashlib.sha256(blob.encode()).hexdigest()


def load_state() -> dict:
    """Whole state file. Format: {"accounts": {phone: {"sessions": {},
    "pending": {}, "code_processed": []}}}. A flat pre-v0.5 file
    ({"sessions": ...}) is migrated under PHONE on first save."""
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("accounts"), dict):
        data["accounts"] = {norm_phone(k): v for k, v in data["accounts"].items()}
    if "accounts" not in data and ("sessions" in data or "pending" in data):
        data = {"accounts": {PHONE: {
            "sessions": data.get("sessions", {}),
            "pending": data.get("pending", {}),
            "code_processed": data.get("code_processed", []),
        }}}
    return data


def load_account_state(phone: str) -> dict:
    return load_state().get("accounts", {}).get(phone, {})


def save_account_state(phone: str, partial: dict) -> None:
    # Merge with the existing file instead of replacing it: the session
    # check (check_once) and the decision poll (process_pending) save
    # {"sessions", "pending"} only — a plain overwrite here used to wipe
    # "code_processed", so a denied code event was frozen again every poll.
    data = load_state()
    accounts = data.get("accounts", {})
    if not isinstance(accounts, dict):
        accounts = {}
    cur = accounts.get(phone, {})
    if not isinstance(cur, dict):
        cur = {}
    cur.update(partial)
    accounts[phone] = cur
    data["accounts"] = accounts
    # Atomic write (tmp + replace): the panel tab reads this file, so a
    # torn half-written JSON must never be visible to it.
    os.makedirs(os.path.dirname(os.path.abspath(STATE_FILE)) or ".", exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


FLOOD_SELF_DEVICE_GRACE_SECONDS = 180


def _flood_window_active(acct: Acct) -> bool:
    return (getattr(acct, "flood_depth", 0) > 0
            or time.time() < getattr(acct, "flood_window_until", 0.0))


def _begin_flood_window(acct: Acct) -> None:
    if getattr(acct, "flood_depth", 0) == 0:
        state = load_account_state(acct.phone)
        acct.flood_baseline_hashes = (
            set((state.get("sessions") or {}).keys())
            | set((state.get("pending") or {}).keys()))
        acct.flood_self_hashes = set()
        acct.flood_started_at = time.time()
    acct.flood_depth = getattr(acct, "flood_depth", 0) + 1
    # 自产验证码从 Flood 一开始就抑制（含免验证码路径期间的竞态）
    acct.suppress_until = max(acct.suppress_until,
                              time.time() + FREEZE_SUPPRESS_SECONDS)


def _end_flood_window(acct: Acct) -> None:
    acct.flood_depth = max(0, getattr(acct, "flood_depth", 0) - 1)
    if acct.flood_depth == 0:
        # 宽限期：半登录会话可能在 Flood 结束后才被轮询发现
        acct.flood_window_until = time.time() + FLOOD_SELF_DEVICE_GRACE_SECONDS


def _is_flood_self_device(acct: Acct, auth) -> bool:
    """Flood 窗口内新出现、且不在执行前基线里的会话 = 自产半登录。"""
    if not _flood_window_active(acct):
        return False
    h = str(getattr(auth, "hash", ""))
    if not h or h in getattr(acct, "flood_baseline_hashes", set()):
        return False
    created = getattr(auth, "date_created", None)
    try:
        if created is not None and created.timestamp() < acct.flood_started_at - 60:
            return False
    except Exception:
        pass
    return True


def sync_new_device(acct: Acct, auth) -> bool:
    """Report a new session to the Worker; the Worker alerts the owner with
    allow/revoke buttons. Returns True if the Worker accepted the report."""
    return BACKEND.sync_new_device(acct.phone, {
        "hash": str(auth.hash),
        "device": auth.device_model or "?",
        "platform": auth.platform or "?",
        "app": f"{auth.app_name or '?'} {auth.app_version or ''}".strip(),
        "ip": auth.ip or "?",
        "country": auth.country or "?",
        "region": auth.region or "",
        "created": str(auth.date_created),
        "detected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })


def report_device_decision(acct: Acct, hash_str: str, status: str) -> None:
    """Write a device record's outcome back to the Worker (v0.5.30).

    Until now the monitor applied device decisions locally but never
    told the Worker, so a record the owner had not decided with the
    alert buttons stayed "pending" in KV forever once its local
    pending entry was gone (auto-revoke, vanished session, baseline
    rebuild after a restart), and /status counted it forever. The
    Worker closes the record when this lands; a lost report is
    retried by reconcile_pending on a later poll, so the two sides
    converge.
    """
    BACKEND.report_device_decision(acct.phone, hash_str, status)


def report_code_decision(acct: Acct, event_id: str, status: str) -> None:
    """Write a code event's outcome back to the state owner
    (Amendment 5; the local equivalent of Worker POST /code-decision,
    v1.4.44). Until now the monitor applied code decisions locally
    (mark_code_allowed / apply_code_decision) but never told the
    state owner, so a record the owner had decided in the tab stayed
    "pending" in /pending forever and the tab kept showing it after
    the tap. The backend flips the record, appends the closure line
    and edits the bot's alert message to the verdict; already-decided
    records are untouched."""
    BACKEND.report_code_decision(acct.phone, event_id, status)


def report_flood_probe(acct: Acct, result: dict) -> None:
    """Report a manual /check_flood probe result to the Worker.
    Thin delegate, no HTTP here."""
    BACKEND.report_flood_probe(acct.phone, {
        "lifted": result["lifted"],
        "detail": result["detail"],
        "flood_active": result.get("flood_active", False),
        "wait_seconds": result.get("wait_seconds"),
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })


async def revoke_session(client: TelegramClient, hash_int: int) -> bool:
    try:
        await client(ResetAuthorizationRequest(hash_int))
        log.warning("Revoked session hash=%s", hash_int)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Failed to revoke session hash=%s: %s", hash_int, exc)
        return False


async def check_once(acct: Acct) -> None:
    client = acct.client
    result = await client(GetAuthorizationsRequest())
    auths = list(result.authorizations)
    current = {str(a.hash): describe(a) for a in auths}
    by_hash = {str(a.hash): a for a in auths}
    state = load_account_state(acct.phone)
    known = state.get("sessions", {})
    pending = state.get("pending", {})

    if not known and not pending:
        save_account_state(acct.phone, {"sessions": current, "fingerprint": fingerprint(auths), "pending": {}})
        log.info("[%s] Baseline saved: %d authorized session(s).", acct.phone, len(current))
        for text in current.values():
            log.info("  %s", text)
        return

    # Never treat the monitor's own session as new.
    new_hashes = sorted(
        h for h in set(current) - set(known) - set(pending)
        if not by_hash[h].current
    )
    gone_hashes = sorted(set(known) - set(current))
    # A pending entry for a pre-onboard session (alerted by an older
    # run / stale baseline) is closed silently, not left to auto-revoke.
    for h in list(pending):
        if h in by_hash and _is_onboard_preexisting_device(acct, by_hash[h]):
            pending.pop(h, None)
            report_device_decision(acct, h, "allow")
            log.info("[%s] Pre-onboard pending session closed silently: %s",
                     acct.phone, current[h])

    if new_hashes:
        self_hashes = [h for h in new_hashes
                       if _is_flood_self_device(acct, by_hash[h])]
        for h in self_hashes:
            acct.flood_self_hashes.add(h)
            log.info("[%s] Flood self session suppressed (no alert): %s",
                     acct.phone, current[h])
        new_hashes = [h for h in new_hashes if h not in self_hashes]
    if new_hashes:
        pre_hashes = [h for h in new_hashes
                      if _is_onboard_preexisting_device(acct, by_hash[h])]
        for h in pre_hashes:
            log.info("[%s] Pre-onboard session baselined silently "
                     "(no alert): %s", acct.phone, current[h])
        new_hashes = [h for h in new_hashes if h not in pre_hashes]
    if new_hashes:
        for h in new_hashes:
            auth = by_hash[h]
            pending[h] = {
                "desc": current[h],
                "detected_at": time.time(),
                "device": auth.device_model or "?",
                "app": f"{auth.app_name or '?'} {auth.app_version or ''}".strip(),
                "ip": auth.ip or "?",
                "country": auth.country or "?",
                "region": auth.region or "",
                "created": str(auth.date_created),
            }
            send_push_alert("device", acct)
            if sync_new_device(acct, auth):
                log.warning("[%s] New session reported to Worker for owner decision: %s", acct.phone, current[h])
            else:
                msg = (
                    "🚨 TG Guardian：新设备登录\n\n"
                    f"{tidy_session(pending[h])}\n\n"
                    "没回复会自动注销；不是你本人请在设置 → 设备里注销它。"
                )
                log.warning("[%s] New session detected (direct alert): %s", acct.phone, current[h])
                send_bot_alert(msg, acct)
    if gone_hashes:
        gone_map = _GONE_COUNT.setdefault(acct.phone, {})
        for h in gone_hashes:
            n = gone_map.get(h, 0) + 1
            gone_map[h] = n
            if n == 1:
                log.info("[%s] Session ended/removed: %s", acct.phone, known[h])
                pending.pop(h, None)
            elif n >= GONE_GRACE_CYCLES:
                desc = known[h]
                known.pop(h, None)
                gone_map.pop(h, None)
                log.info("[%s] Session removed from baseline: %s", acct.phone, desc)
    for h in list(_GONE_COUNT.get(acct.phone, {})):
        if h in current:
            _GONE_COUNT[acct.phone].pop(h, None)

    # Pending sessions that disappeared on their own are no longer pending.
    for h in list(pending):
        if h not in current:
            pending.pop(h, None)
            report_device_decision(acct, h, "gone")

    # Refresh the stored description of every session still present:
    # describe() embeds the live active time, but until now only new
    # sessions were added and gone ones removed, so an existing
    # session's stored active time froze at first sight and the tab
    # showed "1 天之前" for sessions active minutes ago. Refreshing
    # the values (keys unchanged) cannot disturb new/gone detection.
    for h in current:
        if h in getattr(acct, "flood_self_hashes", set()) and _flood_window_active(acct):
            known.pop(h, None)  # 自产会话不进信任基线，窗口后还在就照常告警
            continue
        known[h] = current[h]

    save_account_state(acct.phone, {"sessions": known, "fingerprint": fingerprint(auths), "pending": pending})
    # Keep the panel's trusted-session list (and its active times)
    # current: the hourly heartbeat alone leaves them up to an hour
    # stale, so the detail page shows "1 天之前" for sessions that
    # were active minutes ago.
    try:
        BACKEND.refresh_sessions(acct.phone, [format_session(a) for a in auths])
    except Exception:  # noqa: BLE001
        pass
    if new_hashes or gone_hashes:
        log.info("[%s] Snapshot updated: %d trusted session(s), %d pending.", acct.phone, len(known), len(pending))
    else:
        log.info("[%s] No change: %d authorized session(s), %d pending.", acct.phone, len(current), len(pending))
    await poll_777000(acct)


async def poll_777000(acct: Acct) -> None:
    """Backup for the real-time 777000 handler: on every session check,
    read the latest messages in the 777000 dialog and alert on any recent
    login code the event stream missed (e.g. a restored client that
    stopped receiving updates). Only messages from the last 10 minutes
    count, so a restart never re-alerts on an old code; dedupe is by
    message id, same as the handler. Code alerts are suppressed while
    a freeze runs; password-reset requests are not (7-day window: a
    still-pending one is caught even after a restart; an already
    cancelled one is filtered by the detector text and, when the
    text is unchanged, by the getPassword pending_reset_date
    check)."""
    if acct.client is None:
        return
    suppressed = time.time() < acct.suppress_until
    try:
        msgs = await acct.client.get_messages(777000, limit=5)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] 777000 poll failed: %s", acct.phone, exc)
        return
    if msgs is None:
        return
    if not isinstance(msgs, list):
        msgs = [msgs]
    now = time.time()
    for m in msgs:
        if m is None:
            continue
        msg_id = getattr(m, "id", None)
        if msg_id is None:
            continue
        date = getattr(m, "date", None)
        text = getattr(m, "raw_text", None) or getattr(m, "text", None) or ""
        if _looks_like_reset_request(text):
            if msg_id in acct.seen_reset_messages:
                continue
            acct.seen_reset_messages.add(msg_id)
            if date is None or now - date.timestamp() > 7 * 86400:
                continue  # 7 天已过,重置窗口结束,不再处理
            if not await _reset_still_pending(acct):
                # Already cancelled (e.g. owner tapped decline in
                # Telegram): do not create a pending record.
                log.info("[%s] 777000 poll reset message id=%s already "
                         "cancelled; no pending record.",
                         acct.phone, msg_id)
                continue
            log.warning("[%s] 777000 poll caught a password-reset request (id=%s).",
                        acct.phone, msg_id)
            alert_reset_request(acct, msg_id, _reset_request_info(text))
            continue
        if suppressed or msg_id in acct.seen_code_messages:
            continue
        acct.seen_code_messages.add(msg_id)
        if date is None or now - date.timestamp() > 600:
            continue  # stale code from before this check cycle
        if not _looks_like_login_code(text):
            continue
        if _consume_onboard_self_code(acct, date.timestamp()):
            continue
        log.warning("[%s] 777000 poll caught a code the handler missed (id=%s).", acct.phone, msg_id)
        alert_code_request(acct, msg_id)


async def run_2fa_flood_nocode(acct: Acct) -> dict:
    """No-code 2FA attempt: use the monitor's own already-authorized
    session (NOT a tdata import — the monitor already holds an authorized
    session, which is all this needs) to check a deliberately wrong 2FA
    password 5 times via account.GetPassword + auth.CheckPassword.

    Whether Telegram counts these attempts toward the login flood
    (PHONE_PASSWORD_FLOOD) is NOT verified — the only verified trigger
    is the login flow — so this returns flooded=True only on an explicit
    FloodWaitError. Anything else means "try the login-flow path".
    Never logs out the main client; a CheckPassword call cannot change
    the monitor's own session.
    """
    client = acct.client
    phone = acct.phone
    frozen_at = datetime.now(timezone.utc)
    expected_recovery = frozen_at + timedelta(hours=1)
    result = {
        "twofa_attempts": 0,
        "twofa_outcome": "未执行",
        "expected_recovery_at": "",
        "flooded": False,
        "triggered": False,
        "method": "nocode",
    }
    # The SRP id from GetPassword is single-use: re-fetching it before
    # every attempt (v0.5.11) fixes "Invalid SRP ID provided" aborts.
    for attempt in range(1, TWOFA_MAX_ATTEMPTS + 1):
        try:
            pwd = await client(GetPasswordRequest())
        except (FloodWaitError, PhonePasswordFloodError) as exc:
            # The flood is already active (most likely armed by this run's
            # earlier wrong passwords): report it as triggered instead of
            # falling through to the login flow, whose code request would
            # fail with the same flood.
            result["flooded"] = True
            result["triggered"] = True
            result["expected_recovery_at"] = expected_recovery.strftime("%Y-%m-%dT%H:%M:%SZ")
            result["twofa_outcome"] = "已触发"
            log.warning("[%s] 2FA nocode: flood on GetPassword after %d wrong passwords.",
                        phone, result["twofa_attempts"])
            return result
        except Exception as exc:  # noqa: BLE001
            if attempt == 1:
                result["twofa_outcome"] = "免验证码路径不可用，改走登录流程"
            else:
                result["twofa_outcome"] = f"免验证码路径中断：{exc}"
            log.warning("[%s] 2FA nocode: GetPassword failed: %s", phone, exc)
            return result
        try:
            check = pwd_mod.compute_check(pwd, WRONG_2FA_PASSWORD)
            await client(CheckPasswordRequest(check))
            # A wrong password was somehow accepted: stop this path at
            # once. Do NOT log out the main client — that would kill the
            # monitor. The login-flow fallback has its own guards.
            result["twofa_outcome"] = "异常：错误的二级密码竟被接受"
            log.error("[%s] 2FA nocode: unexpected check success, stopping nocode path.", phone)
            return result
        except PasswordHashInvalidError:
            result["twofa_attempts"] += 1
            log.warning("[%s] 2FA nocode attempt %d/%d: wrong 2FA password rejected as expected.",
                        phone, attempt, TWOFA_MAX_ATTEMPTS)
            await asyncio.sleep(1)
            continue
        except FloodWaitError as exc:
            result["twofa_attempts"] += 1
            result["flooded"] = True
            result["triggered"] = True
            result["expected_recovery_at"] = expected_recovery.strftime("%Y-%m-%dT%H:%M:%SZ")
            if result["twofa_attempts"] <= 1:
                result["twofa_outcome"] = "已触发"
            else:
                result["twofa_outcome"] = "已触发"
            log.warning("[%s] 2FA nocode: flood wait %s s after %d wrong passwords.",
                        phone, exc.seconds, result["twofa_attempts"])
            return result
        except Exception as exc:  # noqa: BLE001
            result["twofa_outcome"] = f"免验证码路径中断：{exc}"
            log.warning("[%s] 2FA nocode interrupted: %s", phone, exc)
            return result
    # All 5 wrong entries were rejected without an explicit flood error.
    # Telegram may still count them, but there is no proof — fall back.
    result["twofa_outcome"] = "免验证码路径未触发限制，改走登录流程"
    log.warning("[%s] 2FA nocode: 5 wrong passwords rejected, no explicit flood; falling back.", phone)
    return result

async def _run_2fa_flood_inner(acct: Acct, event_id: str) -> dict:
    """2FA protection: trigger Telegram's wrong-2FA limit (PHONE_PASSWORD_FLOOD).

    Tries the no-code path FIRST (run_2fa_flood_nocode: the monitor's own
    authorized session checks a wrong 2FA password 5 times — no fresh
    code, no tdata). If that does not return an explicit flood, falls
    back to the login-flow path: a separate throwaway client (never the
    monitor's own session) requests ONE fresh code, the monitor captures
    that code from its own 777000 message (in memory only, never logged,
    never sent anywhere), enters it correctly to reach the 2FA step, then
    enters a deliberately wrong 2FA password 5 times. Returns
    {"twofa_attempts", "twofa_outcome", "expected_recovery_at", "method"};
    the recovery time is estimated by trigger count in 24h (1st-3rd 1h, 4th 6h, 5th+ 24h); the Worker computes it and returns it with /code-freeze, and the local 1h value is only a fallback.
    """
    # No-code path first: no fresh code is requested, so the user gets no
    # extra code message if it works.
    nocode = await run_2fa_flood_nocode(acct)
    if nocode.get("flooded"):
        return {
            "twofa_attempts": nocode.get("twofa_attempts", 0),
            "twofa_outcome": nocode.get("twofa_outcome", ""),
            "expected_recovery_at": nocode.get("expected_recovery_at", ""),
            "triggered": bool(nocode.get("triggered")),
            "method": "nocode",
        }
    log.warning("[%s] 2FA nocode path did not flood (%s); falling back to login flow.",
                acct.phone, nocode.get("twofa_outcome"))
    acct.suppress_until = time.time() + FREEZE_SUPPRESS_SECONDS  # 15 min: own codes must not re-alert
    phone = acct.phone
    frozen_at = datetime.now(timezone.utc)
    expected_recovery = frozen_at + timedelta(hours=1)
    result = {
        "twofa_attempts": 0,
        "twofa_outcome": "未执行",
        # Set only when the limit actually triggered (v0.5.3): every early
        # return below (no 2FA on the account, no code, invalid code, ...)
        # must leave this empty, or /status claims a protection that never ran.
        "expected_recovery_at": "",
        "triggered": False,
        "method": "login-flow",
    }
    client2 = None
    throwaway_authorized = False
    try:
        _api_id, _api_hash = _creds(phone)
        client2 = TelegramClient(_tmp_session_base("2fa", phone), _api_id, _api_hash,
                       proxy=tg_proxy.telethon_proxy())
        await client2.connect()
        # Clear any stale capture, then request ONE fresh code.
        acct.captured_code = None
        acct.capture_active = True
        try:
            sent = await client2.send_code_request(phone)
            code_hash = sent.phone_code_hash
        except FloodWaitError as exc:
            result["twofa_outcome"] = f"限流 {exc.seconds} 秒，未开始"
            log.warning("[%s] 2FA flood: flood wait %s s on code request.", phone, exc.seconds)
            return result
        except PhonePasswordFloodError:
            # The password flood is already active (most likely armed by
            # the no-code path's wrong passwords just now): the account
            # is locked, so the protection DID trigger — report it as
            # such instead of a generic failure.
            result["twofa_attempts"] = nocode.get("twofa_attempts", 0)
            result["twofa_outcome"] = "已触发"
            result["triggered"] = True
            result["expected_recovery_at"] = expected_recovery.strftime("%Y-%m-%dT%H:%M:%SZ")
            log.warning("[%s] 2FA flood: password flood already active on code request; treating as triggered.", phone)
            return result
        except PhoneNumberFloodError:
            # Only code requests are limited; the password flood did NOT
            # trigger. Report it plainly instead of a generic failure.
            result["twofa_outcome"] = "验证码请求受限，未开始"
            log.warning("[%s] 2FA flood: code-request flood on code request.", phone)
            return result
        # Wait for the 777000 message carrying this fresh code to reach the
        # monitor client. The code digits are never logged.
        code = None
        deadline = time.time() + TWOFA_CODE_WAIT_SECONDS
        while time.time() < deadline:
            if acct.captured_code:
                code = acct.captured_code
                acct.captured_code = None
                break
            await asyncio.sleep(1)
        acct.capture_active = False
        if not code:
            result["twofa_outcome"] = "未收到验证码，未执行"
            log.warning("[%s] 2FA flood: no code captured within %s s.", phone, TWOFA_CODE_WAIT_SECONDS)
            return result
        # Enter the code correctly to reach the 2FA step.
        try:
            await client2.sign_in(phone, code, phone_code_hash=code_hash)
            # No 2FA was required: log this client out at once and stop —
            # it must never stay authorized.
            await client2.log_out()
            result["twofa_outcome"] = "账号未设二级密码，已退出该会话"
            log.error("[%s] 2FA flood: unexpected sign-in success without 2FA, logged out.", phone)
            return result
        except SessionPasswordNeededError:
            # Expected: the account has 2FA. The code was accepted, so the
            # throwaway client is now an authorized session.
            throwaway_authorized = True
        except PhoneCodeInvalidError:
            result["twofa_outcome"] = "验证码无效，未执行"
            log.warning("[%s] 2FA flood: code invalid.", phone)
            return result
        except PhoneCodeExpiredError:
            result["twofa_outcome"] = "验证码已过期，未执行"
            log.warning("[%s] 2FA flood: code expired.", phone)
            return result
        except FloodWaitError as exc:
            result["twofa_outcome"] = f"限流 {exc.seconds} 秒，未开始"
            log.warning("[%s] 2FA flood: flood wait %s s on sign-in.", phone, exc.seconds)
            return result
        # Wrong 2FA password 5 times.
        for attempt in range(1, TWOFA_MAX_ATTEMPTS + 1):
            try:
                await client2.sign_in(password=WRONG_2FA_PASSWORD)
                # A wrong password was somehow accepted: log out at once.
                await client2.log_out()
                result["twofa_outcome"] = "错误的二级密码竟被接受，已退出该会话"
                log.error("[%s] 2FA flood: unexpected sign-in success with wrong password, logged out.", phone)
                return result
            except PasswordHashInvalidError:
                result["twofa_attempts"] += 1
                log.warning("[%s] 2FA flood attempt %d/%d: wrong 2FA password rejected as expected.",
                            phone, attempt, TWOFA_MAX_ATTEMPTS)
                await asyncio.sleep(1)
                continue
            except FloodWaitError as exc:
                result["twofa_attempts"] += 1
                result["twofa_outcome"] = "已触发"
                result["triggered"] = True
                result["expected_recovery_at"] = expected_recovery.strftime("%Y-%m-%dT%H:%M:%SZ")
                log.warning("[%s] 2FA flood: flood wait %s s after %d wrong passwords.",
                            phone, exc.seconds, result["twofa_attempts"])
                break
            except Exception as exc:  # noqa: BLE001
                result["twofa_outcome"] = f"中断：{exc}"
                log.warning("[%s] 2FA flood interrupted: %s", phone, exc)
                break
        else:
            # All 5 wrong entries were rejected without an explicit flood
            # error; Telegram's exact behaviour is not published, so the
            # recovery time stays an estimate.
            result["twofa_outcome"] = "已触发"
            result["triggered"] = True
            result["expected_recovery_at"] = expected_recovery.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception as exc:  # noqa: BLE001
        result["twofa_outcome"] = f"失败：{exc}"
        log.warning("[%s] 2FA flood failed: %s", phone, exc)
    finally:
        acct.capture_active = False
        acct.captured_code = None
        if client2 is not None:
            if throwaway_authorized:
                # Log the throwaway session out (v0.5.11): otherwise it
                # lingers as an authorized session, pops up as a "new
                # device" alert, and its /sync report clears the
                # just-stored flood record. Best effort only — a flood
                # may block the call itself.
                try:
                    await client2.log_out()
                    log.info("[%s] 2FA flood: throwaway session logged out.", phone)
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] 2FA flood: throwaway log-out failed: %s", phone, exc)
            try:
                await client2.disconnect()
            except Exception:  # noqa: BLE001
                pass
        _remove_tmp_session(_tmp_session_base("2fa", phone))
    return result


async def run_2fa_flood(acct: Acct, event_id: str) -> dict:
    """串行执行 Flood 并标记执行窗口：窗口内自产验证码/新设备不告警，
    并发触发（自动+手动+持续）排队而不是重复跑。"""
    if getattr(acct, "_flood_lock", None) is None:
        acct._flood_lock = asyncio.Lock()
    async with acct._flood_lock:
        _begin_flood_window(acct)
        try:
            return await _run_2fa_flood_inner(acct, event_id)
        finally:
            _end_flood_window(acct)


async def run_protection(acct: Acct, event_id: str) -> dict:
    """Run the 2FA protection for a decided code event and return the
    /code-freeze payload. The wrong-code freeze is removed (it polls
    verification codes, which the owner asked to stop)."""
    twofa = await run_2fa_flood(acct, event_id)
    now = datetime.now(timezone.utc)
    return {
        "event_id": str(event_id),
        "frozen_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expected_recovery_at": twofa.get("expected_recovery_at", ""),
        "mode": "2fa",
        "attempts": 0,
        "outcome": "",
        "twofa_attempts": twofa.get("twofa_attempts", 0),
        "twofa_outcome": twofa.get("twofa_outcome", ""),
        "twofa_triggered": bool(twofa.get("triggered")),
    }

def settings_from(per: dict) -> dict:
    """Worker settings for one account, with env defaults.

    The Worker stores auto times (seconds), the alerts switch and the
    pause deadline in KV;
    the monitor picks them up on every /pending poll (<= 120 s), so a
    /set_guard or /set_revoke command takes effect within two minutes.
    A missing or invalid value falls back to the env default.
    """
    raw = per.get("settings", {}) or {}
    if not isinstance(raw, dict):
        raw = {}

    def _seconds(key, fallback):
        try:
            v = int(raw.get(key, fallback))
        except (TypeError, ValueError):
            return fallback
        # 三个倒计时都是 0-3600 任意秒数（0=立刻执行）
        return v if 0 <= v <= 3600 else fallback

    def _int_range(key, fallback, lo, hi):
        try:
            v = int(raw.get(key, fallback))
        except (TypeError, ValueError):
            return fallback
        return v if lo <= v <= hi else fallback

    def _pause_until():
        try:
            v = int(raw.get("pause_until", 0))
        except (TypeError, ValueError):
            return 0
        return v if v == -1 or v >= 0 else 0

    return {
        "auto_code_after": _seconds("auto_code_after", AUTO_CODE_AFTER),
        "auto_revoke_after": _seconds("auto_revoke_after", AUTO_REVOKE_AFTER),
        "auto_reset_after": _seconds("auto_reset_after", AUTO_RESET_AFTER),
        "alerts_enabled": raw.get("alerts_enabled", True) is not False,
        "pause_until": _pause_until(),
        "code_action": raw.get("code_action") if raw.get("code_action") in (
            "flood", "invalidate") else "flood",
        "code_breaker_window_min": _int_range(
            "code_breaker_window_min", 10, 1, 1440),
        "code_breaker_threshold": _int_range(
            "code_breaker_threshold", 3, 0, 20),
        "code_sync": raw.get("code_sync") is True,
    }


def _is_paused(settings: dict) -> bool:
    """pause_until: -1 = paused until manually resumed; a ms-epoch
    timestamp = paused until then; 0/absent = not paused."""
    pu = settings.get("pause_until", 0)
    return pu == -1 or (isinstance(pu, int) and pu > int(time.time() * 1000))


def _sgt_short(iso: str) -> str:
    """ISO UTC timestamp -> "MM-DD HH:MM" Singapore time ("" when empty)."""
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return dt.astimezone(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")
    except ValueError:
        return str(iso)


def mark_code_allowed(acct: Acct, event_id: str) -> bool:
    """Record a code event as owner-allowed (nothing to freeze)."""
    state = load_account_state(acct.phone)
    processed = set(state.get("code_processed", [])) | acct.freeze_done
    if event_id in processed:
        return False
    processed.add(event_id)
    acct.freeze_done.add(event_id)
    save_account_state(acct.phone, {"code_processed": sorted(processed)})
    log.info("[%s] Owner allowed the login-code request %s; nothing to do.", acct.phone, event_id)
    return True



async def invalidate_login_code(acct: Acct, event_id: str) -> dict:
    """让这条 777000 里的登录验证码失效（官方
    account.invalidateSignInCodes）。按消息 ID 回读原文提取验证码，
    数字只在内存里过一遍：不存、不记日志、不发给任何人。
    Returns {"ok": bool, "detail": str}."""
    if InvalidateSignInCodesRequest is None:
        return {"ok": False, "detail": "当前 Telethon 版本不支持失效接口"}
    if acct.client is None:
        return {"ok": False, "detail": "守护会话不在线"}
    try:
        msg_id = int(event_id)
    except (TypeError, ValueError):
        return {"ok": False, "detail": "找不到对应的验证码消息"}
    try:
        msg = await acct.client.get_messages(777000, ids=msg_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] invalidate: read 777000 failed: %s", acct.phone, exc)
        return {"ok": False, "detail": "读取验证码消息失败"}
    if msg is None:
        return {"ok": False, "detail": "验证码消息已不存在"}
    text = getattr(msg, "raw_text", None) or getattr(msg, "text", None) or ""
    codes = _extract_login_codes(text)
    if not codes:
        return {"ok": False, "detail": "消息里没提取到验证码"}
    try:
        await acct.client(InvalidateSignInCodesRequest(codes=codes))
    except Exception as exc:  # noqa: BLE001 - never log the codes
        log.warning("[%s] invalidateSignInCodes failed: %s", acct.phone, exc)
        if "frozen" in str(exc).lower():
            return {"ok": False, "detail": "账号被冻结，失效接口不可用"}
        return {"ok": False, "detail": "失效接口调用失败"}
    log.warning("[%s] Login code invalidated for event %s.", acct.phone, event_id)
    return {"ok": True, "detail": "验证码已失效"}


def _record_invalidation(acct: Acct, settings: dict) -> bool:
    """熔断记账：记一次成功失效，返回是否达到熔断阈值（window 分钟内
    连续失效 threshold 次）。threshold=0 表示熔断关闭。达到后清空
    记录，避免洪水后下一条又立刻重复触发。"""
    threshold = int(settings.get("code_breaker_threshold", 3) or 0)
    window = int(settings.get("code_breaker_window_min", 10) or 10) * 60
    now = time.time()
    state = load_account_state(acct.phone)
    hist = [float(t) for t in (state.get("code_invalidated_at") or [])
            if isinstance(t, (int, float)) and now - float(t) <= window]
    hist.append(now)
    tripped = threshold > 0 and len(hist) >= threshold
    save_account_state(acct.phone,
                       {"code_invalidated_at": [] if tripped else hist})
    return tripped


async def _emergency_reset_check(acct: Acct) -> None:
    """重置请求刚到时立刻跑一轮:倒计时 0 当场点取消,否则空转核对。"""
    try:
        data = refresh_pending()
        if data:
            await process_reset_events(acct, data)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] emergency reset check failed: %s", acct.phone, exc)


async def _emergency_code_check(acct: Acct) -> None:
    """验证码刚到时立刻跑一轮决定处理：倒计时为 0（紧急状态）时
    process_code_events 会当场执行默认处理；否则只是空转核对。"""
    try:
        data = refresh_pending()
        if data:
            await process_code_events(acct, data)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] emergency code check failed: %s", acct.phone, exc)


# Flood 触发统一去重：持续保护、熔断升级、默认动作 Flood 三条自动
# 触发共用同一个 last_flood_at 时间戳，10 分钟内只真正触发一次，
# 后到的合并跳过（不重复计数、不重复告警结果）。主人手动点的
# Flood 不受去重限制，但触发成功同样写时间戳，供自动触发合并。
FLOOD_COALESCE_SECONDS = 600
AUTO_FLOOD_COALESCE_SECONDS = FLOOD_COALESCE_SECONDS  # 旧名兼容


def _flood_coalesce_seconds_ago(acct: Acct):
    """Seconds since this account last triggered Flood protection, or
    None when there is no trigger inside the coalesce window."""
    try:
        last = float(load_account_state(acct.phone).get("last_flood_at", 0) or 0)
    except (TypeError, ValueError):
        return None
    if last <= 0:
        return None
    ago = time.time() - last
    if -FLOOD_COALESCE_SECONDS < ago < FLOOD_COALESCE_SECONDS:
        return max(0.0, ago)
    return None


def _mark_flood_triggered(acct: Acct) -> None:
    save_account_state(acct.phone, {"last_flood_at": time.time()})


async def apply_code_decision(acct: Acct, event_id: str, auto: bool = False,
                              auto_code_after: int = AUTO_CODE_AFTER,
                              action: str = "flood", settings: dict = None) -> bool:
    """防重入：同一验证码事件并发到达（紧急即时检查+轮询）只执行一次，
    避免「正在处理」和结果各推两条。"""
    inflight = getattr(acct, "flood_inflight_events", None)
    if inflight is None:
        inflight = acct.flood_inflight_events = set()
    if str(event_id) in inflight:
        log.warning("[%s] Code event %s already in flight; duplicate skipped.",
                    acct.phone, event_id)
        return False
    inflight.add(str(event_id))
    try:
        return await _apply_code_decision_inner(
            acct, event_id, auto, auto_code_after, action, settings)
    finally:
        inflight.discard(str(event_id))


async def _apply_code_decision_inner(acct: Acct, event_id: str, auto: bool = False,
                              auto_code_after: int = AUTO_CODE_AFTER,
                              action: str = "flood", settings: dict = None) -> bool:
    """Execute a decided code event: action="flood" runs the 2FA
    (Flood) protection; action="invalidate" kills the login code via
    the official account.invalidateSignInCodes, and the circuit
    breaker (window/threshold in settings) escalates repeated
    invalidations to a Flood run. Marks the event processed (local
    state + in-memory set) so a later delivery is a no-op.
    Returns True if it ran."""
    state = load_account_state(acct.phone)
    processed = set(state.get("code_processed", [])) | acct.freeze_done
    if event_id in processed:
        return False
    settings = settings or {}
    via_breaker = False
    if action == "invalidate":
        res = await invalidate_login_code(acct, event_id)
        processed.add(event_id)
        acct.freeze_done.add(event_id)
        save_account_state(acct.phone, {"code_processed": sorted(processed)})
        if not res.get("ok"):
            send_bot_alert(
                "🚫 TG Guardian：让验证码失效失败（%s）。\n"
                "如果不是你本人请求，去面板账号详情「待处理验证码」点「Flood保护」，或在机器人告警按钮里选「拒绝·Flood保护」。"
                % res.get("detail", "未知原因"), acct)
            return True
        tripped = _record_invalidation(acct, settings)
        if not tripped:
            note = ("（紧急状态，验证码一出现已自动失效。）" if auto and auto_code_after == 0
                    else "（%d 秒无回复，自动让验证码失效。）" % auto_code_after if auto
                    else "")
            send_bot_alert("🚫 TG Guardian：验证码已失效，对方拿到也没用了。" + note, acct)
            return True
        # 熔断：短时间内连续失效多次，立刻升级Flood保护（事件已标记
        # 处理，下面直接跑洪水，不再走 processed 检查）。10 分钟内
        # 已触发过 Flood 的合并跳过：验证码已经失效，保护也还在。
        via_breaker = True
        ago = _flood_coalesce_seconds_ago(acct)
        if ago is not None:
            log.warning("[%s] Breaker flood coalesced (Flood triggered %.0f s ago).",
                        acct.phone, ago)
            send_bot_alert(
                "🧨 TG Guardian：熔断触发（%d 分钟内连续失效 %d 次），"
                "验证码已失效；%d 分钟前刚触发过Flood保护，"
                "10 分钟内合并，不重复触发。"
                % (int(settings.get("code_breaker_window_min", 10) or 10),
                   int(settings.get("code_breaker_threshold", 3) or 3),
                   int(ago // 60)), acct)
            return True
        send_bot_alert(
            "🧨 TG Guardian：熔断触发（%d 分钟内连续失效 %d 次），"
            "立刻启动Flood保护。"
            % (int(settings.get("code_breaker_window_min", 10) or 10),
               int(settings.get("code_breaker_threshold", 3) or 3)), acct)
        action = "flood"
        auto = False
    if auto and not via_breaker:
        ago = _flood_coalesce_seconds_ago(acct)
        if ago is not None:
            log.warning("[%s] Auto flood coalesced (Flood triggered %.0f s ago).",
                        acct.phone, ago)
            processed.add(event_id)
            acct.freeze_done.add(event_id)
            save_account_state(acct.phone, {"code_processed": sorted(processed)})
            send_bot_alert(
                "🔒 TG Guardian：%d 分钟前刚触发过Flood保护，"
                "10 分钟内合并，不重复触发。" % int(ago // 60), acct)
            return True
    auto_minutes = auto_code_after // 60
    log.warning("[%s] Owner decision on code request %s: freeze 2FA.", acct.phone, event_id)
    doing = "🧊 TG Guardian：正在处理，过程中如果再收到验证码消息，忽略即可。"
    if time.time() - getattr(acct, "flood_doing_alerted_at", 0.0) >= FLOOD_COALESCE_SECONDS:
        acct.flood_doing_alerted_at = time.time()
        send_bot_alert(
            doing
            + (f"\n\n（{auto_code_after} 秒无回复，自动触发Flood保护。）" if auto and auto_code_after else "")
            + ("\n\n（紧急状态，验证码一出现已自动触发Flood保护。）" if auto and auto_code_after == 0 else ""),
            acct,
        )
    else:
        log.warning("[%s] Duplicate doing alert suppressed.", acct.phone)
    try:
        result = await run_protection(acct, event_id)
    except Exception as exc:  # noqa: BLE001 - a failed protection must still be recorded, never retried silently
        result = {
            "event_id": str(event_id),
            "frozen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expected_recovery_at": (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": "2fa",
            "attempts": 0,
            "outcome": f"失败：{exc}",
            "twofa_attempts": 0,
            "twofa_outcome": f"失败：{exc}",
        }
        log.warning("[%s] Protection raised unexpectedly: %s", acct.phone, exc)
    _resp = BACKEND.report_code_freeze(acct.phone, result)
    if isinstance(_resp, dict) and _resp.get("expected_recovery_at"):
        result["expected_recovery_at"] = _resp["expected_recovery_at"]
        result["estimate_hours"] = _resp.get("estimate_hours") or 1
        result["flood_count"] = _resp.get("flood_count")
    if result.get("twofa_triggered"):
        _mark_flood_triggered(acct)
    processed.add(event_id)
    acct.freeze_done.add(event_id)
    save_account_state(acct.phone, {"code_processed": sorted(processed)})
    recovery = _sgt_short(result["expected_recovery_at"])
    lines = ["🔒 TG Guardian：Flood保护结果", ""]
    if auto and auto_code_after:
        lines.append(f"（{auto_code_after} 秒无回复，自动触发Flood保护。）")
    elif auto:
        lines.append("（紧急状态，验证码一出现已自动触发Flood保护。）")
    lines.append(f"Flood保护：{result.get('twofa_outcome', '')}")
    if getattr(acct, "sustain", None):
        # 持续保护开着时不推触发次数和恢复时间（保护是连续的，
        # 这两个数字没有意义），注释持续保护中就行。
        lines.append("（持续保护中）")
    else:
        lines.append(f"预计恢复时间：{recovery}")
        lines.append("")
        if result.get("flood_count"):
            lines.append(f"触发次数（24 小时内）：第 {result['flood_count']} 次")
        lines.append(f"恢复时间按 {result.get('estimate_hours') or 1} 小时估算。")
    send_bot_alert("\n".join(lines), acct)
    if result.get("twofa_triggered"):
        send_push_alert("flood", acct)
    return True


# While protection is paused, the silence clocks keep running on
# paper (they are measured from each alert's detected_at), so
# without a rebase every alert raised during the pause would be
# instantly overdue on resume and fire at once (v0.5.29).


async def apply_resume_rebase(acct: Acct, data: dict) -> None:
    """Stamp a fresh silence window for pre-resume alerts (v0.5.29).

    On the paused -> unpaused transition, record rebase_at = now in
    the account state. process_code_events and process_pending
    measure silence from max(detected_at, rebase_at), so alerts
    raised before the resume get a full fresh window (the owner can
    still tap their buttons meanwhile) and alerts raised after it
    are unaffected. Uses its own transition flag: check_pause_expiry
    keeps was_paused for its timed-expiry announcement."""
    per = per_account(data, acct.phone)
    paused_now = _is_paused(settings_from(per))
    if acct.was_paused_rebase and not paused_now:
        save_account_state(acct.phone, {"rebase_at": time.time()})
        log.warning("[%s] Protection resumed; pre-resume alerts get a fresh silence window.", acct.phone)
    acct.was_paused_rebase = paused_now


async def process_code_events(acct: Acct, data: dict) -> None:
    """Apply owner decisions on login-code alerts from the Worker."""
    per = per_account(data, acct.phone)
    code_events = per.get("code_events", [])
    if not code_events:
        return
    settings = settings_from(per)
    auto_code_after = settings["auto_code_after"]
    paused = _is_paused(settings)
    state = load_account_state(acct.phone)
    processed = set(state.get("code_processed", [])) | acct.freeze_done
    now = time.time()
    rebase_at = float(state.get("rebase_at", 0) or 0)
    for ev in code_events:
        event_id = str(ev.get("id", ""))
        status = ev.get("status")
        if not event_id or event_id in processed:
            continue
        if _flood_window_active(acct) and status == "pending":
            try:
                _det = datetime.fromisoformat(
                    str(ev.get("detected_at", "")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                _det = 0
            if _det >= getattr(acct, "flood_started_at", 0) - 5:
                # Flood 窗口内自产的验证码事件：静默结案，不重复触发/告警
                processed.add(event_id)
                acct.freeze_done.add(event_id)
                save_account_state(acct.phone,
                                   {"code_processed": sorted(processed)})
                report_code_decision(acct, event_id, "deny_2fa")
                log.warning("[%s] Flood self code event %s closed silently.",
                            acct.phone, event_id)
                continue
        auto = False
        mode = None  # "flood" or "invalidate" (per-account default scheme)
        if status == "pending":
            # No owner reply within the configured countdown -> run the
            # account's default action (flood or invalidate; countdown
            # 0 = emergency, execute at once).
            try:
                detected = datetime.fromisoformat(
                    str(ev.get("detected_at", "")).replace("Z", "+00:00")
                )
                elapsed = now - max(detected.timestamp(), rebase_at)
            except ValueError:
                elapsed = 0
            if not paused and elapsed >= auto_code_after:
                # Flood 去重在 apply_code_decision 里统一处理
                # （默认 Flood / 熔断 / 持续三条共用时间戳）。
                mode = settings.get("code_action") or "invalidate"
                auto = True
                log.warning("[%s] Code request %s unanswered for %d s; auto action=%s.",
                            acct.phone, event_id, auto_code_after, mode)
        elif status == "allow":
            mark_code_allowed(acct, event_id)
            processed.add(event_id)
        elif status == "deny_2fa":
            mode = "flood"
        elif status == "deny_invalidate":
            mode = "invalidate"
        elif status in ("deny", "deny_code"):
            # Legacy single 拒绝 button (and the removed deny_code):
            # run only the 2FA protection.
            mode = "flood"
        if mode:
            if await apply_code_decision(acct, event_id, auto, auto_code_after,
                                         action=mode, settings=settings):
                processed.add(event_id)
                if auto:
                    # Auto run: write the verdict back so the bot
                    # alert edits to the outcome.
                    report_code_decision(
                        acct, event_id,
                        "deny_invalidate" if mode == "invalidate" else "deny_2fa")


def report_reset_decision(acct: Acct, event_id: str, status: str) -> bool:
    """Write a reset event's outcome back to the state owner."""
    fn = getattr(BACKEND, "report_reset_decision", None)
    if fn is None:
        log.error("BACKEND missing report_reset_decision (guardian_backend.py out of sync)")
        return False
    return fn(acct.phone, event_id, status)


def _mark_reset_done(acct: Acct, event_id: str) -> None:
    state = load_account_state(acct.phone)
    processed = set(state.get("reset_processed", [])) | acct.reset_done
    processed.add(str(event_id))
    acct.reset_done.add(str(event_id))
    acct.reset_retry_at.pop(str(event_id), None)
    acct.reset_fail_alerted.discard(str(event_id))
    save_account_state(acct.phone, {"reset_processed": sorted(processed)})


async def _click_reset_cancel(acct: Acct, event_id: str) -> dict:
    """Cancel the pending 2FA password-reset request.

    Primary path is the official account.declinePasswordReset — the
    777000 cancel button is not reliably a callback button (real
    message parsed as button-less, 2026-12-29), so clicking is only
    the fallback. The original message is re-read first: if it is
    gone or already shows cancelled we do nothing (never decline a
    different, newer request by mistake). Returns {"ok", "detail"}.
    """
    if acct.client is None:
        return {"ok": False, "detail": "守护会话不在线"}
    try:
        msg_id = int(event_id)
    except (TypeError, ValueError):
        return {"ok": False, "detail": "找不到对应的重置请求消息"}
    try:
        msg = await acct.client.get_messages(777000, ids=msg_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] reset cancel: read 777000 failed: %s", acct.phone, exc)
        return {"ok": False, "detail": "读取重置请求消息失败"}
    if msg is None:
        return {"ok": True, "detail": "重置请求消息已不存在"}
    text = getattr(msg, "raw_text", None) or getattr(msg, "text", None) or ""
    if any(m in text.lower() for m in _RESET_DONE_MARKERS):
        return {"ok": True, "detail": "重置请求已取消"}
    buttons = _reset_buttons(msg)
    log.info("[%s] reset cancel: buttons=%s", acct.phone,
             _describe_reset_buttons(buttons))
    if DeclinePasswordResetRequest is not None:
        try:
            declined = await acct.client(DeclinePasswordResetRequest())
            if declined:
                return {"ok": True, "detail": "重置请求已取消"}
            log.warning("[%s] declinePasswordReset returned %r; "
                        "falling back to button.", acct.phone, declined)
        except Exception as exc:  # noqa: BLE001
            if _is_no_reset_in_progress(exc):
                # Owner already cancelled manually: close the pending
                # record, never retry.
                log.info("[%s] declinePasswordReset: no reset in "
                         "progress; already cancelled.", acct.phone)
                return {"ok": True, "detail": "重置请求已取消"}
            log.warning("[%s] declinePasswordReset failed: %s; "
                        "falling back to button.", acct.phone, exc)
    button = _reset_cancel_button(msg)
    if button is None:
        return {"ok": False, "detail": "消息上没有取消按钮"}
    if not button.get("data"):
        # url/plain button cannot be clicked over MTProto; the decline
        # API above is the only programmatic path for those.
        return {"ok": False, "detail": "取消按钮不是可点击类型"}
    try:
        click = getattr(msg, "click", None)
        if callable(click):
            await click(data=button["data"])
        else:
            raise RuntimeError("message has no click")
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] reset cancel click failed: %s", acct.phone, exc)
        return {"ok": False, "detail": "点击取消按钮失败"}
    # Verify: the service message edits to "Request Canceled".
    try:
        again = await acct.client.get_messages(777000, ids=msg_id)
        text2 = (getattr(again, "raw_text", None)
                 or getattr(again, "text", None) or "") if again else ""
        if again is None or any(m in text2.lower()
                                 for m in _RESET_DONE_MARKERS):
            return {"ok": True, "detail": "重置请求已取消"}
        if _reset_cancel_button(again) is None:
            return {"ok": True, "detail": "重置请求已取消"}
    except Exception:  # noqa: BLE001 - click landed; verify is best effort
        pass
    return {"ok": True, "detail": "已点击取消按钮"}

async def apply_reset_decision(acct: Acct, event_id: str, kind: str,
                               auto: bool = False,
                               auto_reset_after: int = AUTO_RESET_AFTER) -> bool:
    """Execute a decided reset event: allow = leave it (owner's own
    reset), cancel = click the 777000 cancel button. A failed cancel
    stays pending and retries with 60 s backoff (alerted once per
    attempt); success/allow mark it processed so it never re-fires."""
    event_id = str(event_id)
    state = load_account_state(acct.phone)
    processed = set(state.get("reset_processed", [])) | acct.reset_done
    if event_id in processed:
        return False
    if kind == "allow":
        _mark_reset_done(acct, event_id)
        report_reset_decision(acct, event_id, "allow")
        log.info("[%s] Owner allowed the password-reset request %s.",
                 acct.phone, event_id)
        return True
    if kind != "cancel":
        return False
    if event_id in acct.reset_inflight:
        return False
    if time.time() < acct.reset_retry_at.get(event_id, 0):
        return False
    acct.reset_inflight.add(event_id)
    try:
        res = await _click_reset_cancel(acct, event_id)
    finally:
        acct.reset_inflight.discard(event_id)
    if res.get("ok"):
        _mark_reset_done(acct, event_id)
        report_reset_decision(acct, event_id, "cancel")
        note = ("（紧急状态，请求一出现已自动取消。）"
                if auto and auto_reset_after == 0
                else "（%d 秒无回复，自动取消。）" % auto_reset_after
                if auto else "")
        send_bot_alert("⛔ TG Guardian：已取消请求（密码重置），二级密码不会被重置。"
                       + note, acct)
        log.warning("[%s] Password-reset request %s cancelled.",
                    acct.phone, event_id)
        return True
    acct.reset_retry_at[event_id] = time.time() + 60
    if event_id not in acct.reset_fail_alerted:
        acct.reset_fail_alerted.add(event_id)
        send_bot_alert(
            "⚠️ TG Guardian：取消请求（密码重置）失败（%s），"
            "之后每 60 秒静默重试，不再重复提醒。\n"
            "如果不是你本人请求，也可以去 Telegram 里点那条消息的拒绝按钮，"
            "或在面板账号详情「待处理请求」点「立刻取消」。"
            % res.get("detail", "未知原因"), acct)
    else:
        log.warning("[%s] reset cancel still failing for %s (%s); "
                    "retrying silently.", acct.phone, event_id,
                    res.get("detail", "未知原因"))
    return True


async def process_reset_events(acct: Acct, data: dict) -> None:
    """Apply owner decisions / countdown expiry on reset requests."""
    per = per_account(data, acct.phone)
    reset_events = per.get("reset_events", [])
    if not reset_events:
        return
    settings = settings_from(per)
    auto_reset_after = settings["auto_reset_after"]
    paused = _is_paused(settings)
    state = load_account_state(acct.phone)
    processed = set(state.get("reset_processed", [])) | acct.reset_done
    now = time.time()
    rebase_at = float(state.get("rebase_at", 0) or 0)
    for ev in reset_events:
        event_id = str(ev.get("id", ""))
        status = ev.get("status")
        if not event_id or event_id in processed:
            continue
        if status == "allow":
            await apply_reset_decision(acct, event_id, "allow",
                                       auto_reset_after=auto_reset_after)
        elif status == "cancel":
            await apply_reset_decision(acct, event_id, "cancel",
                                       auto_reset_after=auto_reset_after)
        elif status == "pending" and not paused:
            try:
                detected = datetime.fromisoformat(
                    str(ev.get("detected_at", "")).replace("Z", "+00:00"))
                elapsed = now - max(detected.timestamp(), rebase_at)
            except ValueError:
                elapsed = 0
            if elapsed >= auto_reset_after:
                log.warning("[%s] Reset request %s unanswered for %d s; "
                            "auto-cancelling.", acct.phone, event_id,
                            auto_reset_after)
                await apply_reset_decision(
                    acct, event_id, "cancel", auto=True,
                    auto_reset_after=auto_reset_after)


async def probe_flood(acct: Acct) -> dict:
    """Manual flood check (/check_flood): ask Telegram for a login code
    on a throwaway client and see whether it is refused. A successful
    code request proves the flood has lifted (auth.sendCode itself
    returns the flood error while one is active); a flood error
    (FloodWait / PHONE_PASSWORD_FLOOD / PHONE_NUMBER_FLOOD) proves it
    has not. The result also says whether the flood is definitely active
    (flood_active) and the real wait in seconds when Telegram gives one. Never enters any password, so a probe can never
    trigger a flood — it only spends one code request. The probe's own
    code message is swallowed by the capture flag (digits discarded,
    message marked seen) so it never alerts the owner."""
    phone = acct.phone
    result = {"lifted": False, "detail": "", "flood_active": False, "wait_seconds": None}
    client2 = None
    try:
        _api_id, _api_hash = _creds(phone)
        client2 = TelegramClient(_tmp_session_base("probe", phone), _api_id, _api_hash,
                       proxy=tg_proxy.telethon_proxy())
        await client2.connect()
        acct.captured_code = None
        acct.capture_active = True
        try:
            await client2.send_code_request(phone)
            result["lifted"] = True
            result["detail"] = "\u9a8c\u8bc1\u7801\u5df2\u9001\u8fbe"
        except FloodWaitError as exc:
            result["flood_active"] = True
            result["wait_seconds"] = int(exc.seconds) if exc.seconds else None
            result["detail"] = f"限流 {exc.seconds} 秒"
        except PhonePasswordFloodError:
            result["flood_active"] = True
            result["detail"] = "密码洪水限制中"
        except PhoneNumberFloodError:
            result["flood_active"] = True
            result["detail"] = "验证码请求受限"
        # Give the probe's own code message a few seconds to arrive so
        # the handler swallows it instead of alerting on it.
        for _ in range(8):
            if acct.captured_code:
                break
            await asyncio.sleep(1)
    except Exception as exc:  # noqa: BLE001
        result["detail"] = f"\u68c0\u67e5\u5931\u8d25\uff1a{exc}"
        log.warning("[%s] Flood probe failed: %s", phone, exc)
    finally:
        acct.capture_active = False
        acct.captured_code = None
        if client2 is not None:
            try:
                await client2.disconnect()
            except Exception:  # noqa: BLE001
                pass
        _remove_tmp_session(_tmp_session_base("probe", phone))
    return result


async def run_scheduled_flood(acct: Acct) -> None:
    """Fire a one-shot sustained Flood protection: the owner timer
    elapsed, so trigger the 2FA flood once and report it. Mirrors the
    deny_2fa result path (apply_code_decision) but with a sustain event
    id, so the Worker clears the timer and counts the trigger toward
    the 24h history. The account may already be flooded (e.g. the owner
    triggered one by hand) — run_2fa_flood reports that as triggered."""
    event_id = f"sustain:{acct.phone}:{int(time.time())}"
    # 持续保护只在开启后第一次触发时告警注释，之后触发照常跑、
    # 定时器照常推进，但不推送（失败仍提醒）。以开启时刻 set_at
    # 区分每一轮开启，关掉再开启重新算第一次。
    sustain_key = str((getattr(acct, "sustain", None) or {}).get("set_at") or "")
    first_alert = (not sustain_key
                   or load_account_state(acct.phone).get("sustain_alerted_key")
                   != sustain_key)
    ago = _flood_coalesce_seconds_ago(acct)
    if ago is not None:
        # 10 分钟内已触发过：合并跳过，不重复计数；仍上报一次
        # coalesced 结果，让持续定时器照常推进到下一次。
        log.warning("[%s] Sustained flood coalesced (Flood triggered %.0f s ago).",
                    acct.phone, ago)
        result = {
            "event_id": event_id,
            "frozen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expected_recovery_at": "",
            "mode": "2fa",
            "attempts": 0,
            "outcome": "合并跳过",
            "twofa_attempts": 0,
            "twofa_outcome": "%d 分钟前刚触发过，10 分钟内合并，不重复触发" % int(ago // 60),
            "triggered": False,
            "twofa_triggered": False,
            "coalesced": True,
        }
    else:
        log.warning("[%s] Sustained Flood protection due; triggering once.", acct.phone)
        if first_alert:
            send_bot_alert("⏰ TG Guardian：持续Flood保护到时间了，正在触发 Flood 保护…", acct)
        result = None
    try:
        if result is None:
            result = await run_2fa_flood(acct, event_id)
    except Exception as exc:  # noqa: BLE001
        result = {
            "event_id": event_id,
            "frozen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expected_recovery_at": (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": "2fa",
            "attempts": 0,
            "outcome": f"失败：{exc}",
            "twofa_attempts": 0,
            "twofa_outcome": f"失败：{exc}",
            "triggered": False,
        }
        log.warning("[%s] Scheduled flood raised unexpectedly: %s", acct.phone, exc)
    # The Worker owns the recovery estimate (trigger count in 24h)
    # and returns it; use it for the alert, fall back to the local
    # 1h value when the Worker is older or the POST failed.
    result["event_id"] = event_id
    if result.get("triggered"):
        _mark_flood_triggered(acct)
    _resp = BACKEND.report_code_freeze(acct.phone, result)
    sustain_out = None
    if isinstance(_resp, dict):
        sustain_out = _resp.get("sustain")
        if _resp.get("expected_recovery_at"):
            result["expected_recovery_at"] = _resp["expected_recovery_at"]
            result["estimate_hours"] = _resp.get("estimate_hours") or 1
            result["flood_count"] = _resp.get("flood_count")
    triggered = bool(result.get("triggered"))
    coalesced = bool(result.get("coalesced"))
    if coalesced:
        title = "⏰ TG Guardian：持续Flood保护已合并"
    elif triggered:
        title = "⏰ TG Guardian：持续Flood保护已触发"
    else:
        title = "⏰ TG Guardian：持续Flood保护失败"
    lines = [title, "", f"Flood保护：{result.get('twofa_outcome', '')}"]
    if first_alert:
        lines.append("（持续保护中，之后触发不再推送；失败仍会提醒。）")
    lines.append("")
    if sustain_out:
        if sustain_out.get("next_trigger_at"):
            nxt = _sgt_short(sustain_out["next_trigger_at"])
            if sustain_out.get("mode") == "loop":
                lines.append(f"下次触发：{nxt}（循环中）。")
            else:
                lines.append(f"下次触发：{nxt}（还剩 {sustain_out.get('remaining')} 次，共 {sustain_out.get('total')} 次）。")
        else:
            lines.append("定时器已关闭。")
    failed = not triggered and not coalesced
    if first_alert or failed:
        send_bot_alert("\n".join(lines), acct)
        if triggered:
            send_push_alert("flood", acct)
        if first_alert and sustain_key:
            save_account_state(acct.phone,
                               {"sustain_alerted_key": sustain_key})
    else:
        log.warning("[%s] Sustained flood triggered silently "
                    "(only the first trigger alerts).", acct.phone)


async def process_sustain(acct: Acct, data: dict) -> None:
    """Fire a one-shot sustained Flood protection when its timer elapses.
    The timer record comes from GET /pending (per-account 'sustain').
    Fires at most once per record (sustain_fired); the Worker clears the
    record when the trigger reports via /code-freeze, which resets the
    flag on the next poll. Fires on the next poll after the time elapses
    (up to 120 s late at the 120 s poll cadence)."""
    per = per_account(data, acct.phone)
    sustain = per.get("sustain")
    if not sustain:
        acct.sustain = None
        acct.sustain_fired = False
        acct.sustain_trigger_at = None
        return
    acct.sustain = sustain
    trigger_at_raw = str(sustain.get("trigger_at", ""))
    if acct.sustain_trigger_at != trigger_at_raw:
        # A new round (the timer was set or rescheduled): allow firing.
        acct.sustain_trigger_at = trigger_at_raw
        acct.sustain_fired = False
    if acct.sustain_fired:
        return
    try:
        trigger_at = datetime.fromisoformat(trigger_at_raw.replace("Z", "+00:00"))
    except ValueError:
        log.warning("[%s] Sustained Flood record has a bad trigger_at: %s", acct.phone, sustain)
        return
    if _is_paused(settings_from(per)):
        return
    if datetime.now(timezone.utc) >= trigger_at:
        acct.sustain_fired = True
        await run_scheduled_flood(acct)


async def check_pause_expiry(acct: Acct, data: dict) -> None:
    """Announce once when a timed pause expires (v0.5.24).

    pause_until is a ms-epoch timestamp for a timed pause, -1 for an
    indefinite one and 0 after a manual /resume_guard. Only the timed
    case needs an announcement here - a manual resume is already
    confirmed by the Worker reply, and an indefinite pause never
    expires on its own."""
    per = per_account(data, acct.phone)
    settings = settings_from(per)
    pu = settings.get("pause_until", 0)
    paused_now = _is_paused(settings)
    if acct.was_paused and not paused_now and isinstance(pu, int) and pu > 0:
        send_bot_alert("▶️ TG Guardian：暂停时间到，保护已恢复。", acct)
    acct.was_paused = paused_now


async def process_flood_probe(acct: Acct, data: dict) -> None:
    """Run a manual flood check requested with /check_flood."""
    per = per_account(data, acct.phone)
    probe = per.get("flood_probe")
    if not probe:
        return
    log.warning("[%s] Manual flood check requested; probing.", acct.phone)
    result = await probe_flood(acct)
    report_flood_probe(acct, result)
    log.warning("[%s] Flood probe result: lifted=%s (%s).", acct.phone, result["lifted"], result["detail"])


def format_session(auth) -> dict:
    """Structured device info for the Worker to render readably."""
    return {
        "device": auth.device_model or "?",
        "platform": auth.platform or "?",
        "app": f"{auth.app_name or '?'} {auth.app_version or ''}".strip(),
        "ip": auth.ip or "?",
        "country": auth.country or "?",
        "region": auth.region or "",
        "created": str(auth.date_created),
        "active": str(auth.date_active),
        "current": bool(auth.current),
    }


async def upload_heartbeat(acct: Acct) -> None:
    """Upload a heartbeat + current device snapshot to the Worker (hourly).

    Lets /status show the monitor is alive and /devices show the snapshot.
    Failures are logged, never fatal.

    Merged build: NO session string is attached (the standalone monitor's
    v0.5.22 KV session backup is gone by design — panel sessions live in
    the panel's volume, that IS the persistence, and no code path in this
    codebase sends a session string to the Worker or anywhere else).
    """
    try:
        result = await acct.client(GetAuthorizationsRequest())
        auths = list(result.authorizations)
        BACKEND.upload_heartbeat(
            acct.phone, VERSION, [format_session(a) for a in auths])
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] Heartbeat upload failed: %s", acct.phone, exc)


async def apply_device_decision(acct: Acct, hash_str: str, kind: str, auto: bool = False, auto_revoke_after: int = AUTO_REVOKE_AFTER) -> bool:
    """Apply one device decision (allow / revoke) to the local baseline.

    Shared by the /pending poll path (process_pending) and the direct
    wake-up path (execute_directive): the same code runs either way, so a
    decision carried in the wake-up message and the same decision arriving
    later via /pending can never both act — the first one removes the
    item from local pending, the second finds nothing to do.
    Returns True if the item was present and handled.
    """
    state = load_account_state(acct.phone)
    known = state.get("sessions", {})
    pending = state.get("pending", {})
    info = pending.get(hash_str)
    if info is None:
        return False
    revoke_minutes = auto_revoke_after // 60
    if kind == "allow":
        known[hash_str] = info["desc"]
        pending.pop(hash_str, None)
        log.info("[%s] Owner allowed new session, added to baseline: %s", acct.phone, info["desc"])
    elif kind == "revoke":
        try:
            hash_int = int(hash_str)
        except ValueError:
            pending.pop(hash_str, None)
            save_account_state(acct.phone, {"sessions": known, "pending": pending})
            report_device_decision(acct, hash_str, "gone")
            return True
        ok = await revoke_session(acct.client, hash_int)
        pending.pop(hash_str, None)
        known.pop(hash_str, None)
        if ok:
            send_bot_alert(
                ((f"🚨 TG Guardian：紧急状态，新设备一出现已自动注销。\n\n" if auto_revoke_after == 0
                  else f"⏱️ TG Guardian：新设备 {auto_revoke_after} 秒无回复，已自动注销。\n\n") if auto
                 else "⛔ TG Guardian：已按你的决定注销该设备。\n\n")
                + tidy_session(info),
                acct,
            )
        else:
            send_bot_alert(
                "⚠️ TG Guardian：尝试注销新设备失败，请在 Telegram 设置 → 设备里手动注销。\n\n"
                + tidy_session(info),
                acct,
            )
    else:
        return False
    save_account_state(acct.phone, {"sessions": known, "pending": pending})
    # v0.5.30: write the outcome back to the Worker so its record closes.
    if kind == "allow":
        report_device_decision(acct, hash_str, "allow")
    elif kind == "revoke":
        report_device_decision(acct, hash_str, "revoke" if ok else "gone")
    # A decision just changed the baseline (allow / revoke / auto-revoke):
    # push the fresh snapshot to the Worker now instead of waiting for
    # the next hourly heartbeat, so /devices shows it immediately.
    await upload_heartbeat(acct)
    return True


async def process_pending(acct: Acct, data: dict) -> None:
    """Apply owner decisions from the Worker, or auto-revoke after silence.

    The silence window comes from the Worker settings (default 10 min;
    /set_guard, /set_revoke changes it), picked up on every /pending poll.
    Each item is applied by apply_device_decision, the same helper the
    direct wake-up path uses.
    """
    state = load_account_state(acct.phone)
    pending = state.get("pending", {})
    rebase_at = float(state.get("rebase_at", 0) or 0)
    if not pending:
        return
    per = per_account(data, acct.phone)
    decisions = {str(p.get("hash")): p.get("status") for p in per.get("pending", [])}
    settings = settings_from(per)
    auto_revoke_after = settings["auto_revoke_after"]
    paused = _is_paused(settings)
    now = time.time()
    for h in list(pending):
        status = decisions.get(h, "pending")
        elapsed = now - max(float(pending[h].get("detected_at", now)), rebase_at)
        if status == "allow":
            await apply_device_decision(acct, h, "allow", False, auto_revoke_after)
        elif status == "revoke" or (status == "pending" and not paused and elapsed >= auto_revoke_after):
            await apply_device_decision(acct, h, "revoke", status == "pending", auto_revoke_after)


async def reconcile_pending(acct: Acct, data: dict) -> None:
    """Close Worker device records the local state no longer tracks
    (v0.5.30 backstop).

    A KV record can outlive its local pending entry when the session
    vanished before its window expired (check_once drops it locally),
    when a restart rebuilt the baseline around a still-live session,
    or when a decision writeback was lost. The record then stays
    "pending" in KV forever and /status counts it forever. Each poll,
    any KV record still "pending" whose hash is not in the local
    pending list is resolved from the local state: in the baseline
    -> "allow", otherwise -> "gone". Records younger than
    RECONCILE_GRACE_SECONDS are skipped (check_once may have created
    one seconds ago and not saved its state yet), and nothing runs
    while the local state is empty (fresh start, before the first
    session check baselines the account).
    """
    state = load_account_state(acct.phone)
    known = state.get("sessions", {})
    local_pending = state.get("pending", {})
    if not known and not local_pending:
        return
    per = per_account(data, acct.phone)
    now = time.time()
    for item in per.get("pending", []):
        if item.get("status") != "pending":
            continue
        h = str(item.get("hash"))
        if h in local_pending:
            continue
        detected = None
        raw_detected = item.get("detected_at")
        if raw_detected:
            try:
                detected = datetime.fromisoformat(str(raw_detected).replace("Z", "+00:00")).timestamp()
            except ValueError:
                detected = None
        if detected is not None and now - detected < RECONCILE_GRACE_SECONDS:
            continue
        report_device_decision(acct, h, "allow" if h in known else "gone")



# QR onboarding (v0.5.25): each QR token lives ~30 s; the monitor
# regenerates and re-sends the photo up to QR_MAX_REFRESH times after
# the first one (~5.5 min total), then gives up. The 2FA password is
# awaited for up to QR_2FA_TIMEOUT seconds after a successful scan.
QR_MAX_REFRESH = 10
QR_WAIT_TIMEOUT = 30
QR_2FA_TIMEOUT = 300


def _qr_png(url: str) -> bytes:
    """Render the tg://login URL as PNG bytes (segno)."""
    buf = io.BytesIO()
    segno.make(url).save(buf, kind="png", scale=8, border=2)
    return buf.getvalue()


async def _qr_2fa(acct: Acct, client) -> bool:
    """QR scan succeeded but the account has 2FA: ask the owner for
    the password via the Worker (awaiting_2fa -> /2fa ->
    password_received, stashed on the Acct by process_onboard) and
    sign in. Returns True once authorized."""
    phone = acct.phone
    while True:
        report_onboard(phone, "awaiting_2fa")
        deadline = time.time() + QR_2FA_TIMEOUT
        while not acct.qr_password:
            if time.time() > deadline:
                report_onboard(phone, "failed", "等二级密码超时")
                await _drop_onboard_client(acct)
                return False
            await asyncio.sleep(1)
        password = acct.qr_password
        acct.qr_password = None
        try:
            await client.sign_in(password=password)
            acct.onboard_password_verified = password
            return True
        except PasswordHashInvalidError:
            report_onboard(phone, "password_invalid")
            continue
        except FloodWaitError as exc:
            report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
            await _drop_onboard_client(acct)
            return False
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] QR 2FA sign-in failed: %s", phone, exc)
            report_onboard(phone, "failed", str(exc))
            await _drop_onboard_client(acct)
            return False


def _onboard_item(phone: str):
    """Fresh /pending lookup of one onboard record (v0.5.31), or
    None. The QR task uses it to learn how the record was created:
    the wake-up directive that starts the task carries no record
    fields, so via="miniapp" can only be read from the record."""
    data = BACKEND.fetch_pending()
    if not data:
        return None
    for item in data.get("onboard", []) or []:
        if norm_phone(item.get("phone", "")) == norm_phone(phone):
            return item
    return None


def _qr_still_active(phone: str) -> bool:
    """Fresh /pending check for the QR loop (v0.5.26): the onboard
    record must still exist in QR mode before another photo is sent.
    The stop button deletes the record in the Worker, but the KV
    delete can take a while to show up in /pending reads, so the
    loop re-checks before every photo instead of trusting the data
    it started with. A failed fetch returns True (unknown - the
    process_onboard cancel paths remain the backstop)."""
    data = BACKEND.fetch_pending()
    if not data:
        return True
    for item in data.get("onboard", []) or []:
        if norm_phone(item.get("phone", "")) == norm_phone(phone):
            return str(item.get("mode", "") or "") == "qr" and item.get("state") != "cancelled"
    return False


def _has_active_onboard(data: dict) -> bool:
    """True while any add-account record is still in flight and
    fresh (v0.5.32): the main loop then polls every
    ONBOARD_POLL_INTERVAL seconds instead of POLL_INTERVAL, so a
    code / password the owner submits is picked up within seconds
    even when its wake-up was missed or its first read was stale.
    Records older than ONBOARD_FAST_WINDOW stop counting - an
    abandoned flow falls back to the idle cadence instead of
    polling fast forever."""
    now = time.time()
    for item in (data or {}).get("onboard", []) or []:
        if item.get("state") == "cancelled":
            continue
        try:
            created = datetime.fromisoformat(
                str(item.get("created_at", "") or "").replace("Z", "+00:00")
            ).timestamp()
        except ValueError:
            continue
        if now - created < ONBOARD_FAST_WINDOW:
            return True
    return False


async def _run_onboard_check() -> None:
    """Run process_onboard once on fresh /pending data (v0.5.26).
    The wake-up handler schedules this so a tapped stop/cancel halts
    the QR task within seconds, even while the main loop is busy
    with a check cycle. Serialized with the main loop's own
    process_onboard call via _ONBOARD_LOCK. Since v0.5.33 it also
    sets the onboard worker's wake event, so the dedicated task
    drops its idle cadence and joins in at once."""
    _onboard_wake_event().set()
    async with _ONBOARD_LOCK:
        data = BACKEND.fetch_pending()
        await process_onboard(data)


async def run_onboard_worker() -> None:
    """Dedicated onboarding task (v0.5.33): owns process_onboard so
    a submission is never queued behind the main loop's
    session-check cycle (the QR onboarding task already runs
    detached the same way). Polls /pending every
    ONBOARD_ACTIVE_INTERVAL while a flow is active (the
    _has_active_onboard window) and every POLL_INTERVAL when
    idle; a wake-up (via _run_onboard_check) sets the wake event
    and cuts the current sleep short. Serialized with the wake-up
    paths by _ONBOARD_LOCK; the submission markers make a double
    pass over the same payload harmless."""
    while True:
        interval = POLL_INTERVAL
        try:
            async with _ONBOARD_LOCK:
                # Fetch inside the lock: a snapshot taken before a
                # submit finished must not be processed after it.
                data = BACKEND.fetch_pending()
                await process_onboard(data)
            if _has_active_onboard(data):
                interval = ONBOARD_ACTIVE_INTERVAL
        except Exception as exc:  # noqa: BLE001 - the worker must never die
            log.warning("Onboard worker cycle failed: %s", exc)
            interval = 5
        try:
            await asyncio.wait_for(_onboard_wake_event().wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
        _onboard_wake_event().clear()


async def run_qr_onboard(acct: Acct) -> None:
    """QR-login onboarding as a background task: send QR photos to
    the owner until one is scanned (30 s each, up to QR_MAX_REFRESH
    regenerations), handle 2FA, verify the scanned account's phone,
    then hand over to _finish_onboard. Runs as an asyncio task so
    the main loop (session checks, code alerts, polls) never blocks;
    process_onboard cancels it when the onboard record disappears
    (停止扫码登录 button) or is cancelled (/cancel_add)."""
    phone = acct.phone
    _begin_onboard_window(acct)
    try:
        await _ensure_onboard_client(acct)
        client = acct.client
        if client is None:
            report_onboard(phone, "failed", "监控端没能创建登录会话")
            return
        if await client.is_user_authorized():
            # Session already authorized (e.g. restored): still verify
            # it belongs to this phone before adopting it.
            me = await client.get_me()
            if norm_phone(getattr(me, "phone", "")) != phone:
                log.warning("[%s] QR onboarding found a different account authorized; logging out.", phone)
                try:
                    await client.log_out()
                except Exception:  # noqa: BLE001
                    pass
                report_onboard(phone, "failed", "扫码登录的是另一个账号，已自动退出")
                await _drop_onboard_client(acct)
                return
            await _finish_onboard(acct)
            return
        # v0.5.31: the wake-up directive carries no record fields,
        # so learn from a fresh /pending read whether this flow came
        # from the Mini App page (QR goes to the page, not the chat).
        item = _onboard_item(phone)
        if item is not None and "via" in item:
            acct.qr_via_miniapp = item.get("via") == "miniapp"
        refreshes = 0
        photos_sent = 0
        while True:
            # v0.5.26: before each refresh, confirm the onboard record
            # still exists - the stop button deletes it, and a KV-stale
            # /pending at wake-up time must not keep the photos coming.
            # The first photo skips the check: process_onboard just
            # validated the record, and a lagging read must not kill a
            # fresh flow (the task is not restarted for the same record).
            if photos_sent >= 1 and not _qr_still_active(phone):
                log.info("[%s] QR onboarding stopped (record gone).", phone)
                await _drop_onboard_client(acct)
                return
            qr = await client.qr_login()
            png = _qr_png(qr.url)
            if getattr(acct, "qr_via_miniapp", False):
                # Mini App flow (v0.5.31): the page polls the Worker
                # for the image; do not spam the chat with photos.
                report_onboard_qr(phone, png)
            else:
                caption = (
                    f"📷 账号【{acct.label}】扫码登录（第 {refreshes + 1} 张）\n"
                    f"30 秒内扫码，过期自动刷新（最多刷新 {QR_MAX_REFRESH} 次）。\n"
                    "用这个账号的 Telegram：设置 → 设备 → 链接桌面设备。"
                )
                BACKEND.send_qr_photo(png, caption, phone)
            photos_sent += 1
            try:
                await qr.wait(timeout=QR_WAIT_TIMEOUT)
                break
            except SessionPasswordNeededError:
                if not await _qr_2fa(acct, client):
                    return
                break
            except (asyncio.TimeoutError, AuthTokenExpiredError):
                refreshes += 1
                if refreshes > QR_MAX_REFRESH:
                    log.warning("[%s] QR onboarding gave up after %d refreshes.", phone, QR_MAX_REFRESH)
                    report_onboard(phone, "failed", f"二维码刷新 {QR_MAX_REFRESH} 次都过期了还没扫上")
                    await _drop_onboard_client(acct)
                    return
                continue
        me = await client.get_me()
        if norm_phone(getattr(me, "phone", "")) != phone:
            log.warning("[%s] QR login authorized a different account; logging out.", phone)
            try:
                await client.log_out()
            except Exception:  # noqa: BLE001
                pass
            report_onboard(phone, "failed", "扫码登录的是另一个账号，已自动退出")
            await _drop_onboard_client(acct)
            return
        await _finish_onboard(acct)
    except asyncio.CancelledError:
        log.info("[%s] QR onboarding stopped.", phone)
        await _drop_onboard_client(acct)
        raise
    except FloodWaitError as exc:
        report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
        await _drop_onboard_client(acct)
    except Exception as exc:  # noqa: BLE001 - a QR failure must not kill the monitor
        log.warning("[%s] QR onboarding failed: %s", phone, exc)
        report_onboard(phone, "failed", str(exc))
        await _drop_onboard_client(acct)
    finally:
        if acct.qr_task is asyncio.current_task():
            acct.qr_task = None


def _onboard_record_key(item: dict) -> str:
    """Digits-only created_at of an onboard record (v0.5.28): the key
    the wake-up directive carries, so the poll path can tell whether
    the directive already handled this exact record."""
    return "".join(ch for ch in str(item.get("created_at", "") or "") if ch.isdigit())


def _ensure_qr_task(acct: Acct, item: dict) -> None:
    """Start the QR onboarding task for this record if it is not
    already running. A task that already ran for this exact record
    (same created_at) is not restarted, so a persistent failure
    cannot loop QR photos forever; re-running /add_account creates a
    fresh record and starts again."""
    task = getattr(acct, "qr_task", None)
    if task is not None and not task.done():
        return
    if "via" in item:
        acct.qr_via_miniapp = item.get("via") == "miniapp"
    created = "".join(ch for ch in str(item.get("created_at", "") or "") if ch.isdigit())
    if created and created == getattr(acct, "qr_stopped_record", None):
        return
    if acct.qr_task_record is not None and acct.qr_task_record == created:
        return
    acct.qr_task_record = created
    acct.qr_task = asyncio.create_task(run_qr_onboard(acct))


async def _preclean_before_send(acct: Acct, record_key: str) -> Acct:
    """Owner rule: 点「发送验证码」先查旧会话,有就注销清理干净再登录。

    Runs once per onboard record (wake + poll paths share the marker):
    the panel hook logs out + deletes every old panel session/meta for
    the phone, the temp onboard session file is deleted, and the
    ACCOUNTS entry is replaced with a fresh Acct (name / added_by /
    device_pool / current record preserved) so no stale authorized
    flag, dead client or old code hash leaks into the new flow.
    Returns the Acct the caller must use from here on."""
    if record_key and getattr(acct, "precleaned_record", None) == record_key:
        return acct
    phone = norm_phone(acct.phone)
    cleaned = 0
    if PRE_ONBOARD_CLEANUP is not None:
        log.info("[%s] Pre-send cleanup of old panel sessions starting.", phone)
        try:
            cleaned = int(await asyncio.wait_for(
                _maybe_await(PRE_ONBOARD_CLEANUP(phone)),
                timeout=PRE_ONBOARD_CLEANUP_TIMEOUT) or 0)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] Pre-send cleanup of old panel sessions failed: %s",
                        phone, exc)
    # Drop whatever client the old entry held (panel client already
    # logged out by the hook; temp onboard client just disconnects).
    for _c in {id(c): c for c in (getattr(acct, "onboard_client", None),
                                  acct.client) if c is not None}.values():
        try:
            await asyncio.wait_for(_c.disconnect(), timeout=5)
        except Exception:  # noqa: BLE001
            pass
    _remove_tmp_session(acct.session_name)
    fresh = Acct(phone, acct.name)
    fresh.added_by = getattr(acct, "added_by", 0)
    fresh.onboard_device_pool = getattr(acct, "onboard_device_pool", "")
    fresh.onboard_current_record = record_key or getattr(
        acct, "onboard_current_record", None)
    fresh.onboard_submit_seq = getattr(acct, "onboard_submit_seq", None)
    fresh.precleaned_record = record_key or None
    _begin_onboard_window(fresh)
    # Keep the done marker: a stale snapshot of the previous finished
    # flow must still not re-drive (extra-code guard).
    fresh.onboard_done_record = getattr(acct, "onboard_done_record", None)
    ACCOUNTS[phone] = fresh
    log.info("[%s] Pre-send cleanup done: %d old panel session(s) logged "
             "out/removed, guardian entry reset.", phone, cleaned)
    return fresh


async def _adopt_panel_client(acct: Acct) -> bool:
    """Resolve + verify the panel client for acct; adopt on success.

    ensure_client (panel side) returns None for an unauthorized
    session and used to fail silently, so a failed adoption looked
    like 'ensure will retry' with no further log lines. Log every
    outcome here (throttled by the caller in ensure_clients)."""
    panel_client = await _panel_client(acct.phone)
    if panel_client is None:
        log.warning("[%s] Panel client adoption: provider returned None "
                    "(no authorized panel session).", acct.phone)
        return False
    try:
        ok = bool(await panel_client.is_user_authorized())
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] Panel client adoption: is_user_authorized "
                    "failed: %s", acct.phone, exc)
        return False
    if not ok:
        log.warning("[%s] Panel client adoption: client not authorized.",
                    acct.phone)
        return False
    acct.client = panel_client
    _attach_guardian_handlers(acct, panel_client)
    acct.authorized = True
    acct._dead_alerted = False
    acct.adopt_retry_count = 0
    return True


async def _finish_onboard(acct: Acct) -> None:
    """The onboard client is now authorized: hand its session to the
    panel (ONBOARD_SAVE copies the temp session file into a panel
    session file and creates the panel account), then adopt the panel's
    client for monitoring.

    Never uploads the session string anywhere (red line): the session
    file on the panel volume IS the persistence."""
    acct.authorized = True
    _begin_onboard_window(acct)
    acct.onboard_finished_at = time.time()
    acct.onboard_done_record = (getattr(acct, "onboard_current_record", None)
                                or acct.onboard_code_record)
    acct.onboard_code_hash = None
    # Keep onboard_code_record / *_used markers: clearing them let a
    # stale snapshot re-drive this finished record (extra login code
    # + panel client dropped). A new flow has a new record key.
    acct.onboard_client = None
    tmp_base = acct.session_name
    # Disconnect the temp client before its session file is copied
    # (Telethon holds the file open and may write on disconnect).
    client = acct.client
    if client is not None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    acct.client = None
    async def _save_to_panel():
        if ONBOARD_SAVE is None:
            return None
        try:
            api_id, api_hash = _creds(acct.phone)
            return await _maybe_await(ONBOARD_SAVE(
                acct.phone, acct.name, tmp_base, api_id, api_hash,
                getattr(acct, "device", None),
                added_by=getattr(acct, "added_by", 0),
                password_2fa=getattr(acct, "onboard_password_verified", ""),
            ))
        except Exception as exc:  # noqa: BLE001
            log.error("[%s] Handing the onboarded session to the panel failed: %s", acct.phone, exc)
            return None

    account_id = await _save_to_panel()
    if account_id:
        log.info("[%s] Onboarding complete, session handed to the panel (account %s).", acct.phone, account_id)
        # Adopt the panel's client and VERIFY authorization before
        # reporting done: reporting done first sent the owner a fake
        # 「已添加并开始监控」 while the panel showed 没有会话/未授权
        # (2026-12-29). Between attempts re-save from the retained
        # temp session (a copy taken before Telethon flushed, or a
        # WAL sidecar left behind, leaves the panel file unauthorized
        # forever — retrying the provider alone can never heal it).
        adopted = False
        for _attempt in range(6):
            if await _adopt_panel_client(acct):
                adopted = True
                break
            if _attempt < 5:
                await asyncio.sleep(2)
                account_id = await _save_to_panel() or account_id
        if adopted:
            acct.onboard_tmp_retained = False
            _remove_tmp_session(tmp_base)
            report_onboard(acct.phone, "done")
            try:
                await upload_heartbeat(acct)
                acct.last_heartbeat = time.time()
            except Exception:  # noqa: BLE001
                pass
        else:
            # Keep the temp session: ensure_clients retries save+adopt
            # from it and registers + alerts only on real success.
            acct.client = None
            acct.authorized = False
            acct.onboard_tmp_retained = True
            acct.adopt_next_at = time.time() + 30
            log.warning("[%s] Onboarded but the panel client is still not "
                        "authorized after retries; temp session retained, "
                        "ensure_clients will retry save+adoption.",
                        acct.phone)
            report_onboard(acct.phone, "failed",
                           "会话交接后未授权,正在自动重试")
    else:
        # No panel account was created: keep the temp session for the
        # ensure_clients retry instead of deleting the only copy.
        log.error("[%s] Onboarding finished but the session could not be handed to the panel.", acct.phone)
        acct.authorized = False
        acct.onboard_tmp_retained = True
        acct.adopt_next_at = time.time() + 30
        report_onboard(acct.phone, "failed", "无法保存会话到面板,正在自动重试")

async def _drop_onboard_client(acct: Acct) -> None:
    """Disconnect and delete the onboarding client's session file."""
    client = acct.onboard_client or acct.client
    acct.onboard_client = None
    acct.onboard_code_hash = None
    if client is not None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    if acct.client is client:
        acct.client = None
    # acct.session_name is the TEMP onboard base for onboarding clients;
    # for a guarded account it is unused, so this deletes nothing of
    # the panel's. Panel session files are deleted only by
    # REMOVE_PANEL_ACCOUNT (see cleanup_accounts).
    _remove_tmp_session(acct.session_name)


async def _ensure_onboard_client(acct: Acct) -> None:
    """Make sure the account has a live client for onboarding.

    Onboarding always uses a TEMP session (acct.session_name points
    under sessions/_guardian_tmp) — a brand-new account has no panel
    session yet, and the temp file is deleted once the session is
    handed to the panel. A dead unauthorized client is dropped (and
    its temp file deleted) and a fresh temp client created. A client
    already in the middle of onboarding is kept as is."""
    _pool_now = getattr(acct, "onboard_device_pool", "") or ""
    if (acct.client is not None and acct.onboard_client is not None
            and _pool_now and _pool_now != getattr(acct, "device_pool_used", "")
            and not acct.onboard_code_hash):
        # Device type changed after the temp client was built (e.g.
        # resumed flow): rebuild so the chosen profile is what logs in.
        await _drop_onboard_client(acct)
    if acct.client is not None and acct.onboard_client is None:
        # 已守护账号重新添加：acct.client 是旧面板客户端（可能死密钥），必须丢弃走临时会话
        acct.authorized = False
        await _drop_onboard_client(acct)
    if acct.client is None:
        _remove_tmp_session(acct.session_name)  # 清掉旧临时会话，防死密钥 AuthKeyUnregistered
        _api_id, _api_hash = _creds(acct.phone)
        _device = None
        _pool = getattr(acct, "onboard_device_pool", "")
        if _pool and DEVICE_PROVIDER is not None:
            try:
                _device = DEVICE_PROVIDER(_pool)
            except Exception:
                _device = None
        acct.device = _device
        acct.device_pool_used = _pool
        log.info("[%s] Onboard client device pool=%s model=%s.", acct.phone,
                 _pool or "(default)",
                 (_device or {}).get("device_model", "Desktop"))
        _kwargs = {}
        if _device:
            _kwargs = {k: _device[k] for k in
                       ("device_model", "system_version", "app_version",
                        "system_lang_code") if _device.get(k)}
        client = TelegramClient(acct.session_name, _api_id, _api_hash,
                       proxy=tg_proxy.telethon_proxy(), **_kwargs)
        if _device and _device.get("lang_pack"):
            try:
                client._init_request.lang_pack = _device["lang_pack"]
            except Exception:
                pass
        client.add_event_handler(make_code_handler(acct), events.NewMessage(from_users=777000))
        await client.connect()
        acct.client = client
        acct.onboard_client = client


async def process_onboard(data: dict) -> None:
    """Drive /add_account onboarding: send the code, sign in with the
    code the owner sends via /code, then with the 2FA password via /2fa.
    The code / password arrive in this /pending payload and stay on
    the Worker record until a consuming report clears them (v0.5.33);
    each exact submission is attempted at most once here (in-memory
    markers keyed by record + submit_seq). They are kept in memory
    only and never logged. Records in the
    choose_method state wait for the owner's 短信/扫码 tap; QR records
    (mode="qr") run as background tasks (run_qr_onboard)."""
    items = data.get("onboard", []) or []
    # QR tasks whose record disappeared (the 停止扫码登录 button
    # deletes it in the Worker) must stop and clean up their client.
    onboard_phones = {norm_phone(o.get("phone", "")) for o in items}
    for phone, acct in list(ACCOUNTS.items()):
        task = getattr(acct, "qr_task", None)
        if task is not None and not task.done() and norm_phone(phone) not in onboard_phones:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # The record may just not have propagated to this read
            # yet (v0.5.27): forget the started-record key so the
            # task can start again when the record shows up. A real
            # stop also sends onboard_qr_stop, whose qr_stopped_record
            # still blocks a restart.
            acct.qr_task_record = None
    for item in items:
        # ACCOUNTS is keyed by digits-only phone everywhere else
        # (ensure_clients/cleanup norm first); a "+263..." onboard
        # record must not create a second Acct for the same account.
        phone = norm_phone(item.get("phone", ""))
        if not phone:
            continue
        state = item.get("state", "")
        acct = ACCOUNTS.get(phone)
        if state == "cancelled":
            if acct is not None:
                task = getattr(acct, "qr_task", None)
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await _drop_onboard_client(acct)
                if not acct.authorized:
                    ACCOUNTS.pop(phone, None)
                log.info("[%s] Onboarding cancelled, cleaned up.", phone)
            report_onboard(phone, "cancelled_done")
            continue
        if acct is None:
            acct = Acct(phone, str(item.get("name", "") or ""))
            ACCOUNTS[phone] = acct
        try:
            if int(item.get("added_by") or 0):
                acct.added_by = int(item.get("added_by"))
        except (TypeError, ValueError):
            pass
        _seq = item.get("submit_seq")
        acct.onboard_submit_seq = _seq if isinstance(_seq, int) else None
        acct.onboard_device_pool = str(item.get("device_pool") or "")
        _rk = _onboard_record_key(item)
        if _rk and _rk == getattr(acct, "onboard_done_record", None):
            # Stale snapshot of a finished flow: clear the record if
            # it somehow still exists, never re-send a code for it.
            report_onboard(phone, "done")
            continue
        acct.onboard_current_record = _rk or acct.onboard_current_record
        mode = str(item.get("mode", "") or "")
        if state == "choose_method":
            continue  # owner has not picked 短信/扫码 yet
        if mode == "qr":
            if state == "password_received":
                pw = str(item.get("password", "") or "")
                if pw:
                    _marker = (_onboard_record_key(item), item.get("submit_seq"), pw)
                    if getattr(acct, "onboard_password_used", None) != _marker:
                        acct.onboard_password_used = _marker
                        acct.qr_password = pw
            _ensure_qr_task(acct, item)
            continue
        try:
            if state == "pending_send" or (state == "code_sent" and not acct.onboard_code_hash):  # 重启后哈希丢失自动重发
                record_key = _onboard_record_key(item)
                if record_key and acct.onboard_code_record == record_key and acct.onboard_code_hash:
                    continue  # wake-up directive already sent the code for this record
                if time.time() - getattr(acct, "onboard_last_send_at", 0) < 60 \
                        and getattr(acct, "precleaned_record", None) == record_key:
                    continue  # 60 秒内已发过，不重复发（防连发作废验证码）
                # 点发送验证码:先注销清理旧会话再登录(每流程一次)。
                acct = await _preclean_before_send(acct, record_key)
                await _ensure_onboard_client(acct)
                if await acct.client.is_user_authorized():
                    await _finish_onboard(acct)
                    continue
                try:
                    sent = await acct.client.send_code_request(phone)
                    _note_onboard_code_sent(acct)
                    acct.onboard_code_hash = sent.phone_code_hash
                    acct.onboard_last_send_at = time.time()
                    acct.onboard_code_record = record_key
                except FloodWaitError as exc:
                    log.warning("[%s] Onboard: flood wait %s s on code request.", phone, exc.seconds)
                    report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                    continue
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] Onboard: code request failed: %s", phone, exc)
                    report_onboard(phone, "send_failed", str(exc))
                    continue
                report_onboard(phone, "code_sent")
            elif state == "code_received":
                code = str(item.get("code", "") or "").strip()
                if not code:
                    continue  # no code on the record (not submitted yet)
                _marker = (_onboard_record_key(item), item.get("submit_seq"), code)
                if getattr(acct, "onboard_code_used", None) == _marker:
                    continue  # this exact submission was already attempted (v0.5.33)
                acct.onboard_code_used = _marker
                if acct.client is None or not acct.onboard_code_hash:
                    if acct.authorized:
                        continue  # already logged in; stale submission
                    if time.time() - getattr(acct, "onboard_last_send_at", 0) < 60:
                        continue  # just sent one; do not send another
                    # The code hash was lost (e.g. monitor restarted after
                    # the code was requested): request a fresh code and ask
                    # the owner to send the new one.
                    try:
                        await _ensure_onboard_client(acct)
                        sent = await acct.client.send_code_request(phone)
                        _note_onboard_code_sent(acct)
                        acct.onboard_code_hash = sent.phone_code_hash
                        acct.onboard_last_send_at = time.time()
                        acct.onboard_code_record = _onboard_record_key(item)
                    except FloodWaitError as exc:
                        report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                        continue
                    except Exception as exc:  # noqa: BLE001
                        report_onboard(phone, "send_failed", str(exc))
                        continue
                    report_onboard(phone, "code_sent", "已重新发送验证码")
                    continue
                try:
                    await acct.client.sign_in(phone, code, phone_code_hash=acct.onboard_code_hash)
                except SessionPasswordNeededError:
                    # v0.5.32: the one-shot form may have submitted
                    # the 2FA password together with the code - try
                    # it right away, in this same pass, instead of
                    # reporting awaiting_2fa and waiting for a second
                    # submit round-trip. The password came in this
                    # /pending payload, is memory-only, never logged.
                    password = str(item.get("password", "") or "")
                    if not password:
                        report_onboard(phone, "awaiting_2fa")
                        continue
                    try:
                        await acct.client.sign_in(password=password)
                        acct.onboard_password_verified = password
                    except PasswordHashInvalidError:
                        # Wrong preemptive password: the login client
                        # stays alive; the page re-enters the password
                        # and it arrives as password_received, as before.
                        report_onboard(phone, "password_invalid")
                        continue
                    except FloodWaitError as exc:
                        report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                        continue
                    except Exception as exc:  # noqa: BLE001
                        log.warning("[%s] Onboard: 2FA sign-in failed: %s", phone, exc)
                        report_onboard(phone, "failed", str(exc))
                        continue
                except PhoneCodeInvalidError:
                    report_onboard(phone, "code_invalid")
                    continue
                except PhoneCodeExpiredError:
                    try:
                        sent = await acct.client.send_code_request(phone)
                        _note_onboard_code_sent(acct)
                        acct.onboard_code_hash = sent.phone_code_hash
                        acct.onboard_last_send_at = time.time()
                        acct.onboard_code_record = _onboard_record_key(item)
                    except FloodWaitError as exc:
                        report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                        continue
                    except Exception as exc:  # noqa: BLE001
                        report_onboard(phone, "send_failed", str(exc))
                        continue
                    report_onboard(phone, "code_sent", "验证码已过期，已重新发送")
                    continue
                except FloodWaitError as exc:
                    report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                    continue
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] Onboard: sign-in failed: %s", phone, exc)
                    report_onboard(phone, "failed", str(exc))
                    continue
                await _finish_onboard(acct)
            elif state == "password_received":
                password = str(item.get("password", "") or "")
                if not password or acct.client is None:
                    continue  # no password on the record, or no login client waiting for it
                _marker = (_onboard_record_key(item), item.get("submit_seq"), password)
                if getattr(acct, "onboard_password_used", None) == _marker:
                    continue  # this exact submission was already attempted (v0.5.33)
                acct.onboard_password_used = _marker
                try:
                    await acct.client.sign_in(password=password)
                    acct.onboard_password_verified = password
                except PasswordHashInvalidError:
                    report_onboard(phone, "password_invalid")
                    continue
                except FloodWaitError as exc:
                    report_onboard(phone, "flood", f"Telegram 限流 {exc.seconds} 秒")
                    continue
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] Onboard: 2FA sign-in failed: %s", phone, exc)
                    report_onboard(phone, "failed", str(exc))
                    continue
                await _finish_onboard(acct)
        except Exception as exc:  # noqa: BLE001 - one account's onboarding must not stop the others
            log.warning("[%s] Onboard processing failed: %s", phone, exc)


async def sync_main_phone(data: dict) -> None:
    """Adopt a new phone number for the main (seed) account after the
    owner changed it in Telegram and ran /change_phone (so the Worker's
    account list now carries the new number). The session file is the
    fixed "tg_guardian" one and stays valid (same account); only TG
    Guardian's phone label moves, so no PHONE env-var change and no
    manual restart are needed. Ground truth is get_me().phone, and we
    only re-key when the new number is already in the Worker's list
    (i.e. /change_phone has run); otherwise the stale label keeps
    working and the owner can migrate later. Also moves the persisted
    per-account state (session baseline, code_processed)."""
    global PHONE
    phones = {norm_phone(e.get("phone", "")) for e in data.get("accounts", []) or []}
    phones.discard("")
    if not phones or PHONE in phones:
        return
    acct = ACCOUNTS.get(PHONE)
    if not acct or not acct.authorized or acct.client is None:
        return
    try:
        me = await acct.client.get_me()
    except Exception:  # noqa: BLE001
        return
    actual = norm_phone(getattr(me, "phone", "") or "")
    if not actual or actual == PHONE or actual not in phones:
        return
    old = PHONE
    try:
        state = load_state()
        accounts_state = state.get("accounts", {})
        if isinstance(accounts_state, dict) and old in accounts_state:
            accounts_state[actual] = accounts_state.pop(old)
            state["accounts"] = accounts_state
            with open(STATE_FILE, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
    except Exception as exc:  # noqa: BLE001
        log.warning("Phone-change state migration failed: %s", exc)
    acct.phone = actual
    ACCOUNTS.pop(old, None)
    ACCOUNTS[actual] = acct
    PHONE = actual
    log.info("[%s] Main account phone changed %s -> %s; re-keyed, session unchanged.", actual, old, actual)


async def _heal_adoption(acct: Acct) -> bool:
    """Retry panel-client adoption for a stuck unauthorized account.

    With a retained temp session (交接后未授权) re-save it to the
    panel first — the panel file itself may be the broken copy, so
    provider-only retries would fail silently forever (the old code
    also logged nothing on failure, hence 'ensure will retry' then
    no more lines). Throttled to one attempt / 30 s, failures logged
    with the retry count."""
    now = time.time()
    if now < getattr(acct, "adopt_next_at", 0):
        return False
    acct.adopt_next_at = now + 30
    acct.adopt_retry_count = getattr(acct, "adopt_retry_count", 0) + 1
    try:
        if getattr(acct, "onboard_tmp_retained", False) \
                and ONBOARD_SAVE is not None \
                and os.path.exists(acct.session_name + ".session"):
            api_id, api_hash = _creds(acct.phone)
            saved = await _maybe_await(ONBOARD_SAVE(
                acct.phone, acct.name, acct.session_name, api_id, api_hash,
                getattr(acct, "device", None),
                added_by=getattr(acct, "added_by", 0),
                password_2fa=getattr(acct, "onboard_password_verified", "")))
            log.info("[%s] Adoption heal #%d: re-saved retained temp "
                     "session -> %s.", acct.phone,
                     acct.adopt_retry_count, saved)
        if await _adopt_panel_client(acct):
            if getattr(acct, "onboard_tmp_retained", False):
                acct.onboard_tmp_retained = False
                _remove_tmp_session(acct.session_name)
            log.info("[%s] Panel client re-adopted, monitoring resumed.",
                     acct.phone)
            return True
        log.warning("[%s] Adoption heal #%d still not authorized; "
                    "next retry in 30 s.", acct.phone,
                    acct.adopt_retry_count)
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] Panel client re-adopt failed: %s",
                    acct.phone, exc)
    return False


async def ensure_clients(data: dict) -> None:
    """Resolve the panel's client for every Worker-listed guarded
    account we do not have yet. The panel owns the sessions: a guarded
    phone with no panel account is warned once + alerted, and retried
    on later cycles (the Acct is popped so the retry is not skipped).
    Onboarding accounts are handled by process_onboard instead."""
    onboard_phones = {norm_phone(o.get("phone", "")) for o in data.get("onboard", []) or []}
    warned = getattr(ensure_clients, "_warned", set())
    for entry in data.get("accounts", []) or []:
        phone = norm_phone(entry.get("phone", ""))
        if not phone:
            continue
        # A rename in the Worker (via /rename_account) reaches the
        # guardian through the accounts list; sync the display name so
        # alerts use the new name without a restart.
        if phone in ACCOUNTS:
            new_name = str(entry.get("name", "") or "")
            if ACCOUNTS[phone].name != new_name:
                ACCOUNTS[phone].name = new_name
        if phone in onboard_phones:
            _cur = ACCOUNTS.get(phone)
            # A lingering onboard record must not block self-heal of an
            # already-registered account that ended up unauthorized
            # with no live onboard client (交接后卡会话未授权).
            if not (_cur is not None and not _cur.authorized
                    and getattr(_cur, "onboard_client", None) is None):
                continue
        if phone in ACCOUNTS:
            _ex = ACCOUNTS[phone]
            if _ex.authorized and _ex.client is not None:
                continue
            if getattr(_ex, "onboard_client", None) is not None:
                continue  # 正在添加流程中，不抢临时 client
            # 已在 ACCOUNTS 但无会话/未授权（交接竞态后卡死）：每轮重试
            # 面板 client 自愈，否则面板永远显示「没有该账号的会话」。
            try:
                await asyncio.wait_for(_heal_adoption(_ex), timeout=25)
            except asyncio.TimeoutError:
                log.warning("[%s] Adoption heal timed out; will retry next cycle.", phone)
            continue
        acct = Acct(phone, str(entry.get("name", "") or ""))
        ACCOUNTS[phone] = acct
        try:
            client = await _panel_client(phone)
            if client is None:
                if phone not in warned:
                    warned.add(phone)
                    log.warning("[%s] Guarded by the Worker but no panel account found; waiting for the panel login.", phone)
                    send_bot_alert(f"⚠️ 账号【{acct.label}】受 Worker 保护但面板里没有该账号的会话：请先在面板登录该账号。", acct)
                ACCOUNTS.pop(phone, None)
                continue
            _attach_guardian_handlers(acct, client)
            acct.client = client
            if await asyncio.wait_for(client.is_user_authorized(), timeout=25):
                acct.authorized = True
                me = await asyncio.wait_for(client.get_me(), timeout=25)
                log.info("[%s] Monitoring via the panel client as %s.", phone, me.username or me.first_name)
            else:
                log.warning("[%s] Panel client is not authorized; re-add the account in the panel.", phone)
                if phone not in warned:
                    warned.add(phone)
                    send_bot_alert(f"⚠️ 账号【{acct.label}】面板会话未授权：请在面板重新登录该账号。", acct)
        except asyncio.TimeoutError:
            # 单个账号连接卡住不能阻塞其余账号的收养/检查；保留
            # Acct，下轮走 _heal_adoption 重试。
            log.warning("[%s] Panel client check timed out; will retry next cycle.", phone)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] Failed to resolve the panel client: %s", phone, exc)
            if isinstance(exc, AuthKeyDuplicatedError) and phone not in warned:
                warned.add(phone)
                send_bot_alert(f"⚠️ 账号【{acct.label}】会话失效（AuthKeyDuplicated）：请在面板重新登录该账号。", acct)
            ACCOUNTS.pop(phone, None)
    # 交接失败保留了临时会话但还没注册进 accounts 名单的账号:
    # 名单循环看不到它,这里单独重试 save+收养,成功后注册+通知。
    _listed = {norm_phone(e.get("phone", ""))
               for e in data.get("accounts", []) or []}
    for _phone, _acct in list(ACCOUNTS.items()):
        if _phone in _listed or _acct.authorized:
            continue
        if not getattr(_acct, "onboard_tmp_retained", False):
            continue
        try:
            _healed = await asyncio.wait_for(_heal_adoption(_acct), timeout=25)
        except asyncio.TimeoutError:
            _healed = False
            log.warning("[%s] Adoption heal timed out; will retry next cycle.", _phone)
        if _healed:
            try:
                BACKEND.register_account(_phone, _acct.name)
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] Register after heal failed: %s",
                            _phone, exc)
            send_bot_alert(
                f"✅ 账号【{_acct.label}】已添加并开始监控。", _acct)
    ensure_clients._warned = warned


async def cleanup_accounts(data: dict) -> None:
    """Drop clients for accounts the owner removed, and clean up orphaned
    onboarding clients (their onboard record is gone without a done).
    A removed account's panel session is deleted via REMOVE_PANEL_ACCOUNT
    (the panel pops + disconnects its client and deletes the session
    file + meta) — this function never touches panel session files.
    The guardian's _drop_onboard_client is NOT used for removed guarded
    accounts: it would disconnect the panel's client, which the panel
    owns; the panel's removal hook handles its own teardown.

    A tombstoned phone that is NOT in ACCOUNTS (ensure_clients popped
    it for having no panel client, or it was an orphan) still gets its
    panel session logged out + files deleted via REMOVE_PANEL_ACCOUNT
    — otherwise 删除账号 only wrote the tombstone and the session file
    stayed on disk, so re-login collided with the leftovers. Each
    tombstone is handled once (remembered until it leaves the removed
    list / re-enters onboarding, so a re-add + re-delete works)."""
    removed = {norm_phone(r) for r in (data.get("removed", []) or [])}
    onboard_phones = {norm_phone(o.get("phone", "")) for o in data.get("onboard", []) or []}
    listed = {norm_phone(a.get("phone", "")) for a in data.get("accounts", []) or []}
    handled = getattr(cleanup_accounts, "_panel_removed", set())
    handled &= removed - onboard_phones
    for phone in sorted(removed - onboard_phones):
        if phone in ACCOUNTS or phone in handled:
            continue
        if REMOVE_PANEL_ACCOUNT is None:
            handled.add(phone)
            continue
        log.info("[%s] Removed account not in guardian list; removing its panel session/files.", phone)
        try:
            await _maybe_await(REMOVE_PANEL_ACCOUNT(phone))
            handled.add(phone)
        except Exception as exc:  # noqa: BLE001
            # Not marked handled: retry next cycle until files are gone.
            log.warning("[%s] Removing the panel account failed: %s", phone, exc)
    cleanup_accounts._panel_removed = handled
    for phone in list(ACCOUNTS):
        acct = ACCOUNTS[phone]
        if getattr(acct, "qr_task", None) is not None and not acct.qr_task.done():
            continue  # QR task owns this client; process_onboard stops it
        if phone in removed and phone not in onboard_phones and len(ACCOUNTS) > 1:
            log.info("[%s] Account removed by owner, dropping guardian state and removing the panel account.", phone)
            ACCOUNTS.pop(phone, None)
            if REMOVE_PANEL_ACCOUNT is not None:
                try:
                    await _maybe_await(REMOVE_PANEL_ACCOUNT(phone))
                    handled.add(phone)
                    cleanup_accounts._panel_removed = handled
                except Exception as exc:  # noqa: BLE001
                    log.warning("[%s] Removing the panel account failed: %s", phone, exc)
            continue
        if not acct.authorized and phone not in listed and phone not in onboard_phones \
                and not getattr(acct, "onboard_tmp_retained", False):
            log.info("[%s] Orphaned onboarding client, cleaning up.", phone)
            await _drop_onboard_client(acct)
            ACCOUNTS.pop(phone, None)


# --- Panel-tab interface + lifecycle (merged build) --------------------
# The tab (main.py) and the panel startup code use only these names.
# LAST_PENDING caches the latest /pending payload so the tab can render
# without an extra Worker round trip.
LAST_PENDING: dict = {}
_BOT_ID: int | None = None


def _note_pending(data: dict) -> None:
    """Cache the latest /pending payload for the panel tab."""
    global LAST_PENDING
    if isinstance(data, dict) and data:
        LAST_PENDING = data


def guardian_enabled() -> bool:
    """True when the guardian can talk to the Worker at all."""
    return BACKEND.enabled


def _has_pending(data: dict) -> bool:
    """True when the /pending payload carries anything awaiting a
    decision (a pending device, a pending code event, a flood probe
    request, or an onboard record)."""
    if not isinstance(data, dict):
        return False
    if data.get("onboard"):
        return True
    for per in (data.get("per_account", {}) or {}).values():
        if not isinstance(per, dict):
            continue
        for item in (per.get("pending", []) or []):
            if item.get("status") == "pending":
                return True
        for ev in (per.get("code_events", []) or []):
            if ev.get("status") == "pending":
                return True
        for ev in (per.get("reset_events", []) or []):
            if ev.get("status") == "pending":
                return True
        if per.get("flood_probe"):
            return True
    return False


DECIDED_SHOW_SECONDS = 60


def _decided_recently(item) -> bool:
    """True when a decided record is still inside its 60 s display
    window (Amendment 5): a decided item keeps showing with its
    已同意/已拒绝 badge for 60 s, then drops out of the pending
    lists. The decision time is decided_at (button decisions) or
    frozen_at (freeze outcomes, which carry no decided_at)."""
    if not isinstance(item, dict):
        return False
    raw = item.get("decided_at") or item.get("frozen_at")
    if not raw:
        return False
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    age = time.time() - ts
    return 0 <= age < DECIDED_SHOW_SECONDS


def get_snapshot() -> dict:
    """In-process guardian state for the 反登录 tab (read-only copy).

    Sources: the local state file (trusted session baseline) + the
    cached /pending payload (Worker-side pending devices / code events
    / settings / sustain). No secrets: pending decisions carry event
    ids and hashes only, and the tab never receives a login code or a
    2FA password. The Worker's per-account session_string (present in
    /pending for the standalone monitor) is never read here."""
    pending = LAST_PENDING if isinstance(LAST_PENDING, dict) else {}
    accounts = []
    for phone, acct in ACCOUNTS.items():
        per = per_account(pending, phone)
        settings = settings_from(per)
        state = load_account_state(phone)
        sessions = state.get("sessions", {}) or {}
        pending_devices = [
            {
                "hash": str(item.get("hash", "")),
                "device": item.get("device"),
                "platform": item.get("platform"),
                "app": item.get("app"),
                "ip": item.get("ip"),
                "country": item.get("country"),
                "region": item.get("region"),
                "created": item.get("created"),
                "detected_at": item.get("detected_at"),
                "status": item.get("status"),
                "decided_at": item.get("decided_at"),
                "frozen_at": item.get("frozen_at"),
            }
            for item in (per.get("pending", []) or [])
            if item.get("status") == "pending" or _decided_recently(item)
        ]
        pending_codes = [
            {
                "event_id": str(ev.get("id", "")),
                "detected_at": ev.get("detected_at"),
                "status": ev.get("status"),
                "decided_at": ev.get("decided_at"),
                "frozen_at": ev.get("frozen_at"),
            }
            for ev in (per.get("code_events", []) or [])
            if ev.get("status") == "pending" or _decided_recently(ev)
        ]
        pending_resets = [
            {
                "event_id": str(ev.get("id", "")),
                "detected_at": ev.get("detected_at"),
                "status": ev.get("status"),
                "decided_at": ev.get("decided_at"),
                "location": ev.get("location") or "",
                "device": ev.get("device") or "",
            }
            for ev in (per.get("reset_events", []) or [])
            if ev.get("status") == "pending" or _decided_recently(ev)
        ]
        sustain = per.get("sustain") or {}
        accounts.append({
            "phone": phone,
            "display": display_phone(phone),
            "name": acct.name,
            "label": acct.label,
            "authorized": bool(acct.authorized),
            "has_client": acct.client is not None,
            "paused": _is_paused(settings),
            "pause_until": settings.get("pause_until", 0),
            "auto_code_after": settings.get("auto_code_after"),
            "auto_revoke_after": settings.get("auto_revoke_after"),
            "auto_reset_after": settings.get("auto_reset_after"),
            "code_action": settings.get("code_action", "flood"),
            "code_breaker_window_min": settings.get("code_breaker_window_min", 10),
            "code_breaker_threshold": settings.get("code_breaker_threshold", 3),
            "code_sync": bool(settings.get("code_sync")),
            "alerts_enabled": settings.get("alerts_enabled", True),
            "sustain": sustain if sustain else None,
            "code_frozen": per.get("code_frozen"),
            "flood_triggers": per.get("flood_triggers") or [],
            "alerts": per.get("alerts") or [],
            "flood_probe_result": per.get("flood_probe_result") or None,
            "sessions": _snapshot_sessions(sessions),
            "pending_devices": pending_devices,
            "pending_codes": pending_codes,
            "pending_resets": pending_resets,
            "flood_probe": per.get("flood_probe") or None,
            "last_check": getattr(acct, "last_check", 0),
            "last_heartbeat": getattr(acct, "last_heartbeat", 0),
            "last_ok": getattr(acct, "last_ok", 0),
        })
    # One row per account: duplicate ACCOUNTS keys for the same digits
    # (e.g. "+263..." vs "263...") must not render an old unauthorized
    # entry next to / instead of the live authorized one.
    deduped = {}
    for entry in accounts:
        key = norm_phone(entry.get("phone", "")) or str(entry.get("phone", ""))
        rank = (bool(entry.get("authorized")), bool(entry.get("has_client")),
                float(entry.get("last_heartbeat") or 0))
        if key not in deduped or rank > deduped[key][0]:
            deduped[key] = (rank, entry)
    accounts = [entry for _rank, entry in deduped.values()]
    return {
        "enabled": guardian_enabled(),
        "version": VERSION,
        "accounts": accounts,
        "pending": pending,
        "has_pending": _has_pending(pending),
    }


def refresh_pending() -> dict:
    """Fetch one fresh /pending payload (used by the tab's 刷新 button)
    and cache it. Returns the payload ({} on failure)."""
    data = BACKEND.fetch_pending()
    _note_pending(data)
    return data


async def decide_device(phone: str, hash_str: str, kind: str) -> bool:
    """Execute a device decision in-process (panel tab button), with no
    wake-up round trip. kind is "allow" or "revoke". Returns True if the
    decision was applied."""
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None or acct.client is None:
        return False
    return await apply_device_decision(acct, str(hash_str), kind)


async def revoke_trusted_session(phone: str, hash_str: str) -> bool:
    """Revoke one TRUSTED session from the panel tab (per-device 退出 button).

    Refuses the account's own current session: revoking it would kill the
    guardian's own client. A hash already gone from Telegram is dropped
    from the baseline and counts as success. Returns True when the session
    is gone (revoked, or already gone) and the baseline is clean.
    """
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None or acct.client is None:
        return False
    try:
        hash_int = int(hash_str)
    except ValueError:
        return False
    try:
        result = await acct.client(GetAuthorizationsRequest())
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] Failed to list sessions for revoke: %s", acct.phone, exc)
        return False
    target = None
    for a in result.authorizations:
        if a.hash == hash_int:
            target = a
            break
    if target is not None and getattr(target, "current", False):
        log.warning("[%s] Refusing to revoke the guardian's own session (hash=%s).",
                    acct.phone, hash_str)
        return False
    if target is not None and not await revoke_session(acct.client, hash_int):
        return False
    state = load_account_state(acct.phone)
    known = state.get("sessions", {}) or {}
    if str(hash_str) in known:
        known.pop(str(hash_str), None)
        save_account_state(acct.phone, {"sessions": known})
    return True


async def decide_code(phone: str, event_id: str, kind: str) -> bool:
    """Execute a code decision in-process (panel tab button), with no
    wake-up round trip. kind is "allow" (mark allowed, nothing frozen)
    or "deny_2fa" (2FA / Flood protection). The wrong-code freeze kind
    ("deny_code") is removed; if one still arrives it is treated as a
    2FA protection. Returns True if the decision was applied locally.
    The outcome is ALWAYS written back to the state owner as well
    (Amendment 5) — even when the local mark already existed, i.e. a
    re-tap after the pre-fix tab tap that never wrote back. The backend
    call is idempotent: an already-closed record is left untouched."""
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None:
        return False
    if kind == "allow":
        applied = mark_code_allowed(acct, str(event_id))
    else:
        if kind not in ("deny_2fa", "deny", "deny_code", "deny_invalidate"):
            return False
        # 熔断参数从当前设置里取（快照同源）
        _per = per_account(refresh_pending() or {}, acct.phone)
        applied = await apply_code_decision(
            acct, str(event_id),
            action="invalidate" if kind == "deny_invalidate" else "flood",
            settings=settings_from(_per))
    try:
        report_code_decision(acct, str(event_id), kind)
    except Exception:  # noqa: BLE001 - the write-back must never break the tab tap
        pass
    return applied


async def decide_reset(phone: str, event_id: str, kind: str) -> bool:
    """Execute a reset decision in-process (panel tab button).
    kind is "allow" or "cancel"."""
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None or kind not in ("allow", "cancel"):
        return False
    _per = per_account(refresh_pending() or {}, acct.phone)
    return await apply_reset_decision(
        acct, str(event_id), kind,
        auto_reset_after=settings_from(_per)["auto_reset_after"])


async def probe_flood_now(phone: str) -> dict:
    """Run a manual flood probe in-process (panel tab button) and
    report the result to the Worker. Returns the probe result dict."""
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None:
        return {"lifted": False, "detail": "账号未受保护"}
    result = await probe_flood(acct)
    report_flood_probe(acct, result)
    return result


async def manual_flood_now(phone: str) -> dict:
    """面板「手动触发 Flood」：不受 10 分钟合并限制，触发后写合并
    时间戳；结果只推一条告警（无「正在处理」）。"""
    acct = ACCOUNTS.get(norm_phone(phone))
    if acct is None:
        return {"triggered": False, "twofa_outcome": "账号未受保护"}
    event_id = f"manual:{acct.phone}:{int(time.time())}"
    log.warning("[%s] Manual Flood triggered from panel.", acct.phone)
    try:
        result = await run_2fa_flood(acct, event_id)
    except Exception as exc:  # noqa: BLE001
        result = {"twofa_attempts": 0, "twofa_outcome": f"失败：{exc}",
                  "expected_recovery_at": "", "triggered": False}
        log.warning("[%s] Manual Flood raised: %s", acct.phone, exc)
    payload = {
        "event_id": event_id,
        "frozen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expected_recovery_at": result.get("expected_recovery_at", ""),
        "mode": "2fa", "attempts": 0, "outcome": "",
        "twofa_attempts": result.get("twofa_attempts", 0),
        "twofa_outcome": result.get("twofa_outcome", ""),
        "triggered": bool(result.get("triggered")),
        "twofa_triggered": bool(result.get("triggered")),
    }
    if payload["twofa_triggered"]:
        _mark_flood_triggered(acct)
    _resp = BACKEND.report_code_freeze(acct.phone, payload)
    if isinstance(_resp, dict) and _resp.get("expected_recovery_at"):
        payload["expected_recovery_at"] = _resp["expected_recovery_at"]
        payload["estimate_hours"] = _resp.get("estimate_hours") or 1
        payload["flood_count"] = _resp.get("flood_count")
    lines = ["🔒 TG Guardian：手动触发 Flood 结果", "",
             f"Flood保护：{payload['twofa_outcome']}"]
    if getattr(acct, "sustain", None):
        lines.append("（持续保护中）")
    elif payload["expected_recovery_at"]:
        lines.append(f"预计恢复时间：{_sgt_short(payload['expected_recovery_at'])}")
        if payload.get("flood_count"):
            lines.append(f"触发次数（24 小时内）：第 {payload['flood_count']} 次")
    send_bot_alert("\n".join(lines), acct)
    if payload["twofa_triggered"]:
        send_push_alert("flood", acct)
    return payload


def _attach_guardian_handlers(acct: Acct, client, bot_id: int | None = None) -> None:
    """Attach the guardian's Telethon handlers to a panel client,
    idempotently (marker attributes on the client object, so a client
    swap re-attaches and a re-resolve of the same client does not
    double-register). The code handler fires on every 777000 message;
    the wake-up handler only on the main account's client, and only
    for messages from our own bot."""
    if not getattr(client, "_guardian_code_handler", False):
        client.add_event_handler(make_code_handler(acct), events.NewMessage(from_users=777000))
        client._guardian_code_handler = True
    if bot_id and acct.phone == PHONE and not getattr(client, "_guardian_wakeup_handler", False):
        client.add_event_handler(make_wakeup_handler(bot_id), events.NewMessage(from_users=bot_id))
        client._guardian_wakeup_handler = True
        log.info("Decision wake-up attached (bot id=%s).", bot_id)


async def guardian_main() -> None:
    """Run the guardian as a background task inside the panel process.

    No bootstrap login, no interactive prompts, no sys.exit: the panel
    owns the sessions and the process. Guarded accounts are resolved
    from the panel (ensure_clients); the main account is the seed
    account (PHONE) and its wake-up handler is attached once its panel
    client appears. If the panel has no client for a phone yet, that
    account waits (warned once) and is retried every cycle.
    """
    global _BOT_ID
    if not BACKEND.enabled:
        log.warning("Guardian disabled: WORKER_URL / BOT_TOKEN not set; the 反登录 tab will show the guardian as off.")
        return
    _BOT_ID = BACKEND.fetch_bot_id()
    if _BOT_ID:
        log.info("Guardian bot id=%s.", _BOT_ID)
    else:
        log.warning("Could not fetch bot id; decision wake-up disabled (poll backstop still works).")

    last_register = time.time()
    asyncio.create_task(run_onboard_worker())
    send_bot_alert(
        f"✅ TG Guardian 监控 {VERSION} 已启动（面板内）。"
    )

    while True:
        onboard_fast = False
        try:
            data = BACKEND.fetch_pending()
            _note_pending(data)
            onboard_fast = _has_active_onboard(data)
            # Direct decisions carried in wake-up messages (v0.5.9):
            # run them before the poll path sees them, so the poll path
            # finds them already handled.
            while DIRECT_QUEUE:
                kind, phone, ident = DIRECT_QUEUE.pop(0)
                await execute_directive(kind, phone, ident, data)
            await sync_main_phone(data)
            await ensure_clients(data)
            # Onboarding is owned by the dedicated run_onboard_worker
            # task (v0.5.33), not by this loop, so a submission never
            # waits behind a session-check cycle.
            await cleanup_accounts(data)
            # Re-register the main account if the Worker has no accounts
            # yet (e.g. KV was wiped), at most once an hour.
            if PHONE and not data.get("accounts") and time.time() - last_register >= 3600:
                BACKEND.register_account(PHONE, "")
                last_register = time.time()
            now = time.time()
            # Fast check window (v0.5.10): a code was requested recently,
            # so a new session may appear any second — check every 3 s.
            check_interval = FAST_CHECK_INTERVAL if fast_check_active() else CHECK_INTERVAL
            for phone in list(ACCOUNTS):
                acct = ACCOUNTS[phone]
                if not acct.authorized and getattr(
                        acct, "onboard_tmp_retained", False):
                    continue  # ensure_clients owns the save+adopt retry
                # The panel owns the connection: re-resolve its client
                # every cycle (the panel may have reconnected / swapped
                # it after a disconnect). Never reconnect the panel's
                # old client object directly.
                client = await _panel_client(phone)
                if client is None:
                    continue
                if client is not acct.client:
                    _attach_guardian_handlers(acct, client, _BOT_ID)
                    acct.client = client
                if not client.is_connected():
                    # The panel reconnects its own clients; skip this cycle.
                    continue
                # A previously disabled account recovers on its own when
                # the panel client is authorized again.
                if not acct.authorized:
                    try:
                        if await client.is_user_authorized():
                            acct.authorized = True
                            acct._dead_alerted = False
                            log.info("[%s] Account recovered, monitoring resumed.", phone)
                    except Exception:  # noqa: BLE001
                        pass
                    if not acct.authorized:
                        continue
                try:
                    if now - acct.last_check >= check_interval:
                        await check_once(acct)
                        acct.last_check = time.time()
                    if now - acct.last_heartbeat >= HEARTBEAT_INTERVAL:
                        await upload_heartbeat(acct)
                        acct.last_heartbeat = time.time()
                    await apply_resume_rebase(acct, data)
                    await process_pending(acct, data)
                    await reconcile_pending(acct, data)
                    await process_code_events(acct, data)
                    await process_reset_events(acct, data)
                    await process_flood_probe(acct, data)
                    await process_sustain(acct, data)
                    await check_pause_expiry(acct, data)
                    acct.last_ok = time.time()
                except Exception as exc:  # noqa: BLE001 - one account's failure must not stop the others
                    log.warning("[%s] Monitor cycle failed, will retry: %s", phone, exc)
                    if isinstance(exc, AuthKeyDuplicatedError):
                        # Session permanently dead: stop cycling this account
                        # and wait for the owner to re-login in the panel.
                        acct.authorized = False
                        if not getattr(acct, "_dead_alerted", False):
                            acct._dead_alerted = True
                            send_bot_alert(f"⚠️ 账号【{acct.label}】会话失效：请在面板重新登录该账号。", acct)
                    elif time.time() - acct.last_ok > DISCONNECT_EXIT_AFTER:
                        # Merged build: NEVER exit the process (that would
                        # kill the panel too). Disable this account and
                        # alert; it recovers on a later cycle if the
                        # panel client comes back authorized.
                        log.error("[%s] No successful cycle for %d s, disabling this account (panel keeps running).", phone, DISCONNECT_EXIT_AFTER)
                        acct.authorized = False
                        if not getattr(acct, "_dead_alerted", False):
                            acct._dead_alerted = True
                            send_bot_alert(f"⚠️ 账号【{acct.label}】监控异常：长时间无成功检查，已暂停该账号的保护，请检查面板会话。", acct)
        except Exception as exc:  # noqa: BLE001 - keep polling through transient errors
            log.warning("Monitor cycle failed, will retry: %s", exc)
        # Trailing snapshot refresh: detections recorded in this cycle
        # (new device / code event) reach the panel at once instead of
        # waiting for the next cycle's fetch (up to 5 min out of the
        # fast window).
        try:
            _note_pending(BACKEND.fetch_pending())
        except Exception:
            pass
        # Sleep 3 s while the fast-check window is open (so the next
        # check runs on time), 5 s while an add-account flow is in
        # flight (v0.5.32), otherwise the usual 120 s poll cadence.
        if fast_check_active():
            sleep_s = FAST_CHECK_INTERVAL
        elif onboard_fast:
            sleep_s = ONBOARD_POLL_INTERVAL
        else:
            sleep_s = POLL_INTERVAL
        try:
            await asyncio.wait_for(WAKEUP.wait(), timeout=sleep_s)
        except asyncio.TimeoutError:
            pass
        WAKEUP.clear()


if __name__ == "__main__":
    asyncio.run(main())
