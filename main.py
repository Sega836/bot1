#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ЖУК-БОТ  v3.2
=============
Полная совместимость со старыми базами данных (Users.csv, Sulki.csv, ex.csv,
analytics.csv, bugs_list.json, mapping.json). При первом запуске бот сам
досоздаёт недостающие файлы и колонки, ничего не удаляя.

ЧТО НОВОГО
----------
1) В каждом сообщении аналитики внизу выводится список других аналитических команд.
2) Исправлен подсчёт рефералов: бот теперь реально пишет их в Sulki.csv
   (раньше файл не заполнялся, поэтому /stats показывал 0), плюс показываются
   старые реф-события из журнала ex.csv. Добавлена защита от накрутки: за одного
   приглашённого награда даётся один раз.
3) Новые команды аналитики: /hours, /starts, /funnel, /retention, /cmdstats,
   /chats, /topgroups, /promos, /events (+ улучшены /stats, /groups, /globaltop).
4) Все новые метрики попадают в файл полной аналитики (/fullreport).
5) Все данные пишутся на старые пути (DATA_DIR), формат CSV сохранён.
6) /game КОЛИЧЕСТВО КОД — розыгрыш создаётся сразу, без задержки. Бот не пишет
   в канал: он только спрашивает кнопками, разослать ли по чатам рекламу о том,
   что в канале есть промокод. Участие: /promo КОД в личке с ботом -> карточка
   жука приходит в группу, где игрок играл последним.
7) /spin — 1 раз в 12 часов на группу, шанс 15% сбросить кулдаун всей группы.
8) Редкости карточек: 4 вида (Нищий 40%, Обычный 30%, Мажор 20%, Блатной 10%).
   Шансы следующей карточки зависят от редкости прошлой (таблица в RARITY_MODIFIERS).
   Узнать свои шансы: /shans. Редкость показывается в сообщении с карточкой под
   названием жука. Старые карточки из прежних баз считаются редкостью «Нищий».
9) Профиль (/profile) показывает счётчики по каждой редкости и 10 последних карт.
10) Если в группе не играли больше 4 дней, бот присылает случайную «оброненную»
    карту с кнопкой «Забрать карту» (файл loot.csv, настройка LOOT_INACTIVITY_DAYS).

УСТАНОВКА
---------
    pip install "python-telegram-bot>=20" pandas requests
Запуск:
    BOT_TOKEN=... python zuuk_bot.py
"""

import io
import os
import re
import csv
import json
import math
import html
import random
import asyncio
import logging
import zipfile
import urllib.parse
from datetime import datetime, timedelta, date
from collections import OrderedDict

import pandas as pd
import requests

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    filters,
)

try:  # PTB >= 20
    from telegram import BotCommandScopeChat
except Exception:  # pragma: no cover
    BotCommandScopeChat = None


# =====================================================================================
#                                   КОНФИГУРАЦИЯ
# =====================================================================================

BOT_TOKEN = os.environ.get("BOT_TOKEN")
YANDEX_TOKEN = "y0__wgBELWr7MIHGNuWAyCsvq7BGTDq4puDCH-DErd6M12ptPH6G-hTU0f8qayp"
ADMIN_ID = int(os.environ.get("ADMIN_ID", 6597229121))

DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except PermissionError:
    DATA_DIR = "data"
    os.makedirs(DATA_DIR, exist_ok=True)

BUGS_ARCHIVE_PATH = "Bugs.zip"
LOCAL_IMAGE_DIR = os.path.join(DATA_DIR, "bug_images")

USERS_FILE = os.path.join(DATA_DIR, "Users.csv")
SULKI_FILE = os.path.join(DATA_DIR, "Sulki.csv")
EX_FILE = os.path.join(DATA_DIR, "ex.csv")
BUGS_LIST_FILE = os.path.join(DATA_DIR, "bugs_list.json")
ANALYTICS_FILE = os.path.join(DATA_DIR, "analytics.csv")
MAPPING_FILE = os.path.join(DATA_DIR, "mapping.json")

# --- новые файлы (создаются автоматически, старые базы не трогают) ---
CHATS_FILE = os.path.join(DATA_DIR, "chats.csv")            # реестр групп: когда добавлена и т.п.
PROMOS_FILE = os.path.join(DATA_DIR, "promos.csv")          # розыгрыши /game
CLAIMS_FILE = os.path.join(DATA_DIR, "promo_claims.csv")    # кто активировал промокод
SPINS_FILE = os.path.join(DATA_DIR, "spins.csv")            # /spin по группам
DROPS_FILE = os.path.join(DATA_DIR, "drops.csv")            # история выпадений (жук + редкость)
LOOT_FILE = os.path.join(DATA_DIR, "loot.csv")              # карты, оброненные в неактивных группах

REPORT_FILE = os.path.join(DATA_DIR, "full_analytics_report.txt")

COOLDOWN_HOURS = 12                 # кулдаун /bugs
SPIN_COOLDOWN_HOURS = 12            # /spin: 1 раз в 12 часов на группу
SPIN_RESET_CHANCE = 0.15            # 15% шанс сбросить кулдаун всей группы

# --- редкости жуков ---
RARITIES = ("Нищий", "Обычный", "Мажор", "Блатной")
RARITY_EMOJI = {"Нищий": "🥉", "Обычный": "🥈", "Мажор": "🥇", "Блатной": "💎"}
RARITY_BASE = {"Нищий": 40, "Обычный": 30, "Мажор": 20, "Блатной": 10}
# строка = редкость выпавшей карточки, столбец = редкость следующей карточки
RARITY_MODIFIERS = {
    "Нищий":   {"Нищий": -4, "Обычный": 3,  "Мажор": 0,  "Блатной": 1},
    "Обычный": {"Нищий": 1,  "Обычный": -2, "Мажор": 2,  "Блатной": -1},
    "Мажор":   {"Нищий": 0,  "Обычный": 0,  "Мажор": -1, "Блатной": 1},
    "Блатной": {"Нищий": 3,  "Обычный": -1, "Мажор": -1, "Блатной": -1},
}

# --- оброненные карты в «мёртвых» группах ---
LOOT_INACTIVITY_DAYS = int(os.environ.get("LOOT_INACTIVITY_DAYS", "4"))
LOOT_CHECK_INTERVAL = int(os.environ.get("LOOT_CHECK_INTERVAL", "300"))  # сек

PROMO_WORKER_INTERVAL = 5           # как часто проверяем запросы на рассылку (сек)
CHANNEL_URL = os.environ.get("CHANNEL_URL", "https://t.me/zuukbotchanel")
CHANNEL_TITLE = os.environ.get("CHANNEL_TITLE", "@zuukbotchanel")

MAX_TG_TEXT = 3800

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("zuuk_bot")


# =====================================================================================
#                              МЕЛКИЕ УТИЛИТЫ
# =====================================================================================

def _now() -> datetime:
    return datetime.now()


def _now_iso() -> str:
    return _now().isoformat()


def parse_dt(value):
    """Аккуратно превращает что угодно (строку, Timestamp, NaN) в datetime или None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, pd.Timestamp):
        try:
            return value.to_pydatetime()
        except Exception:
            return None
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none", "nat", "null"):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        pass
    try:
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return None
        return dt.to_pydatetime().replace(tzinfo=None)
    except Exception:
        return None


def _num(value, default=0):
    try:
        if value is None:
            return default
        if isinstance(value, float) and math.isnan(value):
            return default
        s = str(value).strip()
        if not s or s.lower() in ("nan", "none", ""):
            return default
        return int(float(s))
    except Exception:
        return default


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def fmt_id(value) -> str:
    """ID для текста: пустые/NA значения не должны попадать в сообщение."""
    n = _num(value, None)
    return "—" if n is None else str(n)


def fmt_dt(value, fmt="%d.%m.%Y %H:%M") -> str:
    dt = parse_dt(value)
    return dt.strftime(fmt) if dt else "—"


_TAG_RE = re.compile(r"</?([a-zA-Z][\w-]*)[^>]*>")


def balance_html(text: str) -> str:
    """Закрывает незакрытые теги и убирает обрезанный тег в конце.

    Нужно после обрезки/разрезания сообщений: Telegram отклоняет сообщение
    с несбалансированным HTML («can't parse entities»).
    """
    if not text:
        return text
    text = re.sub(r"<[^<>]*$", "", text)
    out, stack, pos = [], [], 0
    for m in _TAG_RE.finditer(text):
        out.append(text[pos:m.start()])
        tag = m.group(0)
        name = m.group(1).lower()
        if tag.startswith("</"):
            if stack and stack[-1] == name:
                stack.pop()
                out.append(tag)
        elif tag.endswith("/>"):
            out.append(tag)
        else:
            stack.append(name)
            out.append(tag)
        pos = m.end()
    out.append(text[pos:])
    for name in reversed(stack):
        out.append(f"</{name}>")
    return "".join(out)


def split_text(text: str, limit: int = MAX_TG_TEXT):
    """Режет длинный текст по строкам (и слишком длинные строки — по символам)."""
    parts, cur = [], ""
    for raw_line in str(text).split("\n"):
        line = raw_line
        while len(line) > limit:
            if cur:
                parts.append(cur.rstrip("\n"))
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit and cur:
            parts.append(cur.rstrip("\n"))
            cur = ""
        cur += line + "\n"
    if cur.strip():
        parts.append(cur.rstrip("\n"))
    return parts or [""]


def collection_total(raw) -> int:
    """Сумма жуков из collection_json (устойчиво к мусору и NaN)."""
    if raw is None:
        return 0
    if isinstance(raw, dict):
        data = raw
    else:
        s = str(raw).strip()
        if not s or s.lower() in ("nan", "none", "null", "{}"):
            return 0
        try:
            data = json.loads(s)
        except Exception:
            return 0
    if not isinstance(data, dict):
        return 0
    total = 0
    for v in data.values():
        try:
            total += int(v)
        except Exception:
            continue
    return total


def collection_dict(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    s = str(raw).strip() if raw is not None else ""
    if not s or s.lower() in ("nan", "none", "null", "{}"):
        return {}
    try:
        data = json.loads(s)
        return dict(data) if isinstance(data, dict) else {}
    except Exception:
        return {}


# =====================================================================================
#                                   РЕДКОСТИ
# =====================================================================================

def normalize_rarity(value) -> str:
    s = str(value or "").strip()
    for r in RARITIES:
        if r.lower() == s.lower():
            return r
    return ""


def parse_rarity_counts(raw) -> dict:
    """Возвращает счётчики по всем 4 редкостям (отсутствующие = 0)."""
    counts = {r: 0 for r in RARITIES}
    if isinstance(raw, dict):
        data = raw
    else:
        s = str(raw).strip() if raw is not None else ""
        if not s or s.lower() in ("nan", "none", "null", "{}"):
            return counts
        try:
            data = json.loads(s)
        except Exception:
            return counts
    if not isinstance(data, dict):
        return counts
    for k, v in data.items():
        r = normalize_rarity(k)
        if not r:
            continue
        try:
            counts[r] += int(v)
        except Exception:
            pass
    return counts


def rarity_chances(last_rarity=None) -> dict:
    """Шансы следующей карточки. Модификаторы зависят от редкости прошлой."""
    probs = {r: int(RARITY_BASE[r]) for r in RARITIES}
    last = normalize_rarity(last_rarity)
    if last:
        mods = RARITY_MODIFIERS.get(last, {})
        for r in RARITIES:
            probs[r] = max(0, probs[r] + int(mods.get(r, 0)))
    total = sum(probs.values())
    if total and total != 100:
        # страховка от ручных правок таблицы: приводим сумму к 100
        scaled = {r: probs[r] * 100 / total for r in RARITIES}
        probs = {r: round(scaled[r], 1) for r in RARITIES}
    return probs


def roll_rarity(last_rarity=None) -> str:
    probs = rarity_chances(last_rarity)
    x = random.uniform(0, 100)
    acc = 0.0
    for r in RARITIES:
        acc += probs[r]
        if x < acc:
            return r
    return RARITIES[-1]


def rarity_boost_line(last_rarity) -> str:
    """Строка-подсказка после выпадения карточки: что усилилось в следующем ходе."""
    last = normalize_rarity(last_rarity)
    if not last:
        return ""
    nxt = rarity_chances(last)
    boosts = []
    for r in RARITIES:
        delta = nxt[r] - RARITY_BASE[r]
        if delta > 0:
            boosts.append(f"{RARITY_EMOJI[r]} {r} <b>+{delta:g}%</b>")
    if not boosts:
        return "🍀 Шансы на следующую карточку: /shans"
    return ("📈 В следующем ходе повышен шанс на редкость: " + ", ".join(boosts) +
            "\n🍀 Полные шансы на редкости: /shans")


def rarity_line(rarity) -> str:
    r = normalize_rarity(rarity)
    if not r:
        return "Редкость: —"
    return f"Редкость: {RARITY_EMOJI[r]} <b>{esc(r)}</b>"


# =====================================================================================
#                                 СЛОЙ CSV
# =====================================================================================

USERS_COLUMNS = ["user_id", "username", "chat_id", "collection_json",
                 "last_command_time", "reg_date", "rarity_json", "last_rarity"]
SULKI_COLUMNS = ["ref_link", "chat_id", "user_id", "invited_user_id", "created_at"]
EX_COLUMNS = ["timestamp", "user_id", "chat_id", "action", "bug_name"]
ANALYTICS_COLUMNS = ["date", "bugs_clicked", "new_users"]

CHATS_COLUMNS = ["chat_id", "title", "chat_type", "first_seen_at", "added_at",
                 "added_by", "left_at", "member_count", "active", "last_seen_at", "source",
                 "last_game_at"]
PROMOS_COLUMNS = ["code", "amount", "winners_left", "created_at", "created_by",
                  "announce_at", "announced_at", "broadcasted_at", "channel_message_id",
                  "status", "claims_count", "attempts", "broadcast_status"]
CLAIMS_COLUMNS = ["code", "user_id", "username", "chat_id", "bug_name", "claimed_at"]
SPINS_COLUMNS = ["chat_id", "last_spin_at", "total_spins", "total_resets", "last_user_id"]
DROPS_COLUMNS = ["timestamp", "user_id", "chat_id", "bug_name", "rarity", "source"]
LOOT_COLUMNS = ["drop_id", "chat_id", "message_id", "bug_name", "rarity",
                "dropped_at", "status", "claimed_by", "claimed_at"]


def _read_csv(path: str, columns) -> pd.DataFrame:
    """Чтение CSV с защитой от пустых/битых/старых файлов.

    keep_default_na=False — важно: пустые строки остаются пустыми строками,
    а не превращаются в NaN/float (иначе запись текста в такую колонку падает).
    """
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return pd.DataFrame(columns=columns)
    df = None
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            df = pd.read_csv(path, encoding=enc, keep_default_na=False, na_values=[])
            break
        except Exception:
            df = None
    if df is None:
        try:
            df = pd.read_csv(path, sep=";", encoding="utf-8-sig",
                             keep_default_na=False, na_values=[])
        except Exception:
            return pd.DataFrame(columns=columns)
    if df is None or df.empty:
        return pd.DataFrame(columns=columns)
    # Если в файле нет ни одной ожидаемой колонки (например, потерялась шапка
    # или файл когда-то пересохранили) — читаем без шапки и подставляем имена.
    if all(col not in df.columns for col in columns):
        try:
            df2 = pd.read_csv(path, header=None, names=list(columns),
                              encoding=enc, keep_default_na=False, na_values=[])
            if not df2.empty and list(df2.iloc[0].astype(str)) == list(columns):
                df2 = df2.iloc[1:].reset_index(drop=True)
            if not df2.empty:
                logger.warning("CSV без шапки восстановлен: %s", os.path.basename(path))
                df = df2
        except Exception:
            pass
    for col in columns:
        if col not in df.columns:
            df[col] = ""
    return df


def _to_str(df: pd.DataFrame, cols) -> pd.DataFrame:
    """Приводит текстовые колонки к object/str (NaN -> '')."""
    for c in cols:
        if c in df.columns:
            df[c] = df[c].fillna("").astype(str)
            df[c] = df[c].replace({"nan": "", "None": "", "NaT": "", "<NA>": ""})
    return df


def _write_csv(df: pd.DataFrame, path: str):
    """Атомарная запись: сначала .tmp, потом замена (чтобы не потерять базу при сбое)."""
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def _ensure_file(path: str, columns):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        _write_csv(pd.DataFrame(columns=columns), path)


def _coerce_ids(df: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    return df


# ------------------------------- пользователи ---------------------------------

def load_users() -> pd.DataFrame:
    df = _read_csv(USERS_FILE, USERS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=USERS_COLUMNS)
    df = _to_str(df, ["username", "collection_json", "last_command_time", "reg_date",
                      "rarity_json", "last_rarity"])
    return _coerce_ids(df, ["user_id", "chat_id"])


def save_users(df: pd.DataFrame):
    df = _coerce_ids(df, ["user_id", "chat_id"])
    _write_csv(df, USERS_FILE)


def load_sulki() -> pd.DataFrame:
    df = _read_csv(SULKI_FILE, SULKI_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=SULKI_COLUMNS)
    df = _to_str(df, ["ref_link", "created_at"])
    return _coerce_ids(df, ["chat_id", "user_id", "invited_user_id"])


def save_sulki(df: pd.DataFrame):
    df = _coerce_ids(df, ["chat_id", "user_id", "invited_user_id"])
    _write_csv(df, SULKI_FILE)


def load_events() -> pd.DataFrame:
    """ex.csv — журнал событий. Колонки те же, что и в старой версии."""
    df = _read_csv(EX_FILE, EX_COLUMNS)
    if df.empty:
        out = pd.DataFrame(columns=EX_COLUMNS + ["_dt"])
        return out
    df = _coerce_ids(df, ["user_id", "chat_id"])
    df["action"] = df["action"].fillna("").astype(str).str.strip()
    df["bug_name"] = df["bug_name"].fillna("").astype(str)
    df["timestamp"] = df["timestamp"].fillna("").astype(str)
    df["_dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
    return df


def load_chats() -> pd.DataFrame:
    df = _read_csv(CHATS_FILE, CHATS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=CHATS_COLUMNS)
    df = _to_str(df, ["title", "chat_type", "first_seen_at", "added_at",
                      "added_by", "left_at", "last_seen_at", "source", "last_game_at"])
    return _coerce_ids(df, ["chat_id"])


def save_chats(df: pd.DataFrame):
    df = _coerce_ids(df, ["chat_id"])
    _write_csv(df, CHATS_FILE)


def load_promos() -> pd.DataFrame:
    df = _read_csv(PROMOS_FILE, PROMOS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=PROMOS_COLUMNS)
    df = _to_str(df, ["code", "created_at", "announce_at", "announced_at",
                      "broadcasted_at", "status", "broadcast_status"])
    df["code"] = df["code"].str.strip().str.upper()
    for c in ("amount", "winners_left", "claims_count", "attempts", "channel_message_id"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
    return df


def save_promos(df: pd.DataFrame):
    _write_csv(df, PROMOS_FILE)


def load_claims() -> pd.DataFrame:
    df = _read_csv(CLAIMS_FILE, CLAIMS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=CLAIMS_COLUMNS)
    df = _to_str(df, ["code", "username", "bug_name", "claimed_at"])
    df = _coerce_ids(df, ["user_id", "chat_id"])
    df["code"] = df["code"].str.strip().str.upper()
    return df


def save_claims(df: pd.DataFrame):
    _write_csv(df, CLAIMS_FILE)


def load_spins() -> pd.DataFrame:
    df = _read_csv(SPINS_FILE, SPINS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=SPINS_COLUMNS)
    df = _to_str(df, ["last_spin_at"])
    df = _coerce_ids(df, ["chat_id", "last_user_id"])
    df["total_spins"] = pd.to_numeric(df["total_spins"], errors="coerce").fillna(0).astype(int)
    df["total_resets"] = pd.to_numeric(df["total_resets"], errors="coerce").fillna(0).astype(int)
    return df


def save_spins(df: pd.DataFrame):
    df = _coerce_ids(df, ["chat_id", "last_user_id"])
    _write_csv(df, SPINS_FILE)


def load_drops() -> pd.DataFrame:
    """История выпадений карточек: кто, что, какой редкости и когда получил."""
    df = _read_csv(DROPS_FILE, DROPS_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=DROPS_COLUMNS + ["_dt"])
    df = _to_str(df, ["timestamp", "bug_name", "rarity", "source"])
    df = _coerce_ids(df, ["user_id", "chat_id"])
    df["_dt"] = pd.to_datetime(df["timestamp"], errors="coerce")
    return df


def save_drops(df: pd.DataFrame):
    df = _coerce_ids(df, ["user_id", "chat_id"])
    _write_csv(df, DROPS_FILE)


def append_drop(timestamp, user_id, chat_id, bug_name, rarity, source="bugs"):
    """Быстро дописывает одну строку в drops.csv (без перечитывания файла)."""
    row = [timestamp, "" if user_id is None else int(user_id),
           "" if chat_id is None else int(chat_id),
           str(bug_name), str(rarity), str(source)]
    need_header = (not os.path.exists(DROPS_FILE)) or os.path.getsize(DROPS_FILE) == 0
    if not need_header:
        with open(DROPS_FILE, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                with open(DROPS_FILE, "ab") as f2:
                    f2.write(b"\n")
    with open(DROPS_FILE, "a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if need_header:
            writer.writerow(DROPS_COLUMNS)
        writer.writerow(row)


def load_loot() -> pd.DataFrame:
    df = _read_csv(LOOT_FILE, LOOT_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=LOOT_COLUMNS + ["_dt"])
    df = _to_str(df, ["bug_name", "rarity", "dropped_at", "status",
                      "claimed_by", "claimed_at"])
    df = _coerce_ids(df, ["drop_id", "chat_id", "message_id"])
    df["_dt"] = pd.to_datetime(df["dropped_at"], errors="coerce")
    return df


def save_loot(df: pd.DataFrame):
    df = _coerce_ids(df, ["drop_id", "chat_id", "message_id"])
    _write_csv(df, LOOT_FILE)


# ------------------------------- инициализация ---------------------------------

def init_csv_files():
    _ensure_file(USERS_FILE, USERS_COLUMNS)
    _ensure_file(SULKI_FILE, SULKI_COLUMNS)
    _ensure_file(EX_FILE, EX_COLUMNS)
    _ensure_file(ANALYTICS_FILE, ANALYTICS_COLUMNS)
    _ensure_file(CHATS_FILE, CHATS_COLUMNS)
    _ensure_file(PROMOS_FILE, PROMOS_COLUMNS)
    _ensure_file(CLAIMS_FILE, CLAIMS_COLUMNS)
    _ensure_file(SPINS_FILE, SPINS_COLUMNS)
    _ensure_file(DROPS_FILE, DROPS_COLUMNS)
    _ensure_file(LOOT_FILE, LOOT_COLUMNS)

    # миграция Users.csv: добавляем недостающие колонки старым базам
    try:
        raw_cols = list(pd.read_csv(USERS_FILE, nrows=0).columns)
    except Exception:
        raw_cols = []
    users = load_users()
    if not users.empty and any(c not in raw_cols for c in USERS_COLUMNS):
        save_users(users)
    elif not users.empty:
        # просто нормализуем типы (Int64 вместо 1234.0), данные не меняются
        save_users(users)

    _migrate_user_rarities()
    _backfill_chats()
    _migrate_chats_activity()
    _backfill_drops()
    _migrate_promos()


def _migrate_user_rarities():
    """Совместимость со старыми базами: старые карточки считаем редкостью «Нищий».

    Новые карточки (после обновления) получают редкость случайно по таблице шансов.
    """
    try:
        users = load_users()
        if users.empty:
            return
        changed = False
        for i, row in users.iterrows():
            raw = str(row.get("rarity_json", "")).strip()
            collection = collection_dict(row.get("collection_json"))
            total = collection_total(collection)
            if raw in ("", "nan", "none", "null", "{}"):
                counts = {r: 0 for r in RARITIES}
                if total > 0:
                    counts["Нищий"] = total
                users.at[i, "rarity_json"] = json.dumps(counts, ensure_ascii=False)
                changed = True
                if total > 0 and not normalize_rarity(row.get("last_rarity")):
                    # у старых карточек редкость не записывалась — считаем прошлой «Нищий»
                    users.at[i, "last_rarity"] = "Нищий"
                    changed = True
            else:
                parsed = parse_rarity_counts(raw)
                normalized = {r: int(parsed.get(r, 0)) for r in RARITIES}
                new_raw = json.dumps(normalized, ensure_ascii=False)
                if new_raw != raw:
                    users.at[i, "rarity_json"] = new_raw
                    changed = True
                if not normalize_rarity(row.get("last_rarity")) and total > 0:
                    users.at[i, "last_rarity"] = "Нищий"
                    changed = True
        if changed:
            save_users(users)
            logger.info("Users.csv: добавлены счётчики редкостей")
    except Exception as e:
        logger.warning("Не удалось обновить редкости в Users.csv: %s", e)


def _backfill_drops():
    """Один раз строит drops.csv по старому журналу ex.csv (редкость — «Нищий»)."""
    try:
        if not os.path.exists(DROPS_FILE):
            return
        existing = load_drops()
        if not existing.empty:
            return
        events = load_events()
        if events.empty:
            return
        old = events[(events["action"] == "bugs_command") &
                     events["_dt"].notna() &
                     events["bug_name"].astype(str).str.strip().ne("")].copy()
        if old.empty:
            return
        old = old.sort_values("_dt")
        rows = []
        for _, r in old.iterrows():
            rows.append({
                "timestamp": r["_dt"].isoformat(),
                "user_id": _num(r.get("user_id"), None),
                "chat_id": _num(r.get("chat_id"), None),
                "bug_name": str(r["bug_name"]).strip(),
                "rarity": "Нищий",
                "source": "legacy",
            })
        save_drops(pd.DataFrame(rows, columns=DROPS_COLUMNS))
        logger.info("drops.csv: восстановлена история (строк: %s)", len(rows))
    except Exception as e:
        logger.warning("Не удалось восстановить drops.csv: %s", e)


def _migrate_chats_activity():
    """Добавляет last_game_at старым группам (для редких «оброненных» карт)."""
    try:
        chats = load_chats()
        if chats.empty:
            return
        try:
            raw_cols = list(pd.read_csv(CHATS_FILE, nrows=0).columns)
        except Exception:
            raw_cols = []
        changed = "last_game_at" not in raw_cols
        events = load_events()
        for i, row in chats.iterrows():
            if str(row.get("last_game_at", "")).strip():
                continue
            cid = _num(row.get("chat_id"), None)
            last = None
            if cid is not None and not events.empty:
                e = events[(events["chat_id"] == cid) &
                           events["action"].isin(PLAY_ACTIONS) & events["_dt"].notna()]
                if not e.empty:
                    last = e["_dt"].max().to_pydatetime()
            if last is None:
                last = parse_dt(row.get("last_seen_at")) or parse_dt(row.get("first_seen_at"))
            if last is not None:
                chats.at[i, "last_game_at"] = last.isoformat()
                changed = True
        if changed:
            save_chats(chats)
    except Exception as e:
        logger.warning("Не удалось обновить last_game_at в chats.csv: %s", e)


def _migrate_promos():
    """Совместимость с прошлой версией: старые «pending» промокоды делаем активными."""
    try:
        try:
            raw_cols = (list(pd.read_csv(PROMOS_FILE, nrows=0).columns)
                        if os.path.getsize(PROMOS_FILE) else [])
        except Exception:
            raw_cols = []

        promos = load_promos()
        changed = bool(set(PROMOS_COLUMNS) - set(raw_cols)) and not promos.empty
        for i, row in promos.iterrows():
            status = str(row.get("status", "")).strip()
            if status == "pending":
                promos.at[i, "status"] = "active"
                if not str(row.get("announced_at", "")).strip():
                    promos.at[i, "announced_at"] = _now_iso()
                if not str(row.get("broadcast_status", "")).strip():
                    promos.at[i, "broadcast_status"] = "declined"
                changed = True
            # прерванная рассылка (бот упал) -> продолжим после старта
            if str(row.get("broadcast_status", "")).strip() == "sending":
                promos.at[i, "broadcast_status"] = "pending"
                changed = True
        if changed:
            save_promos(promos)
            logger.info("promos.csv обновлён под новую версию")
    except Exception as e:
        logger.warning("Не удалось обновить promos.csv: %s", e)


def _backfill_chats():
    """Заполняет реестр групп по старой базе Users.csv (дата добавления — приблизительно)."""
    try:
        users = load_users()
        if users.empty:
            return
        chats = load_chats()
        known = set()
        if not chats.empty:
            known = {_num(v, None) for v in chats["chat_id"].tolist()}
        rows = []
        for cid, grp in users.groupby("chat_id"):
            c = _num(cid, None)
            if c is None or c in known:
                continue
            reg = pd.to_datetime(grp["reg_date"], errors="coerce").min()
            first = reg.to_pydatetime().isoformat() if pd.notna(reg) else _now_iso()
            rows.append({
                "chat_id": c, "title": "", "chat_type": "group",
                "first_seen_at": first, "added_at": "", "added_by": "",
                "left_at": "", "member_count": 0, "active": 1,
                "last_seen_at": first, "source": "backfill",
            })
        if rows:
            chats = pd.concat([chats, pd.DataFrame(rows)], ignore_index=True)
            save_chats(chats)
            logger.info("Реестр групп: добавлено %s старых чатов", len(rows))
    except Exception as e:
        logger.warning("Не удалось восстановить реестр групп: %s", e)


# =====================================================================================
#                             РАБОТА С ЯНДЕКС.ДИСКОМ
# =====================================================================================

def download_and_extract_bugs() -> bool:
    print("\n" + "=" * 40 + "\n🚀 [ЛОГ] ЗАГРУЗКА ЖУКОВ\n" + "=" * 40)
    os.makedirs(LOCAL_IMAGE_DIR, exist_ok=True)

    meta_url = "https://cloud-api.yandex.net/v1/disk/resources"
    headers = {"Authorization": f"OAuth {YANDEX_TOKEN}"}
    params = {"path": BUGS_ARCHIVE_PATH}

    try:
        resp = requests.get(meta_url, headers=headers, params=params, timeout=30)
        if resp.status_code != 200:
            print(f"❌ [ЛОГ] Не удалось найти {BUGS_ARCHIVE_PATH} на Диске.")
            return False

        meta = resp.json()
        download_href = meta.get("file")
        if not download_href:
            dl_resp = requests.get(
                "https://cloud-api.yandex.net/v1/disk/resources/download",
                headers=headers, params=params, timeout=30,
            )
            download_href = dl_resp.json().get("href")

        if not download_href:
            return False

        file_resp = requests.get(download_href, timeout=120)
        file_resp.raise_for_status()

        for root, dirs, files in os.walk(LOCAL_IMAGE_DIR, topdown=False):
            for name in files:
                os.remove(os.path.join(root, name))
            for name in dirs:
                os.rmdir(os.path.join(root, name))

        mapping = {}
        bugs_list = []

        with zipfile.ZipFile(io.BytesIO(file_resp.content)) as z:
            nomera_filename = None
            for name in z.namelist():
                if name.lower().endswith("nomera.txt"):
                    nomera_filename = name
                    break

            if nomera_filename:
                raw_bytes = z.read(nomera_filename)
                content = ""
                for encoding in ("utf-8", "cp1251", "cp866"):
                    try:
                        content = raw_bytes.decode(encoding)
                        break
                    except UnicodeDecodeError:
                        continue

                for line in content.splitlines():
                    match = re.match(r"^(\d+)\s*[,\-:]?\s*(.*)$", line.strip())
                    if match:
                        num, name = match.group(1).strip(), match.group(2).strip()
                        if name:
                            mapping[num] = name
                            bugs_list.append(name)

            for info in z.infolist():
                if info.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    filename = os.path.basename(info.filename).lower()
                    source = z.open(info.filename)
                    target_path = os.path.join(LOCAL_IMAGE_DIR, filename)
                    with open(target_path, "wb") as target:
                        target.write(source.read())

        final_mapping = {}
        for file in os.listdir(LOCAL_IMAGE_DIR):
            if file.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                file_id = os.path.splitext(file)[0]
                display_name = mapping.get(file_id, file_id)
                final_mapping[display_name] = file

        if not bugs_list:
            bugs_list = list(final_mapping.keys())
        bugs_list = list(set(bugs_list))

        with open(MAPPING_FILE, "w", encoding="utf-8") as f:
            json.dump(final_mapping, f, ensure_ascii=False)
        with open(BUGS_LIST_FILE, "w", encoding="utf-8") as f:
            json.dump(bugs_list, f, ensure_ascii=False)
        print(f"✅ [ЛОГ] Жуков загружено: {len(bugs_list)}")
        return True
    except Exception as e:
        print(f"❌ [ЛОГ] Ошибка: {e}")
        return False


def get_bug_list():
    if os.path.exists(BUGS_LIST_FILE):
        try:
            with open(BUGS_LIST_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return list(data) if isinstance(data, list) else []
        except Exception:
            return []
    return []


def get_bug_image_path(bug_name):
    if not os.path.exists(MAPPING_FILE):
        return None
    try:
        with open(MAPPING_FILE, "r", encoding="utf-8") as f:
            mapping = json.load(f)
    except Exception:
        return None
    filename = mapping.get(bug_name)
    if not filename:
        return None
    test_path = os.path.join(LOCAL_IMAGE_DIR, filename)
    if os.path.exists(test_path):
        return test_path
    return None


# =====================================================================================
#                           ДОМЕННЫЕ ОПЕРАЦИИ С БАЗОЙ
# =====================================================================================

def update_daily_analytics(action_type):
    """Старый формат analytics.csv (date, bugs_clicked, new_users) — не меняем."""
    today = _now().strftime("%Y-%m-%d")
    df = _read_csv(ANALYTICS_FILE, ANALYTICS_COLUMNS)
    if df.empty:
        df = pd.DataFrame(columns=ANALYTICS_COLUMNS)
    if today not in df["date"].astype(str).values:
        df = pd.concat([df, pd.DataFrame([{"date": today, "bugs_clicked": 0, "new_users": 0}])],
                       ignore_index=True)
    df["date"] = df["date"].astype(str)
    idx = df.index[df["date"] == today]
    if len(idx) == 0:
        return
    i = idx[0]
    df.at[i, "bugs_clicked"] = _num(df.at[i, "bugs_clicked"]) + (1 if action_type == "bugs" else 0)
    df.at[i, "new_users"] = _num(df.at[i, "new_users"]) + (1 if action_type == "new_user" else 0)
    _write_csv(df, ANALYTICS_FILE)


def log_event(user_id, chat_id, action, detail="", timestamp=None):
    """Пишет событие в ex.csv (формат не менялся с прошлой версии).

    Дописываем строку в конец файла — это в разы быстрее, чем читать и
    перезаписывать весь журнал на каждое нажатие кнопки.
    """
    row = [
        (timestamp or _now()).isoformat(),
        "" if user_id is None else int(user_id),
        "" if chat_id is None else int(chat_id),
        str(action),
        str(detail),
    ]
    need_header = (not os.path.exists(EX_FILE)) or os.path.getsize(EX_FILE) == 0
    if not need_header:
        with open(EX_FILE, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                with open(EX_FILE, "ab") as f2:
                    f2.write(b"\n")
    with open(EX_FILE, "a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if need_header:
            writer.writerow(EX_COLUMNS)
        writer.writerow(row)


def grant_bug_to_user(user_id, username, chat_id, bug_name,
                      rarity=None, source="bugs", timestamp=None):
    """Выдаёт жука с редкостью.

    Возвращает словарь: is_new, rarity, bug_name, user_id, chat_id.
    Если редкость не передана — бросает кубик по шансам прошлой карточки игрока.
    Все старые счётчики collection_json сохраняются как есть.
    """
    user_id, chat_id = int(user_id), int(chat_id)
    users = load_users()
    mask = (users["user_id"] == user_id) & (users["chat_id"] == chat_id)
    user_row = users[mask]
    now_dt = timestamp or _now()
    now_iso = now_dt.isoformat()
    now_date = now_dt.strftime("%Y-%m-%d")
    is_new = False
    requested = normalize_rarity(rarity)

    if user_row.empty:
        chosen = requested or roll_rarity(None)
        collection = {bug_name: 1}
        counts = {r: 0 for r in RARITIES}
        counts[chosen] = 1
        new_row = {
            "user_id": user_id,
            "username": username or "",
            "chat_id": chat_id,
            "collection_json": json.dumps(collection, ensure_ascii=False),
            "last_command_time": now_iso,
            "reg_date": now_date,
            "rarity_json": json.dumps(counts, ensure_ascii=False),
            "last_rarity": chosen,
        }
        users = pd.concat([users, pd.DataFrame([new_row])], ignore_index=True)
        is_new = True
        update_daily_analytics("new_user")
    else:
        idx = user_row.index[0]
        collection = collection_dict(users.at[idx, "collection_json"])
        old_total = collection_total(collection)
        last_old = normalize_rarity(users.at[idx, "last_rarity"])
        chosen = requested or roll_rarity(last_old)
        raw_counts = str(users.at[idx, "rarity_json"]).strip()
        if raw_counts in ("", "nan", "none", "null", "{}"):
            counts = {r: 0 for r in RARITIES}
            if old_total > 0:
                counts["Нищий"] = old_total
        else:
            counts = parse_rarity_counts(raw_counts)
        counts[chosen] = int(counts.get(chosen, 0)) + 1
        collection[bug_name] = int(collection.get(bug_name, 0)) + 1
        users.at[idx, "collection_json"] = json.dumps(collection, ensure_ascii=False)
        users.at[idx, "rarity_json"] = json.dumps(counts, ensure_ascii=False)
        users.at[idx, "last_rarity"] = chosen
        users.at[idx, "last_command_time"] = now_iso
        if username:
            users.at[idx, "username"] = username

    save_users(users)
    append_drop(now_iso, user_id, chat_id, bug_name, chosen, source)
    touch_chat_activity(chat_id, timestamp=now_dt)
    return {"is_new": is_new, "rarity": chosen, "bug_name": bug_name,
            "user_id": user_id, "chat_id": chat_id}


def add_bug_to_user(user_id, username, chat_id, bug_name, rarity=None, source="bugs"):
    """Старая совместимая обёртка. Возвращает True, если игрок новый."""
    return grant_bug_to_user(user_id, username, chat_id, bug_name,
                             rarity=rarity, source=source)["is_new"]


def reset_cooldown_in_chat(chat_id) -> int:
    """Сбрасывает кулдаун /bugs всем игрокам группы. Возвращает кол-во человек."""
    chat_id = int(chat_id)
    users = load_users()
    if users.empty:
        return 0
    group_users = users[users["chat_id"] == chat_id]
    if group_users.empty:
        return 0
    past_time = (_now() - timedelta(hours=COOLDOWN_HOURS + 1)).isoformat()
    for idx in group_users.index:
        users.at[idx, "last_command_time"] = past_time
    save_users(users)
    return len(group_users)


def record_referral(referrer_id, invited_id, chat_id, ref_link) -> bool:
    """Пишет реферала в Sulki.csv. False — если такой приглашённый уже был учтён."""
    referrer_id, invited_id, chat_id = int(referrer_id), int(invited_id), int(chat_id)
    sulki = load_sulki()
    if not sulki.empty:
        invited = pd.to_numeric(sulki["invited_user_id"], errors="coerce")
        if (invited == invited_id).any():
            return False
    new_row = {
        "ref_link": ref_link,
        "chat_id": chat_id,
        "user_id": referrer_id,
        "invited_user_id": invited_id,
        "created_at": _now_iso(),
    }
    sulki = pd.concat([sulki, pd.DataFrame([new_row])], ignore_index=True)
    save_sulki(sulki)
    return True


# --------------------------------- реестр групп ---------------------------------

def ensure_chat(chat, source="event", user_id=None):
    """Регистрирует группу и обновляет last_seen (не чаще раза в 5 минут)."""
    if chat is None or getattr(chat, "type", None) not in ("group", "supergroup"):
        return
    try:
        cid = int(chat.id)
    except Exception:
        return

    chats = load_chats()
    now = _now()
    title = getattr(chat, "title", "") or ""
    mask = chats["chat_id"] == cid
    idx = chats.index[mask]

    if len(idx) > 0:
        i = idx[0]
        changed = False
        if title and str(chats.at[i, "title"]) != title:
            chats.at[i, "title"] = title
            changed = True
        if _num(chats.at[i, "active"], 0) != 1:
            chats.at[i, "active"] = 1
            chats.at[i, "left_at"] = ""
            changed = True
        if str(chats.at[i, "chat_type"]) != str(chat.type):
            chats.at[i, "chat_type"] = str(chat.type)
            changed = True
        last = parse_dt(chats.at[i, "last_seen_at"])
        if last is None or (now - last).total_seconds() > 300:
            chats.at[i, "last_seen_at"] = now.isoformat()
            changed = True
        if source == "added" and not str(chats.at[i, "added_at"]).strip():
            chats.at[i, "added_at"] = now.isoformat()
            if user_id:
                chats.at[i, "added_by"] = str(int(user_id))
            changed = True
        if changed:
            save_chats(chats)
    else:
        new_row = {
            "chat_id": cid,
            "title": title,
            "chat_type": str(chat.type),
            "first_seen_at": now.isoformat(),
            "added_at": now.isoformat() if source == "added" else "",
            "added_by": int(user_id) if user_id else "",
            "left_at": "",
            "member_count": 0,
            "active": 1,
            "last_seen_at": now.isoformat(),
            "source": source,
            "last_game_at": "",
        }
        chats = pd.concat([chats, pd.DataFrame([new_row])], ignore_index=True)
        save_chats(chats)


def touch_chat_activity(chat_id, timestamp=None):
    """Отмечает игровую активность в группе (для проверки «4 дня тишины»)."""
    try:
        cid = int(chat_id)
    except Exception:
        return
    chats = load_chats()
    if chats.empty:
        return
    idx = chats.index[chats["chat_id"] == cid]
    if len(idx) == 0:
        return
    i = idx[0]
    ts = (timestamp or _now()).isoformat()
    chats.at[i, "last_game_at"] = ts
    chats.at[i, "last_seen_at"] = ts
    save_chats(chats)


def mark_chat_left(chat_id):
    chats = load_chats()
    idx = chats.index[chats["chat_id"] == int(chat_id)]
    if len(idx) == 0:
        return
    i = idx[0]
    chats.at[i, "active"] = 0
    chats.at[i, "left_at"] = _now_iso()
    save_chats(chats)


def update_member_counts(counts: dict):
    if not counts:
        return
    chats = load_chats()
    if chats.empty:
        return
    changed = False
    for i, row in chats.iterrows():
        cid = _num(row["chat_id"], None)
        if cid in counts and counts[cid]:
            chats.at[i, "member_count"] = int(counts[cid])
            changed = True
    if changed:
        save_chats(chats)


def last_played_chat(user_id):
    """Группа, где игрок играл последним.

    Важно: last_command_time в Users.csv портится сбросами кулдауна
    (туда пишется «прошлое» время), поэтому сначала смотрим реальные
    игровые события в ex.csv, а Users.csv — только как запасной вариант.
    """
    user_id = int(user_id)
    ev = load_events()
    if not ev.empty:
        mine = ev[(ev["user_id"] == user_id)
                  & (ev["action"].isin(("bugs_command", "promo_claim", "loot_claim")))
                  & ev["chat_id"].notna()]
        mine = mine.dropna(subset=["_dt"])
        if not mine.empty:
            row = mine.sort_values("_dt").iloc[-1]
            cid = _num(row["chat_id"], None)
            if cid is not None:
                return cid, row["_dt"].to_pydatetime()

    users = load_users()
    if not users.empty:
        mine = users[users["user_id"] == user_id]
        if not mine.empty:
            mine = mine.copy()
            mine["_lt"] = pd.to_datetime(mine["last_command_time"], errors="coerce")
            mine = mine.sort_values("_lt", ascending=False)
            for _, row in mine.iterrows():
                cid = _num(row["chat_id"], None)
                if cid is not None:
                    return cid, parse_dt(row["last_command_time"])
    return None, None


# =====================================================================================
#                             АНАЛИТИЧЕСКИЙ ДВИЖОК
# =====================================================================================

ACTIVITY_ACTIONS = ("start", "bugs_command", "spin", "promo_claim", "loot_claim")
PLAY_ACTIONS = ("bugs_command", "spin", "promo_claim", "loot_claim")

ACTION_LABELS = {
    "start": "Запуск /start",
    "bugs_command": "Ловля /bugs",
    "ref_success": "Успешный реферал",
    "spin": "Прокрутка /spin",
    "promo_claim": "Активация промокода",
    "loot_claim": "Забрал оброненную карту",
    "game_created": "Создан розыгрыш /game",
    "group_added": "Бот добавлен в группу",
    "group_left": "Бот удалён из группы",
}


def action_label(action: str) -> str:
    if action in ACTION_LABELS:
        return ACTION_LABELS[action]
    if str(action).startswith("cmd_"):
        return "/" + str(action)[4:]
    return str(action)


def daily_table(days=None) -> pd.DataFrame:
    """Сводка по дням: старты, жуки, рефералы, спины, промокоды, новые игроки."""
    ev = load_events()
    analytics = _read_csv(ANALYTICS_FILE, ANALYTICS_COLUMNS)
    data = {}

    def ensure(day):
        return data.setdefault(day, {
            "starts": 0, "bugs": 0, "bugs_legacy": 0, "refs": 0,
            "spins": 0, "spin_resets": 0, "promo": 0, "new_users": 0,
        })

    if not analytics.empty:
        for _, r in analytics.iterrows():
            day = str(r.get("date", ""))[:10]
            if len(day) != 10:
                continue
            e = ensure(day)
            e["new_users"] += _num(r.get("new_users"))
            e["bugs_legacy"] += _num(r.get("bugs_clicked"))

    if not ev.empty:
        ev = ev.dropna(subset=["_dt"]).copy()
        ev["_day"] = ev["_dt"].dt.strftime("%Y-%m-%d")
        for (day, action), grp in ev.groupby(["_day", "action"], sort=False):
            e = ensure(str(day))
            n = len(grp)
            if action == "start":
                e["starts"] += n
            elif action == "bugs_command":
                e["bugs"] += n
            elif action == "ref_success":
                e["refs"] += n
            elif action == "spin":
                e["spins"] += n
                e["spin_resets"] += int((grp["bug_name"].astype(str).str.strip() == "reset").sum())
            elif action == "promo_claim":
                e["promo"] += n

    if not data:
        return pd.DataFrame(columns=["date", "starts", "bugs", "bugs_total", "refs",
                                     "spins", "spin_resets", "promo", "new_users"])

    df = pd.DataFrame.from_dict(data, orient="index")
    df.index.name = "date"
    df = df.sort_index()
    df["bugs_total"] = df.apply(
        lambda r: int(r["bugs"]) if int(r["bugs"]) > 0 else int(r["bugs_legacy"]), axis=1
    )
    cols = ["starts", "bugs", "bugs_total", "refs", "spins", "spin_resets", "promo", "new_users"]
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)

    if days:
        end = date.today()
        start = end - timedelta(days=days - 1)
        idx = pd.date_range(start, end, freq="D").strftime("%Y-%m-%d")
        df = df.reindex(idx).fillna(0)
        df.index.name = "date"
        for c in cols:
            df[c] = df[c].astype(int)

    df = df.reset_index()
    return df


def monthly_table(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    tmp = df.copy()
    tmp["month"] = tmp["date"].str.slice(0, 7)
    agg = tmp.groupby("month")[["starts", "bugs_total", "refs", "spins",
                                "spin_resets", "promo", "new_users"]].sum().reset_index()
    agg = agg.rename(columns={"bugs_total": "bugs"})
    agg["date"] = agg["month"]
    return agg.sort_values("month")


def hourly_counts(days=None, actions=ACTIVITY_ACTIONS):
    """24 значения — активность по часам (по времени сервера)."""
    ev = load_events()
    zeros = [0] * 24
    if ev.empty:
        return zeros
    ev = ev.dropna(subset=["_dt"])
    if ev.empty:
        return zeros
    ev = ev[ev["action"].isin(actions)]
    if days:
        edge = _now() - timedelta(days=days)
        ev = ev[ev["_dt"] >= edge]
    if ev.empty:
        return zeros
    counts = ev["_dt"].dt.hour.value_counts()
    return [int(counts.get(h, 0)) for h in range(24)]


def funnel_stats():
    users = load_users()
    ev = load_events()
    sulki = load_sulki()

    players = set()
    if not users.empty:
        players = {int(x) for x in users["user_id"].dropna().tolist()}

    starts = set()
    active7 = set()
    if not ev.empty:
        starts = {int(x) for x in ev.loc[ev["action"] == "start", "user_id"].dropna().tolist()}
        edge = _now() - timedelta(days=7)
        recent = ev[(ev["_dt"] >= edge) & (ev["action"].isin(ACTIVITY_ACTIONS))]
        active7 = {int(x) for x in recent["user_id"].dropna().tolist()}

    refs = set()
    if not sulki.empty:
        refs = {int(x) for x in sulki["invited_user_id"].dropna().tolist()}

    return {
        "starts": len(starts),
        "players": len(players),
        "active7": len(active7),
        "refs": len(refs),
        "players_not_in_starts": len(players - starts) if starts else 0,
    }


def retention_stats():
    """D1 / D7 — возвращается ли игрок на следующий день и в течение недели."""
    users = load_users()
    ev = load_events()
    empty = {"d1_num": 0, "d1_den": 0, "d7_num": 0, "d7_den": 0,
             "d1": 0.0, "d7": 0.0}
    if users.empty or ev.empty:
        return empty

    reg = users.copy()
    reg["reg_dt"] = pd.to_datetime(reg["reg_date"], errors="coerce")
    reg = reg.dropna(subset=["reg_dt", "user_id"])
    if reg.empty:
        return empty
    first = reg.groupby("user_id")["reg_dt"].min()

    act = ev[ev["action"].isin(PLAY_ACTIONS) & ev["_dt"].notna()][["user_id", "_dt"]].copy()
    if act.empty:
        return empty
    act = act.dropna(subset=["user_id"])

    m = act.merge(first.rename("reg_dt"), left_on="user_id", right_index=True, how="inner")
    if m.empty:
        return empty
    m["delta"] = (m["_dt"].dt.normalize() - m["reg_dt"].dt.normalize()).dt.days

    first_df = first.to_frame("reg_dt")
    today = pd.Timestamp(date.today())

    d1_den = int((first_df["reg_dt"].dt.normalize() <= today - pd.Timedelta(days=1)).sum())
    d7_den = int((first_df["reg_dt"].dt.normalize() <= today - pd.Timedelta(days=7)).sum())

    d1_users = set(m.loc[m["delta"] == 1, "user_id"].tolist())
    d7_users = set(m.loc[(m["delta"] >= 1) & (m["delta"] <= 7), "user_id"].tolist())

    d1_num = len(d1_users & set(first_df.index.tolist()))
    d7_num = len(d7_users & set(first_df.index.tolist()))

    return {
        "d1_num": d1_num, "d1_den": d1_den,
        "d7_num": d7_num, "d7_den": d7_den,
        "d1": (d1_num / d1_den * 100) if d1_den else 0.0,
        "d7": (d7_num / d7_den * 100) if d7_den else 0.0,
    }


def chat_aggregates():
    """chat_id -> {players, bugs, last_event}."""
    users = load_users()
    agg = {}
    if not users.empty:
        for _, r in users.iterrows():
            cid = _num(r["chat_id"], None)
            if cid is None:
                continue
            d = agg.setdefault(cid, {"players": 0, "bugs": 0, "last_event": None})
            d["players"] += 1
            d["bugs"] += collection_total(r["collection_json"])

    ev = load_events()
    if not ev.empty:
        e = ev[ev["chat_id"].notna() & ev["_dt"].notna()]
        for cid, grp in e.groupby("chat_id"):
            c = _num(cid, None)
            if c is None:
                continue
            d = agg.setdefault(c, {"players": 0, "bugs": 0, "last_event": None})
            last = grp["_dt"].max()
            if d["last_event"] is None or last > d["last_event"]:
                d["last_event"] = last
    return agg


def event_counts(limit=25):
    ev = load_events()
    if ev.empty:
        return []
    counts = ev["action"].astype(str).value_counts().head(limit)
    return [(action_label(a), int(n)) for a, n in counts.items()]


def all_chat_ids():
    ids = []
    chats = load_chats()
    if not chats.empty:
        for _, r in chats.iterrows():
            cid = _num(r["chat_id"], None)
            if cid is not None and _num(r["active"], 0) == 1:
                ids.append(cid)
    users = load_users()
    if not users.empty:
        for cid in users["chat_id"].dropna().unique().tolist():
            c = _num(cid, None)
            if c is not None:
                ids.append(c)
    return list(OrderedDict.fromkeys(ids))


# =====================================================================================
#                                    ГРАФИКИ
# =====================================================================================

def _chart_config(kind, labels, datasets, title):
    return {
        "type": kind,
        "data": {"labels": list(labels), "datasets": datasets},
        "options": {
            "title": {"display": True, "text": title, "fontSize": 15},
            "legend": {"display": len(datasets) > 1, "labels": {"fontSize": 11}},
            "scales": {"yAxes": [{"ticks": {"beginAtZero": True, "precision": 0}}]},
        },
    }


def chart_url(config, width=760, height=340):
    raw = json.dumps(config, ensure_ascii=False)
    return ("https://quickchart.io/chart?c=" + urllib.parse.quote(raw)
            + f"&w={width}&h={height}&bkg=white")


def _line_dataset(label, values, color):
    return {
        "label": label,
        "data": [int(v) for v in values],
        "borderColor": color,
        "backgroundColor": color + "33",
        "fill": True,
        "tension": 0.3,
        "pointRadius": 2,
        "borderWidth": 2,
    }


def _bar_dataset(label, values, color):
    return {
        "label": label,
        "data": [int(v) for v in values],
        "backgroundColor": color,
        "borderColor": color,
        "borderWidth": 1,
    }


async def fetch_chart_image(url):
    """Скачивает картинку сами, чтобы Telegram не зависел от внешнего сервиса."""
    try:
        resp = await asyncio.to_thread(requests.get, url, timeout=25)
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code == 200 and resp.content and "image" in ctype:
            return io.BytesIO(resp.content)
        logger.warning("QuickChart вернул %s / %s", resp.status_code, ctype)
    except Exception as e:
        logger.warning("Не удалось скачать график: %s", e)
    return None


async def send_chart(context, chat_id, config, caption, fallback_text=""):
    """Отправляет график; если сервис недоступен — текстовую таблицу."""
    url = chart_url(config)
    img = await fetch_chart_image(url)
    caption_full = cap_with_footer(caption)
    if img is not None:
        try:
            await context.bot.send_photo(chat_id=chat_id, photo=img,
                                         caption=caption_full,
                                         parse_mode=ParseMode.HTML)
            return True
        except Exception as e:
            logger.warning("send_photo failed: %s", e)
    try:
        await context.bot.send_photo(chat_id=chat_id, photo=url,
                                     caption=caption_full,
                                     parse_mode=ParseMode.HTML)
        return True
    except Exception as e:
        logger.warning("send_photo by url failed: %s", e)

    text = f"{caption}\n\n{fallback_text or 'График временно недоступен.'}\n\n{analytics_footer()}"
    for part in split_text(text):
        await context.bot.send_message(chat_id=chat_id, text=balance_html(part),
                                       parse_mode=ParseMode.HTML,
                                       disable_web_page_preview=True)
    return False


# =====================================================================================
#                        СПИСОК КОМАНД АНАЛИТИКИ (ПОДПИСЬ)
# =====================================================================================

ANALYTICS_COMMANDS = [
    "/stats", "/fullreport", "/ex", "/exall", "/hours", "/starts",
    "/funnel", "/retention", "/cmdstats", "/chats", "/groups",
    "/topgroups", "/promos", "/events", "/globaltop",
]

_ANALYTICS_FOOTER = (
    "━━━━━━━━━━━━━━━━━━━━\n"
    "📊 <b>Другие команды аналитики:</b>\n"
    + " · ".join(f"<code>{c}</code>" for c in ANALYTICS_COMMANDS)
)


def analytics_footer() -> str:
    return _ANALYTICS_FOOTER


def with_footer(text: str) -> str:
    return f"{text}\n\n{_ANALYTICS_FOOTER}"


def cap_with_footer(caption: str, limit: int = 1024) -> str:
    """Подпись к фото: футер со списком команд должен остаться целиком."""
    footer = _ANALYTICS_FOOTER
    if len(caption) + len(footer) + 2 <= limit:
        return caption + "\n\n" + footer
    room = max(0, limit - len(footer) - 3)
    return balance_html(caption[:room].rstrip()) + "\n\n" + footer


def is_admin(update: Update) -> bool:
    return bool(update.effective_user and update.effective_user.id == ADMIN_ID)


def _parts_with_footer(text: str, limit: int = MAX_TG_TEXT):
    """Режет длинный текст так, чтобы футер со списком команд шёл целиком в конце."""
    footer = _ANALYTICS_FOOTER
    if len(text) + len(footer) + 2 <= limit:
        return [text + "\n\n" + footer]
    body = split_text(text, max(500, limit - len(footer) - 2))
    for i in range(len(body) - 1, -1, -1):
        if len(body[i]) + len(footer) + 2 <= 4096:
            body[i] = body[i] + "\n\n" + footer
            return body
    body.append(footer)
    return body


async def reply_analytics(update: Update, text: str, limit: int = MAX_TG_TEXT):
    """Отправляет аналитику с обязательным списком команд в конце."""
    for part in _parts_with_footer(text, limit):
        await update.message.reply_text(balance_html(part), parse_mode=ParseMode.HTML)


async def _reply_plain(update: Update, text: str):
    """Обычный ответ без футера аналитики (для служебных команд)."""
    for part in split_text(text):
        await update.message.reply_text(balance_html(part), parse_mode=ParseMode.HTML,
                                        disable_web_page_preview=True)


async def log_admin_cmd(update: Update, name: str):
    try:
        log_event(update.effective_user.id, update.effective_chat.id, f"cmd_{name}")
    except Exception:
        pass


async def refresh_member_counts(app, chat_ids, limit=150, concurrency=8, timeout=4):
    """Параллельно (но аккуратно) узнаёт реальное число участников групп."""
    result = {}
    ids = [int(c) for c in chat_ids][:limit]
    if not ids:
        return result
    sem = asyncio.Semaphore(concurrency)

    async def one(cid):
        async with sem:
            try:
                n = await asyncio.wait_for(app.bot.get_chat_member_count(chat_id=cid),
                                           timeout=timeout)
                result[cid] = int(n)
            except Exception:
                result[cid] = None

    await asyncio.gather(*(one(c) for c in ids))
    return result


# =====================================================================================
#                              ИГРОВЫЕ КОМАНДЫ
# =====================================================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if user is None:
        return

    payload = context.args[0].strip() if context.args else ""

    # --- 1. Промокод через deep-link: t.me/bot?start=promo_CODE ---
    if payload.lower().startswith("promo_"):
        code = payload[6:].upper()
        await handle_promo_claim(update, context, code)
        return

    # --- 2. Обычная реферальная ссылка ---
    if payload and chat.type == "private":
        try:
            referrer_id = int(re.sub(r"\D", "", payload) or 0)
        except Exception:
            referrer_id = 0

        if referrer_id and referrer_id != user.id:
            users_df = load_users()
            ref_groups = users_df[users_df["user_id"] == referrer_id] if not users_df.empty else users_df
            if not ref_groups.empty:
                ref_groups = ref_groups.copy()
                ref_groups["_lt"] = pd.to_datetime(ref_groups["last_command_time"], errors="coerce")
                ref_groups = ref_groups.sort_values("_lt", ascending=False)
                target_chat_id = _num(ref_groups.iloc[0]["chat_id"], None)
                ref_username = ref_groups.iloc[0]["username"]

                if target_chat_id is not None:
                    bot_username = context.bot.username or "bot"
                    is_new_ref = record_referral(referrer_id, user.id, target_chat_id,
                                                 f"https://t.me/{bot_username}?start={referrer_id}")
                    if is_new_ref:
                        bug_list = get_bug_list()
                        cards = []
                        last_card_rarity = None
                        if bug_list:
                            for _ in range(3):
                                b = random.choice(bug_list)
                                gi = grant_bug_to_user(referrer_id, ref_username,
                                                       target_chat_id, b, source="ref")
                                last_card_rarity = gi["rarity"]
                                cards.append(f"• {esc(b)} — {RARITY_EMOJI[gi['rarity']]} "
                                             f"<b>{esc(gi['rarity'])}</b>")
                        reset_cooldown_in_chat(target_chat_id)
                        log_event(referrer_id, target_chat_id, "ref_success", "3 bugs")
                        cards_text = ("\n" + "\n".join(cards)) if cards else ""
                        boost_text = rarity_boost_line(last_card_rarity) if last_card_rarity else ""
                        boost_text = ("\n\n" + boost_text) if boost_text else ""
                        msg = (
                            f"🎁 <b>Реферальная программа!</b>\n\n"
                            f"Пользователь {user.mention_html()} перешёл по ссылке.\n"
                            f"Пригласивший <a href='tg://user?id={referrer_id}'>{esc(ref_username)}</a> "
                            f"получает <b>3 бонусных жука</b>!{cards_text}{boost_text}\n"
                            f"⚡ У <b>всей группы</b> сброшен кулдаун!"
                        )
                        try:
                            await context.bot.send_message(chat_id=target_chat_id, text=msg,
                                                           parse_mode=ParseMode.HTML)
                        except Exception:
                            pass
                    await update.message.reply_text(
                        f"👋 Привет, {esc(user.first_name)}!\n\nТы перешёл по приглашению!\n"
                        f"Добавь меня в свою группу и начинай ловить жуков: /bugs"
                    )
                    log_event(user.id, chat.id, "start", "ref")
                    return

    log_event(user.id, chat.id, "start", "ref" if payload else "direct")

    if chat.type == "private":
        text = (
            f"Привет! Я <b>Жук-Бот</b> — бот для чатов.\n"
            f"Смысл бота: раз в {COOLDOWN_HOURS} часов игрок может прописать /bugs "
            f"и получить случайного жука.\n\n"
            f"Вопросы: /help"
        )
        keyboard = [[InlineKeyboardButton(
            "➕ Добавить в группу",
            url=f"https://t.me/{context.bot.username}?startgroup=true")]]
        await update.message.reply_text(text, parse_mode=ParseMode.HTML,
                                        reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        ensure_chat(chat, "event", user.id)
        await update.message.reply_text(f"👋 Привет, {esc(user.first_name)}! Напиши /bugs!")


async def bugs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    user_id, chat_id = int(user.id), int(chat.id)
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Эта команда работает только в группах!")
        return

    ensure_chat(chat, "event", user.id)

    users = load_users()
    user_row = users[(users["user_id"] == user_id) & (users["chat_id"] == chat_id)] if not users.empty else users
    if not user_row.empty:
        last_time = parse_dt(user_row.iloc[0]["last_command_time"])
        if last_time and _now() - last_time < timedelta(hours=COOLDOWN_HOURS):
            remaining = timedelta(hours=COOLDOWN_HOURS) - (_now() - last_time)
            hours = int(remaining.total_seconds() // 3600)
            minutes = int((remaining.total_seconds() % 3600) // 60)
            await update.message.reply_text(
                f"⏳ Кулдаун! Следующий жук через {hours} ч. {minutes} мин.\n\n"
                f"🎁 /ref — за каждого приглашённого друга даём 3 жука "
                f"и сбрасываем кулдаун всей группе.\n"
                f"🎡 Или попробуй /spin — шанс {int(SPIN_RESET_CHANCE * 100)}% "
                f"сбросить кулдаун группы."
            )
            return

    bug_list = get_bug_list()
    if not bug_list:
        await update.message.reply_text("База пуста.")
        return

    random_bug = random.choice(bug_list)
    # защита от повтора: не даём того же жука, что и в прошлый раз (если видов > 1)
    if len(bug_list) > 1:
        ev = load_events()
        if not ev.empty:
            mine = ev[(ev["user_id"] == user_id) & (ev["action"] == "bugs_command")]
            mine = mine.dropna(subset=["_dt"])
            if not mine.empty:
                last_bug = str(mine.sort_values("_dt").iloc[-1]["bug_name"]).strip()
                if last_bug and last_bug == random_bug:
                    random_bug = random.choice([b for b in bug_list if b != last_bug])

    info = grant_bug_to_user(user_id, user.username or user.first_name, chat_id,
                             random_bug, source="bugs")
    rarity = info["rarity"]
    log_event(user_id, chat_id, "bugs_command", random_bug)
    update_daily_analytics("bugs")

    image_path = get_bug_image_path(random_bug)
    caption = (f"🎉 {user.mention_html()}, ты поймал <b>{esc(random_bug)}</b>!\n"
               f"{rarity_line(rarity)}\n\n"
               f"{rarity_boost_line(rarity)}\n\n"
               f"Он добавлен в твою коллекцию. Следующая попытка через {COOLDOWN_HOURS} ч.")
    if image_path and os.path.exists(image_path):
        try:
            with open(image_path, "rb") as photo:
                await update.message.reply_photo(photo=photo, caption=caption,
                                                 parse_mode=ParseMode.HTML)
            return
        except Exception:
            pass
    await update.message.reply_text(caption, parse_mode=ParseMode.HTML)


async def new_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or chat.type not in ("group", "supergroup"):
        return
    ensure_chat(chat, "added", update.effective_user.id if update.effective_user else None)
    await update.message.reply_text(
        "👋 Привет! Я готов к работе. Напиши /bugs, чтобы начать ловить жуков!"
    )


async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ловит момент, когда бота добавили в группу или удалили из неё."""
    cm = getattr(update, "my_chat_member", None)
    if cm is None:
        return
    chat = cm.chat
    if chat.type not in ("group", "supergroup"):
        return

    old_status = getattr(cm.old_chat_member, "status", "")
    new_status = getattr(cm.new_chat_member, "status", "")
    was_absent = old_status in ("left", "kicked")
    now_present = new_status in ("member", "administrator", "creator")

    if was_absent and now_present:
        # Только регистрируем группу: приветствие отправляет new_chat_member,
        # чтобы не было двух сообщений подряд.
        ensure_chat(chat, "added", cm.from_user.id if cm.from_user else None)
        log_event(cm.from_user.id if cm.from_user else None, chat.id, "group_added",
                  chat.title or "")
    elif new_status in ("left", "kicked") and not now_present:
        mark_chat_left(chat.id)
        log_event(cm.from_user.id if cm.from_user else None, chat.id, "group_left",
                  chat.title or "")


async def ref_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ref_link = f"https://t.me/{context.bot.username}?start={user.id}"
    text = (
        f"🎁 <b>Твоя реферальная ссылка:</b>\n\n<code>{ref_link}</code>\n\n"
        f"Отправь её другу. Как только он перейдёт по ней и запустит бота, ты "
        f"<b>сразу получишь 3 бонусных жука</b>!"
    )
    keyboard = [[InlineKeyboardButton(
        "📤 Поделиться ссылкой",
        url=f"https://t.me/share/url?url={ref_link}&text=Присоединяйся к охоте на жуков!")]]
    await update.message.reply_text(text, parse_mode=ParseMode.HTML,
                                    reply_markup=InlineKeyboardMarkup(keyboard))


def recent_drops(user_id, chat_id, limit=10):
    """Последние выпадения карточек игрока в конкретной группе."""
    drops = load_drops()
    if drops.empty:
        return []
    mine = drops[(drops["user_id"] == int(user_id)) &
                 (drops["chat_id"] == int(chat_id))].copy()
    if mine.empty:
        return []
    mine = mine.dropna(subset=["_dt"]).sort_values("_dt", ascending=False).head(limit)
    return [row for _, row in mine.iterrows()]


def get_last_rarity_for(user_id, chat_id=None):
    """Редкость последней карточки. chat_id=None — берём последнюю игру в любом чате."""
    drops = load_drops()
    if not drops.empty:
        mine = drops[drops["user_id"] == int(user_id)].copy()
        if chat_id is not None:
            mine = mine[mine["chat_id"] == int(chat_id)]
        mine = mine.dropna(subset=["_dt"])
        if not mine.empty:
            row = mine.sort_values("_dt").iloc[-1]
            r = normalize_rarity(row.get("rarity"))
            if r:
                return r
    users = load_users()
    if users.empty:
        return ""
    mine = users[users["user_id"] == int(user_id)].copy()
    if chat_id is not None:
        mine = mine[mine["chat_id"] == int(chat_id)]
    else:
        mine["_lt"] = pd.to_datetime(mine["last_command_time"], errors="coerce")
        mine = mine.sort_values("_lt", ascending=False)
    if mine.empty:
        return ""
    return normalize_rarity(mine.iloc[0]["last_rarity"])


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup"):
        return
    users = load_users()
    user_id, chat_id = int(user.id), int(chat.id)
    user_row = users[(users["user_id"] == user_id) & (users["chat_id"] == chat_id)] if not users.empty else users
    if user_row.empty:
        await update.message.reply_text("У тебя пока нет жуков. Напиши /bugs!")
        return
    row = user_row.iloc[0]
    collection = collection_dict(row["collection_json"])
    total_bugs = sum(collection.values())
    counts = parse_rarity_counts(row.get("rarity_json"))
    if sum(counts.values()) == 0 and total_bugs > 0:
        counts["Нищий"] = total_bugs
    text = (
        f"👤 <b>Профиль {esc(user.first_name)}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🐞 Всего жуков: <b>{total_bugs}</b>\n"
        f"📦 Уникальных видов: <b>{len(collection)}</b>\n\n"
        "🏅 <b>По редкости:</b>\n"
    )
    for r in ("Блатной", "Мажор", "Обычный", "Нищий"):
        text += f"{RARITY_EMOJI[r]} {r} — <b>{counts.get(r, 0)}</b>\n"

    drops = recent_drops(user_id, chat_id, 10)
    if drops:
        text += "\n🕘 <b>Последние 10 жуков:</b>\n"
        for i, drop in enumerate(drops, 1):
            r = normalize_rarity(drop.get("rarity"))
            when = fmt_dt(drop.get("_dt"), "%d.%m %H:%M")
            r_text = f"{RARITY_EMOJI[r]} {r}" if r else "—"
            text += (f"{i}. <b>{esc(drop.get('bug_name'))}</b> — {r_text} · {when}\n")
    else:
        text += "\n🕘 <b>Последние 10 жуков:</b>\n"
        text += "<i>История появится после новых карточек. Пока топ коллекции:</i>\n"
        for bug, count in sorted(collection.items(), key=lambda x: x[1],
                                 reverse=True)[:10]:
            text += f"• {esc(bug)} — {count} шт.\n"

    text += "\n🍀 Шансы на следующую карточку: /shans"
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def shans_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    chat_id = None if chat.type == "private" else int(chat.id)
    last = get_last_rarity_for(user.id, chat_id)
    current = rarity_chances(last or None)

    text = "🍀 <b>Шансы редкостей</b>\n\n"
    if last:
        text += (f"Твоя последняя карточка: {RARITY_EMOJI[last]} "
                 f"<b>{esc(last)}</b>\n\n")
    else:
        text += "У тебя ещё нет карточек — шансы базовые.\n\n"
    text += "<b>Шансы следующей карточки:</b>\n"
    for r in RARITIES:
        text += f"{RARITY_EMOJI[r]} {r} — <b>{current[r]:g}%</b>\n"
    text += "\n<b>Базовые шансы:</b>\n"
    for r in RARITIES:
        text += f"• {r} — {RARITY_BASE[r]}%\n"
    if last:
        diffs = []
        for r in RARITIES:
            d = current[r] - RARITY_BASE[r]
            if d:
                sign = "+" if d > 0 else ""
                diffs.append(f"{r} {sign}{d:g}%")
        if diffs:
            text += "\n📊 Изменение от последней карточки: " + ", ".join(diffs)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


def _leaderboard(users_df, chat_id=None, limit=10):
    if users_df.empty:
        return []
    df = users_df if chat_id is None else users_df[users_df["chat_id"] == chat_id]
    board = {}
    for _, row in df.iterrows():
        uid = _num(row["user_id"], None)
        if uid is None:
            continue
        name = str(row["username"]) if str(row["username"]).strip() not in ("", "nan") else f"id{uid}"
        entry = board.setdefault(uid, {"name": name, "total": 0})
        entry["total"] += collection_total(row["collection_json"])
        if name:
            entry["name"] = name
    return sorted(board.values(), key=lambda x: x["total"], reverse=True)[:limit]


async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup"):
        return
    board = _leaderboard(load_users(), int(chat.id), 10)
    if not board:
        return
    text = "🏆 <b>Топ охотников за жуками:</b>\n\n"
    for i, data in enumerate(board, 1):
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        text += f"{medal} {esc(data['name'])} — {data['total']} жуков\n"
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🐞 <b>Охота на жуков — Справка</b>\n\n"
        "📜 <b>Доступные команды:</b>\n"
        "• /bugs — Поймать жука (раз в 12 часов)\n"
        "• /spin — Прокрутка: 1 раз в 12 ч на группу, шанс 15% сбросить кулдаун всей группе\n"
        "• /promo КОД — Ввести промокод из розыгрыша (в личке с ботом)\n"
        "• /ref — Реферальная ссылка (+3 жука)\n"
        "• /profile — Моя коллекция и редкости\n"
        "• /shans — Шансы редкостей\n"
        "• /top — Топ игроков группы\n"
        "• /help — Помощь"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def adminhelp_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    text = (
        "👑 <b>Команды администратора</b>\n\n"
        "📊 <b>Аналитика:</b>\n"
        "• /stats — Подробная статистика (рефералы исправлены)\n"
        "• /fullreport — Полный TXT-отчёт по всем метрикам\n"
        "• /ex — Графики за 7 дней\n"
        "• /exall — Графики за всё время\n"
        "• /hours — Активность по часам\n"
        "• /starts — Нажатия /start и конверсия\n"
        "• /funnel — Воронка start → игра → реферал\n"
        "• /retention — Удержание D1 / D7\n"
        "• /cmdstats — Какие команды используют\n"
        "• /chats — Когда группы были добавлены\n"
        "• /groups — Список групп из базы\n"
        "• /topgroups — Топ групп по активности\n"
        "• /promos — Розыгрыши и промокоды\n"
        "• /events — Последние события журнала\n"
        "• /globaltop — Глобальный топ игроков\n\n"
        "🎁 <b>Розыгрыши:</b>\n"
        "• <code>/game 10 КОД</code> — создать розыгрыш (10 карточек)\n"
        "   Промокод активен сразу, бот спросит про рассылку по чатам\n\n"
        "🛠 <b>Управление:</b>\n"
        "• /an (ответом) — Рассылка\n"
        "• /do — Скачать базы данных\n"
        "• /deluser (ответом) — Удалить юзера\n"
        "• /del — ОЧИСТИТЬ ВСЕ БАЗЫ\n"
        "• /fixbugs — Перекачать жуков"
    )
    await update.message.reply_text(with_footer(text), parse_mode=ParseMode.HTML,
                                    disable_web_page_preview=True)


# =====================================================================================
#                            АНАЛИТИКА: ОСНОВНЫЕ ОТЧЁТЫ
# =====================================================================================

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "stats")
    msg = await update.message.reply_text("⏳ Собираю статистику...")

    users = load_users()
    events = load_events()
    sulki = load_sulki()
    chats = load_chats()
    analytics = _read_csv(ANALYTICS_FILE, ANALYTICS_COLUMNS)

    total_records = len(users)
    unique_players = int(users["user_id"].nunique()) if not users.empty else 0

    chat_ids = []
    if not chats.empty:
        chat_ids = [c for c in (_num(x, None) for x in chats["chat_id"].tolist()) if c]
    if not users.empty:
        for c in users["chat_id"].dropna().unique().tolist():
            n = _num(c, None)
            if n is not None:
                chat_ids.append(n)
    chat_ids = list(OrderedDict.fromkeys(chat_ids))

    counts = await refresh_member_counts(context.application, chat_ids)
    update_member_counts(counts)

    total_people = sum(v for v in counts.values() if v)
    active_groups = sum(1 for v in counts.values() if v)
    dead_groups = sum(1 for v in counts.values() if v is None)

    # ---- рефералы (главный фикс) ----
    refs_unique = 0
    if not sulki.empty:
        refs_unique = int(sulki["invited_user_id"].dropna().nunique())
    ref_events = 0
    refs_7d = 0
    if not events.empty:
        ref_events = int((events["action"] == "ref_success").sum())
        edge = _now() - timedelta(days=7)
        refs_7d = int(((events["action"] == "ref_success") & (events["_dt"] >= edge)).sum())

    ref_top = []
    if not sulki.empty:
        valid = sulki.dropna(subset=["user_id"])
        if not valid.empty:
            grp = valid.groupby("user_id").size().sort_values(ascending=False).head(3)
            name_map = {}
            if not users.empty:
                for _, r in users.iterrows():
                    uid = _num(r["user_id"], None)
                    if uid is not None and uid not in name_map:
                        name_map[uid] = str(r["username"])
            for uid, cnt in grp.items():
                ref_top.append((name_map.get(_num(uid, 0), f"id{uid}"), int(cnt)))

    # ---- игра ----
    bugs_total = 0
    bugs_7d = 0
    bugs_today = 0
    if not events.empty:
        bugs_total = int((events["action"] == "bugs_command").sum())
        edge = _now() - timedelta(days=7)
        bugs_7d = int(((events["action"] == "bugs_command") & (events["_dt"] >= edge)).sum())
        today_edge = _now().replace(hour=0, minute=0, second=0, microsecond=0)
        bugs_today = int(((events["action"] == "bugs_command") & (events["_dt"] >= today_edge)).sum())
    if bugs_total == 0 and not analytics.empty:
        bugs_total = int(pd.to_numeric(analytics["bugs_clicked"], errors="coerce").fillna(0).sum())

    starts_total = 0
    starts_7d = 0
    if not events.empty:
        starts_total = int((events["action"] == "start").sum())
        edge = _now() - timedelta(days=7)
        starts_7d = int(((events["action"] == "start") & (events["_dt"] >= edge)).sum())

    dau = 0
    if not events.empty:
        today_edge = _now().replace(hour=0, minute=0, second=0, microsecond=0)
        recent = events[(events["_dt"] >= today_edge) & (events["action"].isin(ACTIVITY_ACTIONS))]
        dau = int(recent["user_id"].nunique())
    peak_hour = hourly_counts(7)
    peak = max(range(24), key=lambda h: peak_hour[h]) if any(peak_hour) else 0

    spins = load_spins()
    spins_total = int(spins["total_spins"].sum()) if not spins.empty else 0
    resets_total = int(spins["total_resets"].sum()) if not spins.empty else 0

    promos = load_promos()
    claims = load_claims()
    promos_total = len(promos)
    promos_active = int((promos["status"] == "active").sum()) if not promos.empty else 0
    claims_total = len(claims)

    conversion = (unique_players / total_people * 100) if total_people else 0
    avg_bugs = (bugs_total / unique_players) if unique_players else 0

    text = (
        "📈 <b>ПОЛНАЯ СТАТИСТИКА БОТА</b>\n\n"
        "👥 <b>Аудитория:</b>\n"
        f"• Людей в группах (реально): <b>{total_people}</b>\n"
        f"• Активных групп: <b>{active_groups}</b>\n"
        f"• Групп с ошибкой доступа: <b>{dead_groups}</b>\n"
        f"• Всего групп в реестре: <b>{len(chat_ids)}</b>\n\n"
        "🎮 <b>Вовлечённость:</b>\n"
        f"• Уникальных игроков: <b>{unique_players}</b>\n"
        f"• Всего записей в базе: <b>{total_records}</b>\n"
        f"• Конверсия в игру: <b>{conversion:.2f}%</b>\n"
        f"• Активных сегодня / за 7 дней: <b>{dau}</b> / <b>{funnel_stats()['active7']}</b>\n"
        f"• Среднее жуков на игрока: <b>{avg_bugs:.1f}</b>\n\n"
        "🔗 <b>Рефералы:</b>\n"
        f"• Уникальных приглашённых: <b>{refs_unique}</b>\n"
        f"• Реф-событий в журнале (включая старые): <b>{ref_events}</b>\n"
        f"• Успешных за 7 дней: <b>{refs_7d}</b>\n"
    )
    if ref_top:
        text += "• Топ пригласивших: " + ", ".join(f"{esc(n)} — {c}" for n, c in ref_top) + "\n"
    text += (
        "\n🚀 <b>Запуски /start:</b>\n"
        f"• Всего нажатий: <b>{starts_total}</b>\n"
        f"• За 7 дней: <b>{starts_7d}</b>\n"
        f"• Конверсия start → игра: "
        f"<b>{min(100.0, funnel_stats()['players'] / starts_total * 100) if starts_total else 0:.1f}%</b>\n\n"
        "🐞 <b>Игровой процесс:</b>\n"
        f"• Всего нажатий /bugs: <b>{bugs_total}</b>\n"
        f"• За 7 дней: <b>{bugs_7d}</b>\n"
        f"• Сегодня: <b>{bugs_today}</b>\n"
        f"• Пиковый час (7 дней): <b>{peak:02d}:00–{peak:02d}:59</b>\n\n"
        "🎡 <b>Спины:</b>\n"
        f"• Прокруток: <b>{spins_total}</b>\n"
        f"• Сбросов кулдауна группы: <b>{resets_total}</b>\n\n"
        "🎁 <b>Розыгрыши:</b>\n"
        f"• Создано: <b>{promos_total}</b> (активных: {promos_active})\n"
        f"• Активаций промокодов: <b>{claims_total}</b>\n"
    )

    parts = [balance_html(p) for p in _parts_with_footer(text)]
    try:
        await msg.edit_text(parts[0], parse_mode=ParseMode.HTML,
                            disable_web_page_preview=True)
        for part in parts[1:]:
            await update.message.reply_text(part, parse_mode=ParseMode.HTML,
                                            disable_web_page_preview=True)
    except Exception:
        for part in parts:
            await update.message.reply_text(part, parse_mode=ParseMode.HTML,
                                            disable_web_page_preview=True)


# =====================================================================================
#                                 ПОЛНЫЙ ОТЧЁТ
# =====================================================================================

async def build_full_report(app) -> str:
    now = _now()
    users = load_users()
    events = load_events()
    sulki = load_sulki()
    chats = load_chats()
    claims = load_claims()
    promos = load_promos()
    spins = load_spins()
    drops = load_drops()
    loot = load_loot()
    analytics = _read_csv(ANALYTICS_FILE, ANALYTICS_COLUMNS)
    agg = chat_aggregates()
    table = daily_table(None)
    hourly = hourly_counts(None)
    hourly7 = hourly_counts(7)
    funnel = funnel_stats()
    retention = retention_stats()

    chat_ids = []
    if not chats.empty:
        chat_ids = [c for c in (_num(x, None) for x in chats["chat_id"].tolist()) if c]
    if not users.empty:
        for c in users["chat_id"].dropna().unique().tolist():
            n = _num(c, None)
            if n is not None:
                chat_ids.append(n)
    chat_ids = list(OrderedDict.fromkeys(chat_ids))

    live = await refresh_member_counts(app, chat_ids, limit=300, concurrency=6, timeout=6)
    update_member_counts(live)

    unique_players = int(users["user_id"].nunique()) if not users.empty else 0
    bugs_total = int((events["action"] == "bugs_command").sum()) if not events.empty else 0
    if bugs_total == 0 and not analytics.empty:
        bugs_total = int(pd.to_numeric(analytics["bugs_clicked"], errors="coerce").fillna(0).sum())
    starts_total = int((events["action"] == "start").sum()) if not events.empty else 0
    refs_unique = int(sulki["invited_user_id"].dropna().nunique()) if not sulki.empty else 0
    ref_events = int((events["action"] == "ref_success").sum()) if not events.empty else 0
    total_people = sum(v for v in live.values() if v)

    R = []
    R.append("=" * 64)
    R.append("ПОЛНЫЙ ОТЧЁТ ПО БОТУ «ОХОТА НА ЖУКОВ»")
    R.append(f"Дата генерации: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    R.append("=" * 64)
    R.append("")

    # ---- 1 ----
    R.append("--- 1. ОБЩАЯ СВОДКА ---")
    R.append(f"Записей игроков (строк в Users.csv): {len(users)}")
    R.append(f"Уникальных ID игроков: {unique_players}")
    R.append(f"Групп в реестре: {len(chat_ids)}")
    R.append(f"Людей в доступных группах: {total_people}")
    R.append(f"Всего нажатий /bugs: {bugs_total}")
    R.append(f"Всего нажатий /start: {starts_total}")
    R.append(f"Уникальных приглашённых (Sulki.csv): {refs_unique}")
    R.append(f"Реф-событий в журнале: {ref_events}")
    R.append(f"Прокруток /spin: {int(spins['total_spins'].sum()) if not spins.empty else 0}")
    R.append(f"Сбросов кулдауна спином: {int(spins['total_resets'].sum()) if not spins.empty else 0}")
    R.append(f"Розыгрышей создано: {len(promos)}")
    R.append(f"Активаций промокодов: {len(claims)}")
    R.append(f"Событий в журнале ex.csv: {len(events)}")
    R.append("")

    # ---- 2 ----
    R.append("--- 2. ВОРОНКА (START -> ИГРА -> АКТИВНОСТЬ -> РЕФЕРАЛ) ---")
    base = funnel["starts"] or funnel["players"] or 1
    for label, value in (
        ("Нажали /start", funnel["starts"]),
        ("Зашли в игру (/bugs)", funnel["players"]),
        ("Активны за 7 дней", funnel["active7"]),
        ("Привели реферала", funnel["refs"]),
    ):
        pct = value / base * 100
        bar = "█" * max(0, min(20, int(round(pct / 5))))
        R.append(f"{label}: {value} ({pct:.1f}%) {bar}")
    if funnel["starts"] == 0:
        R.append("Примечание: события /start начали писаться только с этой версии,")
        R.append("поэтому у старых данных воронка может быть неполной.")
    R.append("")

    # ---- 3 ----
    R.append("--- 3. УДЕРЖАНИЕ (RETENTION) ---")
    R.append(f"D1 (вернулись на следующий день): {retention['d1_num']} из "
             f"{retention['d1_den']} = {retention['d1']:.1f}%")
    R.append(f"D7 (вернулись в течение 7 дней): {retention['d7_num']} из "
             f"{retention['d7_den']} = {retention['d7']:.1f}%")
    R.append("")

    # ---- 4 ----
    R.append("--- 4. АКТИВНОСТЬ ПО ЧАСАМ (время сервера) ---")
    R.append(f"{'Час':>5} | {'всего':>7} | {'7 дней':>7}")
    for h in range(24):
        R.append(f"{h:02d}:00 | {hourly[h]:>7} | {hourly7[h]:>7}")
    if any(hourly):
        best = max(range(24), key=lambda h: hourly[h])
        R.append(f"Пиковый час за всё время: {best:02d}:00")
    R.append("")

    # ---- 5 ----
    R.append("--- 5. АКТИВНОСТЬ ПО ДНЯМ (последние 30) ---")
    R.append(f"{'Дата':<12}| {'start':>6} | {'bugs':>6} | {'новые':>6} | "
             f"{'реф':>4} | {'spin':>5} | {'промо':>5}")
    if isinstance(table, pd.DataFrame) and not table.empty:
        tail = table.tail(30)
        for _, row in tail.iterrows():
            R.append(f"{str(row['date']):<12}| {int(row['starts']):>6} | "
                     f"{int(row['bugs_total']):>6} | {int(row['new_users']):>6} | "
                     f"{int(row['refs']):>4} | {int(row['spins']):>5} | "
                     f"{int(row['promo']):>5}")
    else:
        R.append("Нет данных.")
    R.append("")

    # ---- 6 ----
    R.append("--- 6. ИНФОРМАЦИЯ ПО ГРУППАМ ---")
    rows = []
    if not chats.empty:
        for _, c in chats.iterrows():
            cid = _num(c["chat_id"], None)
            if cid is None:
                continue
            a = agg.get(cid, {})
            members = live.get(cid)
            if members is None:
                members = _num(c["member_count"], 0) or None
            rows.append({
                "cid": cid,
                "title": str(c["title"]) if str(c["title"]).strip() not in ("", "nan") else "Без названия",
                "added": str(c["added_at"] or c["first_seen_at"]),
                "active": _num(c["active"], 0),
                "members": members,
                "players": a.get("players", 0),
                "bugs": a.get("bugs", 0),
            })
    for cid in chat_ids:
        if all(r["cid"] != cid for r in rows):
            a = agg.get(cid, {})
            rows.append({"cid": cid, "title": "Нет в реестре", "added": "",
                         "active": 1, "members": live.get(cid), "players": a.get("players", 0),
                         "bugs": a.get("bugs", 0)})
    rows.sort(key=lambda r: r["bugs"], reverse=True)
    for r in rows:
        R.append(f"Группа: {r['title']} (ID: {r['cid']})")
        R.append(f" - Людей в чате: {r['members'] if r['members'] is not None else '?'}")
        R.append(f" - Игроков в базе: {r['players']}")
        R.append(f" - Поймано жуков: {r['bugs']}")
        R.append(f" - Добавлена: {fmt_dt(r['added'])}")
        R.append(f" - Статус: {'активна' if r['active'] == 1 else 'бот удалён'}")
        R.append("-" * 30)
    R.append(f"ИТОГО людей во всех доступных группах: {total_people}")
    R.append("")

    # ---- 7 ----
    R.append("--- 7. КОГДА ГРУППЫ БЫЛИ ДОБАВЛЕНЫ ---")
    dated = []
    if not chats.empty:
        for _, c in chats.iterrows():
            cid = _num(c["chat_id"], None)
            if cid is None:
                continue
            added_raw = str(c["added_at"]).strip()
            dt = parse_dt(added_raw) or parse_dt(c["first_seen_at"])
            dated.append((dt, cid, str(c["title"]), added_raw != ""))
    dated.sort(key=lambda x: (x[0] is None, -(x[0].timestamp() if x[0] else 0)))
    for dt, cid, title, exact in dated:
        if dt is None:
            R.append(f"ID {cid} — дата неизвестна (старая база)")
        else:
            approx = "" if exact else " (приблизительно, по регистрации игроков)"
            R.append(f"{dt.strftime('%d.%m.%Y %H:%M')} — {title or 'Без названия'} "
                     f"(ID: {cid}){approx}")
    if not dated:
        R.append("Нет данных.")
    R.append("")

    # ---- 8 ----
    R.append("--- 8. ГЛОБАЛЬНЫЙ ТОП ИГРОКОВ (ТОП-50) ---")
    leaders = _leaderboard(users, None, 50)
    if leaders:
        for i, data in enumerate(leaders, 1):
            R.append(f"{i}. {data['name']} — {data['total']} жуков")
    else:
        R.append("Нет игроков.")
    R.append("")

    # ---- 9 ----
    R.append("--- 9. ИСПОЛЬЗОВАНИЕ КОМАНД / СОБЫТИЯ ---")
    for label, cnt in event_counts(40):
        R.append(f"{label}: {cnt}")
    R.append("")

    # ---- 10 ----
    R.append("--- 10. РОЗЫГРЫШИ И ПРОМОКОДЫ ---")
    if promos.empty:
        R.append("Розыгрышей ещё не было.")
    else:
        for _, p in promos.iterrows():
            R.append(f"Код: {p['code']} | карточек: {_num(p['amount'])} | "
                     f"осталось: {_num(p['winners_left'])} | статус: {p['status']}")
            R.append(f"  создан: {fmt_dt(p['created_at'])} | анонс: {fmt_dt(p['announced_at'])}")
        R.append("")
        R.append("Активации:")
        for _, c in claims.iterrows():
            R.append(f"  {c['code']}: {c['username']} (ID {c['user_id']}) — "
                     f"{c['bug_name']} в чате {c['chat_id']} ({fmt_dt(c['claimed_at'])})")
    R.append("")

    # ---- 11 ----
    R.append("--- 11. СПИНЫ (/spin) ---")
    if spins.empty:
        R.append("Спинов ещё не было.")
    else:
        for _, s in spins.iterrows():
            R.append(f"Чат {s['chat_id']}: прокруток {_num(s['total_spins'])}, "
                     f"сбросов {_num(s['total_resets'])}, последний {fmt_dt(s['last_spin_at'])}")
    R.append("")

    # ---- 12 ----
    R.append("--- 12. СЫРЫЕ ДАННЫЕ analytics.csv ---")
    if analytics.empty:
        R.append("Нет данных.")
    else:
        for _, row in analytics.iterrows():
            R.append(f"{row['date']}: /bugs = {_num(row['bugs_clicked'])}, "
                     f"новых юзеров = {_num(row['new_users'])}")
    R.append("")

    # ---- 13 ----
    R.append("--- 13. ПОСЛЕДНИЕ 100 СОБЫТИЙ ex.csv ---")
    if events.empty:
        R.append("Нет данных.")
    else:
        tail = events.dropna(subset=["_dt"]).sort_values("_dt").tail(100)
        for _, e in tail.iterrows():
            R.append(f"{e['_dt'].strftime('%Y-%m-%d %H:%M:%S')} | "
                     f"{str(e['action']):<14} | user {fmt_id(e['user_id'])} | "
                     f"chat {fmt_id(e['chat_id'])} | "
                     f"{e['bug_name']}")
    R.append("")

    # ---- 14 ----
    R.append("--- 14. КОМАНДЫ АНАЛИТИКИ ---")
    R.append(" · ".join(ANALYTICS_COMMANDS))
    R.append("")

    # ---- 15 ----
    R.append("--- 15. РЕДКОСТИ КАРТОЧЕК ---")
    rarity_totals = {r: 0 for r in RARITIES}
    for _, row in users.iterrows():
        counts = parse_rarity_counts(row.get("rarity_json"))
        if sum(counts.values()) == 0:
            total = collection_total(row.get("collection_json"))
            if total:
                counts["Нищий"] = total
        for r in RARITIES:
            rarity_totals[r] += int(counts.get(r, 0))
    total_cards = sum(rarity_totals.values())
    R.append(f"Всего карточек: {total_cards}")
    for r in RARITIES:
        pct = (rarity_totals[r] / total_cards * 100) if total_cards else 0
        R.append(f"{RARITY_EMOJI[r]} {r}: {rarity_totals[r]} ({pct:.1f}%)")
    if not drops.empty:
        R.append(f"Записей в drops.csv: {len(drops)}")
    R.append("")

    # ---- 16 ----
    R.append("--- 16. ОБРОНЕННЫЕ КАРТЫ В НЕАКТИВНЫХ ГРУППАХ ---")
    if loot.empty:
        R.append("Нет данных.")
    else:
        statuses = loot["status"].astype(str).value_counts().to_dict()
        R.append(f"Всего: {len(loot)} | " + ", ".join(
            f"{k}: {v}" for k, v in statuses.items()))
        for _, row in loot.tail(20).iterrows():
            R.append(f"{fmt_dt(row['dropped_at'])} | чат {fmt_id(row['chat_id'])} | "
                     f"{row['bug_name']} ({row['rarity']}) | статус {row['status']} | "
                     f"забрал {fmt_id(row['claimed_by'])}")
    R.append("")
    R.append("=" * 64)
    R.append("КОНЕЦ ОТЧЁТА")
    R.append("=" * 64)
    return "\n".join(R)


async def fullreport_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "fullreport")
    msg = await update.message.reply_text(
        "📦 Генерирую полный отчёт (свежие данные по группам)... Пожалуйста, подождите."
    )
    try:
        report = await build_full_report(context.application)
    except Exception as e:
        logger.exception("fullreport error")
        await msg.edit_text(f"❌ Ошибка при сборке отчёта: {e}")
        return

    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(report)

    await msg.edit_text("✅ Отчёт готов! Отправляю файл...")
    caption = cap_with_footer("📊 <b>Полная выгрузка данных</b>\n"
                              f"Строк в отчёте: {len(report.splitlines())}")
    try:
        with open(REPORT_FILE, "rb") as f:
            await update.message.reply_document(
                document=f, filename="Full_Analytics.txt",
                caption=caption, parse_mode=ParseMode.HTML,
            )
    except Exception as e:
        logger.exception("send report failed")
        await update.message.reply_text(f"❌ Не удалось отправить файл: {e}")


# =====================================================================================
#                                ГРАФИКИ / КОМАНДЫ
# =====================================================================================

def _short_labels(df):
    labels = []
    for d in df["date"].tolist():
        s = str(d)
        labels.append(s[8:10] + "." + s[5:7] if len(s) >= 10 else s)
    return labels


async def ex_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "ex")
    df = daily_table(7)
    labels = _short_labels(df)
    bugs = df["bugs_total"].tolist()
    new_users = df["new_users"].tolist()
    starts = df["starts"].tolist()

    total_bugs = sum(int(x) for x in bugs)
    total_new = sum(int(x) for x in new_users)
    total_starts = sum(int(x) for x in starts)

    cap1 = (f"📈 <b>Активность за 7 дней</b>\n"
            f"Жуков: <b>{total_bugs}</b> · Новых игроков: <b>{total_new}</b> · "
            f"Стартов: <b>{total_starts}</b>")
    await send_chart(context, update.effective_chat.id,
                     _chart_config("line", labels,
                                   [_line_dataset("Нажатий /bugs", bugs, "#36a64f")],
                                   "Нажатия /bugs за 7 дней"),
                     cap1, fallback_text=_table_fallback(labels, bugs, "/bugs"))

    cap2 = (f"📊 <b>Прирост игроков за 7 дней</b>\nВсего новых: <b>{total_new}</b>")
    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar", labels,
                                   [_bar_dataset("Новые игроки", new_users, "#007bff")],
                                   "Прирост игроков за 7 дней"),
                     cap2, fallback_text=_table_fallback(labels, new_users, "новых"))


async def exall_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "exall")
    df = daily_table(None)
    if df.empty:
        await reply_analytics(update, "📭 Данных пока нет.")
        return
    monthly = len(df) > 45
    if monthly:
        df = monthly_table(df)
        labels = df["date"].tolist()
    else:
        labels = _short_labels(df)
    bugs = df["bugs_total"].tolist()
    new_users = df["new_users"].tolist()

    cap1 = (f"📈 <b>Активность за всё время</b>\n"
            f"Жуков всего: <b>{sum(int(x) for x in bugs)}</b>")
    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar" if monthly else "line", labels,
                                   [_bar_dataset("Нажатий /bugs", bugs, "#36a64f")],
                                   "Нажатия /bugs за всё время"),
                     cap1, fallback_text=_table_fallback(labels, bugs, "/bugs"))

    cap2 = (f"📊 <b>Прирост игроков за всё время</b>\n"
            f"Всего новых: <b>{sum(int(x) for x in new_users)}</b>")
    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar", labels,
                                   [_bar_dataset("Новые игроки", new_users, "#007bff")],
                                   "Прирост игроков за всё время"),
                     cap2, fallback_text=_table_fallback(labels, new_users, "новых"))


def _table_fallback(labels, values, what):
    lines = [f"• {lab}: {int(v)} {what}" for lab, v in zip(labels, values)]
    return "\n".join(lines[-15:]) if lines else "Нет данных."


async def hours_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "hours")
    all_hours = hourly_counts(None)
    week = hourly_counts(7)
    labels = [f"{h:02d}:00" for h in range(24)]

    total = sum(all_hours)
    peak = max(range(24), key=lambda h: all_hours[h]) if total else 0
    best_week = max(range(24), key=lambda h: week[h]) if sum(week) else 0
    quiet = min(range(24), key=lambda h: all_hours[h]) if total else 0

    text = (
        "🕒 <b>АКТИВНОСТЬ ПО ЧАСАМ</b>\n\n"
        f"• Всего событий: <b>{total}</b>\n"
        f"• Пиковый час (всё время): <b>{peak:02d}:00–{peak:02d}:59</b>\n"
        f"• Пиковый час (7 дней): <b>{best_week:02d}:00–{best_week:02d}:59</b>\n"
        f"• Самый тихий час: <b>{quiet:02d}:00</b>\n\n"
        "<i>Учитываются /start, /bugs, /spin и активации промокодов. "
        "Время — по часовому поясу сервера.</i>"
    )
    await reply_analytics(update, text)
    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar", labels,
                                   [_bar_dataset("События", week, "#ff9800")],
                                   "Активность по часам (7 дней)"),
                     "🕒 <b>За последние 7 дней</b>",
                     fallback_text=_table_fallback(labels, week, "соб."))
    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar", labels,
                                   [_bar_dataset("События", all_hours, "#9c27b0")],
                                   "Активность по часам (всё время)"),
                     "🕒 <b>За всё время</b>",
                     fallback_text=_table_fallback(labels, all_hours, "соб."))


async def starts_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "starts")
    df = daily_table(7)
    labels = _short_labels(df)
    starts7 = df["starts"].tolist()

    all_df = daily_table(None)
    starts_total = int(all_df["starts"].sum()) if not all_df.empty else 0
    players = funnel_stats()["players"]
    conv = min(100.0, players / starts_total * 100) if starts_total else 0
    today_starts = int(starts7[-1]) if starts7 else 0

    text = (
        "🚀 <b>НАЖАТИЯ /start</b>\n\n"
        f"• Всего стартов: <b>{starts_total}</b>\n"
        f"• За 7 дней: <b>{sum(int(x) for x in starts7)}</b>\n"
        f"• Сегодня: <b>{today_starts}</b>\n"
        f"• Уникальных игроков в базе: <b>{players}</b>\n"
        f"• Конверсия start → игра: <b>{conv:.1f}%</b>\n\n"
        "<i>Счётчик стартов ведётся с версии 3.0. Более старые запуски "
        "в статистике отсутствуют.</i>"
    )
    await reply_analytics(update, text)

    await send_chart(context, update.effective_chat.id,
                     _chart_config("bar", labels,
                                   [_bar_dataset("Старты", starts7, "#03a9f4")],
                                   "Нажатия /start за 7 дней"),
                     "🚀 <b>Старты за 7 дней</b>",
                     fallback_text=_table_fallback(labels, starts7, "стартов"))

    if not all_df.empty:
        if len(all_df) > 45:
            all_df = monthly_table(all_df)
            labels_all = all_df["date"].tolist()
        else:
            labels_all = _short_labels(all_df)
        vals = all_df["starts"].tolist()
        await send_chart(context, update.effective_chat.id,
                         _chart_config("bar", labels_all,
                                       [_bar_dataset("Старты", vals, "#03a9f4")],
                                       "Нажатия /start за всё время"),
                         "🚀 <b>Старты за всё время</b>",
                         fallback_text=_table_fallback(labels_all, vals, "стартов"))


async def funnel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "funnel")
    f = funnel_stats()
    base = f["starts"] or f["players"] or 1

    def line(label, value, extra=""):
        pct = value / base * 100
        bar = "█" * max(0, min(18, int(round(pct / 5.5))))
        return f"{label}: <b>{value}</b> ({pct:.1f}%) {bar}{extra}"

    text = (
        "🧭 <b>ВОРОНКА</b>\n\n"
        + line("1. Нажали /start", f["starts"]) + "\n"
        + line("2. Зашли в игру (/bugs)", f["players"]) + "\n"
        + line("3. Активны за 7 дней", f["active7"]) + "\n"
        + line("4. Привели реферала", f["refs"]) + "\n\n"
        f"• Потерялись между start и игрой: <b>{max(0, f['starts'] - f['players'])}</b>\n"
        f"• Играют, но не звали друзей: <b>{max(0, f['players'] - f['refs'])}</b>\n"
    )
    if f["starts"] == 0:
        text += ("\n<i>Счётчик /start включён только в версии 3.0 — у старых данных "
                 "воронка будет неполной.</i>")
    await reply_analytics(update, text)


async def retention_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "retention")
    r = retention_stats()
    text = (
        "🔁 <b>УДЕРЖАНИЕ (RETENTION)</b>\n\n"
        f"• D1 (вернулись на следующий день): <b>{r['d1_num']}</b> из "
        f"{r['d1_den']} = <b>{r['d1']:.1f}%</b>\n"
        f"• D7 (вернулись за неделю): <b>{r['d7_num']}</b> из "
        f"{r['d7_den']} = <b>{r['d7']:.1f}%</b>\n\n"
        "<i>Считается по первому появлению игрока (reg_date) и его игровым "
        "событиям (/bugs, /spin, промокоды).</i>"
    )
    await reply_analytics(update, text)


async def cmdstats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "cmdstats")
    counts = event_counts(30)
    if not counts:
        await reply_analytics(update, "📭 Событий пока нет.")
        return
    total = sum(c for _, c in counts)
    text = "🧮 <b>ИСПОЛЬЗОВАНИЕ КОМАНД И СОБЫТИЯ</b>\n\n"
    for label, cnt in counts:
        pct = cnt / total * 100 if total else 0
        text += f"• {esc(label)} — <b>{cnt}</b> ({pct:.1f}%)\n"
    text += f"\nВсего учтённых событий: <b>{total}</b>"
    await reply_analytics(update, text)


async def chats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "chats")
    chats = load_chats()
    if chats.empty:
        await reply_analytics(update, "📭 Реестр групп пуст.")
        return

    agg = chat_aggregates()
    rows = []
    for _, c in chats.iterrows():
        cid = _num(c["chat_id"], None)
        if cid is None:
            continue
        dt = parse_dt(c["added_at"]) or parse_dt(c["first_seen_at"])
        rows.append((dt, cid, str(c["title"]), str(c["added_at"]).strip() != "",
                     _num(c["active"], 0), agg.get(cid, {}).get("players", 0)))
    rows.sort(key=lambda x: (x[0] is None, -(x[0].timestamp() if x[0] else 0)))

    now = _now()
    text = "📅 <b>КОГДА ГРУППЫ БЫЛИ ДОБАВЛЕНЫ</b>\n\n"
    text += f"Всего групп в реестре: <b>{len(rows)}</b>\n"
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)
    text += ("За 7 дней: <b>%d</b> · За 30 дней: <b>%d</b>\n\n" % (
        sum(1 for r in rows if r[0] and r[0] >= week_ago),
        sum(1 for r in rows if r[0] and r[0] >= month_ago),
    ))

    for dt, cid, title, exact, active, players in rows[:30]:
        if dt is None:
            when = "дата неизвестна"
        else:
            days = (now - dt).days
            when = f"{dt.strftime('%d.%m.%Y')} ({days} дн. назад)"
            if not exact:
                when += " ≈"
        mark = "🟢" if active == 1 else "🔴"
        text += (f"{mark} {when} — {esc(title or 'Без названия')}\n"
                 f"    <code>{cid}</code> · 👥 {players} игр.\n")
    if len(rows) > 30:
        text += f"\n…и ещё {len(rows) - 30} групп (полный список — в /fullreport)"
    await reply_analytics(update, text)


async def groups_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "groups")
    users = load_users()
    if users.empty:
        await reply_analytics(update, "📭 База игроков пуста.")
        return
    agg = chat_aggregates()
    chats = load_chats()
    titles = {}
    if not chats.empty:
        for _, c in chats.iterrows():
            titles[_num(c["chat_id"], None)] = str(c["title"])

    group_stats = []
    for cid, data in agg.items():
        last = data.get("last_event")
        group_stats.append((cid, data["players"], data["bugs"], last))
    group_stats.sort(key=lambda x: x[2], reverse=True)

    text = "📋 <b>ГРУППЫ ИЗ БАЗЫ</b>\n\n"
    for i, (cid, players, bugs, last) in enumerate(group_stats[:30], 1):
        title = titles.get(cid) or "Без названия"
        text += (f"{i}. {esc(title)}\n"
                 f"    <code>{cid}</code> — 👥 {players} игр., 🐞 {bugs} жук."
                 f"{' · ' + last.strftime('%d.%m %H:%M') if last is not None else ''}\n")
    text += f"\nВсего групп: <b>{len(group_stats)}</b>"
    await reply_analytics(update, text)


async def topgroups_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "topgroups")
    agg = chat_aggregates()
    if not agg:
        await reply_analytics(update, "📭 Данных пока нет.")
        return
    chats = load_chats()
    titles = {}
    if not chats.empty:
        for _, c in chats.iterrows():
            titles[_num(c["chat_id"], None)] = str(c["title"])

    rows = sorted(agg.items(), key=lambda x: x[1]["bugs"], reverse=True)[:10]
    text = "🏟 <b>ТОП ГРУПП ПО АКТИВНОСТИ</b>\n\n"
    for i, (cid, data) in enumerate(rows, 1):
        players = data["players"] or 0
        avg = data["bugs"] / players if players else 0
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        text += (f"{medal} {esc(titles.get(cid) or 'Без названия')}\n"
                 f"    🐞 {data['bugs']} жук. · 👥 {players} игр. · "
                 f"среднее {avg:.1f}\n")
    await reply_analytics(update, text)


async def promos_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "promos")
    promos = load_promos()
    claims = load_claims()
    if promos.empty:
        await reply_analytics(
            update,
            "🎁 <b>Розыгрыши</b>\n\nПока не создано ни одного.\n"
            "Создать: <code>/game 10 КОД</code>"
        )
        return

    text = "🎁 <b>РОЗЫГРЫШИ И ПРОМОКОДЫ</b>\n\n"
    bc_labels = {"pending": "⏳ в очереди", "done": "✅ разослана",
                 "declined": "❌ без рассылки", "": "— не спрашивали"}
    for _, p in promos.tail(15).iterrows():
        code = p["code"]
        used = int((claims["code"] == code).sum()) if not claims.empty else 0
        bc = str(p.get("broadcast_status", "")).strip()
        text += (f"<code>{esc(code)}</code> — {used}/{_num(p['amount'])} карточек\n"
                 f"    статус: <b>{esc(p['status'])}</b> · создан {fmt_dt(p['created_at'], '%d.%m %H:%M')}\n"
                 f"    рассылка: {bc_labels.get(bc, esc(bc))}\n")
    if not claims.empty:
        text += "\n🏆 <b>Последние активации:</b>\n"
        for _, c in claims.tail(10).iterrows():
            text += (f"• {esc(c['username'])} — <code>{esc(c['code'])}</code> → "
                     f"{esc(c['bug_name'])} ({fmt_dt(c['claimed_at'], '%d.%m %H:%M')})\n")
    await reply_analytics(update, text)


async def events_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "events")
    ev = load_events()
    if ev.empty:
        await reply_analytics(update, "📭 Журнал событий пуст.")
        return
    tail = ev.dropna(subset=["_dt"]).sort_values("_dt").tail(40)
    text = "🧾 <b>ПОСЛЕДНИЕ СОБЫТИЯ</b>\n\n"
    for _, e in tail.iterrows():
        text += (f"{e['_dt'].strftime('%d.%m %H:%M')} · {esc(action_label(e['action']))} · "
                 f"u{fmt_id(e['user_id'])} · c{fmt_id(e['chat_id'])}\n")
    await reply_analytics(update, text)


async def globaltop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await log_admin_cmd(update, "globaltop")
    board = _leaderboard(load_users(), None, 20)
    if not board:
        await reply_analytics(update, "📭 Игроков пока нет.")
        return
    text = "🌍 <b>Глобальный топ игроков:</b>\n\n"
    for i, data in enumerate(board, 1):
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        text += f"{medal} {esc(data['name'])} — {data['total']} жуков\n"
    await reply_analytics(update, text)


# =====================================================================================
#                                   РОЗЫГРЫШИ
# =====================================================================================

def create_promo(code: str, amount: int, admin_id: int):
    """Создаёт розыгрыш. Возвращает (ok, сообщение)."""
    code = code.strip().upper()
    if not re.match(r"^[A-Z0-9_-]{2,32}$", code):
        return False, "Код может содержать только буквы, цифры, _ и - (2–32 символа)."
    if amount <= 0:
        return False, "Количество карточек должно быть больше нуля."
    if amount > 5000:
        return False, "Слишком много карточек (максимум 5000)."

    promos = load_promos()
    if not promos.empty and (promos["code"] == code).any():
        return False, f"Промокод <code>{esc(code)}</code> уже использовался."

    now = _now()
    new_row = {
        "code": code,
        "amount": amount,
        "winners_left": amount,
        "created_at": now.isoformat(),
        "created_by": int(admin_id),
        "announce_at": now.isoformat(),
        "announced_at": now.isoformat(),
        "broadcasted_at": "",
        "channel_message_id": 0,
        "status": "active",
        "claims_count": 0,
        "attempts": 0,
        "broadcast_status": "",
    }
    promos = pd.concat([promos, pd.DataFrame([new_row])], ignore_index=True)
    save_promos(promos)
    log_event(admin_id, None, "game_created", f"{code}:{amount}")
    return True, code


def promo_precheck(code: str, user_id: int):
    """Быстрая проверка кода до выдачи карточки (без списания)."""
    code = (code or "").strip().upper()
    promos = load_promos()
    if promos.empty:
        return {"ok": False, "reason": "not_found"}
    idx = promos.index[promos["code"] == code]
    if len(idx) == 0:
        return {"ok": False, "reason": "not_found"}
    i = idx[0]
    status = str(promos.at[i, "status"])
    left = _num(promos.at[i, "winners_left"])
    if status == "pending":
        return {"ok": False, "reason": "pending",
                "announce_at": parse_dt(promos.at[i, "announce_at"])}
    if status in ("finished", "expired") or left <= 0:
        return {"ok": False, "reason": "empty"}
    claims = load_claims()
    if not claims.empty:
        same = claims[(claims["code"] == code) & (claims["user_id"] == int(user_id))]
        if not same.empty:
            return {"ok": False, "reason": "already"}
    return {"ok": True}


def claim_promo(code: str, user_id: int, username: str, chat_id: int, bug_name: str):
    """Атомарно списывает карточку. Возвращает dict с результатом."""
    code = code.strip().upper()
    promos = load_promos()
    if promos.empty:
        return {"ok": False, "reason": "not_found"}
    idx = promos.index[promos["code"] == code]
    if len(idx) == 0:
        return {"ok": False, "reason": "not_found"}
    i = idx[0]
    status = str(promos.at[i, "status"])
    left = _num(promos.at[i, "winners_left"])
    announce_at = parse_dt(promos.at[i, "announce_at"])

    if status == "pending":
        return {"ok": False, "reason": "pending", "announce_at": announce_at}
    if status in ("finished", "expired") or left <= 0:
        return {"ok": False, "reason": "empty"}

    claims = load_claims()
    if not claims.empty:
        same = claims[(claims["code"] == code) & (claims["user_id"] == int(user_id))]
        if not same.empty:
            return {"ok": False, "reason": "already"}

    left -= 1
    promos.at[i, "winners_left"] = left
    promos.at[i, "claims_count"] = _num(promos.at[i, "claims_count"]) + 1
    if left <= 0:
        promos.at[i, "status"] = "finished"
    save_promos(promos)

    new_claim = {
        "code": code,
        "user_id": int(user_id),
        "username": username or "",
        "chat_id": int(chat_id),
        "bug_name": bug_name,
        "claimed_at": _now_iso(),
    }
    claims = pd.concat([claims, pd.DataFrame([new_claim])], ignore_index=True)
    save_claims(claims)
    return {"ok": True, "left": left, "amount": _num(promos.at[i, "amount"])}


_BROADCAST_LOCK = None


def _broadcast_lock():
    """Один замок на все рассылки: кнопка и фоновый воркер не должны дублировать."""
    global _BROADCAST_LOCK
    if _BROADCAST_LOCK is None:
        _BROADCAST_LOCK = asyncio.Lock()
    return _BROADCAST_LOCK


async def _spawn(app, coro):
    """Запускает фоновую задачу и держит ссылку, чтобы её не собрал GC."""
    task = asyncio.create_task(coro)
    app.bot_data.setdefault("bg_tasks", set()).add(task)
    task.add_done_callback(lambda t: app.bot_data["bg_tasks"].discard(t))
    return task


def _broadcast_text(amount: int) -> str:
    return (
        "🎁 <b>РОЗЫГРЫШ!</b>\n\n"
        f"В канале <a href=\"{CHANNEL_URL}\">{esc(CHANNEL_TITLE)}</a> есть "
        f"промокод на <b>{amount}</b> карточек.\n\n"
        "Зайди в канал, скопируй код и отправь боту в личку:\n"
        "<code>/promo КОД</code>\n\n"
        "Карточка достанется в группе, где ты играл последним."
    )


async def _send_promo_broadcast(app, code: str, amount: int):
    """Рассылает рекламу о промокоде по всем группам. Возвращает (ok, failed)."""
    chat_ids = all_chat_ids()
    ok, failed = 0, 0
    for cid in chat_ids:
        try:
            await app.bot.send_message(
                chat_id=cid,
                text=_broadcast_text(amount),
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("📢 За кодом в канал", url=CHANNEL_URL)
                ]]),
                disable_web_page_preview=True,
            )
            ok += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            failed += 1
            err = str(e).lower()
            if any(s in err for s in ("kicked", "not found", "deactivated",
                                      "chat not found", "user is deactivated")):
                mark_chat_left(cid)
            elif "too many requests" in err or "retry after" in err:
                await asyncio.sleep(3)
    logger.info("Промокод %s: рассылка ok=%s fail=%s", code, ok, failed)
    return ok, failed


async def _process_pending_broadcasts(app):
    """Выполняет рассылки, которые админ подтвердил кнопкой «Да, разослать».

    Устойчиво к перезапускам: если бот упал во время рассылки, после старта
    она продолжится (флаг broadcast_status).
    """
    async with _broadcast_lock():
        promos = load_promos()
        if promos.empty:
            return
        for i, row in promos.iterrows():
            if str(row.get("broadcast_status", "")).strip() != "pending":
                continue
            if str(row.get("broadcasted_at", "")).strip():
                continue

            code = str(row["code"]).upper()
            amount = _num(row["amount"], 0)

            ok, failed = await _send_promo_broadcast(app, code, amount)

            promos.at[i, "broadcasted_at"] = _now_iso()
            promos.at[i, "broadcast_status"] = "done"
            promos.at[i, "attempts"] = _num(row.get("attempts"), 0) + 1
            save_promos(promos)

            try:
                await app.bot.send_message(
                    chat_id=ADMIN_ID,
                    text=(f"✅ Рассылка по промокоду <code>{esc(code)}</code> завершена.\n"
                          f"Карточек: <b>{amount}</b>\n"
                          f"Успешно: {ok}, ошибок: {failed}\n\n"
                          f"Следить: /promos"),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass


async def promo_worker(app):
    """Фоновый воркер рассылок. Не требует APScheduler."""
    await asyncio.sleep(2)
    while True:
        try:
            await _process_pending_broadcasts(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("promo_worker error")
        await asyncio.sleep(PROMO_WORKER_INTERVAL)


# =====================================================================================
#                      ОБРОНЕННЫЕ КАРТЫ В НЕАКТИВНЫХ ГРУППАХ
# =====================================================================================

def _loot_caption(bug_name, rarity) -> str:
    return (
        "🎁 <b>Кто-то обронил карту — успей забрать!</b>\n\n"
        f"<b>{esc(bug_name)}</b>\n"
        f"{rarity_line(rarity)}\n\n"
        "Нажми на кнопку ниже, чтобы добавить жука в свою коллекцию."
    )


def _loot_keyboard(drop_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎁 Забрать карту", callback_data=f"loot_claim:{int(drop_id)}")
    ]])


async def _send_loot_message(app, chat_id, text, keyboard):
    """Отправляет текстовую карточку. Возвращает (message, ошибка)."""
    try:
        sent = await app.bot.send_message(chat_id=chat_id, text=text,
                                          parse_mode=ParseMode.HTML,
                                          reply_markup=keyboard)
        return sent, ""
    except Exception as e:
        return None, str(e)


async def _process_loot_drops(app):
    """Раз в проверку ищет группы, где не играли больше N дней, и кидает карту."""
    chats = load_chats()
    if chats.empty:
        return 0
    bug_list = get_bug_list()
    if not bug_list:
        return 0
    now = _now()
    loot = load_loot()
    next_id = 1
    if not loot.empty:
        ids = pd.to_numeric(loot["drop_id"], errors="coerce").dropna()
        next_id = int(ids.max()) + 1 if not ids.empty else 1
    threshold = timedelta(days=LOOT_INACTIVITY_DAYS)
    sent_count = 0

    for i, row in chats.iterrows():
        if _num(row.get("active"), 0) != 1:
            continue
        cid = _num(row.get("chat_id"), None)
        if cid is None:
            continue

        last_game = (parse_dt(row.get("last_game_at")) or
                     parse_dt(row.get("last_seen_at")) or
                     parse_dt(row.get("first_seen_at")))
        if last_game is None or now - last_game < threshold:
            continue

        previous = loot[loot["chat_id"] == cid] if not loot.empty else loot
        active_idx = []
        if not previous.empty:
            last_drop = pd.to_datetime(previous["dropped_at"], errors="coerce").max()
            # одна карта на период тишины: если после последней игры карту уже
            # кидали — ждём, пока в группе снова не начнут играть
            if pd.notna(last_drop) and last_drop.to_pydatetime() >= last_game:
                continue
            active_idx = previous.index[previous["status"] == "active"].tolist()

        bug_name = random.choice(bug_list)
        rarity = roll_rarity(None)
        text = _loot_caption(bug_name, rarity)
        keyboard = _loot_keyboard(next_id)

        sent = None
        last_err = ""
        image_path = get_bug_image_path(bug_name)
        if image_path and os.path.exists(image_path):
            try:
                with open(image_path, "rb") as photo:
                    sent = await app.bot.send_photo(
                        chat_id=cid, photo=photo, caption=text[:1024],
                        parse_mode=ParseMode.HTML, reply_markup=keyboard)
            except Exception as e:
                last_err = str(e)
                logger.warning("Не удалось отправить фото-карту в %s: %s", cid, e)
        if sent is None:
            sent, err = await _send_loot_message(app, cid, text, keyboard)
            if err:
                last_err = err
        if sent is None:
            err = last_err.lower()
            if any(s in err for s in ("kicked", "not found", "deactivated",
                                      "chat not found", "user is deactivated")):
                mark_chat_left(cid)
            logger.warning("Не удалось отправить оброненную карту в %s: %s", cid, last_err)
            continue

        # новая карта отправлена — старые активные карты в этом чате закрываем
        for j in active_idx:
            loot.at[j, "status"] = "expired"

        new_row = {
            "drop_id": int(next_id),
            "chat_id": int(cid),
            "message_id": int(getattr(sent, "message_id", 0) or 0),
            "bug_name": bug_name,
            "rarity": rarity,
            "dropped_at": now.isoformat(),
            "status": "active",
            "claimed_by": "",
            "claimed_at": "",
        }
        loot = pd.concat([loot, pd.DataFrame([new_row])], ignore_index=True)
        save_loot(loot)
        next_id += 1
        sent_count += 1
        logger.info("Оброненная карта в чат %s: %s (%s)", cid, bug_name, rarity)

    return sent_count


async def loot_worker(app):
    await asyncio.sleep(10)
    while True:
        try:
            await _process_loot_drops(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("loot_worker error")
        await asyncio.sleep(LOOT_CHECK_INTERVAL)


async def loot_claim_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Кнопка «Забрать карту» у оброненной карты."""
    query = update.callback_query
    data = str(getattr(query, "data", "") or "")
    if not data.startswith("loot_claim:"):
        await query.answer()
        return
    user = update.effective_user
    chat = update.effective_chat
    try:
        drop_id = int(data.split(":", 1)[1])
    except Exception:
        await query.answer("Некорректная карта", show_alert=True)
        return

    loot = load_loot()
    idx = loot.index[loot["drop_id"] == drop_id] if not loot.empty else []
    if len(idx) == 0:
        await query.answer("Карта не найдена", show_alert=True)
        return
    i = idx[0]
    row = loot.iloc[i]
    status = str(row.get("status", "")).strip()
    if status != "active":
        msg = "Эту карту уже забрали" if status == "claimed" else "Карта уже недоступна"
        await query.answer(msg, show_alert=True)
        return
    if _num(row.get("chat_id"), None) != int(chat.id):
        await query.answer("Эта карта из другого чата", show_alert=True)
        return

    bug_name = str(row.get("bug_name", "")).strip()
    rarity = normalize_rarity(row.get("rarity")) or roll_rarity(None)
    if not bug_name:
        await query.answer("Карта повреждена", show_alert=True)
        return

    info = grant_bug_to_user(user.id, user.username or user.first_name,
                             int(chat.id), bug_name, rarity=rarity, source="loot")
    log_event(user.id, int(chat.id), "loot_claim", bug_name)

    loot.at[i, "status"] = "claimed"
    loot.at[i, "claimed_by"] = str(int(user.id))
    loot.at[i, "claimed_at"] = _now_iso()
    save_loot(loot)

    await query.answer("Карта твоя! 🎉")
    new_text = (
        f"🎁 Карту забрал {user.mention_html()}!\n\n"
        f"<b>{esc(bug_name)}</b>\n"
        f"{rarity_line(rarity)}\n\n"
        f"{rarity_boost_line(rarity)}\n\n"
        "Жук добавлен в коллекцию. Открыть профиль: /profile"
    )
    updated = False
    empty_kb = InlineKeyboardMarkup([])
    try:
        await query.edit_message_caption(caption=new_text[:1024],
                                         parse_mode=ParseMode.HTML,
                                         reply_markup=empty_kb)
        updated = True
    except Exception:
        pass
    if not updated:
        try:
            await query.edit_message_text(text=new_text, parse_mode=ParseMode.HTML,
                                          reply_markup=empty_kb)
            updated = True
        except Exception:
            pass
    if not updated:
        try:
            await context.bot.send_message(chat_id=chat.id, text=new_text,
                                           parse_mode=ParseMode.HTML)
        except Exception:
            pass


async def game_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    args = context.args or []
    usage = (
        "🎁 <b>Создание розыгрыша</b>\n\n"
        "Формат: <code>/game КОЛИЧЕСТВО КОД</code>\n"
        "Пример: <code>/game 10 ZUUK2026</code>\n\n"
        "• КОЛИЧЕСТВО — сколько карточек разыгрываем\n"
        "• Промокод создаётся сразу и сразу работает\n"
        "• Участие: <code>/promo КОД</code> в личке с ботом\n"
        "• Карточка приходит в группу, где игрок играл последним\n"
        "• После создания бот спросит, рассылать ли рекламу по чатам"
    )
    if len(args) < 2:
        await _reply_plain(update, usage)
        return

    try:
        amount = int(str(args[0]).replace(" ", ""))
    except Exception:
        await _reply_plain(update, "❌ Количество должно быть числом.\n\n" + usage)
        return
    code = str(args[1]).strip()

    ok, result = create_promo(code, amount, update.effective_user.id)
    if not ok:
        await _reply_plain(update, f"❌ {result}")
        return

    await log_admin_cmd(update, "game")
    text = (
        "✅ <b>Промокод создан и уже активен!</b>\n\n"
        f"• Код: <code>{esc(result)}</code>\n"
        f"• Карточек: <b>{amount}</b>\n"
        "• Игроки вводят: <code>/promo {esc(result)}</code> в личке с ботом\n"
        f"• Карточка уходит в группу, где игрок играл последним\n"
        f"• В канале {esc(CHANNEL_TITLE)} код публикуешь ты сам — бот туда не пишет\n\n"
        f"📣 Разослать рекламу по чатам, что в канале {esc(CHANNEL_TITLE)} есть промокод?"
    )
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Да, разослать", callback_data=f"promo_bc:{result}"),
        InlineKeyboardButton("❌ Не рассылать", callback_data=f"promo_no:{result}"),
    ]])
    await update.message.reply_text(text, parse_mode=ParseMode.HTML,
                                    reply_markup=keyboard)


async def promo_broadcast_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Кнопки под /game: рассылать рекламу по чатам или нет."""
    query = update.callback_query
    await query.answer()
    if not is_admin(update):
        return

    data = str(query.data or "")
    action, _, code = data.partition(":")
    code = code.strip().upper()

    promos = load_promos()
    idx = promos.index[promos["code"] == code] if not promos.empty else []
    if len(idx) == 0:
        await query.edit_message_text("❌ Промокод не найден.")
        return
    i = idx[0]

    if action == "promo_bc":
        if str(promos.at[i, "broadcast_status"]).strip() == "done":
            await query.edit_message_text(
                f"ℹ️ По коду <code>{esc(code)}</code> рассылка уже была выполнена.",
                parse_mode=ParseMode.HTML,
            )
            return
        promos.at[i, "broadcast_status"] = "pending"
        promos.at[i, "broadcasted_at"] = ""
        save_promos(promos)
        await query.edit_message_text(
            f"🚀 <b>Рассылка запущена!</b>\n\n"
            f"Код: <code>{esc(code)}</code>\n"
            f"Бот разошлёт рекламу по всем чатам и пришлёт отчёт.\n"
            f"Не забудь опубликовать код в канале {esc(CHANNEL_TITLE)}.\n\n"
            f"Следить: /promos",
            parse_mode=ParseMode.HTML,
        )
        await _spawn(context.application,
                     _process_pending_broadcasts(context.application))
    else:
        promos.at[i, "broadcast_status"] = "declined"
        save_promos(promos)
        await query.edit_message_text(
            f"👍 Ок, без рассылки.\n\n"
            f"Промокод <code>{esc(code)}</code> уже активен — игроки могут вводить "
            f"<code>/promo {esc(code)}</code> в личке с ботом.\n"
            f"Не забудь опубликовать код в канале {esc(CHANNEL_TITLE)}.",
            parse_mode=ParseMode.HTML,
        )


async def handle_promo_claim(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str):
    """Общая логика ввода промокода (из /promo и из deep-link)."""
    user = update.effective_user
    chat = update.effective_chat
    code = (code or "").strip().upper()

    if chat.type != "private":
        await update.message.reply_text(
            "🎁 Промокод вводится в <b>личных сообщениях</b> с ботом.\n"
            "Напиши мне в личку: <code>/promo КОД</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    if not code:
        await update.message.reply_text(
            "🎁 <b>Ввод промокода</b>\n\n"
            "Отправь: <code>/promo КОД</code>\n"
            f"Промокоды публикуются в канале {CHANNEL_TITLE}\n\n"
            "Пример: <code>/promo ZUUK2026</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    # 1. сначала проверяем сам код (чтобы неверный код не путал игрока)
    pre = promo_precheck(code, user.id)
    if not pre["ok"]:
        reason = pre["reason"]
        if reason == "not_found":
            await update.message.reply_text(
                "❌ Такого промокода нет. Проверь код (без пробелов) и попробуй снова.\n"
                f"Актуальные коды — в канале {CHANNEL_TITLE}"
            )
        elif reason == "pending":
            await update.message.reply_text(
                "⏳ Этот розыгрыш ещё не активирован. Попробуй чуть позже.\n"
                f"Следи за каналом {CHANNEL_TITLE}"
            )
        elif reason == "empty":
            await update.message.reply_text(
                "😔 Этот промокод уже разобрали — карточки закончились.\n"
                f"Не пропусти следующий: {CHANNEL_TITLE}"
            )
        elif reason == "already":
            await update.message.reply_text("🙌 Ты уже получал карточку по этому промокоду.")
        else:
            await update.message.reply_text("❌ Не удалось активировать промокод. Попробуй позже.")
        return

    # 2. нужно знать, в какую группу отдавать карточку
    chat_id, _ = last_played_chat(user.id)
    if chat_id is None:
        await update.message.reply_text(
            "⚠️ Сначала сыграй в группе: напиши /bugs в чате, где есть бот.\n"
            "Карточка из промокода приходит именно в ту группу, где ты играл последним."
        )
        return

    bug_list = get_bug_list()
    if not bug_list:
        await update.message.reply_text("⚠️ База жуков пуста, попробуй позже.")
        return
    bug_name = random.choice(bug_list)

    result = claim_promo(code, user.id, user.username or user.first_name, chat_id, bug_name)

    if not result["ok"]:
        reason = result["reason"]
        if reason == "not_found":
            await update.message.reply_text(
                "❌ Такого промокода нет. Проверь код (без пробелов) и попробуй снова.\n"
                f"Актуальные коды — в канале {CHANNEL_TITLE}"
            )
        elif reason == "pending":
            await update.message.reply_text(
                "⏳ Этот розыгрыш ещё не активирован. Попробуй чуть позже.\n"
                f"Следи за каналом {CHANNEL_TITLE}"
            )
        elif reason == "empty":
            await update.message.reply_text(
                "😔 Этот промокод уже разобрали — карточки закончились.\n"
                f"Не пропусти следующий: {CHANNEL_TITLE}"
            )
        elif reason == "already":
            await update.message.reply_text("🙌 Ты уже получал карточку по этому промокоду.")
        else:
            await update.message.reply_text("❌ Не удалось активировать промокод. Попробуй позже.")
        return

    # карточка в ту группу, где играл последний раз
    info = grant_bug_to_user(user.id, user.username or user.first_name,
                             chat_id, bug_name, source="promo")
    rarity = info["rarity"]
    log_event(user.id, chat_id, "promo_claim", f"{code}:{bug_name}")

    chats = load_chats()
    group_title = ""
    if not chats.empty:
        m = chats[chats["chat_id"] == chat_id]
        if not m.empty:
            group_title = str(m.iloc[0]["title"])

    caption = (
        "🎁 <b>Промокод активирован!</b>\n\n"
        f"{user.mention_html()} получает карточку <b>{esc(bug_name)}</b>!\n"
        f"{rarity_line(rarity)}\n\n"
        f"{rarity_boost_line(rarity)}\n\n"
        f"Промокод: <code>{esc(code)}</code> · осталось карточек: <b>{result['left']}</b>"
    )

    sent_to_group = False
    image_path = get_bug_image_path(bug_name)
    try:
        if image_path and os.path.exists(image_path):
            with open(image_path, "rb") as photo:
                await context.bot.send_photo(chat_id=chat_id, photo=photo,
                                             caption=caption, parse_mode=ParseMode.HTML)
        else:
            await context.bot.send_message(chat_id=chat_id, text=caption,
                                           parse_mode=ParseMode.HTML)
        sent_to_group = True
    except Exception as e:
        logger.warning("Не удалось отправить карточку в чат %s: %s", chat_id, e)

    if sent_to_group:
        where = (f"в группу «{esc(group_title)}»" if group_title.strip()
                 else "в группу, где ты играл последним")
        await update.message.reply_text(
            f"✅ Код принят! Карточка <b>{esc(bug_name)}</b> "
            f"({RARITY_EMOJI[rarity]} {esc(rarity)}) отправлена {where}.\n"
            f"Осталось карточек: <b>{result['left']}</b>",
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            f"✅ Код принят! Карточка <b>{esc(bug_name)}</b> "
            f"({RARITY_EMOJI[rarity]} {esc(rarity)}) добавлена в твою коллекцию "
            f"(группа <code>{chat_id}</code>).\n"
            f"Проверь /profile в этой группе.\n"
            f"Осталось карточек: <b>{result['left']}</b>",
            parse_mode=ParseMode.HTML,
        )


async def promo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    code = args[0] if args else ""
    if not code and update.effective_chat.type == "private":
        await handle_promo_claim(update, context, "")
        return
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "🎁 Промокод вводится в <b>личных сообщениях</b> с ботом.\n"
            "Напиши мне в личку: <code>/promo КОД</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    await handle_promo_claim(update, context, code)


# =====================================================================================
#                                     /SPIN
# =====================================================================================

async def spin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text(
            "🎡 /spin работает только в группах!\n"
            "Добавь бота в группу и крути рулетку там."
        )
        return

    ensure_chat(chat, "event", user.id)
    chat_id = int(chat.id)
    spins = load_spins()
    idx = spins.index[spins["chat_id"] == chat_id]

    last_spin = None
    if len(idx) > 0:
        last_spin = parse_dt(spins.at[idx[0], "last_spin_at"])

    if last_spin:
        elapsed = _now() - last_spin
        if elapsed < timedelta(hours=SPIN_COOLDOWN_HOURS):
            remain = timedelta(hours=SPIN_COOLDOWN_HOURS) - elapsed
            hours = int(remain.total_seconds() // 3600)
            minutes = int((remain.total_seconds() % 3600) // 60)
            await update.message.reply_text(
                f"⏳ Рулетка уже крутилась в этой группе.\n"
                f"Следующая прокрутка через {hours} ч. {minutes} мин.\n\n"
                f"<i>1 прокрутка на всю группу раз в {SPIN_COOLDOWN_HOURS} часов.</i>\n\n"
                "🎁 А пока получи бонусы за друзей: /ref — за каждого приглашённого "
                "даём 3 жука и сбрасываем кулдаун всей группе!",
                parse_mode=ParseMode.HTML,
            )
            return

    success = random.random() < SPIN_RESET_CHANCE
    reset_count = 0
    if success:
        reset_count = reset_cooldown_in_chat(chat_id)

    now = _now()
    if len(idx) > 0:
        i = idx[0]
        spins.at[i, "last_spin_at"] = now.isoformat()
        spins.at[i, "total_spins"] = _num(spins.at[i, "total_spins"]) + 1
        spins.at[i, "total_resets"] = _num(spins.at[i, "total_resets"]) + (1 if success else 0)
        spins.at[i, "last_user_id"] = int(user.id)
    else:
        new_row = {
            "chat_id": chat_id,
            "last_spin_at": now.isoformat(),
            "total_spins": 1,
            "total_resets": 1 if success else 0,
            "last_user_id": int(user.id),
        }
        spins = pd.concat([spins, pd.DataFrame([new_row])], ignore_index=True)
    save_spins(spins)
    touch_chat_activity(chat_id, timestamp=now)

    log_event(user.id, chat_id, "spin", "reset" if success else "fail")

    chance = int(SPIN_RESET_CHANCE * 100)
    if success:
        text = (
            "🎰 <b>ДЖЕКПОТ!</b> 🎉\n\n"
            f"{user.mention_html()} крутит рулетку — и выпадает <b>сброс кулдауна</b>!\n"
            f"⚡ Кулдаун сброшен у <b>всей группы</b> ({reset_count} игр.).\n\n"
            "Скорее пишите /bugs!"
        )
    else:
        text = (
            "🎰 <b>Рулетка</b>\n\n"
            f"{user.mention_html()} крутит рулетку…\n"
            f"Выпало: <b>пусто</b> 😢 Шанс сброса был {chance}%.\n\n"
            f"Следующая прокрутка группы через {SPIN_COOLDOWN_HOURS} ч.\n\n"
            "🎁 Не хочешь ждать? /ref — за каждого друга даём 3 жука "
            "и сбрасываем кулдаун всей группе. А ещё можно поймать жука: /bugs"
        )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


# =====================================================================================
#                              АДМИН: УПРАВЛЕНИЕ БАЗАМИ
# =====================================================================================

async def del_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    keyboard = [[InlineKeyboardButton("🗑️ ДА, УДАЛИТЬ ВСЁ", callback_data="confirm_delete")],
                [InlineKeyboardButton("❌ Отмена", callback_data="cancel_delete")]]
    await update.message.reply_text(
        "⚠️ <b>Вы уверены?</b>\n\nБудут очищены игроки, рефералы, журнал событий, "
        "аналитика, розыгрыши и спины.\n"
        "<i>Реестр групп (chats.csv) сохранится, чтобы не потерять даты добавления.</i>",
        reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML)


async def delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(update):
        return
    if query.data == "cancel_delete":
        await query.edit_message_text("✅ Отменено.")
        return
    if query.data == "confirm_delete":
        _write_csv(pd.DataFrame(columns=USERS_COLUMNS), USERS_FILE)
        _write_csv(pd.DataFrame(columns=SULKI_COLUMNS), SULKI_FILE)
        _write_csv(pd.DataFrame(columns=EX_COLUMNS), EX_FILE)
        _write_csv(pd.DataFrame(columns=ANALYTICS_COLUMNS), ANALYTICS_FILE)
        _write_csv(pd.DataFrame(columns=PROMOS_COLUMNS), PROMOS_FILE)
        _write_csv(pd.DataFrame(columns=CLAIMS_COLUMNS), CLAIMS_FILE)
        _write_csv(pd.DataFrame(columns=SPINS_COLUMNS), SPINS_FILE)
        _write_csv(pd.DataFrame(columns=DROPS_COLUMNS), DROPS_FILE)
        _write_csv(pd.DataFrame(columns=LOOT_COLUMNS), LOOT_FILE)
        await query.edit_message_text(
            "✅ <b>Все базы данных очищены!</b>\n"
            "<i>Реестр групп сохранён.</i>",
            parse_mode=ParseMode.HTML,
        )


async def an_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("⚠️ Ответьте на сообщение и напишите /an")
        return
    replied_msg = update.message.reply_to_message
    users = load_users()
    if users.empty:
        await update.message.reply_text("База игроков пуста.")
        return

    chat_ids = all_chat_ids()
    past_time = (_now() - timedelta(hours=COOLDOWN_HOURS + 1)).isoformat()
    users["last_command_time"] = past_time
    save_users(users)

    status_msg = await update.message.reply_text(f"🚀 Рассылка в {len(chat_ids)} чатов...")
    success, error = 0, 0
    ad_postfix = ("🎉 <b>Только благодаря этой рекламе кулдаун на ловлю жуков был сброшен!</b> "
                  "Скорее пишите /bugs!")
    for chat_id in chat_ids:
        try:
            await replied_msg.copy(chat_id=chat_id)
            await context.bot.send_message(chat_id=chat_id, text=ad_postfix,
                                           parse_mode=ParseMode.HTML)
            success += 1
            await asyncio.sleep(0.1)
        except Exception:
            error += 1
    await status_msg.edit_text(f"✅ <b>Готово!</b> Успешно: {success}, Ошибок: {error}",
                               parse_mode=ParseMode.HTML)


async def do_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    await update.message.reply_text("📦 Собираю базы данных...")
    files = [
        (USERS_FILE, "Users.csv"),
        (SULKI_FILE, "Sulki.csv"),
        (EX_FILE, "ex.csv"),
        (ANALYTICS_FILE, "analytics.csv"),
        (CHATS_FILE, "chats.csv"),
        (PROMOS_FILE, "promos.csv"),
        (CLAIMS_FILE, "promo_claims.csv"),
        (SPINS_FILE, "spins.csv"),
        (DROPS_FILE, "drops.csv"),
        (LOOT_FILE, "loot.csv"),
        (BUGS_LIST_FILE, "bugs_list.json"),
        (MAPPING_FILE, "mapping.json"),
    ]
    for path, name in files:
        if os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    await update.message.reply_document(document=f, filename=name)
                await asyncio.sleep(0.5)
            except Exception as e:
                await update.message.reply_text(f"❌ Ошибка ({name}): {e}")


async def deluser_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if user.id != ADMIN_ID:
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("⚠️ Ответьте на сообщение командой /deluser.")
        return
    target_id = int(update.message.reply_to_message.from_user.id)
    if chat.type not in ("group", "supergroup"):
        return
    chat_id = int(chat.id)
    users = load_users()
    user_row = users[(users["user_id"] == target_id) & (users["chat_id"] == chat_id)]
    if user_row.empty:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    users = users.drop(user_row.index)
    save_users(users)
    await update.message.reply_text("✅ <b>Пользователь удален.</b>", parse_mode=ParseMode.HTML)


async def fixbugs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    msg = await update.message.reply_text("🔄 Перекачиваю архив...")
    success = download_and_extract_bugs()
    if success:
        await msg.edit_text("✅ <b>Успешно! Жуки перекачаны.</b>", parse_mode=ParseMode.HTML)
    else:
        await msg.edit_text("❌ Ошибка при скачивании.")


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Ошибка при обработке обновления", exc_info=context.error)


# =====================================================================================
#                                  ЗАПУСК БОТА
# =====================================================================================

async def post_init(application):
    public_commands = [
        BotCommand("bugs", "🐞 Поймать жука"),
        BotCommand("spin", "🎡 Рулетка группы (12 ч)"),
        BotCommand("promo", "🎁 Ввести промокод"),
        BotCommand("ref", "🔗 Моя реф. ссылка"),
        BotCommand("profile", "👤 Мой профиль и редкости"),
        BotCommand("shans", "🍀 Шансы редкостей"),
        BotCommand("top", "🏆 Топ игроков"),
        BotCommand("help", "📜 Помощь"),
    ]
    admin_commands = [
        BotCommand("stats", "📈 Статистика"),
        BotCommand("fullreport", "📦 Полный отчёт в TXT"),
        BotCommand("ex", "📊 Графики 7 дней"),
        BotCommand("exall", "📊 Графики за всё время"),
        BotCommand("hours", "🕒 Активность по часам"),
        BotCommand("starts", "🚀 Нажатия /start"),
        BotCommand("funnel", "🧭 Воронка"),
        BotCommand("retention", "🔁 Удержание D1/D7"),
        BotCommand("cmdstats", "🧮 Использование команд"),
        BotCommand("chats", "📅 Когда добавлены группы"),
        BotCommand("groups", "📋 Группы из базы"),
        BotCommand("topgroups", "🏟 Топ групп"),
        BotCommand("promos", "🎁 Розыгрыши"),
        BotCommand("events", "🧾 Последние события"),
        BotCommand("globaltop", "🌍 Глобальный топ"),
        BotCommand("game", "🎁 Создать розыгрыш"),
        BotCommand("adminhelp", "👑 Админ-справка"),
    ]
    try:
        await application.bot.set_my_commands(public_commands)
        if BotCommandScopeChat is not None:
            await application.bot.set_my_commands(
                public_commands + admin_commands,
                scope=BotCommandScopeChat(chat_id=ADMIN_ID),
            )
    except Exception as e:
        logger.warning("Не удалось установить команды: %s", e)

    # фоновый воркер розыгрышей (без внешнего планировщика)
    application.bot_data["promo_task"] = asyncio.create_task(promo_worker(application))
    # фоновый воркер оброненных карт в неактивных группах
    application.bot_data["loot_task"] = asyncio.create_task(loot_worker(application))


def main():
    if not BOT_TOKEN:
        print("❌ Не задан BOT_TOKEN (переменная окружения).")
        return
    print("\n" + "=" * 40 + "\n🤖 ЗАПУСК БОТА v3.2...\n" + "=" * 40)
    init_csv_files()
    if not get_bug_list():
        download_and_extract_bugs()

    app = ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).build()

    # игроки
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("bugs", bugs_command))
    app.add_handler(CommandHandler("spin", spin_command))
    app.add_handler(CommandHandler("promo", promo_command))
    app.add_handler(CommandHandler("ref", ref_command))
    app.add_handler(CommandHandler("profile", profile_command))
    app.add_handler(CommandHandler("shans", shans_command))
    app.add_handler(CommandHandler("top", top_command))
    app.add_handler(CommandHandler("help", help_command))

    # админ
    app.add_handler(CommandHandler("adminhelp", adminhelp_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("fullreport", fullreport_command))
    app.add_handler(CommandHandler("ex", ex_command))
    app.add_handler(CommandHandler("exall", exall_command))
    app.add_handler(CommandHandler("hours", hours_command))
    app.add_handler(CommandHandler("starts", starts_command))
    app.add_handler(CommandHandler("funnel", funnel_command))
    app.add_handler(CommandHandler("retention", retention_command))
    app.add_handler(CommandHandler("cmdstats", cmdstats_command))
    app.add_handler(CommandHandler("chats", chats_command))
    app.add_handler(CommandHandler("groups", groups_command))
    app.add_handler(CommandHandler("topgroups", topgroups_command))
    app.add_handler(CommandHandler("promos", promos_command))
    app.add_handler(CommandHandler("events", events_command))
    app.add_handler(CommandHandler("globaltop", globaltop_command))
    app.add_handler(CommandHandler("game", game_command))
    app.add_handler(CommandHandler("an", an_command))
    app.add_handler(CommandHandler("do", do_command))
    app.add_handler(CommandHandler("deluser", deluser_command))
    app.add_handler(CommandHandler("del", del_command))
    app.add_handler(CommandHandler("fixbugs", fixbugs_command))

    # группы
    new_members_filter = getattr(getattr(filters, "StatusUpdate", None),
                                 "NEW_CHAT_MEMBERS", None)
    if new_members_filter is not None:
        app.add_handler(MessageHandler(new_members_filter, new_chat_member))
    app.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    app.add_handler(CallbackQueryHandler(delete_callback,
                                         pattern="^(confirm_delete|cancel_delete)$"))
    app.add_handler(CallbackQueryHandler(promo_broadcast_callback,
                                         pattern="^promo_(bc|no):"))
    app.add_handler(CallbackQueryHandler(loot_claim_callback,
                                         pattern="^loot_claim:"))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_error_handler(on_error)

    print("✅ Бот успешно запущен!\n")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
