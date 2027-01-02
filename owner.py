"""Owner tools: see who uses the bot, ban, gift subscriptions and send news. main.py calls setup() once at start."""
import asyncio
import html
import os
import re
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import (BotCommand, BotCommandScopeChat, CallbackQuery, InlineKeyboardButton as Btn,
                           InlineKeyboardMarkup as Kb, Message, PreCheckoutQuery)

ADMIN = int(os.getenv("ADMIN_ID") or 0)
SUPPORT = os.getenv("SUPPORT_CONTACT", "")
SCANS = int(os.getenv("SUB_SCANS") or 100)
IS_OWNER = F.from_user.id == ADMIN
router = Router()


class People:
    """Extra facts about users, kept in the same database as the rest of the bot."""

    def __init__(self, store):
        self.store, self.db = store, store.db
        have = {c[1] for c in self.db.execute("PRAGMA table_info(users)")}
        for col in ("name TEXT DEFAULT ''", "seen INTEGER DEFAULT 0", "banned INTEGER DEFAULT 0", "quiet INTEGER DEFAULT 0"):
            if col.split()[0] not in have:
                self.db.execute(f"ALTER TABLE users ADD COLUMN {col}")

    def saw(self, uid: int, name: str):
        self.store.user(uid)
        self.db.execute("UPDATE users SET name=?, seen=? WHERE id=?", (name, int(time.time()), uid))

    def find(self, who: str) -> int | None:
        """A user ID, or a @username of someone who has used the bot."""
        if re.fullmatch(r"\d{4,15}", who):
            return int(who)
        row = self.db.execute("SELECT id FROM users WHERE LOWER(name)=? ORDER BY seen DESC", ("@" + who.lstrip("@").lower(),)).fetchone()
        return row[0] if row else None

    def label(self, uid: int) -> str:
        return self.db.execute("SELECT name FROM users WHERE id=?", (self.store.user(uid) and uid,)).fetchone()[0] or "no username"

    def is_banned(self, uid: int) -> bool:
        row = self.db.execute("SELECT banned FROM users WHERE id=?", (uid,)).fetchone()
        return bool(row and row[0])

    def ban(self, uid: int, on: bool):
        self.store.user(uid)
        self.db.execute("UPDATE users SET banned=? WHERE id=?", (int(on), uid))

    def paid_until(self, uid: int) -> int:
        return self.db.execute("SELECT COALESCE(MAX(until),0) FROM payments WHERE uid=? AND refunded=0", (uid,)).fetchone()[0]

    def gift(self, uid: int, until: int, scans: int):
        if not self.store.is_pro(uid):
            self.db.execute("UPDATE users SET scans=0 WHERE id=?", (uid,))
        self.db.execute("UPDATE users SET pro_until=MAX(pro_until,?), scans=scans+? WHERE id=?", (until, scans, uid))

    def ungift(self, uid: int):  # keeps any month they paid for
        self.store.user(uid)
        self.db.execute("UPDATE users SET pro_until=? WHERE id=?", (self.paid_until(uid), uid))

    def recent(self, n: int):
        return self.db.execute("SELECT id, name, seen, banned, pro_until FROM users ORDER BY seen DESC LIMIT ?", (n,)).fetchall()

    def quiet(self, uid: int, on: bool):
        self.store.user(uid)
        self.db.execute("UPDATE users SET quiet=? WHERE id=?", (int(on), uid))

    def audience(self, admin: int) -> list[int]:
        return [u for u, in self.db.execute("SELECT id FROM users WHERE banned=0 AND quiet=0 AND id<>?", (admin,))]


people: People


async def gate(handler, m: Message, data):
    """Remembers who uses the bot and stops banned people. Payment notices and help always get through."""
    u, text = m.from_user, m.text or ""
    if not u or u.is_bot:
        return await handler(m, data)
    private = m.chat.type == ChatType.PRIVATE
    if private or text.startswith("/"):
        people.saw(u.id, f"@{u.username}" if u.username else "")
    if (u.id != ADMIN and people.is_banned(u.id) and not m.successful_payment and not m.refunded_payment
            and not text.startswith(("/paysupport", "/terms"))):
        if private:
            await m.answer(f"You are banned from this bot. If you think that is a mistake, message {html.escape(SUPPORT)}.")
        return
    return await handler(m, data)


async def gate_buttons(handler, c: CallbackQuery, data):
    if c.from_user.id != ADMIN and people.is_banned(c.from_user.id):
        await c.answer("You are banned from this bot.", show_alert=True)
        return
    return await handler(c, data)



async def gate_payment(handler, q: PreCheckoutQuery, data):
    if people.is_banned(q.from_user.id):
        await q.answer(ok=False, error_message="You are banned from this bot.")
        return
    return await handler(q, data)


ADMIN_HELP = """<b>Owner commands</b>
/users: the last 20 people who used the bot
/ban and /unban: block someone, or let them back in
/gift: free subscription, like <code>/gift @name 30</code> for 30 days
/ungift: end a free subscription
/broadcast: message everyone, with a check before it sends
/stats: users, sales and Stars
/refund: give Stars back, with the receipt ID

For a person, use their @username or ID, or reply to their message in a group. Nobody else can use these."""


def target(m: Message, args: str | None) -> tuple[int | None, list[str]]:
    words = (args or "").split()
    if words and (uid := people.find(words[0])):
        return uid, words[1:]
    if not (words and words[0].startswith("@")) and m.reply_to_message and m.reply_to_message.from_user and not m.reply_to_message.from_user.is_bot:
        return m.reply_to_message.from_user.id, words
    return None, words


WHO = "I don't know who that is. Use their ID or @username from /users. They must have used the bot at least once."


@router.message(Command("admin"), IS_OWNER)
async def admin_help(m: Message):
    await m.answer(ADMIN_HELP)


@router.message(Command("users"), IS_OWNER, F.chat.type == ChatType.PRIVATE)
async def users_cmd(m: Message):
    now, out = time.time(), []
    for uid, name, seen, banned, until in people.recent(20):
        ago = now - seen
        when = "a while ago" if not seen else "just now" if ago < 3600 else f"{ago / 3600:.0f}h ago" if ago < 172800 else f"{ago / 86400:.0f}d ago"
        tag = " (you)" if uid == ADMIN else " BANNED" if banned else " subscriber" if people.paid_until(uid) > now else " gifted" if until > now else ""
        out.append(f"<code>{uid}</code> {html.escape(name or 'no username')}, {when}{tag}")
    await m.answer("\n".join(out) or "Nobody yet.")


@router.message(Command("ban"), IS_OWNER)
async def ban_cmd(m: Message, command: CommandObject, bot: Bot):
    uid, _ = target(m, command.args)
    if not uid:
        await m.answer(WHO)
        return
    if uid == ADMIN:
        await m.answer("That's you. Not doing that.")
        return
    people.ban(uid, True)
    people.store.unwatch(uid)
    note = ""
    if people.paid_until(uid) > time.time():  # never keep charging someone who is locked out
        stopped = False
        for c in people.store.sub_charges(uid):
            try:
                await bot.edit_user_star_subscription(uid, c, is_canceled=True)
                stopped = True
                break
            except TelegramAPIError:
                pass
        note = ("\n\nThey have a paid subscription. " + ("I stopped it renewing." if stopped else "I could not stop it renewing.")
                + f" Refund them if that's fair:\n<code>/refund {html.escape(people.store.sub_charges(uid)[0])}</code>")
    await m.answer(f"Banned {html.escape(people.label(uid))} (<code>{uid}</code>). Undo: <code>/unban {uid}</code>{note}")


@router.message(Command("unban"), IS_OWNER)
async def unban_cmd(m: Message, command: CommandObject):
    uid, _ = target(m, command.args)
    if not uid:
        await m.answer(WHO)
        return
    people.ban(uid, False)
    await m.answer(f"Unbanned {html.escape(people.label(uid))} (<code>{uid}</code>).")


@router.message(Command("gift"), IS_OWNER)
async def gift_cmd(m: Message, command: CommandObject, bot: Bot):
    uid, rest = target(m, command.args)
    if not uid:
        await m.answer(WHO)
        return
    if rest and not (rest[0].isdigit() and 1 <= int(rest[0]) <= 365):
        await m.answer("Days must be a number from 1 to 365, like: <code>/gift @name 30</code>")
        return
    days = int(rest[0]) if rest else 30
    people.gift(uid, int(time.time()) + days * 86400, SCANS)
    try:
        await bot.send_message(uid, f"You got a free subscription for {days} days: {SCANS} scans, liquidity alerts and the full /rugged and /scammers lists. Nothing to pay, and it does not renew.")
        told = "I told them."
    except TelegramAPIError:
        told = "I could not message them, so tell them yourself."
    await m.answer(f"Gave {html.escape(people.label(uid))} (<code>{uid}</code>) {days} days and {SCANS} scans. {told}")


@router.message(Command("ungift"), IS_OWNER)
async def ungift_cmd(m: Message, command: CommandObject):
    uid, _ = target(m, command.args)
    if not uid:
        await m.answer(WHO)
        return
    people.ungift(uid)
    await m.answer("Free subscription ended." + (" They still have the time they paid for." if people.store.is_pro(uid) else ""))


drafts: dict[int, str] = {}
jobs: set[asyncio.Task] = set()


@router.message(Command("broadcast"), IS_OWNER, F.chat.type == ChatType.PRIVATE)
async def broadcast_cmd(m: Message):
    text = (m.text or "").partition(" ")[2].strip() or (m.text or "").partition("\n")[2].strip()
    if not text or len(text) > 3000:
        await m.answer("Write the message after the command, like: <code>/broadcast New feature is out</code>")
        return
    drafts[m.message_id] = text
    n = len(people.audience(ADMIN))
    await m.answer(f"This goes to {n} {'person' if n == 1 else 'people'}:\n\n{html.escape(text)}", reply_markup=Kb(inline_keyboard=[[
        Btn(text="Send it", callback_data=f"bc:{m.message_id}"), Btn(text="Cancel", callback_data="bc:0")]]))


async def send_all(bot: Bot, text: str):
    sent = failed = 0
    for uid in people.audience(ADMIN):
        for _ in range(2):
            try:
                await bot.send_message(uid, html.escape(text) + "\n\n<i>Send /stop to turn off news.</i>")
                sent += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                continue
            except TelegramAPIError:
                failed += 1
            break
        else:
            failed += 1
        await asyncio.sleep(0.05)
    await bot.send_message(ADMIN, f"Broadcast done. Sent: {sent}. Could not reach: {failed}.")


@router.callback_query(F.data.startswith("bc:"), IS_OWNER)
async def broadcast_btn(c: CallbackQuery, bot: Bot):
    text = drafts.pop(int(c.data[3:]), None)  # pop, so a double tap cannot send twice
    await c.answer()
    if isinstance(c.message, Message):
        await c.message.edit_text("Sending…" if text else "Cancelled." if c.data == "bc:0" else "Already sent or expired. Write it again.")
    if text:
        task = asyncio.create_task(send_all(bot, text))
        jobs.add(task)
        task.add_done_callback(jobs.discard)


@router.message(Command("stop"), F.chat.type == ChatType.PRIVATE)
async def stop_news(m: Message):
    people.quiet(m.from_user.id, True)
    await m.answer("News is off. Scans and your liquidity alerts still work. Send /news to turn it back on.")


@router.message(Command("news"), F.chat.type == ChatType.PRIVATE)
async def start_news(m: Message):
    people.quiet(m.from_user.id, False)
    await m.answer("News is on.")


async def setup(dp: Dispatcher, bot: Bot, store):
    global people
    people = People(store)
    dp.message.outer_middleware(gate)
    dp.callback_query.outer_middleware(gate_buttons)
    dp.pre_checkout_query.outer_middleware(gate_payment)
    dp.include_router(router)
    try:  # the owner gets a longer menu that nobody else sees
        menu = [BotCommand(command="admin", description="Owner commands"), *await bot.get_my_commands()]
        await bot.set_my_commands(menu, scope=BotCommandScopeChat(chat_id=ADMIN))
    except TelegramAPIError:
        pass
