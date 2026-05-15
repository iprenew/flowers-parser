# main.py — с /settings и настраиваемой частотой спама
import asyncio
import sqlite3
from bs4 import BeautifulSoup
import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes, MessageHandler, filters

DB_PATH = "tracked_links.db"
TOKEN = '8099940018:AAHnwHLutPsJA9HHZ-Lxu0VvJDFoYwfWsZ4'

# По умолчанию — 5 секунд
DEFAULT_INTERVAL = 5

# База данных + интервал пользователя
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS tracked_links (
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 chat_id INTEGER,
                 url TEXT,
                 title TEXT,
                 UNIQUE(chat_id, url)
              )''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_settings (
                 chat_id INTEGER PRIMARY KEY,
                 interval INTEGER DEFAULT 5
              )''')
    conn.commit()
    conn.close()

def get_interval(chat_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT interval FROM user_settings WHERE chat_id = ?', (chat_id,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else DEFAULT_INTERVAL

def set_interval(chat_id, interval):
    interval = max(3, min(60, int(interval)))  # от 3 до 60 сек
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('INSERT OR REPLACE INTO user_settings (chat_id, interval) VALUES (?, ?)', (chat_id, interval))
    conn.commit()
    conn.close()

# Остальные функции БД
def add_link(chat_id, url, title):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('INSERT OR IGNORE INTO tracked_links (chat_id, url, title) VALUES (?, ?, ?)', (chat_id, url, title))
    conn.commit()
    conn.close()

def remove_link_by_id(track_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('DELETE FROM tracked_links WHERE id = ?', (track_id,))
    conn.commit()
    conn.close()

def get_user_links(chat_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT id, url, title FROM tracked_links WHERE chat_id = ?', (chat_id,))
    rows = c.fetchall()
    conn.close()
    return rows

# Парсинг уценённых
async def check_discounted(url: str):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(url) as r:
                if r.status != 200:
                    return None, None, False
                html = await r.text()
                soup = BeautifulSoup(html, 'html.parser')
                for row in soup.find_all('tr'):
                    if row.find("div", class_="discounted h-text-warn"):
                        tds = row.find_all("td")
                        title = tds[0].get_text(strip=True) if tds else "Уценённая роза"
                        offer = row.find("td", itemprop="offers")
                        if not offer: continue
                        price = offer.find("meta", itemprop="price")
                        price_str = (price["content"] + " ₽") if price else "—"
                        avail = offer.find("meta", itemprop="availability")
                        in_stock = avail and avail.get("content") == "InStock"
                        return title, price_str, in_stock
                return None, None, False
    except:
        return None, None, False

# Глобальные задачи
ACTIVE_TASKS = {}  # track_id → task

async def monitor_task(track_id: int, chat_id: int, url: str, bot):
    while track_id in ACTIVE_TASKS:
        title, price, in_stock = await check_discounted(url)
        if in_stock and title:
            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton("В магазин", url=url),
                InlineKeyboardButton("Стоп", callback_data=f"stop_{track_id}")
            ]])
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"РОЗА В НАЛИЧИИ!\n\n{title}\nЦена: {price}",
                    reply_markup=keyboard,
                    disable_web_page_preview=True
                )
            except:
                pass
        await asyncio.sleep(get_interval(chat_id))

async def safe_send(bot, chat_id, text, reply_markup=None):
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup, disable_web_page_preview=True)
    except:
        pass

# Команды
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await safe_send(context.bot, update.effective_chat.id,
        "Бот роз v3.0\n\n"
        "/add <ссылка> — добавить каталог\n"
        "/list — список с кнопками\n"
        "/settings — настроить частоту уведомлений\n"
        "Запустить бота: cd flowers\n"
        "python main.py")

async def add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(update.message.text.split()) < 2:
        await safe_send(context.bot, update.effective_chat.id, "Пример: /add https://rozavdohnoveniya.ru/katalog")
        return
    url = update.message.text.split(maxsplit=1)[1].strip()
    chat_id = update.effective_chat.id

    title, price, in_stock = await check_discounted(url)
    if not title:
        await safe_send(context.bot, chat_id, "Нет  роз на этой странице.")
        return

    add_link(chat_id, url, "Уценённые")

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id FROM tracked_links WHERE chat_id = ? AND url = ?", (chat_id, url))
    track_id = c.fetchone()[0]
    conn.close()

    ACTIVE_TASKS[track_id] = asyncio.create_task(monitor_task(track_id, chat_id, url, context.bot))

    status = "В НАЛИЧИИ" if in_stock else "нет"
    await safe_send(context.bot, chat_id, f"Добавлено!\nСейчас: {status}\n{title} — {price}\nЧастота: каждые {get_interval(chat_id)} сек")

async def list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    links = get_user_links(update.effective_chat.id)
    if not links:
        await safe_send(context.bot, update.effective_chat.id, "Ты ничего не отслеживаешь.")
        return

    keyboard = []
    for track_id, url, _ in links:
        title, _, in_stock = await check_discounted(url)
        status = "В наличии" if in_stock and title else "Нет"
        btn_text = f"{title or 'Уценённые'} — {status}"
        keyboard.append([InlineKeyboardButton(btn_text, callback_data=f"view_{track_id}")])

    await safe_send(context.bot, update.effective_chat.id, "Твои отслеживаемые:", InlineKeyboardMarkup(keyboard))

# Настройки
async def settings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    current = get_interval(chat_id)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("3 сек", callback_data="set_3")],
        [InlineKeyboardButton("5 сек", callback_data="set_5")],
        [InlineKeyboardButton("10 сек", callback_data="set_10")],
        [InlineKeyboardButton("20 сек", callback_data="set_20")],
        [InlineKeyboardButton("30 сек", callback_data="set_30")],
        [InlineKeyboardButton("60 сек", callback_data="set_60")]
    ])
    await safe_send(context.bot, chat_id,
        f"Текущая частота уведомлений: каждые {current} сек\n\n"
        "Выбери новую:",
        keyboard)

# Обработка кнопок
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("stop_"):
        track_id = int(data.split("_")[1])
        if track_id in ACTIVE_TASKS:
            ACTIVE_TASKS[track_id].cancel()
            del ACTIVE_TASKS[track_id]
        remove_link_by_id(track_id)
        await query.edit_message_text("Уведомления остановлены и страница удалена.")

    elif data.startswith("view_"):
        track_id = int(data.split("_")[1])
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT url FROM tracked_links WHERE id = ?", (track_id,))
        row = c.fetchone()
        conn.close()
        if not row:
            await query.edit_message_text("Удалено.")
            return
        url = row[0]
        title, price, in_stock = await check_discounted(url)
        status = "В наличии" if in_stock else "Нет"
        text = f"{title or 'Уценённые'}\nСтатус: {status}\nЦена: {price or '—'}\n\n{url}"
        keyboard = [
            [InlineKeyboardButton("В магазин", url=url)],
            [InlineKeyboardButton("Удалить", callback_data=f"stop_{track_id}")],
            [InlineKeyboardButton("Назад", callback_data="back_to_list")]
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "back_to_list":
        await list_cmd(update, context)

    elif data.startswith("set_"):
        new_interval = int(data.split("_")[1])
        set_interval(update.effective_chat.id, new_interval)
        await query.edit_message_text(f"Частота обновлена: каждые {new_interval} сек")

# Восстановление задач
async def restore_tasks(app):
    await asyncio.sleep(3)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, chat_id, url FROM tracked_links")
    for track_id, chat_id, url in c.fetchall():
        if track_id not in ACTIVE_TASKS:
            ACTIVE_TASKS[track_id] = asyncio.create_task(monitor_task(track_id, chat_id, url, app.bot))
    conn.close()

# Запуск
def main():
    init_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("add", add))
    app.add_handler(CommandHandler("list", list_cmd))
    app.add_handler(CommandHandler("settings", settings_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))

    app.job_queue.run_once(lambda ctx: asyncio.create_task(restore_tasks(app)), 2)

    print("Парсер запущен!")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()