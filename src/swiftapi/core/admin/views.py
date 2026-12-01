"""管理后台：账号登录 + 动态模型数据浏览 + 操作日志 + 运行监控（服务端渲染）。

设计原则（架构文档 §22）：
- 模型注册即用：左侧导航来自 `AdminRegistry`，字段/表名/列类型全部从 ORM 元数据推导，
  不写死任何业务模型；
- 所有数据都走 SQLAlchemy，不拼字符串 SQL，因此 PG / MySQL / SQLite 行为一致；
- 读接口默认租户隔离：列表/导出/详情/更新都校验 `tenant_id`，不靠"记得写 where"；
- 写操作必须 CSRF + 审计（before/after diff，落 `platform.admin_audit` 哈希链）。
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Text, func, or_, select, text
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError

from swiftapi.config.settings import Settings
from swiftapi.core.admin.accounts import (
    AdminRole,
    AdminStatus,
    AdminUser,
    authenticate,
    check_ip_throttle,
    create_user,
    get_ip_attempts,
    hash_ip,
    note_login_failure,
    reset_login_throttle,
    set_password,
    verify_password,
)
from swiftapi.core.admin.audit import AdminAudit, diff_changes, record, verify_chain
from swiftapi.core.admin.registry import AdminModel, AdminRegistry
from swiftapi.core.admin.security import (
    ip_allowed,
    issue_csrf,
    login_csrf_cookie,
    new_login_csrf,
    verify_csrf,
    verify_login_csrf,
)
from swiftapi.core.admin.session import CSRF_COOKIE_NAME, SessionClaims
from swiftapi.core.db.tenant_model import TenantScopedModel
from swiftapi.core.db.unit_of_work import UnitOfWork
from swiftapi.core.errors.base import NotFound, PermissionDenied, Unauthenticated
from swiftapi.core.http import Depends, HTMLResponse, Query, Request, Response, Router
from swiftapi.core.security.principal import Principal
from swiftapi.core.tenant.context import current_tenant

_PAGE_SIZE = 50
_MAX_EXPORT = 1000
_LOG_FILES = ("app.log", "access.log", "error.log", "crud.log", "sql.log")


# ======================================================================
# 渲染基础
# ======================================================================

_CSS = """
:root{
  --font:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  --mono:ui-monospace,SFMono-Regular,"SF Mono",Menlo,monospace;
  --ink:#0a1222;--ink-2:#2b3548;--muted:#667085;--faint:#8a94a6;
  --line:rgba(15,23,42,.085);
  --glass:linear-gradient(148deg,rgba(255,255,255,.66) 0%,rgba(241,248,255,.4) 46%,rgba(246,240,255,.32) 100%);
  --glass-soft:linear-gradient(150deg,rgba(255,255,255,.58),rgba(255,255,255,.28));
  --glass-edge:rgba(255,255,255,.78);
  --glass-inner:rgba(255,255,255,.8);
  --input-bg:rgba(255,255,255,.76);
  --input-border:rgba(15,23,42,.12);
  --accent:#0a7cff;--accent-2:#7b5cff;--ok:#0f8a5f;--bad:#d92d20;--warn:#b54708;
  --shadow:0 30px 70px -34px rgba(21,33,74,.5),0 10px 26px -18px rgba(21,33,74,.32);
  --shadow-lift:0 40px 90px -36px rgba(21,33,74,.55),0 18px 40px -22px rgba(21,33,74,.4);
  --radius:26px;--radius-sm:18px;
  --blur:saturate(185%) blur(26px);
}
@media (prefers-color-scheme:dark){
  :root{
    --ink:#eef2f9;--ink-2:#c6cee0;--muted:#99a4ba;--faint:#7d889e;
    --line:rgba(255,255,255,.1);
    --glass:linear-gradient(148deg,rgba(42,53,75,.72) 0%,rgba(24,31,46,.54) 55%,rgba(15,20,32,.46) 100%);
    --glass-soft:linear-gradient(150deg,rgba(40,50,70,.6),rgba(20,26,40,.42));
    --glass-edge:rgba(255,255,255,.2);
    --glass-inner:rgba(255,255,255,.16);
    --input-bg:rgba(255,255,255,.08);
    --input-border:rgba(255,255,255,.16);
    --accent:#3d9bff;--accent-2:#9b7bff;--ok:#36c98a;--bad:#ff6b6b;--warn:#ffb454;
    --shadow:0 34px 80px -34px rgba(0,0,0,.75),0 12px 30px -18px rgba(0,0,0,.6);
    --shadow-lift:0 46px 100px -36px rgba(0,0,0,.85),0 20px 46px -22px rgba(0,0,0,.65);
  }
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  margin:0;min-height:100dvh;font:14px/1.55 var(--font);color:var(--ink);
  background:
    radial-gradient(1300px 900px at 2% -16%,#b7d6ff 0%,rgba(183,214,255,0) 62%),
    radial-gradient(1050px 820px at 99% -8%,#ffc6e4 0%,rgba(255,198,228,0) 58%),
    radial-gradient(1200px 950px at 78% 116%,#b6ffe6 0%,rgba(182,255,230,0) 60%),
    radial-gradient(900px 760px at 16% 112%,#d3c6ff 0%,rgba(211,198,255,0) 62%),
    linear-gradient(158deg,#eef4ff 0%,#e8eefb 44%,#f4ecff 100%);
  background-attachment:fixed;overflow-x:hidden;
}
@media (prefers-color-scheme:dark){
  body{background:
    radial-gradient(1200px 820px at 4% -14%,#12294d 0%,rgba(18,41,77,0) 64%),
    radial-gradient(1000px 760px at 98% -4%,#3a1b46 0%,rgba(58,27,70,0) 60%),
    radial-gradient(1100px 900px at 70% 114%,#0f3a34 0%,rgba(15,58,52,0) 62%),
    linear-gradient(160deg,#0b0f18 0%,#0a0d15 55%,#0d0b14 100%);}
}
::selection{background:rgba(10,124,255,.22)}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:none}
:focus-visible{outline:2px solid color-mix(in srgb,var(--accent) 70%,white);outline-offset:2px}
.ambient{position:fixed;inset:0;z-index:0;overflow:hidden;pointer-events:none}
.blob{position:absolute;width:46vmax;height:46vmax;border-radius:50%;filter:blur(72px);opacity:.55;will-change:transform;animation:drift 26s ease-in-out infinite alternate}
.blob.b1{left:-12vmax;top:-14vmax;background:radial-gradient(circle at 38% 38%,#8ec5ff,rgba(142,197,255,0) 66%)}
.blob.b2{right:-14vmax;top:-10vmax;background:radial-gradient(circle at 55% 40%,#ffc2e2,rgba(255,194,226,0) 66%);animation-delay:-9s}
.blob.b3{right:6vmax;bottom:-20vmax;background:radial-gradient(circle at 50% 50%,#b8ffe4,rgba(184,255,228,0) 66%);animation-delay:-17s}
.blob.b4{left:18vmax;bottom:-24vmax;background:radial-gradient(circle at 50% 50%,#cfc4ff,rgba(207,196,255,0) 66%);animation-delay:-4s}
.blob.b5{left:24vmax;top:26vh;width:34vmax;height:34vmax;filter:blur(58px);background:radial-gradient(circle at 50% 50%,#9fd0ff,rgba(159,208,255,0) 64%);animation-delay:-12s}
.blob.b6{right:22vmax;bottom:18vh;width:32vmax;height:32vmax;filter:blur(60px);background:radial-gradient(circle at 50% 50%,#ffb8dd,rgba(255,184,221,0) 64%);animation-delay:-21s}
@media (prefers-color-scheme:dark){.blob{opacity:.4;mix-blend-mode:screen}}
@keyframes drift{0%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(4vmax,3vmax,0) scale(1.08)}100%{transform:translate3d(-3vmax,5vmax,0) scale(.96)}}

/* ---------- Liquid glass surface ---------- */
.side,.card,.panel,.top,.login-card{
  position:relative;background:var(--glass);
  -webkit-backdrop-filter:var(--blur);backdrop-filter:var(--blur);
  border:1px solid var(--glass-edge);
  box-shadow:var(--shadow),inset 0 1px 0 var(--glass-inner),inset 0 -1px 0 rgba(255,255,255,.22),
             0 0 60px -18px rgba(123,92,255,.28);
  border-radius:var(--radius);
}
.side::before,.card::before,.panel::before,.top::before,.login-card::before{
  content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;z-index:0;
  background:
    radial-gradient(260px circle at var(--mx,24%) var(--my,0%),rgba(255,255,255,.65),rgba(255,255,255,0) 62%),
    linear-gradient(118deg,rgba(255,255,255,.48) 0%,rgba(255,255,255,0) 32%,rgba(255,255,255,0) 68%,rgba(255,255,255,.26) 100%);
  opacity:.78;transition:opacity .4s ease;
}
.side::after,.card::after,.panel::after,.top::after,.login-card::after{
  content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;z-index:0;
  opacity:.16;mix-blend-mode:overlay;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='140' height='140' filter='url(%23n)' opacity='.5'/%3E%3C/svg%3E");
}
@media (prefers-color-scheme:dark){
  .side::after,.card::after,.panel::after,.top::after,.login-card::after{opacity:.1}
}
@media (prefers-color-scheme:dark){
  .side::before,.card::before,.panel::before,.top::before,.login-card::before{
    background:
      radial-gradient(260px circle at var(--mx,24%) var(--my,0%),rgba(255,255,255,.2),rgba(255,255,255,0) 64%),
      linear-gradient(118deg,rgba(255,255,255,.16) 0%,rgba(255,255,255,0) 34%,rgba(255,255,255,0) 70%,rgba(255,255,255,.1) 100%);
  }
}
.side>*,.card>*,.panel>*,.top>*,.login-card>*{position:relative;z-index:1}
@supports not (backdrop-filter:blur(2px)){
  .side,.card,.panel,.top,.login-card{background:rgba(255,255,255,.94)}
  @media (prefers-color-scheme:dark){.side,.card,.panel,.top,.login-card{background:rgba(24,30,44,.96)}}
}

/* ---------- Shell ---------- */
.shell{position:relative;z-index:1;display:flex;gap:20px;min-height:100dvh;padding:18px;align-items:flex-start}
.side{width:262px;flex:none;position:sticky;top:18px;height:calc(100dvh - 36px);display:flex;flex-direction:column;padding:16px 14px 14px;border-radius:30px;overflow:hidden;view-transition-name:sidebar}
.brand{padding:8px 10px 16px;font-weight:650;font-size:16px;letter-spacing:-.015em;color:var(--ink)}
.brand span{display:block;font-weight:450;font-size:11.5px;color:var(--muted);margin-top:3px;letter-spacing:.02em}
.side nav{padding:2px 4px;overflow:auto;flex:1;scrollbar-width:thin}
.nav-group{padding:16px 10px 7px;font-size:10.5px;letter-spacing:.1em;color:var(--faint);text-transform:uppercase;font-weight:600}
.nav-item{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:13px;color:var(--ink-2);font-size:13px;margin:2px 0;border:1px solid transparent;transition:background .2s ease,color .2s ease,transform .2s cubic-bezier(.22,1,.36,1),box-shadow .25s ease;position:relative}
.nav-item:hover{background:rgba(255,255,255,.5);color:var(--ink);transform:translateX(2px)}
@media (prefers-color-scheme:dark){.nav-item:hover{background:rgba(255,255,255,.08)}}
.nav-item.active{
  color:#fff;background:linear-gradient(135deg,#2b8dff 0%,#5b7bff 52%,#8b5cff 100%);
  box-shadow:0 14px 28px -14px rgba(43,141,255,.85),inset 0 1px 0 rgba(255,255,255,.55);
  border-color:rgba(255,255,255,.4);
}
.nav-item.active:hover{transform:none}
.nav-item .pill{font-size:10.5px;color:var(--muted);background:rgba(255,255,255,.55);border:1px solid rgba(255,255,255,.5);border-radius:999px;padding:1px 8px;max-width:98px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:var(--mono)}
@media (prefers-color-scheme:dark){.nav-item .pill{background:rgba(255,255,255,.1);border-color:rgba(255,255,255,.12)}}
.nav-item.active .pill{background:rgba(255,255,255,.2);border-color:rgba(255,255,255,.3);color:#fff}
.side-foot{border-top:1px solid var(--line);padding:14px 8px 2px;font-size:12px;color:var(--muted);margin-top:8px}
.side-foot .who{color:var(--ink);font-size:13px;font-weight:600;margin-bottom:1px}
.side-foot p a{color:var(--accent);font-size:12px}
.side-foot form{margin:10px 0 0}
.side-foot button{width:100%;background:rgba(255,255,255,.45);color:var(--ink-2);border:1px solid var(--glass-edge);border-radius:12px;padding:8px;font:inherit;font-weight:500;box-shadow:inset 0 1px 0 rgba(255,255,255,.6);backdrop-filter:blur(10px)}
.side-foot button:hover{background:rgba(255,255,255,.7);color:var(--ink);transform:none;filter:none}
@media (prefers-color-scheme:dark){.side-foot button{background:rgba(255,255,255,.08)}.side-foot button:hover{background:rgba(255,255,255,.14)}}

/* ---------- Main ---------- */
.main{flex:1;min-width:0;padding:2px 10px 64px;view-transition-name:content}
.top{display:flex;align-items:baseline;gap:14px;padding:18px 24px;margin-bottom:18px;border-radius:24px}
.top h1{font-size:21px;margin:0;font-weight:650;letter-spacing:-.02em}
.crumb{color:var(--muted);font-size:12px;letter-spacing:.01em}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(214px,1fr));gap:16px;margin-bottom:20px}
.card{padding:18px 20px;border-radius:24px;transition:transform .35s cubic-bezier(.22,1,.36,1),box-shadow .35s ease}
.card:hover{transform:translateY(-5px) scale(1.004);box-shadow:var(--shadow-lift),inset 0 1px 0 var(--glass-inner),0 0 70px -20px rgba(10,124,255,.35)}
.card .k{color:var(--muted);font-size:11.5px;font-weight:500;letter-spacing:.02em}
.card .v{font-size:30px;font-weight:650;margin-top:6px;letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.card .s{color:var(--faint);font-size:11.5px;margin-top:3px}
.panel{padding:20px 22px;margin-bottom:18px;border-radius:26px}
.panel h2{font-size:15px;margin:0 0 14px;font-weight:600;letter-spacing:-.01em}
.panel h3{font-size:12.5px;margin:18px 0 8px;color:var(--ink-2);font-weight:600}

/* ---------- Tables ---------- */
table{border-collapse:separate;border-spacing:0;width:100%}
th,td{border-bottom:1px solid var(--line);padding:10px 12px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:11.5px;white-space:nowrap;letter-spacing:.02em}
tbody tr{transition:background .18s ease}
tbody tr:hover{background:linear-gradient(90deg,rgba(10,124,255,.07),rgba(139,92,255,.05),rgba(255,255,255,0))}
tbody tr:last-child td{border-bottom:0}
td.mono,th.mono{font-family:var(--mono);font-size:11.5px}
.table-wrap{overflow-x:auto;border-radius:var(--radius-sm);margin:0 -4px;padding:0 4px}
.muted{color:var(--muted)}
.badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:500;background:rgba(255,255,255,.5);color:var(--ink-2);border:1px solid var(--glass-edge);box-shadow:inset 0 1px 0 rgba(255,255,255,.5)}
.badge.ok{background:rgba(15,138,95,.12);color:var(--ok);border-color:rgba(15,138,95,.2)}
.badge.bad{background:rgba(217,45,32,.12);color:var(--bad);border-color:rgba(217,45,32,.2)}
.badge.warn{background:rgba(181,71,8,.12);color:var(--warn);border-color:rgba(181,71,8,.2)}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.chip{font-size:11.5px;color:var(--ink-2);background:rgba(255,255,255,.45);border:1px solid var(--glass-edge);border-radius:999px;padding:3px 11px;box-shadow:inset 0 1px 0 rgba(255,255,255,.5);transition:background .2s ease,transform .2s ease}
a.chip:hover{background:rgba(255,255,255,.75);transform:translateY(-1px)}
@media (prefers-color-scheme:dark){.chip{background:rgba(255,255,255,.07)}a.chip:hover{background:rgba(255,255,255,.14)}}
.chip.muted{color:var(--muted)}
a.chip.primary{color:#fff;font-weight:600;background:linear-gradient(180deg,#3d9bff,#0a7cff);border-color:rgba(255,255,255,.35);box-shadow:0 10px 22px -14px rgba(10,124,255,.9),inset 0 1px 0 rgba(255,255,255,.45)}
a.chip.primary:hover{color:#fff;background:linear-gradient(180deg,#3d9bff,#0a7cff);filter:brightness(1.05)}
tbody tr[data-href]{cursor:pointer}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
.toolbar form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}

/* ---------- Forms ---------- */
input,select,textarea{
  padding:9px 12px;border:1px solid var(--input-border);border-radius:14px;font:inherit;color:var(--ink);
  background:var(--input-bg);box-shadow:inset 0 1px 2px rgba(15,23,42,.07),inset 0 1px 0 rgba(255,255,255,.6);
  transition:border-color .2s ease,box-shadow .2s ease,background .2s ease;backdrop-filter:blur(8px)
}
input::placeholder,textarea::placeholder{color:var(--faint)}
input:focus,select:focus,textarea:focus{outline:none;border-color:rgba(10,124,255,.55);background:rgba(255,255,255,.94);box-shadow:0 0 0 4px rgba(10,124,255,.14),inset 0 1px 2px rgba(15,23,42,.04)}
@media (prefers-color-scheme:dark){input:focus,select:focus,textarea:focus{background:rgba(255,255,255,.12)}}
button{
  padding:9px 16px;border:1px solid rgba(255,255,255,.35);border-radius:14px;color:#fff;font:inherit;font-weight:600;
  background:linear-gradient(180deg,#3d9bff,#0a7cff);cursor:pointer;letter-spacing:.01em;
  box-shadow:0 12px 24px -12px rgba(10,124,255,.85),inset 0 1px 0 rgba(255,255,255,.55);
  transition:transform .18s cubic-bezier(.22,1,.36,1),box-shadow .2s ease,filter .2s ease;
}
button:hover{filter:brightness(1.05);box-shadow:0 16px 30px -14px rgba(10,124,255,.9),inset 0 1px 0 rgba(255,255,255,.6)}
button:active{transform:scale(.975)}
button.ghost{background:rgba(255,255,255,.5);color:var(--ink-2);border-color:var(--glass-edge);box-shadow:inset 0 1px 0 rgba(255,255,255,.6)}
button.ghost:hover{background:rgba(255,255,255,.78);color:var(--ink);filter:none}
@media (prefers-color-scheme:dark){button.ghost{background:rgba(255,255,255,.08)}button.ghost:hover{background:rgba(255,255,255,.15)}}
button.danger{background:linear-gradient(180deg,#ff6b6b,#d92d20);box-shadow:0 12px 24px -12px rgba(217,45,32,.8),inset 0 1px 0 rgba(255,255,255,.45)}
button.link{background:none;color:var(--accent);padding:0;border:0;box-shadow:none;font-weight:500}
form.inline{display:inline-flex;gap:6px;align-items:center;margin:0}
.form-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px}
.field{display:flex;flex-direction:column;gap:6px;margin-bottom:14px}
.field label{font-size:11.5px;color:var(--muted);font-weight:500;letter-spacing:.02em}
.field input,.field textarea,.field select{width:100%}
.field textarea{min-height:104px;resize:vertical}
.actions{display:flex;gap:10px;align-items:center;margin-top:18px;flex-wrap:wrap}
.notice{padding:11px 15px;border-radius:16px;margin-bottom:14px;font-size:13px;border:1px solid transparent;box-shadow:inset 0 1px 0 rgba(255,255,255,.4)}
.notice.ok{background:rgba(15,138,95,.12);color:var(--ok);border-color:rgba(15,138,95,.18)}
.notice.err{background:rgba(217,45,32,.1);color:var(--bad);border-color:rgba(217,45,32,.18)}
.notice.info{background:rgba(10,124,255,.1);color:var(--accent);border-color:rgba(10,124,255,.18)}
.empty{padding:34px;text-align:center;color:var(--faint);font-size:13px}
pre.log{background:linear-gradient(160deg,rgba(10,14,22,.94),rgba(16,22,34,.9));color:#d7e2f4;padding:16px;border-radius:18px;overflow:auto;font:11.5px/1.65 var(--mono);max-height:520px;border:1px solid rgba(255,255,255,.1);box-shadow:inset 0 1px 0 rgba(255,255,255,.08)}
.pager{display:flex;gap:8px;align-items:center;margin-top:16px;color:var(--muted);font-size:11.5px}
.pager a{padding:6px 12px;border:1px solid var(--glass-edge);border-radius:12px;color:var(--ink-2);background:rgba(255,255,255,.4);transition:background .2s ease,transform .2s ease}
.pager a:hover{background:rgba(255,255,255,.72);transform:translateY(-1px)}
.pager a.disabled{pointer-events:none;opacity:.4}
@media (prefers-color-scheme:dark){.pager a{background:rgba(255,255,255,.07)}.pager a:hover{background:rgba(255,255,255,.14)}}

/* ---------- Login ---------- */
.login-body{display:flex;align-items:center;justify-content:center;padding:24px}
.login-wrap{position:relative;z-index:1;min-height:calc(100dvh - 48px);display:flex;align-items:center;justify-content:center;width:100%}
.login-card{width:min(420px,94vw);padding:38px 34px 28px;border-radius:34px;animation:cardIn .7s cubic-bezier(.22,1,.36,1) both;
  box-shadow:0 40px 90px -30px rgba(24,36,84,.55),0 0 70px -20px rgba(123,92,255,.45),inset 0 1px 0 rgba(255,255,255,.9)}
.login-card .mark{width:52px;height:52px;border-radius:18px;display:grid;place-items:center;font-weight:700;font-size:22px;color:#fff;background:linear-gradient(135deg,#2b8dff,#7b5cff);box-shadow:0 16px 32px -14px rgba(43,141,255,.9),inset 0 1px 0 rgba(255,255,255,.5);margin-bottom:18px;letter-spacing:-.03em}
.login-card h1{font-size:26px;margin:0 0 6px;letter-spacing:-.03em;font-weight:650}
.login-card p.sub{color:var(--muted);font-size:12px;margin:0 0 22px}
.login-card .field{margin-bottom:14px}
.login-card input{padding:11px 14px;border-radius:15px}
.login-card button{width:100%;margin-top:8px;padding:11px;border-radius:15px}
.foot-note{color:var(--faint);font-size:10.5px;margin-top:18px;text-align:center;line-height:1.6}
@keyframes cardIn{from{opacity:.55;transform:translateY(16px) scale(.98)}to{opacity:1;transform:none}}

/* ---------- Motion ---------- */
.main>.top,.main>.notice,.main>.panel,.main>.cards{animation:rise .42s cubic-bezier(.22,1,.36,1) both}
.main>.notice{animation-delay:.03s}
.main>.panel:nth-of-type(2){animation-delay:.06s}
.main>.panel:nth-of-type(3){animation-delay:.1s}
@keyframes rise{from{opacity:.55;transform:translateY(10px)}to{opacity:1;transform:none}}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:rgba(120,134,160,.35);border-radius:999px;border:3px solid transparent;background-clip:content-box}
::-webkit-scrollbar-track{background:transparent}

@view-transition{navigation:auto}
::view-transition-old(root){animation:fadeOut .16s ease both}
::view-transition-new(root){animation:fadeIn .26s ease both}
@keyframes fadeOut{to{opacity:.55}}
@keyframes fadeIn{from{opacity:0}}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001ms!important;animation-iteration-count:1!important;transition-duration:.001ms!important;scroll-behavior:auto!important}
  .main>.top,.main>.notice,.main>.panel,.main>.cards{animation:none}
}

/* ---------- Responsive ---------- */
@media (max-width:980px){
  .shell{display:block;padding:14px}
  .side{width:auto;height:auto;position:static;margin-bottom:16px;border-radius:26px}
  .side nav{display:grid;grid-template-columns:1fr 1fr;gap:2px 8px;max-height:none;overflow:visible}
  .nav-group{grid-column:1/-1;padding-top:12px}
  .nav-item{margin:0}
  .side-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 8px 2px}
  .side-foot form{margin:0}
  .side-foot button{width:auto;padding:8px 14px}
  .side-foot p{margin:0!important}
  .main{padding:0 2px 48px}
  .top{padding:15px 18px}
  .cards{grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}
}
@media (max-width:560px){
  .cards{grid-template-columns:1fr 1fr}
  .card .v{font-size:24px}
  .panel{padding:16px}
}
"""

_AMBIENT = (
    "<div class='ambient' aria-hidden='true'>"
    "<span class='blob b1'></span><span class='blob b2'></span>"
    "<span class='blob b3'></span><span class='blob b4'></span>"
    "<span class='blob b5'></span><span class='blob b6'></span></div>"
)

# 液态玻璃的"光斑跟随"：纯增强，禁用 JS / 减少动态偏好时完全不影响使用
_JS_BODY = """
(() => {
  const root = document.documentElement;
  root.classList.add('has-js');
  // 列表整行可点：点行进入详情（可编辑），但行内按钮/链接/勾选框保持原行为
  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const row = target.closest('tr[data-href]');
    if (!row) return;
    if (target.closest('a,button,input,select,textarea,label,form')) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    window.location.href = row.dataset.href;
  });
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  document.querySelectorAll('.side,.card,.panel,.top,.login-card').forEach((surface) => {
    let frame = 0;
    let point = null;
    const paint = () => {
      frame = 0;
      if (!point) return;
      const rect = surface.getBoundingClientRect();
      const x = (((point.clientX - rect.left) / rect.width) * 100).toFixed(2);
      const y = (((point.clientY - rect.top) / rect.height) * 100).toFixed(2);
      surface.style.setProperty('--mx', x + '%');
      surface.style.setProperty('--my', y + '%');
    };
    surface.addEventListener('pointermove', (event) => {
      point = event;
      if (!frame) frame = requestAnimationFrame(paint);
    }, { passive: true });
    surface.addEventListener('pointerleave', () => {
      point = null;
      surface.style.removeProperty('--mx');
      surface.style.removeProperty('--my');
    });
  });
})();
"""


def _script_tag(settings: Settings) -> str:
    # 外部脚本而不是内联：默认 CSP 是 script-src 'self'，内联会被浏览器拦掉
    return f"<script src='{settings.admin.path}/static/admin.js' defer></script>"


def _esc(value: object) -> str:
    return escape("" if value is None else str(value))


def _fmt(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return str(value)


def _short(value: object, limit: int = 120) -> str:
    text_value = _fmt(value)
    return text_value if len(text_value) <= limit else f"{text_value[:limit]}…"


def _status_badge(value: object) -> str:
    label = _esc(value)
    raw = str(value or "").lower()
    if raw in {"active", "open", "ok", "healthy", "enabled"}:
        return f"<span class='badge ok'>{label}</span>"
    if raw in {"disabled", "closed", "error", "failed", "dead"}:
        return f"<span class='badge bad'>{label}</span>"
    if raw in {"pending", "locked", "warn"}:
        return f"<span class='badge warn'>{label}</span>"
    return f"<span class='badge'>{label}</span>"


@dataclass(frozen=True, slots=True)
class AdminIdentity:
    subject: UUID
    username: str
    role: str
    permissions: frozenset[str]
    tenant_slug: str | None = None
    is_session: bool = True

    @property
    def role_label(self) -> str:
        try:
            return AdminRole(self.role).label
        except ValueError:
            return self.role


def _role_label(role: str) -> str:
    try:
        return AdminRole(role).label
    except ValueError:
        return role


def _nav(settings: Settings, registry: AdminRegistry, active: str, identity: AdminIdentity) -> str:
    base = settings.admin.path
    items = [
        f"<a class='nav-item{' active' if active == 'overview' else ''}' href='{base}'>概览</a>"
    ]
    items.append("<div class='nav-group'>数据模型</div>")
    models = registry.all()
    if not models:
        items.append("<div class='nav-item muted'>尚未注册模型</div>")
    for item in models:
        css = " active" if active == item.slug else ""
        items.append(
            f"<a class='nav-item{css}' href='{base}/{_esc(item.slug)}'>"
            f"<span>{_esc(item.label)}</span><span class='pill'>{_esc(item.table_name)}</span></a>"
        )
    items.append("<div class='nav-group'>系统</div>")
    entries = [("audit", "日志"), ("monitor", "监控")]
    if "admin:manage" in identity.permissions:
        entries.extend([("logs", "系统日志"), ("accounts", "账号")])
    for slug, label in entries:
        css = " active" if active == slug else ""
        items.append(f"<a class='nav-item{css}' href='{base}/{slug}'>{label}</a>")
    return "".join(items)


def _layout(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    *,
    title: str,
    body: str,
    active: str = "",
    subtitle: str = "",
    notice: str = "",
) -> str:
    base = settings.admin.path
    csrf = issue_csrf(settings, str(identity.subject))
    notice_html = f"<div class='notice ok'>{_esc(notice)}</div>" if notice else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_esc(title)} · {_esc(settings.app.name)}</title>"
        f"<link rel='icon' type='image/svg+xml' href='{base}/static/favicon.svg'>"
        f"<style>{_CSS}</style></head>"
        "<body>" + _AMBIENT + "<div class='shell'>"
        "<aside class='side'>"
        f"<div class='brand'>{_esc(settings.app.name)}<span>{_esc(settings.admin.title)}</span></div>"
        f"<nav>{_nav(settings, registry, active, identity)}</nav>"
        "<div class='side-foot'>"
        f"<div class='who'>{_esc(identity.username)}</div><div>{_esc(identity.role_label)}</div>"
        + (
            f"<p style='margin:8px 0 0'><a style='color:#9db4d8' href='{base}/password'>修改口令</a></p>"
            if identity.is_session
            else ""
        )
        + f"<form method='post' action='{base}/logout'>"
        f"<input type='hidden' name='csrf' value='{csrf}'>"
        "<button type='submit'>退出登录</button></form></div></aside>"
        "<main class='main'>"
        f"<div class='top'><h1>{_esc(title)}</h1><span class='crumb'>{_esc(subtitle)}</span></div>"
        f"{notice_html}{body}</main></div>{_script_tag(settings)}</body></html>"
    )


def _plain_page(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>{_esc(title)}</title><style>{_CSS}</style></head>"
        f"<body>{_AMBIENT}<div class='main'><div class='panel'>{body}</div></div></body></html>"
    )


def _login_page(
    settings: Settings, csrf: str, next_path: str, error: str = "", hint: str = ""
) -> str:
    base = settings.admin.path
    error_html = f"<div class='notice err'>{_esc(error)}</div>" if error else ""
    hint_html = f"<div class='notice warn'>{_esc(hint)}</div>" if hint else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>登录 · {_esc(settings.app.name)}</title>"
        f"<link rel='icon' type='image/svg+xml' href='{base}/static/favicon.svg'>"
        f"<style>{_CSS}</style></head>"
        f"<body class='login-body'>{_AMBIENT}<div class='login-wrap'><div class='login-card'>"
        f"<div class='mark'>{_esc(settings.app.name[:1].upper())}</div>"
        f"<h1>{_esc(settings.admin.title)}</h1>"
        f"<p class='sub'>{_esc(settings.app.name)} · 请使用后台账号登录</p>"
        f"{error_html}"
        f"{hint_html}"
        f"<form method='post' action='{base}/login'>"
        f"<input type='hidden' name='csrf' value='{_esc(csrf)}'>"
        f"<input type='hidden' name='next' value='{_esc(next_path)}'>"
        "<div class='field'><label for='username'>用户名</label>"
        "<input id='username' name='username' autocomplete='username' autofocus required></div>"
        "<div class='field'><label for='password'>口令</label>"
        "<input id='password' name='password' type='password' autocomplete='current-password' required></div>"
        "<button type='submit'>登录</button></form>"
        "<div class='foot-note'>连续失败会锁定账号 · 登录行为全部记入审计日志</div>"
        f"</div></div>{_script_tag(settings)}</body></html>"
    )


def _redirect(location: str, headers: dict[str, str] | None = None) -> Response:
    merged = {"location": location, "cache-control": "no-store"}
    if headers:
        merged.update({key.lower(): value for key, value in headers.items()})
    return Response(b"", status_code=303, headers=merged)


def _html(content: str, *, status: int = 200) -> Response:
    return HTMLResponse(content, status_code=status, headers={"cache-control": "no-store"})


def _safe_next(value: str | None, base: str) -> str:
    if not value or not value.startswith("/") or value.startswith("//"):
        return base
    if value == base or value.startswith(f"{base}/"):
        return value
    return base


def _login_url(settings: Settings, next_path: str) -> str:
    base = settings.admin.path
    if not next_path or next_path == base:
        return f"{base}/login"
    return f"{base}/login?{urlencode({'next': next_path})}"


def _page_query(request: Request, *, drop: tuple[str, ...] = (), **overrides: object) -> str:
    """在保留当前查询参数的基础上覆盖/删除参数（翻页、排序、列模式共用）。

    `drop` 用来真正移除参数：只把覆盖值传 `None` 是不够的（旧值仍在
    `request.query_params` 里），"显示全部列 → 仅看注册字段"曾经因此切不回去。
    """
    params = dict(request.query_params)
    for key in drop:
        params.pop(key, None)
    params.update({key: str(value) for key, value in overrides.items() if value is not None})
    params = {key: value for key, value in params.items() if value not in (None, "")}
    return urlencode(params)


# ======================================================================
# 查询辅助
# ======================================================================


def _tenant_scoped(model: type[Any]) -> bool:
    return isinstance(model, type) and issubclass(model, TenantScopedModel)


def _tenant_clause(model: type[Any]) -> Any:
    tenant = current_tenant()
    if tenant is None or not _tenant_scoped(model):
        return None
    return model.tenant_id == tenant.id


def _row_in_tenant(row: Any, model: type[Any]) -> bool:
    tenant = current_tenant()
    if tenant is None or not _tenant_scoped(model):
        return True
    return getattr(row, "tenant_id", None) == tenant.id


async def _count_rows(uow: UnitOfWork, model: type[Any]) -> int:
    stmt = select(func.count()).select_from(model)
    clause = _tenant_clause(model)
    if clause is not None:
        stmt = stmt.where(clause)
    return int((await uow.session.execute(stmt)).scalar() or 0)


def _columns(item: AdminModel) -> list[Any]:
    table = getattr(item.model, "__table__", None)
    return list(table.columns) if table is not None else []


def _field_names(item: AdminModel, *, all_columns: bool = False) -> list[str]:
    columns = [column.name for column in _columns(item)]
    if all_columns or not item.list_fields:
        return columns
    known = set(columns)
    return [field for field in item.list_fields if field in known] or columns


def _column_generated(column: Any) -> bool:
    """主键是否由 ORM/数据库生成（UUID 默认值、自增整型等）。

    新建表单要跳过这类主键；而字符串主键（如 `code`）必须让用户填写。
    """
    if column.default is not None or column.server_default is not None:
        return True
    if not column.primary_key:
        return False
    try:
        return column.type.python_type is int
    except (AttributeError, NotImplementedError):
        return False


def _form_schema(item: AdminModel, *, for_create: bool = False) -> Any | None:
    """编辑用 `form_schema`；新建优先 `create_schema`，未配置时回退到 `form_schema`。"""
    return item.create_form_schema if for_create else item.form_schema


def _form_field_names(item: AdminModel, *, for_create: bool = False) -> list[str]:
    """表单字段白名单：来自注册的 schema，再按主键规则裁剪。"""
    schema = _form_schema(item, for_create=for_create)
    if schema is None:
        return []
    columns = {column.name: column for column in _columns(item)}
    names: list[str] = []
    for name in schema.model_fields:
        column = columns.get(name)
        if column is None:
            # 表单里出现模型没有的列（如只读展示字段）时跳过，避免脏写入
            continue
        if name == "tenant_id":
            # 租户列由框架按当前请求补，表单既不给看也不给改
            continue
        if column.primary_key and (not for_create or _column_generated(column)):
            # 编辑不允许改主键；新建只在主键需要人工填写时展示
            continue
        names.append(name)
    return names


def _input_raw(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _form_inputs(
    item: AdminModel,
    values: dict[str, Any],
    names: list[str],
    *,
    for_create: bool = False,
) -> str:
    """把 Pydantic 字段 + ORM 列类型映射成原生控件（新建/编辑共用）。"""
    schema = _form_schema(item, for_create=for_create)
    columns = {column.name: column for column in _columns(item)}
    inputs = ""
    for name in names:
        column = columns.get(name)
        raw = _input_raw(values.get(name))
        required = (
            " required" if schema is not None and schema.model_fields[name].is_required() else ""
        )
        label = _esc(name)
        attrs = f"id='{_esc(name)}' name='{_esc(name)}'{required}"
        type_name = str(column.type).upper() if column is not None else ""
        if column is not None and isinstance(column.type, Text):
            inputs += (
                f"<div class='field'><label for='{_esc(name)}'>{label}</label>"
                f"<textarea {attrs}>{_esc(raw)}</textarea></div>"
            )
        elif "BOOL" in type_name:
            current = raw.lower()
            options = (
                "<option value=''>—</option>" if column is not None and column.nullable else ""
            )
            for option_value, option_label in (("true", "是"), ("false", "否")):
                selected = " selected" if current == option_value else ""
                options += f"<option value='{option_value}'{selected}>{option_label}</option>"
            inputs += (
                f"<div class='field'><label for='{_esc(name)}'>{label}</label>"
                f"<select {attrs}>{options}</select></div>"
            )
        else:
            numeric = any(token in type_name for token in ("INT", "NUMERIC", "FLOAT", "REAL"))
            inputs += (
                f"<div class='field'><label for='{_esc(name)}'>{label}</label>"
                f"<input {attrs} type='{'number' if numeric else 'text'}' value='{_esc(raw)}'></div>"
            )
    return inputs


def _pk_column(item: AdminModel) -> Any | None:
    return next((column for column in _columns(item) if column.primary_key), None)


def _pk_name(item: AdminModel) -> str:
    column = _pk_column(item)
    return column.name if column is not None else "id"


def _pk_value(item: AdminModel, row: Any) -> Any:
    return getattr(row, _pk_name(item), None)


def _parse_pk(item: AdminModel, raw: str) -> Any:
    """按主键列类型转换；支持 UUID / int / str 主键（模型是动态的）。"""
    column = _pk_column(item)
    if column is None:
        raise NotFound("模型没有主键")
    try:
        python_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        return raw
    if python_type is UUID:
        try:
            return UUID(raw)
        except ValueError as exc:
            raise NotFound(f"主键格式不合法: {raw}") from exc
    if python_type is int:
        try:
            return int(raw)
        except ValueError as exc:
            raise NotFound(f"主键格式不合法: {raw}") from exc
    return raw


def _search_clause(item: AdminModel, q: str) -> Any:
    if not q:
        return None
    if item.search_field and hasattr(item.model, item.search_field):
        return getattr(item.model, item.search_field).ilike(f"%{q}%")
    candidates = [
        getattr(item.model, column.name)
        for column in _columns(item)
        if isinstance(column.type, Text) or column.type.__class__.__name__ in {"String", "VARCHAR"}
    ]
    return or_(*[column.ilike(f"%{q}%") for column in candidates]) if candidates else None


def _apply_tenant(stmt: Any, model: type[Any]) -> Any:
    clause = _tenant_clause(model)
    return stmt.where(clause) if clause is not None else stmt


def _order(item: AdminModel, sort: str | None, direction: str) -> Any:
    columns = {column.name: column for column in _columns(item)}
    key = sort if sort in columns else None
    if key is None:
        primary = next((column.name for column in _columns(item) if column.primary_key), None)
        key = primary or next(iter(columns), None)
    if key is None:
        return None
    attr = getattr(item.model, key)
    return attr.desc() if direction != "asc" else attr.asc()


# ======================================================================
# 路由
# ======================================================================


def build_admin_router(
    settings: Settings,
    registry: AdminRegistry,
    *,
    health: Any = None,
) -> Router:
    router = Router(tags=("admin",))
    base = settings.admin.path
    page_size = settings.admin.page_size

    # ---------------- 身份 ----------------

    async def _identity(
        request: Request, uow: UnitOfWork, permission: str = "admin:view"
    ) -> AdminIdentity:
        if not ip_allowed(settings, request):
            raise NotFound("后台不存在")

        claims = request.state.get("admin_claims")
        if isinstance(claims, SessionClaims):
            async with uow:
                user = await uow.session.get(AdminUser, claims.user_id)
            if user is None or not user.is_active or int(user.session_epoch or 0) != claims.epoch:
                raise Unauthenticated("会话已失效，请重新登录")
            principal = Principal(
                subject=user.id,
                roles=frozenset({user.role}),
                tenants=frozenset({user.tenant_slug}) if user.tenant_slug else frozenset(),
            )
            request.state["principal"] = principal
            identity = AdminIdentity(
                subject=user.id,
                username=user.username,
                role=user.role,
                permissions=user.role_enum.permissions,
                tenant_slug=user.tenant_slug,
                is_session=True,
            )
            if permission not in identity.permissions:
                raise PermissionDenied(f"缺少权限: {permission}")
            return identity

        bearer = request.state.get("principal")
        if isinstance(bearer, Principal):
            if not bearer.can(permission):
                raise PermissionDenied(f"缺少权限: {permission}")
            return AdminIdentity(
                subject=bearer.subject,
                username="API Token",
                role="admin",
                permissions=bearer.permissions,
                is_session=False,
            )
        raise Unauthenticated("请先登录")

    async def _guard(
        request: Request, uow: UnitOfWork, permission: str = "admin:view"
    ) -> AdminIdentity | Response:
        try:
            return await _identity(request, uow, permission)
        except Unauthenticated as exc:
            if request.method in {"GET", "HEAD"}:
                target = request.path
                if request.query_string:
                    target = f"{target}?{request.query_string}"
                # 清掉失效 Cookie，避免"带着坏会话反复跳登录"
                return _redirect(
                    _login_url(settings, target), headers=_codec(settings).clear_headers()
                )
            return _html(
                _plain_page(
                    "需要登录",
                    f"<h2>需要登录</h2><p class='muted'>{_esc(exc.detail)}</p>"
                    f"<p><a href='{base}/login'>去登录</a></p>",
                ),
                status=401,
            )
        except PermissionDenied as exc:
            return _html(
                _plain_page(
                    "没有权限",
                    f"<h2>没有权限</h2><p class='muted'>{_esc(exc.detail)}</p>"
                    f"<p><a href='{base}'>返回概览</a></p>",
                ),
                status=403,
            )
        except NotFound as exc:
            return _html(
                _plain_page("不存在", f"<h2>404</h2><p class='muted'>{_esc(exc.detail)}</p>"),
                status=404,
            )

    async def _form(request: Request, identity: AdminIdentity) -> dict[str, str]:
        form = await request.form()
        if not verify_csrf(settings, str(identity.subject), form.get("csrf", "")):
            raise PermissionDenied("CSRF 校验失败，请刷新页面重试")
        return form

    @router.get(f"{base}/static/favicon.svg", include_in_schema=False)
    async def admin_favicon(request: Request) -> Response:
        initial = _esc(settings.app.name[:1].upper() or "S")
        body = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
            "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
            "<stop stop-color='#2b8dff'/><stop offset='1' stop-color='#8b5cff'/>"
            "</linearGradient></defs>"
            "<rect width='64' height='64' rx='16' fill='url(#g)'/>"
            f"<text x='32' y='43' text-anchor='middle' font-family='-apple-system,system-ui' "
            f"font-size='30' font-weight='700' fill='white'>{initial}</text></svg>"
        )
        return Response(
            body.encode("utf-8"),
            media_type="image/svg+xml",
            headers={"cache-control": "public, max-age=3600"},
        )

    @router.get(f"{base}/static/admin.js", include_in_schema=False)
    async def admin_js(request: Request) -> Response:
        # 静态脚本不参与鉴权：内容公开、无数据；但要能通过 CSP 的 script-src 'self'
        return Response(
            _JS_BODY.encode("utf-8"),
            media_type="application/javascript",
            headers={"cache-control": "public, max-age=300"},
        )

    # ---------------- 登录 / 登出 ----------------

    @router.get(f"{base}/login", include_in_schema=False)
    async def login_form(request: Request, next: Annotated[str | None, Query()] = None) -> Response:
        if not ip_allowed(settings, request):
            raise NotFound("后台不存在")
        if isinstance(request.state.get("admin_claims"), SessionClaims):
            return _redirect(base)
        csrf = new_login_csrf()
        page = _login_page(settings, csrf, _safe_next(next, base))
        return HTMLResponse(
            page,
            headers={"cache-control": "no-store", **login_csrf_cookie(settings, csrf)},
        )

    @router.post(f"{base}/login", include_in_schema=False)
    async def login_submit(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        if not ip_allowed(settings, request):
            raise NotFound("后台不存在")
        form = await request.form()
        next_path = _safe_next(form.get("next"), base)
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        if not verify_login_csrf(csrf_cookie, form.get("csrf")):
            csrf = new_login_csrf()
            return HTMLResponse(
                _login_page(settings, csrf, next_path, "表单已过期，请重试"),
                status_code=400,
                headers={"cache-control": "no-store", **login_csrf_cookie(settings, csrf)},
            )

        username = form.get("username", "")
        password = form.get("password", "")
        trace_id = request.state.get("trace_id")
        client_ip = request.client[0] if request.client else "unknown"
        throttle_secret = settings.security.csrf_secret or settings.security.jwt_private_key
        ip_key = hash_ip(
            client_ip,
            throttle_secret.get_secret_value() if throttle_secret else settings.app.name,
        )
        try:
            async with uow:
                if not await check_ip_throttle(
                    uow.session,
                    ip_hash=ip_key,
                    max_attempts=settings.admin.login_ip_max_attempts,
                    window_s=settings.admin.login_ip_window_s,
                    block_s=settings.admin.login_ip_block_s,
                ):
                    return HTMLResponse(
                        _login_page(
                            settings,
                            new_login_csrf(),
                            next_path,
                            "尝试次数过多，请稍后再试",
                        ),
                        status_code=429,
                        headers={
                            "cache-control": "no-store",
                            "retry-after": str(settings.admin.login_ip_block_s),
                        },
                    )
            async with uow:
                result = await authenticate(
                    uow.session,
                    username,
                    password,
                    max_attempts=settings.admin.login_max_attempts,
                    lockout_s=settings.admin.lockout_s,
                )
                if result.ok and result.user is not None:
                    user = result.user
                    await record(
                        uow.session,
                        actor_id=str(user.id),
                        action="login",
                        model="session",
                        object_id=user.username,
                        changes={
                            "ip": request.client[0] if request.client else "",
                            "role": user.role,
                        },
                        trace_id=trace_id,
                    )
                else:
                    await note_login_failure(
                        uow.session,
                        ip_hash=ip_key,
                        max_attempts=settings.admin.login_ip_max_attempts,
                        window_s=settings.admin.login_ip_window_s,
                        block_s=settings.admin.login_ip_block_s,
                    )
                    await record(
                        uow.session,
                        actor_id=username[:64] or "anonymous",
                        action="login_failed",
                        model="session",
                        object_id=username[:64] or "anonymous",
                        changes={
                            "reason": result.error or "invalid",
                            "ip": request.client[0] if request.client else "",
                        },
                        trace_id=trace_id,
                    )
        except SQLAlchemyError as exc:
            from swiftapi.core.observability.logging import get_logger

            get_logger("swiftapi.admin").warning("admin.login.db_error", error=repr(exc))
            csrf = new_login_csrf()
            return HTMLResponse(
                _login_page(
                    settings,
                    csrf,
                    next_path,
                    "后台账号表不可用：先执行 swiftapi db upgrade 建表",
                ),
                status_code=503,
                headers={"cache-control": "no-store", **login_csrf_cookie(settings, csrf)},
            )

        if not result.ok or result.user is None:
            # 统一文案：不区分"不存在/停用/锁定"，避免账号枚举
            message = "用户名或口令不正确"
            hint = ""
            try:
                async with uow:
                    attempts = await get_ip_attempts(uow.session, ip_hash=ip_key)
                remaining = max(0, settings.admin.login_ip_max_attempts - attempts)
                if 0 < remaining <= 5:
                    hint = f"本网络近期失败 {attempts} 次，再失败 {remaining} 次将临时受限"
            except Exception:  # 提示失败不影响登录主流程
                hint = ""
            csrf = new_login_csrf()
            return HTMLResponse(
                _login_page(settings, csrf, next_path, message, hint),
                status_code=401,
                headers={"cache-control": "no-store", **login_csrf_cookie(settings, csrf)},
            )

        async with uow:
            await reset_login_throttle(uow.session, ip_hash=ip_key)
        token = _codec(settings).issue(result.user)
        return _redirect(
            _safe_next(form.get("next"), base),
            headers=_codec(settings).cookie_headers(token),
        )

    @router.post(f"{base}/logout", include_in_schema=False)
    async def logout(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:view")
        if isinstance(identity, Response):
            return _redirect(f"{base}/login", headers=_codec(settings).clear_headers())
        form = await request.form()
        if (
            verify_csrf(settings, str(identity.subject), form.get("csrf", ""))
            and identity.is_session
        ):
            async with uow:
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="logout",
                    model="session",
                    object_id=identity.username,
                    changes={"ip": request.client[0] if request.client else ""},
                    trace_id=request.state.get("trace_id"),
                )
        return _redirect(f"{base}/login", headers=_codec(settings).clear_headers())

    # ---------------- 概览 ----------------

    @router.get(base, include_in_schema=False)
    async def overview(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        models = registry.all()
        rows: list[tuple[str, str, str, int]] = []
        async with uow:
            for item in models:
                try:
                    rows.append(
                        (item.slug, item.label, item.table_name, await _count_rows(uow, item.model))
                    )
                except SQLAlchemyError:
                    rows.append((item.slug, item.label, item.table_name, -1))
            users = int(
                (await uow.session.execute(select(func.count()).select_from(AdminUser))).scalar()
                or 0
            )
            audit_total = int(
                (await uow.session.execute(select(func.count()).select_from(AdminAudit))).scalar()
                or 0
            )
            recent = list(
                (
                    await uow.session.execute(
                        select(AdminAudit).order_by(AdminAudit.seq.desc()).limit(8)
                    )
                ).scalars()
            )
            user_names = {
                str(user.id): user.username
                for user in (await uow.session.execute(select(AdminUser))).scalars()
            }

        cards = (
            f"<div class='cards'>"
            f"<div class='card'><div class='k'>已注册模型</div><div class='v'>{len(models)}</div>"
            f"<div class='s'>左侧导航自动生成</div></div>"
            f"<div class='card'><div class='k'>后台账号</div><div class='v'>{users}</div>"
            f"<div class='s'>可登录本后台</div></div>"
            f"<div class='card'><div class='k'>审计记录</div><div class='v'>{audit_total}</div>"
            f"<div class='s'>哈希链防篡改</div></div>"
            f"</div>"
        )

        model_rows = (
            "".join(
                f"<tr><td><a href='{base}/{_esc(slug)}'>{_esc(label)}</a></td>"
                f"<td class='mono'>{_esc(table)}</td><td>{count if count >= 0 else '读取失败'}</td></tr>"
                for slug, label, table, count in rows
            )
            or "<tr><td colspan='3' class='empty'>还没有注册模型</td></tr>"
        )

        audit_rows = (
            "".join(
                f"<tr><td class='mono'>{_esc(entry.created_at.strftime('%m-%d %H:%M:%S') if entry.created_at else '')}</td>"
                f"<td>{_esc(_actor_label(entry.actor_id, user_names))}</td>"
                f"<td>{_esc(entry.action)}</td>"
                f"<td>{_esc(entry.model)}</td><td class='mono'>{_esc(_short(entry.object_id, 24))}</td></tr>"
                for entry in recent
            )
            or "<tr><td colspan='5' class='empty'>暂无记录</td></tr>"
        )

        body = (
            cards + "<div class='panel'><h2>数据模型</h2><div class='table-wrap'><table>"
            "<thead><tr><th>模型</th><th>数据表</th><th>行数</th></tr></thead>"
            f"<tbody>{model_rows}</tbody></table></div></div>"
            + "<div class='panel'><h2>最近操作</h2><div class='table-wrap'><table>"
            "<thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>ID</th></tr></thead>"
            f"<tbody>{audit_rows}</tbody></table></div></div>"
        )
        page = _layout(
            settings,
            registry,
            identity,
            title="概览",
            subtitle=f"{settings.app.env.value} · {settings.admin.path}",
            body=body,
            active="overview",
            notice=request.query_params.get("saved") or "",
        )
        return _html(page)

    # ---------------- 模型数据 ----------------

    @router.get(f"{base}/{{slug}}", include_in_schema=False)
    async def model_list(
        request: Request,
        slug: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        q: Annotated[str | None, Query()] = None,
        sort: Annotated[str | None, Query()] = None,
        dir: Annotated[str, Query()] = "desc",
        offset: Annotated[int, Query(0)] = 0,
        cols: Annotated[str | None, Query()] = None,
        schema: Annotated[int, Query(0)] = 0,
        new: Annotated[int, Query(0)] = 0,
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        if schema:
            return _html(_schema_page(settings, registry, identity, item))
        can_create = (
            item.can_create
            and item.create_form_schema is not None
            and "admin:create" in identity.permissions
        )
        if new:
            if not can_create:
                return _html(
                    _plain_page(
                        "没有权限",
                        "<h2>该模型不允许新增</h2>"
                        f"<p><a href='{base}/{_esc(slug)}'>返回列表</a></p>",
                    ),
                    status=403,
                )
            return _html(_create_page(settings, registry, identity, item))

        all_columns = cols == "all"
        fields = _field_names(item, all_columns=all_columns)
        registered_fields = _field_names(item, all_columns=False)
        columns = {column.name: column for column in _columns(item)}
        limit = page_size
        offset = max(offset, 0)
        direction = "asc" if dir == "asc" else "desc"
        async with uow:
            stmt = _apply_tenant(select(item.model), item.model)
            clause = _search_clause(item, q or "")
            if clause is not None:
                stmt = stmt.where(clause)
            order = _order(item, sort, direction)
            if order is not None:
                stmt = stmt.order_by(order)
            stmt = stmt.limit(limit).offset(offset)
            rows = list((await uow.session.execute(stmt)).scalars())
            total = await _count_rows(uow, item.model)

        has_status = any(column.name == "status" for column in _columns(item))
        can_bulk = has_status and "admin:edit" in identity.permissions
        header = "<th>选择</th>" if can_bulk else ""
        for field in fields:
            column = columns.get(field)
            kind = _esc(column.type) if column is not None else ""
            arrow = (
                " ↓" if sort == field and direction == "desc" else (" ↑" if sort == field else "")
            )
            next_dir = "asc" if sort == field and direction == "desc" else "desc"
            link = f"{base}/{_esc(slug)}?{_page_query(request, sort=field, dir=next_dir, offset=0)}"
            header += (
                f"<th><a href='{link}'>{_esc(field)}{arrow}</a>"
                f"<div class='muted' style='font-weight:400'>{kind}</div></th>"
            )
        header += "<th>操作</th>"

        body_rows = ""
        for row in rows:
            cells = ""
            first = True
            for field in fields:
                value = getattr(row, field, None)
                display = _status_badge(value) if field == "status" else _esc(_short(value, 90))
                if first:
                    pk_value = _pk_value(item, row)
                    cells += (
                        f"<td class='mono'><a href='{base}/{_esc(slug)}/{_esc(pk_value)}'>"
                        f"{display}</a></td>"
                    )
                    first = False
                else:
                    cells += f"<td class='mono'>{display}</td>"
            checkbox = (
                f"<td><input type='checkbox' name='ids' value='{_esc(_pk_value(item, row))}'></td>"
                if can_bulk
                else ""
            )
            row_href = f"{base}/{_esc(slug)}/{_esc(_pk_value(item, row))}"
            action = f"<td><a class='chip' href='{row_href}'>详情</a></td>"
            body_rows += f"<tr data-href='{row_href}'>{checkbox}{cells}{action}</tr>"
        if not body_rows:
            colspan = len(fields) + (1 if can_bulk else 0) + 1
            body_rows = f"<tr><td colspan='{colspan}' class='empty'>没有数据</td></tr>"

        tenant = current_tenant()
        chips = (
            f"<div class='chips'><span class='chip'>表 {_esc(item.table_name)}</span>"
            f"<span class='chip'>共 {total} 行</span>"
            f"<span class='chip'>列 {len(columns)}</span>"
            f"<span class='chip'>命名空间 {_esc(getattr(item.model, '__module_schema__', 'public'))}</span>"
            f"<span class='chip'>租户 {_esc(tenant.slug if tenant else '未启用')}</span></div>"
        )

        export_url = f"{base}/{slug}/export.csv?" + _page_query(
            request, drop=("cols",), **({"cols": "all"} if all_columns else {})
        )
        bulk_form = ""
        if can_bulk:
            bulk_form = (
                f"<form method='post' action='{base}/{_esc(slug)}/bulk' data-bulk='1'>"
                f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
            )
            footer_button = "<button type='submit' class='ghost'>批量禁用</button>"
        else:
            footer_button = ""

        if len(registered_fields) < len(columns):
            if all_columns:
                toggle_href = f"{base}/{_esc(slug)}?{_page_query(request, drop=('cols',))}"
                toggle_label = "仅看注册字段"
            else:
                toggle_href = (
                    f"{base}/{_esc(slug)}?{_page_query(request, drop=('cols',), cols='all')}"
                )
                toggle_label = "显示全部列"
            toggle_chip = f"<a class='chip' href='{toggle_href}'>{toggle_label}</a>"
        else:
            toggle_chip = ""

        create_chip = (
            f"<a class='chip primary' href='{base}/{_esc(slug)}?new=1'>＋ 新增</a>"
            if can_create
            else ""
        )

        toolbar = (
            "<div class='toolbar'>"
            + create_chip
            + f"<form method='get' action='{base}/{_esc(slug)}'>"
            + ("<input type='hidden' name='cols' value='all'>" if all_columns else "")
            + f"<input name='q' value='{_esc(q or '')}' placeholder='搜索'>"
            "<button type='submit' class='ghost'>搜索</button>"
            + (f"<a class='chip' href='{base}/{_esc(slug)}'>清除</a>" if q else "")
            + "</form>"
            f"<a class='chip' href='{base}/{_esc(slug)}?schema=1'>表结构</a>"
            f"<a class='chip' href='{export_url}'>导出 CSV</a>" + toggle_chip + "</div>"
        )

        pager = (
            "<div class='pager'>"
            f"<span>第 {offset // limit + 1} 页 · 每页 {limit}</span>"
            f"<a class='{'disabled' if offset <= 0 else ''}' href='{base}/{_esc(slug)}?"
            f"{_page_query(request, offset=max(offset - limit, 0))}'>上一页</a>"
            f"<a class='{'disabled' if offset + limit >= total else ''}' href='{base}/{_esc(slug)}?"
            f"{_page_query(request, offset=offset + limit)}'>下一页</a>"
            "</div>"
        )

        table = (
            "<div class='table-wrap'><table><thead><tr>"
            f"{header}</tr></thead><tbody>{body_rows}</tbody></table></div>"
        )
        panel = (
            "<div class='panel'>"
            f"{chips}{toolbar}"
            + (
                (bulk_form + table + f"<div class='actions'>{footer_button}</div></form>")
                if can_bulk
                else table
            )
            + pager
            + "</div>"
        )
        page = _layout(
            settings,
            registry,
            identity,
            title=item.label,
            subtitle=f"真实数据 · {item.table_name}",
            body=panel,
            active=slug,
            notice=request.query_params.get("saved") or "",
        )
        return _html(page)

    @router.post(f"{base}/{{slug}}", include_in_schema=False)
    async def create(
        request: Request,
        slug: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:create")
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        create_schema = item.create_form_schema
        if not item.can_create or create_schema is None:
            raise PermissionDenied("该模型不允许后台新增")
        form = await _form(request, identity)

        writable = set(_form_field_names(item, for_create=True))
        payload = {
            key: value
            for key, value in form.items()
            if key != "csrf" and value != "" and key in writable
        }
        try:
            data = create_schema.model_validate(payload)
        except ValidationError as exc:
            message = "；".join(
                f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()
            )
            page = _create_page(settings, registry, identity, item, values=form, error=message)
            return _html(page, status=422)

        values = {
            key: value
            for key, value in data.model_dump(exclude_unset=True).items()
            if key != "tenant_id"
        }
        tenant = current_tenant()
        if tenant is not None and _tenant_scoped(item.model):
            # 与列表/详情同一套租户口径：后台新增必须落在当前请求的租户下
            values["tenant_id"] = tenant.id

        try:
            async with uow:
                row = item.model(**values)
                uow.session.add(row)
                await uow.session.flush()
                pk = _pk_value(item, row)
                after = {key: getattr(row, key, None) for key in values}
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="create",
                    model=slug,
                    object_id=str(pk),
                    changes=diff_changes({}, after),
                    trace_id=request.state.get("trace_id"),
                )
        except (IntegrityError, DataError):
            page = _create_page(
                settings,
                registry,
                identity,
                item,
                values=form,
                error="写入失败：唯一键冲突或必填列缺失，请检查数据库约束",
            )
            return _html(page, status=422)

        return _redirect(f"{base}/{slug}/{quote(str(pk))}?saved=1")

    @router.get(f"{base}/{{slug}}/export.csv", include_in_schema=False)
    async def export_csv(
        request: Request,
        slug: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        cols: Annotated[str | None, Query()] = None,
    ) -> Response:
        identity = await _guard(request, uow, "admin:export")
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        fields = _field_names(item, all_columns=cols == "all")
        async with uow:
            stmt = _apply_tenant(select(item.model), item.model).limit(_MAX_EXPORT)
            rows = list((await uow.session.execute(stmt)).scalars())
        buffer = io.StringIO()
        buffer.write("\ufeff")  # Excel 识别 UTF-8
        writer = csv.writer(buffer)
        writer.writerow(fields)
        for row in rows:
            writer.writerow([_csv_cell(getattr(row, field, "")) for field in fields])
        return Response(
            buffer.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "content-disposition": f'attachment; filename="{slug}.csv"',
                "cache-control": "no-store",
            },
        )

    @router.get(f"{base}/{{slug}}/{{obj_id}}", include_in_schema=False)
    async def detail(
        request: Request,
        slug: str,
        obj_id: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
        error: Annotated[str | None, Query()] = None,
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        parsed_id = _parse_pk(item, obj_id)

        async with uow:
            row = await uow.session.get(item.model, parsed_id)
            if row is None or not _row_in_tenant(row, item.model):
                raise NotFound(f"{slug}/{obj_id} 不存在")
            row_count = await _count_rows(uow, item.model)

        page = _detail_page(
            settings,
            registry,
            identity,
            item,
            row,
            row_count=row_count,
            error=error or "",
            notice="已保存" if request.query_params.get("saved") else "",
        )
        return _html(page)

    @router.post(f"{base}/{{slug}}/{{obj_id}}", include_in_schema=False)
    async def update(
        request: Request,
        slug: str,
        obj_id: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:edit")
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        if not item.can_edit or item.form_schema is None:
            raise PermissionDenied("该模型不允许后台编辑")
        form = await _form(request, identity)
        parsed_id = _parse_pk(item, obj_id)

        writable = set(_form_field_names(item))
        payload = {
            key: value
            for key, value in form.items()
            if key != "csrf" and value != "" and key in writable
        }
        try:
            data = item.form_schema.model_validate(payload)
        except ValidationError as exc:
            async with uow:
                row = await uow.session.get(item.model, parsed_id)
                if row is None or not _row_in_tenant(row, item.model):
                    raise NotFound(f"{slug}/{obj_id} 不存在") from None
            message = "；".join(
                f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()
            )
            page = _detail_page(
                settings, registry, identity, item, row, row_count=0, error=message, notice=""
            )
            return _html(page, status=422)

        async with uow:
            row = await uow.session.get(item.model, parsed_id)
            if row is None or not _row_in_tenant(row, item.model):
                raise NotFound(f"{slug}/{obj_id} 不存在")
            before = {key: getattr(row, key, None) for key in data.model_fields_set}
            for key, value in data.model_dump(exclude_unset=True).items():
                setattr(row, key, value)
            await uow.session.flush()
            after = {key: getattr(row, key, None) for key in data.model_fields_set}
            changes = diff_changes(before, after)
            if changes:
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="update",
                    model=slug,
                    object_id=obj_id,
                    changes=changes,
                    trace_id=request.state.get("trace_id"),
                )
        return _redirect(f"{base}/{slug}/{obj_id}?saved=1")

    @router.post(f"{base}/{{slug}}/bulk", include_in_schema=False)
    async def bulk(
        request: Request,
        slug: str,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:edit")
        if isinstance(identity, Response):
            return identity
        item = registry.get(slug)
        if item is None:
            raise NotFound(f"未注册的后台模型: {slug}")
        form = await request.form_multi()
        if not verify_csrf(settings, str(identity.subject), (form.get("csrf") or [""])[0]):
            raise PermissionDenied("CSRF 校验失败")
        if not any(column.name == "status" for column in _columns(item)):
            return _html(
                _plain_page("不支持批量操作", "<p>该模型没有 status 字段。</p>"),
                status=400,
            )
        ids = []
        for value in form.get("ids", []):
            try:
                ids.append(_parse_pk(item, value))
            except NotFound:
                continue
        if not ids:
            return _redirect(f"{base}/{slug}")
        if len(ids) > 100:
            raise PermissionDenied("单次批量操作不得超过 100 条")

        changed = 0
        async with uow:
            for obj_id in ids:
                row = await uow.session.get(item.model, obj_id)
                if row is None or not _row_in_tenant(row, item.model):
                    continue
                before = getattr(row, "status", None)
                row.status = "disabled"
                await uow.session.flush()
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="bulk_disable",
                    model=slug,
                    object_id=str(obj_id),
                    changes={"status": {"before": before, "after": "disabled"}},
                    trace_id=request.state.get("trace_id"),
                )
                changed += 1
        return _redirect(f"{base}/{slug}?saved={quote(f'已禁用 {changed} 条')}")

    # ---------------- 日志 ----------------

    @router.get(f"{base}/audit", include_in_schema=False)
    async def audit_log(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
        action: Annotated[str | None, Query()] = None,
        model: Annotated[str | None, Query()] = None,
        q: Annotated[str | None, Query()] = None,
        offset: Annotated[int, Query(0)] = 0,
        verify: Annotated[int, Query(0)] = 0,
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        offset = max(offset, 0)
        limit = page_size
        async with uow:
            stmt = select(AdminAudit)
            if action:
                stmt = stmt.where(AdminAudit.action == action)
            if model:
                stmt = stmt.where(AdminAudit.model == model)
            if q:
                stmt = stmt.where(
                    or_(AdminAudit.actor_id.ilike(f"%{q}%"), AdminAudit.object_id.ilike(f"%{q}%"))
                )
            total = int(
                (
                    await uow.session.execute(select(func.count()).select_from(stmt.subquery()))
                ).scalar()
                or 0
            )
            rows = list(
                (
                    await uow.session.execute(
                        stmt.order_by(AdminAudit.seq.desc()).limit(limit).offset(offset)
                    )
                ).scalars()
            )
            chain = await verify_chain(uow.session) if verify else None
            user_names = {
                str(user.id): user.username
                for user in (await uow.session.execute(select(AdminUser))).scalars()
            }

        filters = (
            f"<div class='toolbar'><form method='get' action='{base}/audit'>"
            f"<input name='q' value='{_esc(q or '')}' placeholder='操作人 / 对象 ID'>"
            f"<input name='action' value='{_esc(action or '')}' placeholder='动作' size='10'>"
            f"<input name='model' value='{_esc(model or '')}' placeholder='模型' size='10'>"
            "<button class='ghost'>筛选</button>"
            f"<a class='chip' href='{base}/audit'>全部</a>"
            f"<a class='chip' href='{base}/audit?action=login'>登录</a>"
            f"<a class='chip' href='{base}/audit?action=login_failed'>失败登录</a>"
            "</form>"
            f"<a class='chip' href='{base}/audit?{_page_query(request, verify=1)}'>校验哈希链</a>"
            "</div>"
        )
        chain_html = ""
        if chain is not None:
            detail = (
                f"已校验 {chain.checked} 条，链完整"
                if chain.ok
                else f"第 {chain.checked} 条断链：{chain.reason}"
            )
            chain_html = f"<div class='notice {'ok' if chain.ok else 'err'}'>哈希链校验：{_esc(detail)}</div>"
        body_rows = (
            "".join(
                f"<tr><td class='mono'>{entry.seq}</td>"
                f"<td class='mono'>{_esc(entry.created_at.strftime('%Y-%m-%d %H:%M:%S') if entry.created_at else '')}</td>"
                f"<td>{_esc(_actor_label(entry.actor_id, user_names))}</td>"
                f"<td>{_status_badge(entry.action)}</td>"
                f"<td>{_esc(entry.model)}</td><td class='mono'>{_esc(_short(entry.object_id, 22))}</td>"
                f"<td class='mono'>{_esc(_short(entry.changes, 150))}</td></tr>"
                for entry in rows
            )
            or "<tr><td colspan='7' class='empty'>没有日志</td></tr>"
        )
        pager = (
            "<div class='pager'>"
            f"<span>第 {offset // limit + 1} 页 · 共 {total} 条</span>"
            f"<a class='{'disabled' if offset <= 0 else ''}' href='{base}/audit?{_page_query(request, offset=max(offset - limit, 0))}'>上一页</a>"
            f"<a class='{'disabled' if offset + limit >= total else ''}' href='{base}/audit?{_page_query(request, offset=offset + limit)}'>下一页</a>"
            "</div>"
        )
        body = (
            chain_html + f"<div class='panel'>{filters}<div class='table-wrap'><table>"
            "<thead><tr><th>#</th><th>时间</th><th>操作人</th><th>动作</th><th>模型</th><th>对象</th><th>变更</th></tr></thead>"
            f"<tbody>{body_rows}</tbody></table></div>{pager}</div>"
        )
        page = _layout(
            settings,
            registry,
            identity,
            title="操作日志",
            subtitle="登录、编辑、批量操作全部留痕",
            body=body,
            active="audit",
        )
        return _html(page)

    @router.get(f"{base}/logs", include_in_schema=False)
    async def system_logs(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
        file: Annotated[str | None, Query()] = None,
    ) -> Response:
        identity = await _guard(request, uow, "admin:manage")
        if isinstance(identity, Response):
            return identity
        obs = settings.observability
        name = file if file in _LOG_FILES else "app.log"
        lines: list[str] = []
        if not obs.log_to_file:
            hint = "当前未开启落盘日志（observability.log_to_file=false）。"
        else:
            hint = ""
            path = Path(obs.log_dir) / name
            try:
                lines = await asyncio.to_thread(_tail_log, Path(obs.log_dir), name, 300)
            except OSError:
                hint = f"日志文件暂不可读：{path}"
        tabs = "".join(
            f"<a class='chip' href='{base}/logs?file={item}'>{_esc(item)}</a>"
            for item in _LOG_FILES
        )
        content = (
            f"<div class='toolbar'>{tabs}</div>"
            + (f"<div class='notice info'>{_esc(hint)}</div>" if hint else "")
            + f"<pre class='log'>{_esc(''.join(lines) if lines else '（空）')}</pre>"
        )
        page = _layout(
            settings,
            registry,
            identity,
            title="系统日志",
            subtitle=f"{obs.log_dir}/{name} · 最近 300 行",
            body=f"<div class='panel'>{content}</div>",
            active="logs",
        )
        return _html(page)

    # ---------------- 监控 ----------------

    @router.get(f"{base}/monitor", include_in_schema=False)
    async def monitor(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        from swiftapi.core.observability import metrics as metrics_module

        start = time.perf_counter()
        db_ok, db_error = True, ""
        try:
            async with uow:
                await uow.session.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            db_ok, db_error = False, str(exc)
        db_ms = round((time.perf_counter() - start) * 1000, 2)

        checks: list[Any] = []
        if health is not None:
            try:
                checks = list(await health.run(use_cache=False))
            except Exception:  # pragma: no cover - 探针自身异常不影响页面
                checks = []
        snap = metrics_module.snapshot()

        check_rows = (
            "".join(
                f"<tr><td>{_esc(check.name)}</td>"
                f"<td>{'<span class="badge ok">正常</span>' if check.healthy else '<span class="badge bad">异常</span>'}</td>"
                f"<td class='mono'>{check.latency_ms} ms</td>"
                f"<td class='mono'>{_esc(check.detail or '')}</td></tr>"
                for check in checks
            )
            or "<tr><td colspan='4' class='empty'>未注册健康检查</td></tr>"
        )

        status_rows = (
            "".join(
                f"<tr><td class='mono'>{_esc(status)}</td><td>{count}</td></tr>"
                for status, count in dict(snap["by_status"]).items()
            )
            or "<tr><td colspan='2' class='empty'>还没有请求</td></tr>"
        )

        route_rows = (
            "".join(
                f"<tr><td class='mono'>{_esc(route)}</td><td>{count}</td></tr>"
                for route, count in snap["top_routes"]
            )
            or "<tr><td colspan='2' class='empty'>还没有请求</td></tr>"
        )

        async with uow:
            user_total = int(
                (await uow.session.execute(select(func.count()).select_from(AdminUser))).scalar()
                or 0
            )
            audit_total = int(
                (await uow.session.execute(select(func.count()).select_from(AdminAudit))).scalar()
                or 0
            )

        cards = (
            "<div class='cards'>"
            f"<div class='card'><div class='k'>运行时长</div><div class='v'>{_uptime(snap['uptime_s'])}</div>"
            f"<div class='s'>进程内计时</div></div>"
            f"<div class='card'><div class='k'>请求总数</div><div class='v'>{snap['requests_total']}</div>"
            f"<div class='s'>5xx {snap['errors_total']} · 平均 {snap['avg_latency_ms']} ms</div></div>"
            f"<div class='card'><div class='k'>活跃请求</div><div class='v'>{snap['active_requests']}</div>"
            f"<div class='s'>当前在飞</div></div>"
            f"<div class='card'><div class='k'>数据库</div>"
            f"<div class='v'>{'正常' if db_ok else '异常'}</div>"
            f"<div class='s'>{settings.database.dialect} · {db_ms} ms</div></div>"
            f"</div>"
        )
        body = (
            cards
            + (
                f"<div class='notice err'>数据库检查失败：{_esc(db_error)}</div>"
                if db_error
                else ""
            )
            + "<div class='panel'><h2>健康检查</h2><div class='table-wrap'><table>"
            "<thead><tr><th>检查项</th><th>状态</th><th>耗时</th><th>详情</th></tr></thead>"
            f"<tbody>{check_rows}</tbody></table></div></div>"
            + "<div class='panel'><h2>请求分布</h2><div class='form-grid'>"
            "<div><h3>按状态码</h3><div class='table-wrap'><table>"
            f"<thead><tr><th>status</th><th>次数</th></tr></thead><tbody>{status_rows}</tbody></table></div></div>"
            "<div><h3>Top 路由</h3><div class='table-wrap'><table>"
            f"<thead><tr><th>route</th><th>次数</th></tr></thead><tbody>{route_rows}</tbody></table></div></div>"
            "</div></div>" + "<div class='panel'><h2>后台数据</h2><div class='chips'>"
            f"<span class='chip'>账号 {user_total}</span><span class='chip'>审计 {audit_total}</span>"
            f"<span class='chip'>模型 {len(registry.all())}</span>"
            f"<span class='chip'>租户 {'开启' if settings.tenant.enabled else '关闭'}</span>"
            f"<span class='chip'>env {_esc(settings.app.env.value)}</span></div></div>"
        )
        page = _layout(
            settings,
            registry,
            identity,
            title="监控",
            subtitle="健康检查 / 指标 / 数据库",
            body=body,
            active="monitor",
        )
        return _html(page)

    # ---------------- 自身口令 ----------------

    @router.get(f"{base}/password", include_in_schema=False)
    async def password_form(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
        error: Annotated[str | None, Query()] = None,
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        if not identity.is_session:
            raise PermissionDenied("API Token 不能在此修改口令")
        page = _password_page(settings, registry, identity, error=error or "")
        return _html(page)

    @router.post(f"{base}/password", include_in_schema=False)
    async def password_change(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow)
        if isinstance(identity, Response):
            return identity
        if not identity.is_session:
            raise PermissionDenied("API Token 不能在此修改口令")
        form = await _form(request, identity)
        current = form.get("current_password", "")
        new_password = form.get("new_password", "")
        async with uow:
            user = await uow.session.get(AdminUser, identity.subject)
            if user is None:
                raise Unauthenticated("会话已失效")
            if not verify_password(current, user.password_hash):
                return _redirect(f"{base}/password?{urlencode({'error': '当前口令不正确'})}")
            try:
                await set_password(uow.session, user, new_password)
            except ValueError as exc:
                return _redirect(f"{base}/password?{urlencode({'error': str(exc)})}")
            await record(
                uow.session,
                actor_id=str(identity.subject),
                action="change_password",
                model="admin_user",
                object_id=user.username,
                changes={"password": "changed"},
                trace_id=request.state.get("trace_id"),
            )
        return _redirect(f"{base}/login", headers=_codec(settings).clear_headers())

    # ---------------- 账号 ----------------

    @router.get(f"{base}/accounts", include_in_schema=False)
    async def accounts(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
        error: Annotated[str | None, Query()] = None,
        notice: Annotated[str | None, Query()] = None,
    ) -> Response:
        identity = await _guard(request, uow, "admin:manage")
        if isinstance(identity, Response):
            return identity
        async with uow:
            users = list(
                (
                    await uow.session.execute(
                        select(AdminUser).order_by(AdminUser.created_at.desc())
                    )
                ).scalars()
            )
        page = _accounts_page(
            settings, registry, identity, users, error=error or "", notice=notice or ""
        )
        return _html(page)

    @router.post(f"{base}/accounts", include_in_schema=False)
    async def accounts_create(
        request: Request,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:manage")
        if isinstance(identity, Response):
            return identity
        form = await _form(request, identity)
        username = form.get("username", "")
        password = form.get("password", "")
        role = form.get("role", AdminRole.ADMIN.value)
        tenant_slug = form.get("tenant_slug") or None
        try:
            async with uow:
                user = await create_user(
                    uow.session,
                    username=username,
                    password=password,
                    role=AdminRole(role),
                    tenant_slug=tenant_slug,
                )
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="create",
                    model="admin_user",
                    object_id=user.username,
                    changes={"role": user.role, "tenant_slug": user.tenant_slug},
                    trace_id=request.state.get("trace_id"),
                )
        except (ValueError, TypeError) as exc:
            return _redirect(f"{base}/accounts?{urlencode({'error': str(exc)})}")
        return _redirect(f"{base}/accounts?{urlencode({'notice': f'已创建账号 {username}'})}")

    @router.post(f"{base}/accounts/{{user_id}}/status", include_in_schema=False)
    async def accounts_toggle(
        request: Request,
        user_id: UUID,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:manage")
        if isinstance(identity, Response):
            return identity
        form = await _form(request, identity)
        action = form.get("action", "disable")
        if user_id == identity.subject:
            return _redirect(f"{base}/accounts?{urlencode({'error': '不能停用当前登录账号'})}")
        async with uow:
            user = await uow.session.get(AdminUser, user_id)
            if user is None:
                raise NotFound("账号不存在")
            target = AdminStatus.DISABLED.value if action == "disable" else AdminStatus.ACTIVE.value
            if target == AdminStatus.DISABLED.value:
                active_admins = int(
                    (
                        await uow.session.execute(
                            select(func.count())
                            .select_from(AdminUser)
                            .where(AdminUser.role == AdminRole.ADMIN.value)
                            .where(AdminUser.status == AdminStatus.ACTIVE.value)
                        )
                    ).scalar()
                    or 0
                )
                if user.role == AdminRole.ADMIN.value and active_admins <= 1:
                    return _redirect(
                        f"{base}/accounts?{urlencode({'error': '至少保留一个启用的管理员'})}"
                    )
            before = user.status
            user.status = target
            if target == AdminStatus.DISABLED.value:
                user.session_epoch = int(user.session_epoch or 0) + 1
            await uow.session.flush()
            await record(
                uow.session,
                actor_id=str(identity.subject),
                action="disable" if target == AdminStatus.DISABLED.value else "enable",
                model="admin_user",
                object_id=user.username,
                changes={"status": {"before": before, "after": target}},
                trace_id=request.state.get("trace_id"),
            )
        return _redirect(f"{base}/accounts?{urlencode({'notice': '已更新账号状态'})}")

    @router.post(f"{base}/accounts/{{user_id}}/password", include_in_schema=False)
    async def accounts_password(
        request: Request,
        user_id: UUID,
        uow: Annotated[UnitOfWork, Depends("uow")],
    ) -> Response:
        identity = await _guard(request, uow, "admin:manage")
        if isinstance(identity, Response):
            return identity
        form = await _form(request, identity)
        password = form.get("password", "")
        try:
            async with uow:
                user = await uow.session.get(AdminUser, user_id)
                if user is None:
                    raise NotFound("账号不存在")
                await set_password(uow.session, user, password)
                await record(
                    uow.session,
                    actor_id=str(identity.subject),
                    action="reset_password",
                    model="admin_user",
                    object_id=user.username,
                    changes={"password": "changed"},
                    trace_id=request.state.get("trace_id"),
                )
        except ValueError as exc:
            return _redirect(f"{base}/accounts?{urlencode({'error': str(exc)})}")
        return _redirect(f"{base}/accounts?{urlencode({'notice': '口令已重置'})}")

    return router


# ======================================================================
# 页面片段
# ======================================================================


def _codec(settings: Settings) -> Any:
    from swiftapi.core.admin.session import AdminSessionCodec

    return AdminSessionCodec(settings)


def _tail_log(base: Path, name: str, limit: int) -> list[str]:
    """只允许读固定文件名，且必须落在 log_dir 内（防路径穿越）。"""
    base_dir = base.resolve()
    path = (base_dir / name).resolve()
    if path.parent != base_dir:
        raise OSError("非法日志路径")
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return list(deque(handle, maxlen=limit))


def _uptime(seconds: float) -> str:
    total = int(float(seconds))
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _csv_cell(value: object) -> object:
    """中和 CSV 公式注入：以 = + - @ 开头的单元格加前缀单引号。"""
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def _actor_label(actor_id: str, users: dict[str, str]) -> str:
    name = users.get(actor_id)
    return f"{name} ({actor_id[:8]})" if name else actor_id


def _column_default(column: Any) -> str:
    default = getattr(column, "default", None)
    if default is None:
        return "—"
    arg = getattr(default, "arg", None)
    if callable(arg):
        return "应用生成"
    if arg is None:
        return "—"
    text_value = str(arg)
    return "now()" if text_value.startswith("now") else text_value


def _schema_panel(item: AdminModel) -> str:
    columns = _columns(item)
    rows = "".join(
        f"<tr><td class='mono'>{_esc(column.name)}</td><td class='mono'>{_esc(column.type)}</td>"
        f"<td>{'是' if column.primary_key else '否'}</td>"
        f"<td>{'是' if column.nullable else '否'}</td>"
        f"<td class='mono'>{_esc(_column_default(column))}</td></tr>"
        for column in columns
    )
    fks = [
        (column.name, foreign_key.target_fullname)
        for column in columns
        for foreign_key in column.foreign_keys
    ]
    fk_html = (
        "<h3>外键关联</h3><ul>"
        + "".join(f"<li class='mono'>{_esc(name)} → {_esc(target)}</li>" for name, target in fks)
        + "</ul>"
        if fks
        else "<p class='muted'>没有外键约束。</p>"
    )
    return (
        f"<div class='chips'><span class='chip'>物理表 {_esc(item.table_name)}</span>"
        f"<span class='chip'>命名空间 {_esc(getattr(item.model, '__module_schema__', 'public'))}</span>"
        f"<span class='chip'>列 {len(columns)}</span></div>"
        "<div class='panel'><h2>列定义</h2><div class='table-wrap'><table>"
        "<thead><tr><th>列</th><th>类型</th><th>主键</th><th>可空</th><th>默认值</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>{fk_html}</div>"
    )


def _schema_page(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    item: AdminModel,
) -> str:
    base = settings.admin.path
    body = (
        f"<div class='actions' style='margin-top:0'>"
        f"<a class='chip' href='{base}/{_esc(item.slug)}'>← 返回数据</a></div>"
        + _schema_panel(item)
    )
    return _layout(
        settings,
        registry,
        identity,
        title=f"{item.label} · 表结构",
        subtitle=item.table_name,
        body=body,
        active=item.slug,
    )


def _create_page(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    item: AdminModel,
    *,
    values: dict[str, str] | None = None,
    error: str = "",
) -> str:
    """新增记录：字段白名单来自 `create_schema`（或回退的 `form_schema`）。"""
    base = settings.admin.path
    names = _form_field_names(item, for_create=True)
    inputs = _form_inputs(item, dict(values or {}), names, for_create=True)
    if names:
        form_body = (
            f"<form method='post' action='{base}/{_esc(item.slug)}'>"
            f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
            f"<div class='form-grid'>{inputs}</div>"
            "<div class='actions'><button type='submit'>创建</button>"
            f"<a class='chip' href='{base}/{_esc(item.slug)}'>取消</a></div></form>"
        )
    else:
        form_body = (
            "<p class='muted'>该模型没有可创建字段（`create_schema` / `form_schema` 为空或只包含主键）。</p>"
            f"<div class='actions'><a class='chip' href='{base}/{_esc(item.slug)}'>返回列表</a></div>"
        )
    body = (
        f"<div class='actions' style='margin-top:0'>"
        f"<a class='chip' href='{base}/{_esc(item.slug)}'>← 返回列表</a>"
        f"<span class='chip'>表 {_esc(item.table_name)}</span>"
        f"<span class='chip'>可填字段 {len(names)}</span></div>"
        "<div class='panel'><h2>新增记录</h2>"
        + (f"<div class='notice err'>{_esc(error)}</div>" if error else "")
        + form_body
        + "<p class='muted'>字段白名单来自该模型注册的 `create_schema`（未配置时用 `form_schema`）；"
        "主键（自增/UUID 默认值）、租户列与时间戳由框架负责。</p></div>"
    )
    return _layout(
        settings,
        registry,
        identity,
        title=f"{item.label} · 新增",
        subtitle=item.table_name,
        body=body,
        active=item.slug,
    )


def _detail_page(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    item: AdminModel,
    row: Any,
    *,
    row_count: int,
    error: str = "",
    notice: str = "",
) -> str:
    base = settings.admin.path
    obj_id = _pk_value(item, row)
    columns = _columns(item)

    field_names = _form_field_names(item)
    inputs = _form_inputs(
        item, {name: getattr(row, name, None) for name in field_names}, field_names
    )
    edit_form = ""
    if field_names and item.can_edit and "admin:edit" in identity.permissions:
        edit_form = (
            "<div class='panel'><h2>编辑</h2>"
            + (f"<div class='notice err'>{_esc(error)}</div>" if error else "")
            + f"<form method='post' action='{base}/{_esc(item.slug)}/{_esc(obj_id)}'>"
            f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
            f"<div class='form-grid'>{inputs}</div>"
            "<div class='actions'><button type='submit'>保存</button>"
            f"<a class='chip' href='{base}/{_esc(item.slug)}'>返回列表</a></div></form></div>"
        )

    facts = "".join(
        f"<tr><td class='mono'>{_esc(column.name)}</td><td class='mono'>{_esc(column.type)}</td>"
        f"<td>{'是' if column.primary_key else '否'}</td><td>{'是' if column.nullable else '否'}</td>"
        f"<td class='mono'>{_esc(_column_default(column))}</td></tr>"
        for column in columns
    )
    values = "".join(
        f"<tr><td class='mono'>{_esc(column.name)}</td>"
        f"<td class='mono'>{_esc(_short(getattr(row, column.name, None), 300))}</td></tr>"
        for column in columns
    )
    fks = [
        (column.name, foreign_key.target_fullname)
        for column in columns
        for foreign_key in column.foreign_keys
    ]
    fk_html = (
        "<h3>外键关联</h3><ul>"
        + "".join(f"<li class='mono'>{_esc(name)} → {_esc(target)}</li>" for name, target in fks)
        + "</ul>"
        if fks
        else ""
    )
    body = (
        f"<div class='actions' style='margin-top:0'><a class='chip' href='{base}/{_esc(item.slug)}'>← 返回列表</a>"
        f"<span class='chip'>表 {_esc(item.table_name)}</span>"
        f"<span class='chip'>共 {row_count} 行</span>"
        f"<span class='chip'>列 {len(columns)}</span></div>"
        + edit_form
        + "<div class='panel'><h2>当前记录</h2><div class='table-wrap'><table>"
        "<thead><tr><th>字段</th><th>值</th></tr></thead>"
        f"<tbody>{values}</tbody></table></div></div>" + "<div class='panel'><h2>表结构</h2>"
        f"<p class='muted'>物理表 <span class='mono'>{_esc(item.table_name)}</span> · 命名空间 "
        f"<span class='mono'>{_esc(getattr(item.model, '__module_schema__', 'public'))}</span></p>"
        "<div class='table-wrap'><table>"
        "<thead><tr><th>列</th><th>类型</th><th>主键</th><th>可空</th><th>默认值</th></tr></thead>"
        f"<tbody>{facts}</tbody></table></div>{fk_html}</div>"
    )
    return _layout(
        settings,
        registry,
        identity,
        title=f"{item.label} · {obj_id}",
        subtitle=item.table_name,
        body=body,
        active=item.slug,
        notice=notice,
    )


def _password_page(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    *,
    error: str = "",
) -> str:
    base = settings.admin.path
    body = (
        (f"<div class='notice err'>{_esc(error)}</div>" if error else "")
        + "<div class='panel'><h2>修改我的口令</h2>"
        f"<form method='post' action='{base}/password'>"
        f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
        "<div class='form-grid'>"
        "<div class='field'><label for='current_password'>当前口令</label>"
        "<input id='current_password' name='current_password' type='password' required></div>"
        "<div class='field'><label for='new_password'>新口令（至少 8 位）</label>"
        "<input id='new_password' name='new_password' type='password' required></div>"
        "</div><div class='actions'><button type='submit'>保存并重新登录</button></div></form>"
        "<p class='muted'>修改后所有已签发的会话立即失效。</p></div>"
    )
    return _layout(
        settings,
        registry,
        identity,
        title="修改口令",
        subtitle=identity.username,
        body=body,
        active="password",
    )


def _accounts_page(
    settings: Settings,
    registry: AdminRegistry,
    identity: AdminIdentity,
    users: list[AdminUser],
    *,
    error: str = "",
    notice: str = "",
) -> str:
    base = settings.admin.path
    role_options = "".join(
        f"<option value='{role.value}'>{role.label}</option>" for role in AdminRole
    )
    rows = ""
    for user in users:
        locked = user.is_locked()
        status = "locked" if locked else user.status
        rows += (
            f"<tr><td>{_esc(user.username)}</td>"
            f"<td>{_esc(_role_label(user.role))}</td>"
            f"<td>{_status_badge(status)}</td>"
            f"<td class='mono'>{_esc(user.tenant_slug or '—')}</td>"
            f"<td class='mono'>{_esc(user.last_login_at.strftime('%Y-%m-%d %H:%M') if user.last_login_at else '—')}</td>"
            f"<td>{user.failed_attempts}</td>"
            "<td><div class='actions' style='margin:0'>"
            f"<form class='inline' method='post' action='{base}/accounts/{user.id}/status'>"
            f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
            f"<input type='hidden' name='action' value='{'enable' if user.status == 'disabled' else 'disable'}'>"
            f"<button class='ghost' type='submit'>{'启用' if user.status == 'disabled' else '停用'}</button></form>"
            f"<form class='inline' method='post' action='{base}/accounts/{user.id}/password'>"
            f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
            "<input name='password' type='password' placeholder='新口令' size='10'>"
            "<button class='ghost' type='submit'>重置口令</button></form>"
            "</div></td></tr>"
        )
    rows = rows or "<tr><td colspan='7' class='empty'>还没有账号</td></tr>"

    body = (
        (f"<div class='notice err'>{_esc(error)}</div>" if error else "")
        + (f"<div class='notice ok'>{_esc(notice)}</div>" if notice else "")
        + "<div class='panel'><h2>账号列表</h2><div class='table-wrap'><table>"
        "<thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>租户</th><th>最近登录</th><th>失败次数</th><th>操作</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div></div>" + "<div class='panel'><h2>新建账号</h2>"
        f"<form method='post' action='{base}/accounts'>"
        f"<input type='hidden' name='csrf' value='{issue_csrf(settings, str(identity.subject))}'>"
        "<div class='form-grid'>"
        "<div class='field'><label for='username'>用户名</label><input id='username' name='username' required></div>"
        "<div class='field'><label for='password'>口令（至少 8 位）</label>"
        "<input id='password' name='password' type='password' required></div>"
        f"<div class='field'><label for='role'>角色</label><select id='role' name='role'>{role_options}</select></div>"
        "<div class='field'><label for='tenant_slug'>租户 slug（可空）</label>"
        "<input id='tenant_slug' name='tenant_slug' placeholder='acme'></div>"
        "</div><div class='actions'><button type='submit'>创建账号</button></div></form></div>"
    )
    return _layout(
        settings,
        registry,
        identity,
        title="账号",
        subtitle="后台登录账号与角色",
        body=body,
        active="accounts",
    )


__all__ = ["AdminIdentity", "build_admin_router"]
