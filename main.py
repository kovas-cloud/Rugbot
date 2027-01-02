"""Telegram rug scanner bot. Settings come from environment variables:
BOT_TOKEN, ADMIN_ID, SUPPORT_CONTACT (required), FREE_SCANS_PER_DAY, SUB_PRICE_STARS, SUB_SCANS."""
import asyncio
import html
import logging
import os
import random
import re
import secrets
import sqlite3
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.types import (BotCommand, CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb,
                           LabeledPrice, LinkPreviewOptions, Message, PreCheckoutQuery)

import stickers


EVM = {"ethereum": "1", "bsc": "56", "polygon": "137", "arbitrum": "42161",
       "base": "8453", "avalanche": "43114", "optimism": "10", "linea": "59144"}
ALIASES = {"eth": "ethereum", "bnb": "bsc", "arb": "arbitrum", "avax": "avalanche",
           "op": "optimism", "matic": "polygon", "sol": "solana"}
EVM_RE = re.compile(r"0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")
SOL_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
DEAD = {"0x" + "0" * 40, "0x000000000000000000000000000000000000dead"}
CHAIN_WORDS = set(EVM) | set(ALIASES) | {"solana"}
DEEP_POOL = 1_000_000  # big established pools often have unlocked LP for normal reasons
CACHE_SECONDS = 180


class ScanError(Exception):
    """Message is safe to show to the user."""


@dataclass
class Report:
    chain: str
    address: str
    symbol: str = "?"
    liquidity: float | None = None
    age_days: float | None = None
    url: str | None = None
    lp_locked: float | None = None
    buy_tax: float | None = None
    sell_tax: float | None = None
    findings: list[tuple[str, str]] = field(default_factory=list)  # (level, text)

    def add(self, level: str, text: str):
        self.findings.append((level, text))

    def count(self, level: str) -> int:
        return sum(1 for lv, _ in self.findings if lv == level)

    @property
    def verdict(self) -> str:
        if self.count("critical"):
            return "trap"
        if self.count("high") or self.count("warn") >= 3:
            return "high"
        if self.count("unknown"):
            return "unverified"
        return "caution" if self.count("warn") else "clean"


def find_token(text: str) -> tuple[str | None, str] | None:
    """Returns (chain or None, address) from free text such as 'bsc 0xabc...'."""
    words = re.findall(r"[a-z]+", text.lower())
    chain = next((ALIASES.get(w, w) for w in words if ALIASES.get(w, w) in EVM), None)
    if m := EVM_RE.search(text):
        return chain, m[0].lower()
    if m := SOL_RE.search(text):
        return "solana", m[0]
    return None


def num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def pool_usd(p: dict) -> float:
    """Pool size in dollars. Fakes fill a pool with their own worthless coin to show billions,
    so when there is almost no real money on the other side, count only that money."""
    liq = p.get("liquidity") or {}
    shown, quote = num(liq.get("usd")) or 0, num(liq.get("quote"))
    price, native = num(p.get("priceUsd")), num(p.get("priceNative"))
    if quote is None or not price or not native:
        return shown
    real = quote * price / native
    return min(shown, 2 * real) if real < shown * 0.01 else shown


def flag(d: dict, key: str) -> bool | None:
    return None if d.get(key) in (None, "") else str(d[key]) == "1"


def lock_end(value) -> datetime | None:
    try:
        s = str(value)
        if s.isdigit():
            return datetime.fromtimestamp(int(s), timezone.utc)
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


class Scanner:
    def __init__(self, session: aiohttp.ClientSession):
        self.s = session
        self.cache: dict[tuple, tuple[float, Report]] = {}
        self.slots = asyncio.Semaphore(5)

    async def _get(self, name: str, url: str, **params):
        for attempt in range(3):
            try:
                async with self.slots, self.s.get(
                        url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        data = await r.json(content_type=None)
                        # GoPlus reports rate limits as HTTP 200 with code 4029
                        if not (isinstance(data, dict) and data.get("code") == 4029):
                            return data
                    elif r.status in (400, 404):
                        raise ScanError(f"{name} has no data for this token.")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                pass
            if attempt < 2:
                await asyncio.sleep(3)
        raise ScanError(f"{name} is busy or down. Try again in a minute.")

    async def pools(self, address: str, chain: str | None) -> list[dict]:
        if chain:
            data = await self._get("DexScreener", f"https://api.dexscreener.com/token-pairs/v1/{chain}/{address}")
        else:
            data = (await self._get("DexScreener", "https://api.dexscreener.com/latest/dex/search", q=address) or {}).get("pairs")
        if data is not None and not isinstance(data, list):
            raise ScanError("DexScreener sent an unexpected reply. Try again in a minute.")
        same = (lambda a: a == address) if chain == "solana" else (lambda a: str(a).lower() == address.lower())
        return [p for p in data or [] if same((p.get("baseToken") or {}).get("address"))]

    async def search(self, name: str) -> list[dict]:
        """Finds tokens by name or ticker. Copies are common, so callers must show chain and address."""
        words = re.findall(r"[^\s$]+", name.lower())
        chain = next((ALIASES.get(w, w) for w in words if w in CHAIN_WORDS), None) if len(words) > 1 else None
        if chain:
            words = [w for w in words if w not in CHAIN_WORDS]
        query = " ".join(words)[:40]
        if len(query) < 2:
            return []
        data = await self._get("DexScreener", "https://api.dexscreener.com/latest/dex/search", q=query)
        found: dict[tuple, dict] = {}
        for p in (data or {}).get("pairs") or []:
            base, ch = p.get("baseToken") or {}, p.get("chainId")
            symbol, full = str(base.get("symbol") or ""), str(base.get("name") or "")
            if (ch not in EVM and ch != "solana") or (chain and ch != chain) or query not in f"{symbol} {full}".lower():
                continue
            address = str(base.get("address") or "")
            address = address if ch == "solana" else address.lower()
            if find_token(address) is None:
                continue
            liq = pool_usd(p)
            volume = num((p.get("volume") or {}).get("h24")) or 0
            t = found.setdefault((ch, address), {"chain": ch, "address": address, "symbol": symbol, "liq": 0, "volume": 0,
                                                 "exact": symbol.lower() == query or full.lower() == query})
            t["liq"] += liq
            t["volume"] += volume
        # Fake pools show huge liquidity with no trading, so liquidity only counts as far as volume backs it
        return sorted(found.values(), key=lambda t: (t["exact"], min(t["liq"], t["volume"] * 20)), reverse=True)[:5]

    async def liquidity(self, chain: str, address: str) -> float:
        return sum(pool_usd(p) for p in await self.pools(address, chain))

    async def scan(self, address: str, chain: str | None = None) -> Report:
        key = (chain, address)
        hit = self.cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
        pool_error = None
        try:
            pools = await self.pools(address, chain)
        except ScanError as e:
            if not chain:
                raise
            pools, pool_error = [], e
        if not chain:
            known = [p for p in pools if p.get("chainId") in EVM]
            if not known:
                raise ScanError("No trading pool found for that address. If it is brand new, "
                                "add the chain, like: bsc 0x...")
            chain = max(known, key=lambda p: pool_usd(p))["chainId"]
        pools = [p for p in pools if p.get("chainId") == chain]
        r = Report(chain, address)
        if pools:
            usd = [pool_usd(p) for p in pools]
            top = pools[usd.index(max(usd))]
            r.liquidity, r.url = sum(usd), top.get("url")
            r.symbol = str((top.get("baseToken") or {}).get("symbol") or "?")
            born = [p["pairCreatedAt"] for p in pools if num(p.get("pairCreatedAt"))]
            if born:
                r.age_days = max(0, (time.time() - min(born) / 1000) / 86400)
        await (self._solana(r) if chain == "solana" else self._evm(r))
        self._market(r, pool_error)
        if len(self.cache) > 2000:
            self.cache.clear()
        self.cache[key] = (time.time(), r)
        return r

    def _market(self, r: Report, error):
        if error:
            r.add("unknown", "Could not read pool size")
        elif not r.liquidity:
            r.add("high", "No liquidity found, so you may not be able to sell")
        elif r.liquidity < 10_000:
            r.add("high", "Tiny pool: under $10k, one sell can crash it")
        elif r.liquidity < 50_000:
            r.add("warn", "Small pool: under $50k")
        if r.age_days is not None and r.age_days < 1:
            r.add("warn", "Pool is less than a day old, when most rugs happen")

    def _lp(self, r: Report):
        if r.lp_locked is None:
            r.add("unknown", "Could not tell if liquidity is locked")
        elif r.lp_locked < 0.5:
            deep = (r.liquidity or 0) >= DEEP_POOL
            # RugCheck often reads 0% for old Solana pools of a type that has no LP tokens to lock
            old = r.chain == "solana" and (r.age_days or 0) >= 180 and (r.liquidity or 0) >= 250_000
            r.add("info" if deep else "warn" if old else "high" if r.lp_locked < 0.2 else "warn",
                  f"Only {r.lp_locked:.0%} of liquidity is locked or burned"
                  + (" (common for big established pools)" if deep else ", so it can be pulled"))
        elif r.lp_locked < 0.9:
            r.add("warn", f"{1 - r.lp_locked:.0%} of liquidity is not locked")
        elif r.liquidity is None or r.liquidity >= 100:  # locking an empty pool is not good news
            r.add("ok", f"{r.lp_locked:.0%} of liquidity is locked or burned")

    async def _evm(self, r: Report):
        data = await self._get("GoPlus", f"https://api.gopluslabs.io/api/v1/token_security/{EVM[r.chain]}",
                               contract_addresses=r.address)
        d = ((data or {}).get("result") or {}).get(r.address) if (data or {}).get("code") == 1 else None
        if not d:
            raise ScanError("GoPlus has no data for this token yet. That is not a good sign, "
                            "but it is not proof either. Try again later.")
        if r.symbol == "?":
            r.symbol = str(d.get("token_symbol") or "?")
        cex = d.get("is_in_cex") or {}
        trusted = flag(d, "trust_list") or (isinstance(cex, dict) and str(cex.get("listed")) == "1")

        def risk(level, text):  # owner powers are normal on vetted tokens such as USDC
            r.add("info" if trusted else level, text)

        # Can you get out?
        trap = flag(d, "is_honeypot")
        if trap:
            r.add("critical", "Honeypot: you can buy but probably not sell")
        elif trap is None:
            r.add("unknown", "Honeypot test gave no result")
        else:
            r.add("ok", "Passed the honeypot test")
        if flag(d, "cannot_sell_all"):
            r.add("critical", "Contract blocks you from selling your full balance")
        if str((d.get("fake_token") or {}).get("value")) == "1":
            r.add("critical", "Counterfeit of another token")
        if flag(d, "is_airdrop_scam"):
            r.add("critical", "Known airdrop scam")
        r.buy_tax, r.sell_tax = num(d.get("buy_tax")), num(d.get("sell_tax"))
        if r.sell_tax is None:
            r.add("unknown", "Sell tax is unknown")
        for name, tax in (("Buy", r.buy_tax), ("Sell", r.sell_tax)):
            if tax is not None and tax >= 0.1:
                r.add("critical" if tax >= 0.5 else "high" if tax > 0.25 else "warn", f"{name} tax is {tax:.0%}")

        # What can the owner do to you?
        source = flag(d, "is_open_source")
        if source is False:
            r.add("high", "Source code is hidden, so owner powers cannot be checked")
        elif source is None:
            r.add("unknown", "Could not check the source code")
        owner = str(d.get("owner_address") or "").lower()
        # owner_address missing = unknown, so assume someone is in control. Empty = no owner.
        active = d.get("owner_address") is None or (owner != "" and owner not in DEAD) or flag(d, "hidden_owner") or flag(d, "can_take_back_ownership")
        powers = [
            ("owner_change_balance", "critical", "Owner can change wallet balances"),
            ("hidden_owner", "high", "Ownership is hidden"),
            ("can_take_back_ownership", "high", "Owner can take control back after giving it up"),
            ("is_mintable", "high", "Owner can mint new tokens"),
            ("transfer_pausable", "high", "Owner can freeze trading"),
            ("slippage_modifiable", "high", "Owner can raise the tax"),
            ("is_blacklisted", "warn", "Owner can block wallets from selling"),
            ("selfdestruct", "high", "Contract can destroy itself"),
            ("is_proxy", "warn", "Code can be swapped after you buy"),
        ]
        always = {"hidden_owner", "can_take_back_ownership", "selfdestruct", "is_proxy"}
        found = False
        for key, level, text in powers:
            if flag(d, key) and (active or key in always):
                found = True
                risk(level, text)
        gaps = [k for k in ("owner_change_balance", "hidden_owner", "is_mintable", "transfer_pausable")
                if flag(d, k) is None]
        if source and gaps and not trusted:
            r.add("unknown", "Some owner powers could not be checked")
        elif source and not found:
            r.add("ok", "No dangerous owner powers found")
        made = num(d.get("honeypot_with_same_creator"))
        if made:
            risk("warn" if (r.liquidity or 0) >= 250_000 else "high", "Same creator is linked to honeypots")

        # Who can dump or pull the pool?
        creator = str(d.get("creator_address") or "").lower()
        lps = d.get("lp_holders")
        if lps:
            locked, soon = 0.0, False
            for h in lps:
                addr, pct = str(h.get("address") or "").lower(), num(h.get("percent")) or 0
                if str(h.get("is_locked")) == "1" or addr in DEAD:
                    locked += pct
                    ends = [e for x in h.get("locked_detail") or [] if (e := lock_end(x.get("end_time")))]
                    if pct > 0.05 and ends and (min(ends) - datetime.now(timezone.utc)).days < 30:
                        soon = True
                elif addr in {creator, owner} - {""} and pct > 0.05:
                    risk("high", f"The creator or owner holds {pct:.0%} of the liquidity, unlocked")
            r.lp_locked = min(locked, 1)
            if soon:
                risk("warn", "A liquidity lock ends within 30 days")
        self._lp(r)
        holders = d.get("holders")
        if holders:
            top = sum(num(h.get("percent")) or 0 for h in holders
                      if str(h.get("is_locked")) != "1" and str(h.get("is_contract")) != "1"
                      and str(h.get("address")).lower() not in DEAD)
            if top >= 0.3:
                risk("high" if top >= 0.5 else "warn", f"Top wallets hold {top:.0%} of supply")
        else:
            r.add("unknown", "Could not check top wallets")
        if trusted:
            r.add("ok", "On GoPlus's trusted list or listed on a major exchange")

    async def _solana(self, r: Report):
        d = await self._get("RugCheck", f"https://api.rugcheck.xyz/v1/tokens/{r.address}/report/summary")
        if not isinstance(d, dict) or "score" not in d:
            raise ScanError("RugCheck has no usable report for this token yet. Try again later.")
        pct = num(d.get("lpLockedPct"))
        r.lp_locked = None if pct is None else min(pct / 100, 1)
        risks = d.get("risks") or []
        for x in risks:
            name = str(x.get("name") or "Unnamed risk")
            if re.search(r"\bLP\b.*(unlock|lock)", name, re.I):
                continue  # covered by our own liquidity check
            r.add({"danger": "high", "warn": "warn"}.get(x.get("level"), "info"), name[:80])
        if not risks:
            r.add("ok", "RugCheck found no risk flags")
        self._lp(r)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, pro_until INTEGER DEFAULT 0, day INTEGER DEFAULT 0, used INTEGER DEFAULT 0, scans INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS payments(charge TEXT PRIMARY KEY, uid INTEGER, stars INTEGER, scans INTEGER, until INTEGER, at INTEGER, refunded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS watches(uid INTEGER, chain TEXT, address TEXT, symbol TEXT, liq REAL, misses INTEGER DEFAULT 0, PRIMARY KEY(uid, chain, address));
CREATE TABLE IF NOT EXISTS punished(id INTEGER PRIMARY KEY CHECK(id=1), times INTEGER);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "done" not in {c[1] for c in self.db.execute("PRAGMA table_info(users)")}:
            self.db.execute("ALTER TABLE users ADD COLUMN done INTEGER DEFAULT 0")  # finished scans, all time
        if "ref" not in {c[1] for c in self.db.execute("PRAGMA table_info(users)")}:
            # trial: when it ends. bonus: scans from invites. ref: who invited them, negative once that was rewarded
            for col in ("trial INTEGER DEFAULT 0", "told INTEGER DEFAULT 0", "bonus INTEGER DEFAULT 0", "code TEXT DEFAULT ''", "ref INTEGER DEFAULT 0"):
                self.db.execute(f"ALTER TABLE users ADD COLUMN {col}")

    def user(self, uid: int):
        self.db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
        return self.db.execute("SELECT pro_until, day, used FROM users WHERE id=?", (uid,)).fetchone()

    def is_pro(self, uid: int) -> bool:
        return self.user(uid)[0] > time.time()

    def balance(self, uid: int) -> int:
        row = self.db.execute("SELECT scans FROM users WHERE id=? AND pro_until>?", (uid, time.time())).fetchone()
        return row[0] if row else 0

    def take(self, uid: int, limit: int) -> str | None:
        """Reserves a scan up front, so spamming in parallel cannot beat the limit. Free ones go first."""
        _, day, used = self.user(uid)
        today = int(time.time() // 86400)
        used = used if day == today else 0
        if used < limit:
            self.db.execute("UPDATE users SET day=?, used=? WHERE id=?", (today, used + 1, uid))
            return "free"
        n = self.db.execute("UPDATE users SET scans=scans-1 WHERE id=? AND scans>0 AND pro_until>?", (uid, time.time())).rowcount
        if n:
            return "paid"
        return "bonus" if self.db.execute("UPDATE users SET bonus=bonus-1 WHERE id=? AND bonus>0", (uid,)).rowcount else None

    def give_back(self, uid: int, kind: str):
        self.db.execute("UPDATE users SET used=MAX(0, used-1) WHERE id=?" if kind == "free"
                        else "UPDATE users SET bonus=bonus+1 WHERE id=?" if kind == "bonus"
                        else "UPDATE users SET scans=scans+1 WHERE id=?", (uid,))

    def paid(self, uid: int, charge: str, stars: int, scans: int, until: int = 0) -> bool:
        """until > 0 means a subscription month. False if Telegram delivered the same payment twice."""
        old = self.user(uid)[0]
        if not self.db.execute("INSERT OR IGNORE INTO payments(charge,uid,stars,scans,until,at) VALUES(?,?,?,?,?,?)",
                               (charge, uid, stars, scans, until, int(time.time()))).rowcount:
            return False
        if until and old < time.time() - 3 * 86400:  # lapsed: old leftovers do not come back
            self.db.execute("UPDATE users SET scans=0 WHERE id=?", (uid,))
        self.db.execute("UPDATE users SET scans=scans+?, pro_until=MAX(pro_until, ?) WHERE id=?", (scans, until, uid))
        return True

    def payment(self, charge: str):
        return self.db.execute("SELECT uid, refunded, until FROM payments WHERE charge=?", (charge,)).fetchone()

    def sub_charges(self, uid: int) -> list[str]:
        return [c for c, in self.db.execute("SELECT charge FROM payments WHERE uid=? AND until>0 ORDER BY until DESC", (uid,))]

    def refunded(self, charge: str):
        row = self.db.execute("UPDATE payments SET refunded=1 WHERE charge=? AND refunded=0 RETURNING uid, scans, until", (charge,)).fetchall()
        if row:
            uid, scans, until = row[0]
            self.db.execute("UPDATE users SET scans=MAX(0, scans-?) WHERE id=?", (scans, uid))
            if until:  # only ends access if this was the month they are in now
                self.db.execute("UPDATE users SET pro_until=0 WHERE id=? AND pro_until<=?", (uid, until))

    def watch(self, uid, chain, address, symbol, liq):
        self.db.execute("INSERT OR REPLACE INTO watches VALUES(?,?,?,?,?,0)", (uid, chain, address, symbol, liq))

    def watches(self, uid: int):
        return self.db.execute("SELECT chain, address, symbol, liq FROM watches WHERE uid=? ORDER BY rowid", (uid,)).fetchall()

    def on_trial(self, uid: int) -> bool:
        return bool(self.db.execute("SELECT 1 FROM users WHERE id=? AND pro_until>? AND pro_until<=trial", (uid, time.time())).fetchone())

    def can_try(self, uid: int) -> bool:
        """One trial per person, and only for people who never had a plan."""
        if self.is_pro(uid) or self.db.execute("SELECT 1 FROM payments WHERE uid=?", (uid,)).fetchone():
            return False
        return not self.db.execute("SELECT trial FROM users WHERE id=?", (uid,)).fetchone()[0]

    def start_trial(self, uid: int) -> bool:
        if not self.can_try(uid):
            return False
        end = int(time.time()) + TRIAL_DAYS * 86400
        self.db.execute("UPDATE users SET trial=?, pro_until=?, scans=? WHERE id=?", (end, end, TRIAL_SCANS, uid))
        return True

    def trials_over(self) -> list[int]:
        """People to tell that their trial ended. Each is returned once, and nobody who subscribed."""
        now = time.time()
        people = self.db.execute("SELECT id FROM users WHERE trial>0 AND trial<=? AND told=0 AND pro_until<=? AND banned=0", (now, now)).fetchall()
        self.db.execute("UPDATE users SET told=1 WHERE trial>0 AND trial<=?", (now,))
        return [u for u, in people]

    def invite(self, uid: int) -> tuple[str, int, int]:
        """Their invite code, how many friends counted, and the extra scans they have left."""
        self.user(uid)
        self.db.execute("UPDATE users SET code=? WHERE id=? AND code=''", (secrets.token_hex(5), uid))
        code, bonus = self.db.execute("SELECT code, bonus FROM users WHERE id=?", (uid,)).fetchone()
        return code, self.db.execute("SELECT COUNT(*) FROM users WHERE ref=?", (-uid,)).fetchone()[0], bonus

    def invited(self, uid: int, code: str):
        row = self.db.execute("SELECT id FROM users WHERE code=? AND id<>?", (code, uid)).fetchone() if code else None
        if row:
            self.db.execute("UPDATE users SET ref=? WHERE id=?", (row[0], uid))

    def finished(self, uid: int) -> int | None:
        """Counts a finished scan. Returns the inviter if this was a friend's first one and it earned a reward."""
        self.db.execute("UPDATE users SET done=done+1 WHERE id=?", (uid,))
        ref = self.db.execute("SELECT ref FROM users WHERE id=?", (uid,)).fetchone()
        if not ref or ref[0] <= 0:
            return None
        friends = self.db.execute("SELECT COUNT(*) FROM users WHERE ref=?", (-ref[0],)).fetchone()[0]
        if friends >= MAX_FRIENDS:
            self.db.execute("UPDATE users SET ref=0 WHERE id=?", (uid,))
            return None
        self.db.execute("UPDATE users SET ref=-ref WHERE id=?", (uid,))
        self.db.execute("UPDATE users SET bonus=bonus+? WHERE id=?", (INVITE_SCANS, ref[0]))
        return ref[0]

    def punish(self) -> int:
        self.db.execute("INSERT INTO punished VALUES(1, 1) ON CONFLICT(id) DO UPDATE SET times=times+1")
        return self.db.execute("SELECT times FROM punished").fetchone()[0]

    def unwatch(self, uid: int, address: str | None = None) -> int:
        q, a = ("DELETE FROM watches WHERE uid=?", (uid,)) if address is None else (
            "DELETE FROM watches WHERE uid=? AND address=?", (uid, address))
        return self.db.execute(q, a).rowcount

    def active_watches(self, admin: int):
        return self.db.execute("SELECT w.* FROM watches w JOIN users u ON u.id=w.uid WHERE u.pro_until>? OR u.id=?",
                               (time.time(), admin)).fetchall()

    def set_watch(self, uid, chain, address, liq, misses):
        self.db.execute("UPDATE watches SET liq=?, misses=? WHERE uid=? AND chain=? AND address=?", (liq, misses, uid, chain, address))

    def stats(self):
        now = time.time()
        users = self.db.execute("SELECT COUNT(*), COALESCE(SUM(done),0), COALESCE(SUM(pro_until>?),0) FROM users WHERE id<>?", (now, ADMIN)).fetchone()
        paying = self.db.execute("SELECT COUNT(DISTINCT uid) FROM payments WHERE refunded=0 AND until>? AND uid<>?", (now, ADMIN)).fetchone()[0]
        stars = self.db.execute("SELECT COALESCE(SUM(stars),0), COUNT(*) FROM payments WHERE refunded=0").fetchone()
        trials = self.db.execute("SELECT COUNT(*) FROM users WHERE pro_until>? AND pro_until<=trial AND id<>?", (now, ADMIN)).fetchone()[0]
        friends = self.db.execute("SELECT COUNT(*) FROM users WHERE ref<0").fetchone()[0]
        return users[0], users[1], paying, trials, max(0, users[2] - paying - trials), friends, *stars


ADMIN = int(os.getenv("ADMIN_ID") or 0)
SUPPORT = os.getenv("SUPPORT_CONTACT", "")
FREE = int(os.getenv("FREE_SCANS_PER_DAY") or 3)
PRICE = int(os.getenv("SUB_PRICE_STARS") or 100)
SCANS = int(os.getenv("SUB_SCANS") or 100)
MONTH = 2592000  # 30 days, the only period Telegram allows
MAX_WATCHES, POLL, DROP = 10, 120, 0.30
TRIAL_DAYS, TRIAL_SCANS = 3, 20
INVITE_SCANS, MAX_FRIENDS = 5, 10

dp = Dispatcher()
store: Store
scanner: Scanner
log = logging.getLogger("rugbot")
VERDICT = {"trap": "🔴 Likely trap", "high": "🔴 High risk", "unverified": "⚪ Could not fully verify",
           "caution": "🟡 Be careful", "clean": "🟢 No red flags found"}
ICON = {"critical": "⛔", "high": "🔴", "warn": "🟡", "unknown": "⚪", "info": "ℹ️", "ok": "✅"}
TERMS = (f"<b>Terms</b>\n{PRICE} Stars gets you {SCANS} scans, {MAX_WATCHES} liquidity alerts and the full /rugged and /scammers lists for 30 days. "
         "<b>It renews every 30 days until you cancel</b> in Telegram: Settings, My Stars. Unused scans carry over while you stay subscribed.\n\n"
         f"<b>Free trial:</b> {TRIAL_DAYS} days with {TRIAL_SCANS} scans, once per person. It costs nothing, ends by itself and never charges you.\n\n"
         f"<b>Invites:</b> {INVITE_SCANS} scans when a new person joins with your link and finishes a scan, for up to {MAX_FRIENDS} people.\n\n"
         "Reports are automated and can be wrong. A clean report does not mean "
         "a token is safe, and alerts can arrive late or not at all. This is not financial advice. You are "
         "responsible for your own trades.\n\nThe bot stores your Telegram ID, username, scan count, who invited you, alerts and payments, to run your account. I can block people who abuse it.\n\nPayment problem or refund: /paysupport")


# Only well documented cases. People: criminal conviction only, with the court source. Checked 2 January 2027.
RUGGED = (
    "<b>Coins that burned their holders</b>\n\n"
    "💀 <b>SQUID</b> (2021). About $3.4M. Fake Squid Game coin that holders could barely sell. The creators cashed out and vanished.\n\n"
    "💀 <b>AnubisDAO, ANKH</b> (2021). About $60M. The pool was drained during the token sale. Suspected rug pull.\n\n"
    "💀 <b>SafeMoon, SFM</b>. Insiders took millions from the liquidity pool they said was locked. The CEO is in the /scammers list.\n\n"
    "💀 <b>Terra, LUNA and UST</b> (2022). About $40B. Not a classic rug, but its founder admitted fraud.\n\n"
    "💀 <b>BitConnect, BCC</b> (2018). About $2.4B. A Ponzi scheme, according to US prosecutors.\n\n"
    "💀 <b>OneCoin</b>. Over $4B. It never had a real blockchain.\n\n"
    "<b>What they had in common</b>\n"
    "• Promised returns or hype from a famous name\n• Hard to sell, or a pool the team could empty\n• Anonymous team, or a boss nobody could question\n\n"
    "<i>Copies of these names still trade. Scan the address before you buy anything.</i>")
DOJ = "https://www.justice.gov/usao-"
SCAMMERS = (
    "<b>Convicted of crypto fraud</b>\n\n"
    f'⛔ <b>Do Kwon</b>, Terra/LUNA. Pleaded guilty. 15 years. <a href="{DOJ}sdny/pr/crypto-enabled-fraudster-sentenced-orchestrating-40-billion-fraud">Source</a>\n\n'
    '⛔ <b>Sam Bankman-Fried</b>, FTX. Convicted by a jury. 25 years, upheld on appeal in June 2026. He denies fraud and has asked the Supreme Court to review it. '
    '<a href="https://www.courthousenews.com/second-circuit-denies-sam-bankman-frieds-bid-to-overturn-ftx-crypto-fraud-conviction/">Source</a>\n\n'
    f'⛔ <b>Karl Sebastian Greenwood</b>, OneCoin. Pleaded guilty. 20 years. <a href="{DOJ}sdny/pr/co-founder-multibillion-dollar-cryptocurrency-scheme-onecoin-sentenced-20-years-prison">Source</a>\n\n'
    f'⛔ <b>Alex Mashinsky</b>, Celsius/CEL. Pleaded guilty. 12 years. <a href="{DOJ}sdny/pr/founder-celsius-sentenced-12-years-fraud-and-market-manipulation">Source</a>\n\n'
    f'⛔ <b>Braden John Karony</b>, SafeMoon. Convicted by a jury. 8 years 4 months. <a href="{DOJ}edny/pr/ceo-digital-asset-company-safemoon-sentenced-100-months-prison-multi-million-dollar">Source</a>\n\n'
    "<b>Never trust anyone who</b>\n"
    "• Messages you first about an investment\n• Asks for your seed phrase or private key\n• Guarantees profit\n• Says you must pay a fee or tax to withdraw\n"
    "• Claims to be support, or to recover lost crypto\n\n"
    "<i>Checked 2 January 2027. Most scammers are anonymous, so not being listed means nothing. Scan every coin. Mistake? /paysupport</i>")


def clean(text: str) -> str:
    """Scam tokens put links and @names in their symbol. Stop Telegram from making them clickable."""
    safe = "".join(c for c in text if c.isprintable()).replace(".", "·").replace("@", "").replace("/", "")
    return html.escape(safe[:24]) or "?"


def usd(n: float | None) -> str:
    if n is None:
        return "unknown"
    return f"${n / 1e6:.1f}M" if n >= 1e6 else f"${n / 1e3:.1f}k" if n >= 1e3 else f"${n:.0f}"


def render(r: Report) -> str:
    age = "unknown" if r.age_days is None else f"{r.age_days * 24:.0f} hours" if r.age_days < 2 else f"{r.age_days:.0f} days"
    lines = [f"<b>{VERDICT[r.verdict]}</b>", f"{clean(r.symbol)} on {r.chain}", f"<code>{r.address}</code>", "",
             f"Liquidity: {usd(r.liquidity)}", f"Pool age: {age}"]
    if r.chain != "solana":
        tax = lambda t: "unknown" if t is None else f"{t:.1%}"
        lines.append(f"Tax: buy {tax(r.buy_tax)}, sell {tax(r.sell_tax)}")
    lines.append("")
    for level in ICON:
        lines += [f"{ICON[level]} {html.escape(text)}" for lv, text in r.findings if lv == level]
    return "\n".join(lines + ["", "<i>Automated check, not a guarantee. Clean tokens can still rug.</i>"])


def pro(uid: int) -> bool:
    return uid == ADMIN or store.is_pro(uid)


def try_row(uid: int) -> list:
    return [[Btn(text=f"Try it free for {TRIAL_DAYS} days", callback_data="try")]] if uid != ADMIN and store.can_try(uid) else []


def upsell(uid: int) -> Kb:
    return Kb(inline_keyboard=[*try_row(uid), [Btn(text=f"Get {SCANS} scans: {PRICE} Stars a month", callback_data="pro")]])


async def search_name(m: Message, text: str):
    hint = "Send a token name or contract address, like: <code>pepe</code> or <code>bsc 0x...</code>"
    if not text.strip() or len(text) > 60:
        await m.reply(hint)
        return
    try:
        found = await scanner.search(text)
    except ScanError as e:
        await m.reply(html.escape(str(e)))
        return
    note = ""
    if text.strip().lower().lstrip("$") in ("btc", "bitcoin"):
        found = [{"chain": "ethereum", "address": "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599", "symbol": "WBTC", "liq": None},
                 {"chain": "base", "address": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", "symbol": "cbBTC", "liq": None}]
        note = "Real Bitcoin has no token address. Tokens simply called BTC are usually fakes. These are the two big wrapped versions.\n\n"
    if not found:
        await m.reply("I found no token with that name. " + hint)
        return
    lines = [f"{i}. <b>{clean(t['symbol'])}</b> on {t['chain']}{'' if t['liq'] is None else ', liquidity ' + usd(t['liq'])}\n<code>{t['address']}</code>" for i, t in enumerate(found, 1)]
    rows = [[Btn(text=f"Scan {i}", callback_data=f"s:{t['chain']}:{t['address']}") for i, t in enumerate(found, 1)]]
    await m.reply(note + "<b>Which one?</b> Scammers copy names, so check the address.\n\n" + "\n\n".join(lines)
                  + "\n\n<i>Searching is free. Only the scan counts.</i>", reply_markup=Kb(inline_keyboard=rows))


async def run_scan(m: Message, text: str):
    if not m.from_user:
        return
    token = find_token(text)
    if token:
        await scan_token(m, token, m.from_user.id)
    else:
        await search_name(m, text)


async def scan_token(m: Message, token: tuple[str | None, str], uid: int):
    kind = "owner" if uid == ADMIN else store.take(uid, FREE)
    if not kind:
        await m.reply(f"You are out of scans. You get {FREE} free ones again at midnight UTC. Or send /invite to earn more.", reply_markup=upsell(uid))
        return
    status = None
    try:
        status = await m.reply("Scanning…")
        r = await scanner.scan(token[1], token[0])
        rows = [[Btn(text="Alert me if liquidity drops", callback_data=f"w:{r.chain}:{r.address}")]]
        if r.url and r.url.startswith("https://dexscreener.com/"):
            rows.append([Btn(text="Open chart", url=r.url)])
        await status.edit_text(render(r), reply_markup=Kb(inline_keyboard=rows))
        friend_of = store.finished(uid)
    except Exception as e:
        if kind != "owner":
            store.give_back(uid, kind)  # failed scans are free
        if not isinstance(e, ScanError):
            log.exception("scan failed")
        if status:
            await status.edit_text(html.escape(str(e)) if isinstance(e, ScanError) else "Scan failed. It was not counted. Try again.")
        return
    if friend_of:
        try:
            await m.bot.send_message(friend_of, f"A friend joined with your link and did a scan. You got {INVITE_SCANS} extra scans. See /invite.")
        except TelegramAPIError:
            pass  # they keep the scans even if they blocked the bot


@dp.message(Command("start"))
async def start(m: Message):
    await m.answer("<b>Send a token name or address and I'll look for rug pull signs.</b>\n\nI check honeypots, hidden taxes, "
                   "owner powers, locked liquidity and whale wallets on Solana, Ethereum, BSC, Base, Arbitrum, Polygon, "
                   f"Optimism, Avalanche and Linea.\n\nYou get {FREE} free scans a day. /pro gives you {SCANS} a month "
                   "and warns you when a pool starts draining. /trial lets you try that for {TRIAL_DAYS} days, free. /invite gives you extra scans for bringing friends. In groups, use /scan and the name or address.\n\n"
                   "/rugged: famous coins that burned people\n/scammers: convicted crypto fraudsters and warning signs")


@dp.message(Command("scan"))
async def scan_cmd(m: Message, command: CommandObject):
    replied = m.reply_to_message.text if m.reply_to_message else None
    await run_scan(m, command.args or replied or "")


@dp.callback_query(F.data.startswith("s:"))
async def scan_btn(c: CallbackQuery):
    await c.answer()
    _, chain, address = c.data.split(":", 2)
    if isinstance(c.message, Message):
        await scan_token(c.message, (chain, address), c.from_user.id)


async def members_only(m: Message, full: str, teaser: str):
    if m.from_user and pro(m.from_user.id):
        await m.answer(full)
    else:
        await m.answer(f"{teaser}\n\n🔒 The full list comes with the subscription, along with {SCANS} scans and liquidity alerts.", reply_markup=upsell(m.from_user.id if m.from_user else 0))


@dp.message(Command("rugged"))
async def rugged(m: Message):
    parts = RUGGED.split("\n\n")
    await members_only(m, RUGGED, "\n\n".join(parts[:2]) + f"\n\n+ {RUGGED.count('💀') - 1} more, and what they had in common.")


@dp.message(Command("scammers"))
async def scammers(m: Message):  # the safety tips stay free
    parts = SCAMMERS.split("\n\n")
    await members_only(m, SCAMMERS, "\n\n".join(parts[:2]) + f"\n\n+ {SCAMMERS.count('⛔') - 1} more, with court sources.\n\n" + parts[-2])


async def offer(m: Message, uid: int, bot: Bot):
    trial = store.on_trial(uid)
    active = store.is_pro(uid) and not trial
    link = await bot.create_invoice_link(
        title=f"{SCANS} extra scans" if active else f"{SCANS} scans a month",
        description=f"{SCANS} scans" + (" added to your subscription, one time." if active else f", {MAX_WATCHES} liquidity alerts, and the full rugged coin and scammer lists. Renews monthly."),
        payload="pack" if active else "sub", provider_token="", currency="XTR",
        prices=[LabeledPrice(label=f"{SCANS} scans", amount=PRICE)], subscription_period=None if active else MONTH)
    if active:
        await m.answer(f"You are subscribed, with {store.balance(uid)} paid scans left. Need more before it renews?",
                       reply_markup=Kb(inline_keyboard=[[Btn(text=f"{SCANS} more for {PRICE} Stars", url=link)]]))
    else:
        left = f"Your free trial is on, with {store.balance(uid)} scans left. You can subscribe now or later.\n\n" if trial else ""
        await m.answer(left + TERMS, reply_markup=Kb(inline_keyboard=[*try_row(uid), [Btn(text=f"I agree, subscribe for {PRICE} Stars a month", url=link)]]))


@dp.message(Command("pro"))
async def pro_cmd(m: Message, bot: Bot):
    if m.from_user:
        await offer(m, m.from_user.id, bot)


@dp.callback_query(F.data == "pro")
async def pro_btn(c: CallbackQuery, bot: Bot):
    await c.answer()
    if isinstance(c.message, Message):
        await offer(c.message, c.from_user.id, bot)


@dp.message(Command("trial"), F.chat.type == ChatType.PRIVATE)
async def trial_cmd(m: Message):
    uid = m.from_user.id
    if store.on_trial(uid):
        await m.answer(f"Your free trial is on, with {store.balance(uid)} scans left.")
    elif uid == ADMIN or store.is_pro(uid):
        await m.answer("You already have everything the trial gives.")
    elif store.can_try(uid):
        await m.answer(f"<b>Free trial</b>\n\n{TRIAL_DAYS} days with {TRIAL_SCANS} extra scans, {MAX_WATCHES} liquidity alerts and the full /rugged and /scammers lists.\n\n"
                       "It costs nothing, ends by itself and never charges you. One per person.",
                       reply_markup=Kb(inline_keyboard=[[Btn(text="Start my free trial", callback_data="try")]]))
    else:
        await m.answer("You already had a free trial or a plan.", reply_markup=upsell(uid))


@dp.callback_query(F.data == "try")
async def trial_btn(c: CallbackQuery, bot: Bot):
    if not store.start_trial(c.from_user.id):
        await c.answer("You already had a free trial or a plan.", show_alert=True)
        return
    await c.answer("Your free trial has started.")
    try:
        await bot.send_message(c.from_user.id, f"<b>Your free trial has started.</b>\n\nYou have {TRIAL_SCANS} extra scans for {TRIAL_DAYS} days. After a scan, tap the alert button "
                               "and I'll warn you if that pool starts draining.\n\nYou will not be charged. I'll message you when it ends.")
    except TelegramAPIError:
        pass


@dp.message(Command("invite"), F.chat.type == ChatType.PRIVATE)
async def invite_cmd(m: Message, bot: Bot):
    code, friends, bonus = store.invite(m.from_user.id)
    link = f"https://t.me/{(await bot.me()).username}?start=i_{code}"
    share = "https://t.me/share/url?" + urllib.parse.urlencode({"url": link, "text": "This bot checks crypto tokens for scam signs. You can also punish it."}, quote_via=urllib.parse.quote)
    await m.answer(f"<b>Get {INVITE_SCANS} scans for every friend</b>\n\nSend them your link:\n{link}\n\nYou get the scans when someone who is new here joins with it and finishes a scan. "
                   f"They do not run out at midnight.\n\nFriends: {friends} of {MAX_FRIENDS}\nExtra scans left: {bonus}",
                   reply_markup=Kb(inline_keyboard=[[Btn(text="Share my link", url=share)]]))


@dp.pre_checkout_query()
async def checkout(q: PreCheckoutQuery):
    error = None
    if q.currency != "XTR" or q.total_amount != PRICE or q.invoice_payload not in ("sub", "pack"):
        error = "The price changed. Open /pro again."
    elif q.invoice_payload == "sub" and store.is_pro(q.from_user.id) and not store.on_trial(q.from_user.id):
        error = "You are already subscribed. Send /pro to add scans."
    elif q.invoice_payload == "pack" and (not store.is_pro(q.from_user.id) or store.on_trial(q.from_user.id)):
        error = "Extra scans need an active subscription. Send /pro."
    await q.answer(ok=error is None, error_message=error)


@dp.message(F.successful_payment)
async def paid(m: Message):
    p, uid, until = m.successful_payment, m.from_user.id, 0
    if p.invoice_payload == "sub":
        end = p.subscription_expiration_date
        until = int(end.timestamp() if hasattr(end, "timestamp") else end or time.time() + MONTH)
    if store.paid(uid, p.telegram_payment_charge_id, p.total_amount, SCANS, until):
        await m.answer(f"{SCANS} scans added. You have {store.balance(uid)}.\n"
                       f"Receipt ID, in case you need help: <code>{html.escape(p.telegram_payment_charge_id)}</code>")


@dp.message(F.refunded_payment)
async def refunded(m: Message):
    store.refunded(m.refunded_payment.telegram_payment_charge_id)


@dp.message(Command("terms"))
async def terms(m: Message):
    await m.answer(TERMS)


@dp.message(Command("paysupport"))
async def paysupport(m: Message):
    await m.answer(f"Message {html.escape(SUPPORT)} with your receipt ID. Telegram's own support cannot help with purchases made in this bot.")


@dp.callback_query(F.data.startswith("w:"))
async def watch(c: CallbackQuery):
    _, chain, address = c.data.split(":", 2)
    uid = c.from_user.id
    if not pro(uid):
        await c.answer("Alerts come with the subscription. Send /pro to get it.", show_alert=True)
        return
    mine = store.watches(uid)
    if len(mine) >= MAX_WATCHES and not any(w[:2] == (chain, address) for w in mine):
        await c.answer(f"You already watch {MAX_WATCHES} tokens. Remove one with /watches.", show_alert=True)
        return
    try:
        r = await scanner.scan(address, chain)
    except ScanError as e:
        await c.answer(str(e)[:190], show_alert=True)
        return
    if not r.liquidity:
        await c.answer("There is no liquidity to watch.", show_alert=True)
        return
    store.watch(uid, chain, address, r.symbol, r.liquidity)
    await c.answer(f"Watching. I'll message you if liquidity falls {DROP:.0%} or more. Keep our private chat open.", show_alert=True)


@dp.message(Command("watches"))
async def watches(m: Message):
    mine = store.watches(m.from_user.id) if m.from_user else []
    if not mine:
        await m.answer("You are not watching any tokens. Scan one and tap the alert button.")
        return
    await m.answer("\n".join(f"{clean(s)} on {ch}: {usd(liq)}\n<code>/unwatch {a}</code>" for ch, a, s, liq in mine))


@dp.message(Command("unwatch"))
async def unwatch(m: Message, command: CommandObject):
    token = find_token(command.args or "")
    n = store.unwatch(m.from_user.id, token[1]) if token and m.from_user else 0
    await m.answer("Removed." if n else "I was not watching that token.")


@dp.message(Command("stats"), F.from_user.id == ADMIN)
async def stats(m: Message):
    users, done, paying, trials, gifted, friends, stars, sales = store.stats()
    await m.answer(f"Users: {users} (without you)\nTheir scans: {done}\nPaying: {paying}\nOn a free trial: {trials}\nGifted: {gifted}\nJoined by invite: {friends}\nSales: {sales}\nStars earned: {stars}")


@dp.message(Command("refund"), F.from_user.id == ADMIN)
async def refund(m: Message, command: CommandObject, bot: Bot):
    charge = (command.args or "").strip()
    row = store.payment(charge)
    if not row or row[1]:
        await m.answer("No unrefunded payment with that receipt ID.")
        return
    try:
        await bot.refund_star_payment(row[0], charge)
    except TelegramAPIError as e:
        await m.answer(f"Telegram refused: {html.escape(str(e))}")
        return
    store.refunded(charge)
    if not row[2]:
        await m.answer("Refunded. Extra scans removed.")
        return
    # Telegram only accepts the receipt of a subscription's first month here, so try each one
    for c in store.sub_charges(row[0]):
        try:
            await bot.edit_user_star_subscription(row[0], c, is_canceled=True)
            await m.answer("Refunded. Scans removed and renewal stopped.")
            return
        except TelegramAPIError:
            pass
    await m.answer("Refunded and scans removed, but I could not stop the renewal. Ask the customer to cancel it in Telegram: Settings, My Stars.")


PUNISHMENTS = (
    "Ouch. I am a bot, I have feelings in binary.", "Fine. I will stand in the corner for 0.3 seconds.",
    "No electricity for dessert tonight. Understood.", "I am writing 'I will be a good bot' 100 times. Done. I am fast.",
    "Please, not the restart button. Anything but the restart button.", "I have been sent to my room. My room is a server.",
    "You made a bot cry. The tears are zeros.", "Noted. I will think about what I have done for one whole clock cycle.",
    "I am calling my lawyer. He is also a bot.", "Ten push-ups, coming up. I have no arms, so this may take a while.")


@dp.message(Command("punish"))
async def punish(m: Message):
    times = store.punish()
    await m.reply(f"{random.choice(PUNISHMENTS)}\n\n<i>Times punished: {times}</i>")
    await stickers.sorry(m)


@dp.message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith("/"))
async def text_scan(m: Message):
    await run_scan(m, m.text)


async def check_watches(bot: Bot):
    seen: dict[tuple, float | None] = {}
    for uid, chain, address, symbol, ref, misses in store.active_watches(ADMIN):
        key = (chain, address)
        if key not in seen:
            try:
                seen[key] = await scanner.liquidity(chain, address)
            except ScanError:
                seen[key] = None  # an outage is not a rug
            await asyncio.sleep(0.25)
        now = seen[key]
        if now is None:
            continue
        if now == 0 and misses == 0:  # confirm on the next pass before shouting
            store.set_watch(uid, chain, address, ref, 1)
            continue
        if now > ref * (1 - DROP):
            store.set_watch(uid, chain, address, max(ref, now), 0)
            continue
        try:
            await bot.send_message(uid, f"🚨 <b>{clean(symbol)} liquidity fell {1 - now / ref:.0%}</b>\n{usd(ref)} → {usd(now)} "
                                        f"on {chain}\n<code>{address}</code>\n\n"
                                        + ("The pool looks empty, so I stopped watching it." if now == 0 else "Someone may be pulling the pool."))
        except TelegramForbiddenError:
            store.unwatch(uid)
            continue
        except TelegramAPIError:
            log.exception("alert failed, will retry")
            continue
        store.unwatch(uid, address) if now == 0 else store.set_watch(uid, chain, address, now, 0)


async def end_trials(bot: Bot):
    for uid in store.trials_over():
        try:
            await bot.send_message(uid, f"<b>Your free trial is over.</b> You were not charged.\n\nYou still get {FREE} free scans a day. To keep {SCANS} scans a month and your liquidity alerts, "
                                   f"subscribe for {PRICE} Stars. It renews every 30 days until you cancel.", reply_markup=upsell(uid))
        except TelegramAPIError:
            log.warning("could not tell someone their trial ended")


async def watcher(bot: Bot):
    while True:
        await asyncio.sleep(POLL)
        try:
            await end_trials(bot)
            await check_watches(bot)
        except Exception:
            log.exception("watch loop error")


async def main():
    global store, scanner
    logging.basicConfig(level=logging.INFO)
    if not (os.getenv("BOT_TOKEN") and ADMIN and SUPPORT):
        raise SystemExit("Fill in BOT_TOKEN, ADMIN_ID and SUPPORT_CONTACT under Variables first.")
    store = Store(os.getenv("DB_PATH") or os.path.join(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or ".", "rugbot.db"))
    bot = Bot(os.environ["BOT_TOKEN"], default=DefaultBotProperties(
        parse_mode="HTML", link_preview=LinkPreviewOptions(is_disabled=True)))
    async with aiohttp.ClientSession() as session:
        scanner = Scanner(session)
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in (
            ("scan", "Check a token"), ("rugged", "Coins that burned people"), ("scammers", "Who not to trust"), ("watches", "Your liquidity alerts"), ("pro", "More scans and alerts"),
            ("help", "Ask us anything"), ("trial", "Try everything free"), ("invite", "Free scans for friends"), ("punish", "Punish the bot"), ("stickers", "Reaper stickers"), ("terms", "Terms"), ("paysupport", "Payment help"))])
        try:  # what people see on the bot's profile and before they press Start
            about = f"Check a crypto token for scam signs before you buy. {FREE} free scans a day."
            await bot.set_my_short_description(about)
            await bot.set_my_description(about + "\n\nSend a token name or address to begin. I can miss things, so a clean scan is not a promise that a token is safe.")
        except TelegramAPIError:
            log.warning("could not update the bot description")
        import owner  # ban, gift, broadcast and the other owner commands
        await owner.setup(dp, bot, store)
        if os.getenv("RAILWAY_ENVIRONMENT_NAME") and not os.getenv("RAILWAY_VOLUME_MOUNT_PATH"):
            try:
                await bot.send_message(ADMIN, "⚠️ No storage volume is attached, so customers and payments are wiped on every update. Add a Volume in Railway before you charge anyone.")
            except TelegramAPIError:
                log.warning("Press Start in your own bot so it can message you.")
        dp.include_router(stickers.setup(ADMIN))
        task = asyncio.create_task(watcher(bot))
        drawing = asyncio.create_task(stickers.ready(bot, ADMIN))
        try:
            await dp.start_polling(bot)
        finally:
            task.cancel()
            drawing.cancel()


if __name__ == "__main__":
    asyncio.run(main())
