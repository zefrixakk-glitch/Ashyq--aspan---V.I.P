import hashlib
import io
import logging
import os
import re
import sqlite3
import time

from pypdf import PdfReader
from telegram import CopyTextButton, InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Markup
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

logging.basicConfig(level=logging.INFO)

# ---------- Баптаулар (хостингте Environment variables арқылы беріледі) ----------
TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])                      # сенің Telegram ID-ің
CHANNEL_ID = int(os.environ["CHANNEL_ID"])                  # -100... деп басталатын арна ID
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "").lstrip("@")
KASPI_PHONE = os.environ.get("KASPI_PHONE", "+77053865311")
KASPI_NAME = os.environ.get("KASPI_NAME", "Нұрбақыт Б.")
NAME_KEYS = [k.strip().lower() for k in
             os.environ.get("KASPI_NAME_KEYS", "нұрбақыт,нурбакыт").split(",")]
AUTO_VERIFY = os.environ.get("AUTO_VERIFY", "1") == "1"     # 0 болса, бәрін әкімші қолмен растайды
DB_PATH = os.environ.get("DB_PATH", "bot.db")
BRAND = "ashyq aspan V.I.P"
PHONE10 = re.sub(r"\D", "", KASPI_PHONE)[-10:]

PRODUCTS = {
    "bk2": {
        "emoji": "👰",
        "title": "Бес келін (2 маусым)",
        "price": 500,
        "channel_id": CHANNEL_ID,
        "desc": ("Бес келін сериалының 2 маусымы — қазақ тілінде! 🔥\n\n"
                 "✅ Барлық серияларды жабық арнада көріңіз\n"
                 "✅ Жаңа сериялар алдымен осында\n"
                 "✅ Жарнамасыз және ешқандай реакция күтпей көру\n"
                 "✅ Бір реттік төлем (мәңгілікке)"),
    },
}

# ---------- База ----------
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS subs (user_id INTEGER, product TEXT, ts INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS receipts (key TEXT PRIMARY KEY)")
db.commit()


def seen(key):
    return db.execute("SELECT 1 FROM receipts WHERE key=?", (key,)).fetchone() is not None


def mark_seen(key):
    db.execute("INSERT OR IGNORE INTO receipts VALUES (?)", (key,))
    db.commit()


# ---------- Пернетақталар ----------
def home_kb():
    rows = [
        [Btn("🔒 Жабық арналар", callback_data="channels")],
        [Btn("📋 Жазылымдарым", callback_data="subs"), Btn("❓ Көмек", callback_data="help")],
    ]
    last = [Btn("ℹ️ Біз туралы", callback_data="about")]
    if ADMIN_USERNAME:
        last.append(Btn("👨‍💻 Әкімші", url=f"https://t.me/{ADMIN_USERNAME}"))
    rows.append(last)
    return Markup(rows)


def back_row(extra=None):
    rows = []
    if ADMIN_USERNAME:
        rows.append([Btn("👨‍💻 Әкімшіге жазу", url=f"https://t.me/{ADMIN_USERNAME}")])
    rows.append([Btn("⬅️ Басты мәзір", callback_data="home")])
    return Markup((extra or []) + rows)


HOME_TEXT = (f"🔒 <b>{BRAND} · Жабық арна</b>\n\n"
             "Қош келдіңіз! 👋\n\n"
             "Жабық арнаға кіру үшін төмендегі жазылымның бірін таңдаңыз 👇\n\n"
             "🎬 Қазақ тілінде\n"
             "⚡ Жарнамасыз, жылдам\n"
             "🔐 Тек жазылушыларға\n"
             "🤖 Төлем 24/7 тексеріледі\n\n"
             "✨ <i>Мәзірден таңдаңыз:</i>")

HELP_TEXT = ("❓ <b>КӨМЕК</b>\n\n"
             "<b>Қалай жазыламын?</b>\n"
             "1. 🔒 Жабық арналар → арнаны таңдаңыз\n"
             "2. 💳 Сатып алу → көрсетілген Kaspi-ге төлеңіз\n"
             "3. 📎 Чекті ботқа жіберіңіз\n"
             "4. 🔓 Бот бір реттік сілтеме береді\n\n"
             "<b>Kaspi PDF чегін қалай аламын?</b>\n"
             "<i>Kaspi → Платежи → История → төлемді ашыңыз → «Отправить квитанцию» → PDF</i> "
             "файлын осы ботқа жіберіңіз.\n\n"
             "<b>Сілтеме жұмыс істемесе?</b>\n"
             "Сілтеме тек 1 адамға және 24 сағатқа жарамды. Мәселе болса — әкімшіге жазыңыз 👇")

ABOUT_TEXT = (f"ℹ️ <b>{BRAND}</b>\n\n"
              "Біз сериалдар мен анимелерді қазақ тіліне аударып, дыбыстаймыз 🎙️\n\n"
              "Жабық арнаға жазылу арқылы сіз жобаны қолдайсыз ❤️ және жаңа сериалдарды бірінші көресіз!")


# ---------- Көмекші ----------
async def show(update: Update, text: str, kb: Markup):
    q = update.callback_query
    if q:
        try:
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
            return
        except BadRequest:
            await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def grant(bot, uid: int, pid: str):
    p = PRODUCTS[pid]
    link = await bot.create_chat_invite_link(
        p["channel_id"], member_limit=1, expire_date=int(time.time()) + 86400,
        name=f"user {uid}")
    db.execute("INSERT INTO subs VALUES (?,?,?)", (uid, pid, int(time.time())))
    db.commit()
    await bot.send_message(
        uid,
        f"✅ <b>Төлем расталды!</b>\n\n{p['emoji']} <b>{p['title']}</b>\n\n"
        f"🔗 Сіздің жеке сілтемеңіз:\n{link.invite_link}\n\n"
        "⚠️ Сілтеме тек 1 адамға және 24 сағатқа жарамды.",
        parse_mode=ParseMode.HTML, reply_markup=home_kb())


def check_pdf(data: bytes, price: int):
    """Kaspi PDF чегін тексереді: (сома дұрыс па, алушы дұрыс па, чектің бірегей кілті)."""
    try:
        text = " ".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages)
    except Exception:
        return False, False, None
    norm = re.sub(r"\s+", " ", text)
    low = norm.lower()
    digits = re.sub(r"\D", "", norm)
    amount_ok = re.search(rf"(?<![\d ]){price}(?:[.,]0+)?\s*(?:₸|тг|kzt)", norm, re.I) is not None
    name_ok = any(k in low for k in NAME_KEYS) or PHONE10 in digits
    key = hashlib.sha256(norm.encode()).hexdigest() if norm.strip() else None
    return amount_ok, name_ok, key


# ---------- Хэндлерлер ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("buying", None)
    await show(update, HOME_TEXT, home_kb())


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    d = q.data

    if d == "home":
        context.user_data.pop("buying", None)
        await show(update, HOME_TEXT, home_kb())

    elif d == "channels":
        lines = "\n".join(f"{p['emoji']} {p['title']} — {p['price']}₸" for p in PRODUCTS.values())
        kb = [[Btn(f"{p['emoji']} {p['title']} • {p['price']}₸", callback_data=f"p:{pid}")]
              for pid, p in PRODUCTS.items()]
        await show(update,
                   "🔒 <b>ЖАБЫҚ АРНАЛАР</b>\n\nЖабық арнаға кіру үшін төмендегі жазылымның бірін таңдаңыз 👇\n\n"
                   f"{lines}\n\nℹ️ Әр арнаға <b>бөлек</b> төленеді.",
                   Markup(kb + [[Btn("⬅️ Басты мәзір", callback_data="home")]]))

    elif d.startswith("p:"):
        pid = d[2:]
        p = PRODUCTS[pid]
        await show(update,
                   f"{p['emoji']} <b>{p['title'].upper()}</b>\n\n<i>{p['desc']}</i>\n\n💰 Бағасы: <b>{p['price']}₸</b>",
                   Markup([[Btn(f"💳 Сатып алу — {p['price']}₸", callback_data=f"buy:{pid}")],
                           [Btn("⬅️ Жабық арналар", callback_data="channels")]]))

    elif d.startswith("buy:"):
        pid = d[4:]
        p = PRODUCTS[pid]
        context.user_data["buying"] = pid
        await show(update,
                   f"🧾 <b>ТӨЛЕМ — {p['emoji']} {p['title']}</b>\n\n"
                   f"1️⃣ Мына реквизитке <b>{p['price']}₸</b> аударыңыз:\n"
                   f"💳 Kaspi: <code>{KASPI_PHONE}</code>\n"
                   f"👤 Алушы: <b>{KASPI_NAME}</b>\n"
                   "<i>(нөмірді басса — көшіріледі)</i>\n\n"
                   "2️⃣ Төлегеннен кейін <b>чекті осы чатқа жіберіңіз</b> 📎\n\n"
                   "📎 Kaspi чегінің PDF файлын немесе скриншотын жіберіңіз — бот тексереді.\n"
                   "📄 PDF алу:\n<i>Kaspi → Платежи → История → төлемді ашу → «Отправить квитанцию» → PDF</i>\n\n"
                   "⚡ Чек дұрыс болса — сілтеме бірнеше секундта келеді!",
                   Markup([[Btn(f"📋 Kaspi нөмірін көшіру: {KASPI_PHONE}",
                                copy_text=CopyTextButton(KASPI_PHONE))],
                           [Btn("❓ Чекті қалай аламын?", callback_data="help")],
                           [Btn("⬅️ Артқа", callback_data=f"p:{pid}")]]))

    elif d == "help":
        await show(update, HELP_TEXT, back_row([[Btn("🔒 Жабық арналар", callback_data="channels")]]))

    elif d == "about":
        await show(update, ABOUT_TEXT, back_row([[Btn("🔒 Жабық арналар", callback_data="channels")]]))

    elif d == "subs":
        uid = q.from_user.id
        rows = db.execute("SELECT DISTINCT product FROM subs WHERE user_id=?", (uid,)).fetchall()
        if rows:
            names = "\n".join(f"{PRODUCTS[r[0]]['emoji']} {PRODUCTS[r[0]]['title']}"
                              for r in rows if r[0] in PRODUCTS)
            text = f"📋 <b>МЕНІҢ ЖАЗЫЛЫМДАРЫМ</b>\n\n{names}\n\nСілтеме жоғалса — әкімшіге жазыңыз."
        else:
            text = ("📋 <b>МЕНІҢ ЖАЗЫЛЫМДАРЫМ</b>\n\nСізде әзірге жазылым жоқ.\n"
                    "🔒 Жабық арналар бөлімінен таңдаңыз!")
        await show(update, text, back_row([[Btn("🔒 Жабық арналар", callback_data="channels")]]))


async def on_receipt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    user = update.effective_user
    pid = context.user_data.get("buying")
    if pid not in PRODUCTS:
        await msg.reply_text("Алдымен «🔒 Жабық арналар» бөлімінен арнаны таңдап, «Сатып алу» батырмасын басыңыз 👇",
                             reply_markup=home_kb())
        return
    p = PRODUCTS[pid]
    auto = False

    if msg.document and msg.document.mime_type == "application/pdf":
        f = await msg.document.get_file()
        data = bytes(await f.download_as_bytearray())
        amount_ok, name_ok, key = check_pdf(data, p["price"])
        if key and seen(key):
            await msg.reply_text("⚠️ Бұл чек бұрын қолданылған. Басқа төлем чегін жіберіңіз немесе әкімшіге жазыңыз.")
            return
        if AUTO_VERIFY and amount_ok and name_ok and key:
            mark_seen(key)
            auto = True

    if auto:
        await grant(context.bot, user.id, pid)
        await context.bot.send_message(
            ADMIN_ID, f"🤖 Авто-расталды: {user.full_name} (id {user.id}) — {p['title']}")
        return

    # Қолмен тексеру: чекті әкімшіге жібереміз
    await context.bot.copy_message(ADMIN_ID, msg.chat_id, msg.message_id)
    uname = f"@{user.username}" if user.username else "username жоқ"
    await context.bot.send_message(
        ADMIN_ID,
        f"🧾 Жаңа чек\n👤 {user.full_name} ({uname}, id {user.id})\n"
        f"{p['emoji']} {p['title']} — {p['price']}₸",
        reply_markup=Markup([[Btn("✅ Растау", callback_data=f"ok:{user.id}:{pid}"),
                              Btn("❌ Қабылдамау", callback_data=f"no:{user.id}:{pid}")]]))
    await msg.reply_text("⏳ Чек әкімшіге жіберілді. Растаған соң сілтеме осында келеді.")


async def on_admin_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        await q.answer("Рұқсат жоқ", show_alert=True)
        return
    await q.answer()
    action, uid, pid = q.data.split(":")
    uid = int(uid)
    if action == "ok":
        try:
            await grant(context.bot, uid, pid)
            await q.edit_message_text(q.message.text + "\n\n✅ Расталды, сілтеме жіберілді")
        except Exception as e:
            await q.edit_message_text(q.message.text + f"\n\n⚠️ Қате: {e}\n"
                                      "Бот арнада админ екенін тексеріңіз.")
    else:
        await context.bot.send_message(
            uid, "❌ Чек қабылданбады. Сома мен алушыны тексеріп, қайта жіберіңіз немесе әкімшіге жазыңыз.",
            reply_markup=back_row())
        await q.edit_message_text(q.message.text + "\n\n❌ Қабылданбады")


async def fallback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Мәзірден таңдаңыз 👇", reply_markup=home_kb())


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_admin_choice, pattern=r"^(ok|no):"))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, on_receipt))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, fallback))
    app.run_polling()


if __name__ == "__main__":
    main()
