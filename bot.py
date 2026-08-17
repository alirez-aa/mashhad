import os
import json
import sqlite3
import logging
from datetime import datetime

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("trip-bot")

DB_PATH = os.environ.get("DB_PATH", "trip.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.execute(
        """CREATE TABLE IF NOT EXISTS members (
            chat_id INTEGER,
            user_id INTEGER,
            name TEXT,
            PRIMARY KEY (chat_id, user_id)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            payer_id INTEGER,
            title TEXT,
            amount REAL,
            split_among TEXT,
            created_at TEXT
        )"""
    )
    conn.commit()
    conn.close()


def fmt(n):
    return f"{round(n):,}"


def get_members(chat_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_id, name FROM members WHERE chat_id=?", (chat_id,)
    ).fetchall()
    conn.close()
    return {r["user_id"]: r["name"] for r in rows}


def get_expenses(chat_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM expenses WHERE chat_id=? ORDER BY id DESC", (chat_id,)
    ).fetchall()
    conn.close()
    return rows


def simplify_debts(net):
    creditors = [(uid, amt) for uid, amt in net.items() if amt > 0.5]
    debtors = [(uid, -amt) for uid, amt in net.items() if amt < -0.5]
    creditors.sort(key=lambda x: -x[1])
    debtors.sort(key=lambda x: -x[1])
    settlements = []
    i, j = 0, 0
    creditors = [list(c) for c in creditors]
    debtors = [list(d) for d in debtors]
    while i < len(debtors) and j < len(creditors):
        pay = min(debtors[i][1], creditors[j][1])
        settlements.append((debtors[i][0], creditors[j][0], pay))
        debtors[i][1] -= pay
        creditors[j][1] -= pay
        if debtors[i][1] < 0.5:
            i += 1
        if creditors[j][1] < 0.5:
            j += 1
    return settlements


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    name = user.first_name or user.username or str(user.id)
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO members (chat_id, user_id, name) VALUES (?, ?, ?)",
        (chat_id, user.id, name),
    )
    conn.commit()
    conn.close()
    await update.message.reply_text(
        f"سلام {name}! به دفتر هزینه‌ی سفر اضافه شدی. ✅\n\n"
        "برای دیدن راهنما بنویس: /help"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "📋 راهنمای دستورات:\n\n"
        "/start — اضافه‌شدن به دفتر سفر\n"
        "/add مبلغ عنوان — ثبت هزینه (مثال: /add 50000 شام رستوران)\n"
        "   هزینه از طرف تو ثبت می‌شه و بین همه‌ی اعضای ثبت‌شده تقسیم می‌شه\n"
        "/members — لیست اعضا\n"
        "/expenses — لیست هزینه‌های اخیر\n"
        "/balance — موجودی هرکس (طلب/بدهی)\n"
        "/settle — تسویه پیشنهادی (کی به کی چقدر بدهکاره)\n"
        "/undo — حذف آخرین هزینه‌ی ثبت‌شده\n\n"
        "نکته: قبل از ثبت هزینه، هر عضو باید یه‌بار /start رو بزنه."
    )
    await update.message.reply_text(text)


async def add_expense(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    members = get_members(chat_id)

    if user.id not in members:
        await update.message.reply_text(
            "اول باید /start رو بزنی تا به دفتر سفر اضافه بشی."
        )
        return

    if not context.args or len(context.args) < 2:
        await update.message.reply_text(
            "فرمت درست: /add مبلغ عنوان\nمثال: /add 50000 شام رستوران"
        )
        return

    try:
        amount = float(context.args[0])
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("مبلغ باید یه عدد مثبت باشه.")
        return

    title = " ".join(context.args[1:])
    split_among = list(members.keys())

    conn = get_conn()
    conn.execute(
        "INSERT INTO expenses (chat_id, payer_id, title, amount, split_among, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (chat_id, user.id, title, amount, json.dumps(split_among), datetime.utcnow().isoformat()),
    )
    conn.commit()
    conn.close()

    share = amount / len(split_among)
    await update.message.reply_text(
        f"✅ هزینه ثبت شد\n"
        f"عنوان: {title}\n"
        f"مبلغ: {fmt(amount)} تومان\n"
        f"پرداخت‌کننده: {members[user.id]}\n"
        f"سهم هرکس: {fmt(share)} تومان (بین {len(split_among)} نفر)"
    )


async def members_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    members = get_members(chat_id)
    if not members:
        await update.message.reply_text("هنوز کسی /start نزده.")
        return
    text = "👥 اعضای دفتر سفر:\n" + "\n".join(f"• {n}" for n in members.values())
    await update.message.reply_text(text)


async def expenses_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    members = get_members(chat_id)
    rows = get_expenses(chat_id)[:15]
    if not rows:
        await update.message.reply_text("هنوز هزینه‌ای ثبت نشده.")
        return
    lines = ["🧾 هزینه‌های اخیر:"]
    for r in rows:
        payer_name = members.get(r["payer_id"], "؟")
        split = json.loads(r["split_among"])
        lines.append(
            f"• {r['title']} — {fmt(r['amount'])} ت (پرداخت: {payer_name}, بین {len(split)} نفر) [#{r['id']}]"
        )
    await update.message.reply_text("\n".join(lines))


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    members = get_members(chat_id)
    if not members:
        await update.message.reply_text("هنوز کسی /start نزده.")
        return

    net = {uid: 0.0 for uid in members}
    rows = get_expenses(chat_id)
    for r in rows:
        split = json.loads(r["split_among"])
        if not split:
            continue
        share = r["amount"] / len(split)
        net[r["payer_id"]] = net.get(r["payer_id"], 0) + r["amount"]
        for uid in split:
            net[uid] = net.get(uid, 0) - share

    lines = ["💰 موجودی هرکس:"]
    for uid, name in members.items():
        val = net.get(uid, 0)
        if val > 0.5:
            lines.append(f"• {name}: +{fmt(val)} ت (طلبکار)")
        elif val < -0.5:
            lines.append(f"• {name}: -{fmt(abs(val))} ت (بدهکار)")
        else:
            lines.append(f"• {name}: تسویه ✅")
    await update.message.reply_text("\n".join(lines))


async def settle_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    members = get_members(chat_id)
    if not members:
        await update.message.reply_text("هنوز کسی /start نزده.")
        return

    net = {uid: 0.0 for uid in members}
    rows = get_expenses(chat_id)
    for r in rows:
        split = json.loads(r["split_among"])
        if not split:
            continue
        share = r["amount"] / len(split)
        net[r["payer_id"]] = net.get(r["payer_id"], 0) + r["amount"]
        for uid in split:
            net[uid] = net.get(uid, 0) - share

    settlements = simplify_debts(net)
    if not settlements:
        await update.message.reply_text("همه‌چیز تسویه‌ست! کسی به کسی بدهکار نیست. 🎉")
        return

    lines = ["🔄 تسویه پیشنهادی:"]
    for from_id, to_id, amt in settlements:
        from_name = members.get(from_id, "؟")
        to_name = members.get(to_id, "؟")
        lines.append(f"• {from_name} → {to_name}: {fmt(amt)} ت")
    await update.message.reply_text("\n".join(lines))


async def undo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    conn = get_conn()
    row = conn.execute(
        "SELECT id, title, amount FROM expenses WHERE chat_id=? ORDER BY id DESC LIMIT 1",
        (chat_id,),
    ).fetchone()
    if not row:
        await update.message.reply_text("هزینه‌ای برای حذف وجود نداره.")
        conn.close()
        return
    conn.execute("DELETE FROM expenses WHERE id=?", (row["id"],))
    conn.commit()
    conn.close()
    await update.message.reply_text(
        f"🗑 آخرین هزینه حذف شد: {row['title']} ({fmt(row['amount'])} ت)"
    )


def main():
    token = os.environ["BOT_TOKEN"]
    init_db()

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("add", add_expense))
    app.add_handler(CommandHandler("members", members_cmd))
    app.add_handler(CommandHandler("expenses", expenses_cmd))
    app.add_handler(CommandHandler("balance", balance_cmd))
    app.add_handler(CommandHandler("settle", settle_cmd))
    app.add_handler(CommandHandler("undo", undo_cmd))

    # Works across hosting providers: set PUBLIC_URL yourself, or it falls
    # back to the URL a platform provides automatically (Railway/Render).
    external_url = (
        os.environ.get("PUBLIC_URL")
        or (f"https://{os.environ['RAILWAY_PUBLIC_DOMAIN']}" if os.environ.get("RAILWAY_PUBLIC_DOMAIN") else None)
        or os.environ.get("RENDER_EXTERNAL_URL")
    )
    port = int(os.environ.get("PORT", "10000"))

    if external_url:
        # Webhook mode (used on Render)
        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path="webhook",
            webhook_url=f"{external_url}/webhook",
        )
    else:
        # Polling mode (used for local testing)
        app.run_polling()


if __name__ == "__main__":
    main()
