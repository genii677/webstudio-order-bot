import os
import logging
import asyncio
import json
import sqlite3
from pathlib import Path
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Update
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import BaseStorage, StorageKey

logging.basicConfig(level=logging.INFO)
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "9081092471"))
PORT = int(os.getenv("PORT", "10000"))
BASE_URL = os.getenv("RENDER_EXTERNAL_URL", "https://webstudio-order-bot.onrender.com")
BOT_USERNAME = None
WEBHOOK_PATH = "/telegram/webhook"

bot = Bot(token=BOT_TOKEN)

# SQLite FSM storage keeps an in-progress order through a process restart.
# Set DATA_DIR=/var/data in Render only if a persistent disk is mounted there.
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
FSM_DB = DATA_DIR / "webstudio_fsm.sqlite3"

# Referral data is stored in the same SQLite database as the existing bot state.
with sqlite3.connect(FSM_DB) as connection:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS referral_users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            referrer_id INTEGER,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_referral_users_referrer ON referral_users(referrer_id)"
    )

def register_referral_user(user, start_payload: str = ""):
    if not user:
        return
    referrer_id = None
    if start_payload.startswith("ref_") and start_payload[4:].isdigit():
        candidate = int(start_payload[4:])
        if candidate != user.id:
            referrer_id = candidate
    full_name = " ".join(part for part in (user.first_name, user.last_name) if part).strip()
    with sqlite3.connect(FSM_DB) as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO referral_users(user_id, username, full_name) VALUES(?, ?, ?)",
            (user.id, user.username, full_name),
        )
        # Save the inviter only on the user's first-ever /start.
        if cursor.rowcount == 1 and referrer_id is not None:
            connection.execute(
                "UPDATE referral_users SET referrer_id=? WHERE user_id=?",
                (referrer_id, user.id),
            )

def get_referrer_label(user_id: int) -> str:
    with sqlite3.connect(FSM_DB) as connection:
        row = connection.execute(
            "SELECT referrer_id FROM referral_users WHERE user_id=?", (user_id,)
        ).fetchone()
        if not row or not row[0]:
            return "Без приглашения"
        inviter = connection.execute(
            "SELECT username, full_name FROM referral_users WHERE user_id=?", (row[0],)
        ).fetchone()
    if inviter and inviter[0]:
        return f"@{inviter[0]} (ID: {row[0]})"
    if inviter and inviter[1]:
        return f"{inviter[1]} (ID: {row[0]})"
    return f"Telegram ID {row[0]}"

class SQLiteFSMStorage(BaseStorage):
    def __init__(self, db_path: Path):
        self.db_path = str(db_path)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS fsm (key TEXT PRIMARY KEY, state TEXT, data TEXT NOT NULL DEFAULT '{}')"
            )

    @staticmethod
    def _key(key: StorageKey) -> str:
        return ":".join(str(getattr(key, field, "")) for field in (
            "bot_id", "chat_id", "user_id", "thread_id",
            "business_connection_id", "destiny"
        ))

    async def set_state(self, key: StorageKey, state=None) -> None:
        value = state.state if hasattr(state, "state") else state
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO fsm(key, state, data) VALUES(?, ?, '{}') "
                "ON CONFLICT(key) DO UPDATE SET state=excluded.state",
                (self._key(key), value),
            )

    async def get_state(self, key: StorageKey):
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute("SELECT state FROM fsm WHERE key=?", (self._key(key),)).fetchone()
        return row[0] if row else None

    async def set_data(self, key: StorageKey, data: dict) -> None:
        encoded = json.dumps(data, ensure_ascii=False)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO fsm(key, state, data) VALUES(?, NULL, ?) "
                "ON CONFLICT(key) DO UPDATE SET data=excluded.data",
                (self._key(key), encoded),
            )

    async def get_data(self, key: StorageKey) -> dict:
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute("SELECT data FROM fsm WHERE key=?", (self._key(key),)).fetchone()
        if not row:
            return {}
        try:
            value = json.loads(row[0])
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, TypeError):
            logging.warning("Invalid FSM data in SQLite; returning empty data")
            return {}

    async def close(self) -> None:
        # Connections are opened per operation, so there is nothing persistent to close.
        return None

dp = Dispatcher(storage=SQLiteFSMStorage(FSM_DB))
SERVICES = {"site": "🌐 Заказать сайт"}

async def safe_callback_answer(callback: CallbackQuery, text=None, show_alert=False):
    try:
        await callback.answer(text, show_alert=show_alert)
    except Exception as exc:
        # Telegram may expire callback query IDs; don't let this break the webhook.
        logging.warning("Could not answer callback query: %s", type(exc).__name__)

def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=SERVICES["site"], callback_data="service_site")],
        [InlineKeyboardButton(text="🗂 Портфолио", url=f"{BASE_URL}/portfolio")],
        [InlineKeyboardButton(text="⭐ Отзывы", url="https://t.me/webzo_feedback")],
        [InlineKeyboardButton(text="ℹ️ О студии", callback_data="about")],
        [InlineKeyboardButton(text="👥 Пригласить друга", callback_data="invite_friend")],
    ])

class OrderState(StatesGroup):
    name = State()
    description = State()
    budget = State()

@dp.message(F.text.startswith("/start"))
async def start(message: Message, state: FSMContext):
    user_id = message.from_user.id if message.from_user else 0
    chat_id = message.chat.id
    logging.info("START received: user_id=%s chat_id=%s message_id=%s chat_type=%s",
                 user_id, chat_id, message.message_id, message.chat.type)
    await state.clear()
    parts = (message.text or "").split(maxsplit=1)
    start_payload = parts[1].strip() if len(parts) > 1 else ""
    register_referral_user(message.from_user, start_payload)
    text = ("👋 Привет! Добро пожаловать в WEBZO!\n\n"
            "Закажи сайт или посмотри наше портфолио.\n"
            "Выбери действие ниже:")
    try:
        sent = await bot.send_message(chat_id=chat_id, text=text, reply_markup=main_keyboard())
        logging.info("START reply SENT: user_id=%s chat_id=%s sent_message_id=%s",
                     user_id, chat_id, sent.message_id)
    except Exception as exc:
        logging.exception("START reply FAILED: user_id=%s chat_id=%s error=%s",
                         user_id, chat_id, str(exc))
        # Try a plain text fallback, without inline keyboard.
        try:
            sent = await bot.send_message(chat_id=chat_id,
                                          text="Бот получил /start, но меню не загрузилось. Напиши /start ещё раз.")
            logging.info("START fallback SENT: chat_id=%s sent_message_id=%s", chat_id, sent.message_id)
        except Exception as fallback_exc:
            logging.exception("START fallback FAILED: chat_id=%s error=%s", chat_id, str(fallback_exc))

@dp.callback_query(F.data == "invite_friend")
async def invite_friend(callback: CallbackQuery):
    await safe_callback_answer(callback)
    if not BOT_USERNAME:
        await callback.message.answer("Ссылка пока загружается. Попробуй ещё раз через минуту.")
        return
    link = f"https://t.me/{BOT_USERNAME}?start=ref_{callback.from_user.id}"
    invite_text = f"""👥 Пригласи друга в WEBZO!

Поделись своей персональной ссылкой. Если друг перейдёт по ней и отправит заявку на сайт, в заявке появится отметка, что он пришёл от тебя.

🔗 Твоя ссылка:
{link}"""
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Открыть ссылку", url=link)],
        [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="main_menu")],
    ])
    await callback.message.answer(invite_text, reply_markup=keyboard)

@dp.callback_query(F.data == "about")
async def about(callback: CallbackQuery):
    await safe_callback_answer(callback)
    caption = (
        "💼 WEBZO — студия создания сайтов\n\n"
        "Создаём современные сайты для бизнеса: лендинги, сайты-визитки и многостраничные проекты. "
        "Продумываем дизайн, адаптацию под телефон и удобные способы связи с клиентами.\n\n"
        "✨ Наша цель — помочь вашему бизнесу выглядеть профессионально в интернете и получать обращения.\n\n"
        "🌐 Чтобы обсудить проект, нажмите «Заказать сайт»."
    )
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="main_menu")]
    ])
    try:
        await callback.message.answer_photo(
            photo="https://images.unsplash.com/photo-1497366754035-f200968a6e72?auto=format&fit=crop&w=1200&q=85",
            caption=caption,
            reply_markup=back_keyboard,
        )
    except Exception as exc:
        logging.warning("Could not send studio photo to user_id=%s: %s", callback.from_user.id, type(exc).__name__)
        await callback.message.answer(caption, reply_markup=back_keyboard)

@dp.callback_query(F.data == "main_menu")
async def back_to_main_menu(callback: CallbackQuery):
    await safe_callback_answer(callback)
    try:
        await callback.message.answer(
            "⬅️ Главное меню. Выбери, что тебя интересует:",
            reply_markup=main_keyboard(),
        )
    except Exception as exc:
        logging.warning("Could not return to main menu for user_id=%s: %s", callback.from_user.id, type(exc).__name__)

@dp.callback_query(F.data.startswith("service_"))
async def choose_service(callback: CallbackQuery, state: FSMContext):
    key = callback.data.removeprefix("service_")
    service = SERVICES.get(key)
    await safe_callback_answer(callback)
    if not service:
        return
    await state.clear()
    await state.update_data(service=service)
    try:
        await callback.message.answer(f"Выбрано: {service}\n\n👤 Как тебя зовут?")
        await state.set_state(OrderState.name)
    except Exception as exc:
        logging.warning("Could not start order flow for user_id=%s: %s", callback.from_user.id, type(exc).__name__)

@dp.message(OrderState.name)
async def get_name(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши имя текстом.")
        return
    await state.update_data(name=message.text.strip()[:100])
    await message.answer("📝 Опиши, что именно тебе нужно:")
    await state.set_state(OrderState.description)

@dp.message(OrderState.description)
async def get_description(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши описание текстом.")
        return
    await state.update_data(description=message.text.strip()[:3000])
    await message.answer("💰 Какой у тебя бюджет в долларах США ($)? Например: 100 или 300–500. Если пока не знаешь — так и напиши.")
    await state.set_state(OrderState.budget)

@dp.message(OrderState.budget)
async def get_budget(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши бюджет текстом.")
        return
    data = await state.get_data()
    budget = message.text.strip()[:300]
    if budget.lower() not in ("пока не знаю", "не знаю", "без бюджета") and "$" not in budget and "usd" not in budget.lower():
        budget += " USD ($)"
    username = f"@{message.from_user.username}" if message.from_user.username else "не указан"
    text = ("🆕 НОВАЯ ЗАЯВКА WEBZO\n\n"
            f"🧩 Услуга: {data.get('service', 'не указана')}\n"
            f"👤 Имя: {data.get('name', 'не указано')}\n"
            f"📝 Описание: {data.get('description', 'не указано')}\n"
            f"💰 Бюджет: {budget}\n"
            f"🆔 Telegram ID: {message.from_user.id}\n📨 Username: {username}\n\n"
            f"👥 Пришёл от: {get_referrer_label(message.from_user.id)}")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"order_decision_accept_{message.from_user.id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order_decision_reject_{message.from_user.id}")]])
    try:
        await bot.send_message(ADMIN_ID, text, reply_markup=kb)
        await message.answer("✅ Заявка отправлена! Мы свяжемся с тобой.\n\nНовая заявка: /start")
    except Exception:
        logging.exception("Could not send order to admin")
        await message.answer("⚠️ Не получилось доставить заявку. Попробуй позже.")
    await state.clear()

@dp.callback_query(F.data.startswith("order_decision_"))
async def order_decision(callback: CallbackQuery):
    await safe_callback_answer(callback)
    if callback.from_user.id != ADMIN_ID:
        return

    # Format of button payload: order_decision_accept_<telegram_user_id>
    payload = (callback.data or "").removeprefix("order_decision_")
    decision, separator, raw_customer_id = payload.partition("_")
    if not separator or decision not in {"accept", "reject"}:
        logging.error("Malformed order decision payload: %r", callback.data)
        logging.warning("Invalid decision callback received")
        return
    try:
        customer_id = int(raw_customer_id)
    except ValueError:
        logging.error("Invalid customer ID in order decision: %r", raw_customer_id)
        logging.warning("Invalid customer ID in decision callback")
        return

    accepted = decision == "accept"
    status = "✅ ЗАЯВКА ПРИНЯТА" if accepted else "❌ ЗАЯВКА ОТКЛОНЕНА"
    customer_text = (
        "🎉 Отличные новости! Твоя заявка в WEBZO принята. Мы скоро свяжемся с тобой."
        if accepted else
        "❌ К сожалению, твоя заявка в WEBZO отклонена. Спасибо за обращение."
    )
    try:
        sent = await bot.send_message(chat_id=customer_id, text=customer_text)
        logging.info("Customer notification delivered: customer_id=%s message_id=%s decision=%s",
                     customer_id, sent.message_id, decision)
        notify_status = "📨 Клиенту отправлено уведомление."
        answer_text = "Уведомление клиенту отправлено"
    except Exception as exc:
        logging.exception("Telegram failed to notify customer_id=%s decision=%s", customer_id, decision)
        notify_status = f"⚠️ Telegram не доставил сообщение клиенту: {type(exc).__name__}."
        answer_text = "Не удалось отправить клиенту — смотри статус в заявке"
    if callback.message:
        try:
            await callback.message.edit_text((callback.message.text or "") + "\n\n" + status + "\n" + notify_status)
        except Exception as exc:
            logging.warning("Could not edit admin order message: %s", type(exc).__name__)


async def portfolio_page(request):
    return web.FileResponse(Path(__file__).parent / "portfolio.html")

async def shop_page(request):
    return web.FileResponse(Path(__file__).parent / "shop.html")

async def cars_page(request):
    return web.FileResponse(Path(__file__).parent / "cars.html")

async def agency_page(request):
    return web.FileResponse(Path(__file__).parent / "agency.html")

async def dining_page(request):
    return web.FileResponse(Path(__file__).parent / "dining.html")

DEMO_SITES = {
    "estate": {"brand":"PRIME ESTATE","title":"Найдите место, которое станет домом.","subtitle":"Подбор недвижимости с вниманием к деталям. Квартиры, дома и инвестиционные объекты.","category":"Недвижимость","photo":"https://images.unsplash.com/photo-1600607687939-ce8a6c25118c?auto=format&fit=crop&w=1800&q=85","items":["Подбор объектов","Новостройки","Консультация эксперта"]},
    "fitness": {"brand":"PULSE CLUB","title":"Сильнее с каждым днём.","subtitle":"Тренировки, которые вписываются в твой ритм. Пространство для движения и прогресса.","category":"Фитнес-клуб","photo":"https://images.unsplash.com/photo-1534438327276-14e5300c3a48?auto=format&fit=crop&w=1800&q=85","items":["Персональные тренировки","Групповые занятия","Гибкие абонементы"]},
    "beauty": {"brand":"BEAUTY ROOM","title":"Время для себя.","subtitle":"Профессиональный уход, атмосфера спокойствия и внимание к каждому клиенту.","category":"Студия красоты","photo":"https://images.unsplash.com/photo-1522335789203-aabd1fc54bc9?auto=format&fit=crop&w=1800&q=85","items":["Уход и процедуры","Команда мастеров","Онлайн-запись"]},
    "travel": {"brand":"WANDER","title":"Мир ближе, чем кажется.","subtitle":"Открой новые места, собери впечатления и отправляйся в путешествие своей мечты.","category":"Туризм","photo":"https://images.unsplash.com/photo-1501785888041-af3ef285b470?auto=format&fit=crop&w=1800&q=85","items":["Авторские маршруты","Подбор тура","Поддержка путешественника"]},
    "tech": {"brand":"TECHNOVA","title":"Технологии для нового уровня.","subtitle":"Цифровые решения, которые помогают бизнесу работать умнее и быстрее.","category":"IT-компания","photo":"https://images.unsplash.com/photo-1518770660439-4636190af475?auto=format&fit=crop&w=1800&q=85","items":["Разработка решений","Интеграции","Техническая поддержка"]},
    "build": {"brand":"BUILDCRAFT","title":"Создаём пространство будущего.","subtitle":"Надёжные строительные решения, продуманные процессы и качество на каждом этапе.","category":"Строительная компания","photo":"https://images.unsplash.com/photo-1503387762-592deb58ef4e?auto=format&fit=crop&w=1800&q=85","items":["Строительство","Ремонт и отделка","Проектирование"]}
}

async def demo_page(request):
    slug = request.match_info.get("slug", "")
    item = DEMO_SITES.get(slug)
    if not item:
        raise web.HTTPNotFound(text="Демо не найдено")
    brand = item["brand"]
    title = item["title"]
    subtitle = item["subtitle"]
    category = item["category"]
    photo = item["photo"]
    features = "".join(f'<article class="feature"><span>✦</span><h2>{feature}</h2><p>Индивидуальный подход и продуманное решение под вашу задачу.</p></article>' for feature in item["items"])
    html = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#101116"><title>{brand} — концепт WEBZO</title><link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;600;700;800&display=swap" rel="stylesheet"><style>*{{box-sizing:border-box}}body{{margin:0;background:#101116;color:#f6f5f2;font-family:Manrope,Arial,sans-serif}}a{{color:inherit;text-decoration:none}}.wrap{{max-width:1180px;margin:auto;padding:0 24px}}nav{{height:78px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ffffff20}}.brand{{font-weight:800;letter-spacing:2px}}.navlink{{font-size:13px;color:#c5c5ce}}.hero{{min-height:580px;display:flex;align-items:center;position:relative;margin:28px 0 70px;border-radius:22px;overflow:hidden;background:linear-gradient(90deg,#101116f2 0%,#101116a8 52%,#10111620 100%),url('{photo}') center/cover}}.copy{{max-width:680px;padding:70px 8%}}.tag{{color:#c8ff6a;text-transform:uppercase;letter-spacing:3px;font-size:11px;font-weight:700}}h1{{font-size:clamp(42px,7vw,82px);line-height:1.04;letter-spacing:-.06em;margin:22px 0}}.sub{{color:#d0d0d5;line-height:1.8;max-width:530px}}.cta{{display:inline-block;background:#c8ff6a;color:#151610;padding:15px 22px;border-radius:30px;font-weight:800;margin-top:22px}}.section{{padding:30px 0 90px}}.section h2{{font-size:clamp(30px,5vw,54px);letter-spacing:-.05em}}.grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}}.feature{{background:#1b1c23;border:1px solid #ffffff12;border-radius:18px;padding:26px;min-height:210px}}.feature span{{color:#c8ff6a;font-size:24px}}.feature h2{{font-size:21px;margin:20px 0 10px}}.feature p{{font-size:13px;color:#b1b1bd;line-height:1.7}}.note{{border-top:1px solid #ffffff20;padding:22px 0 35px;color:#9b9ba6;font-size:12px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}}@media(max-width:700px){{.wrap{{padding:0 16px}}nav{{height:66px}}.hero{{min-height:500px;margin:18px 0 45px;border-radius:14px}}.copy{{padding:40px 24px}}.grid{{grid-template-columns:1fr}}.section{{padding-bottom:55px}}}}@media(prefers-reduced-motion:reduce){{*{{scroll-behavior:auto}}}}</style></head><body><div class="wrap"><nav><a class="brand" href="/demo/{slug}">{brand}</a><a class="navlink" href="/portfolio">← Все демо WEBZO</a></nav><header class="hero"><div class="copy"><div class="tag">{category} · демонстрационный проект</div><h1>{title}</h1><p class="sub">{subtitle}</p><a class="cta" href="https://t.me/WebzoBot">Обсудить похожий сайт ↗</a></div></header><section class="section"><div class="tag">WHAT WE OFFER</div><h2>Продумано для вашей задачи.</h2><div class="grid">{features}</div></section><footer class="note"><span>© {brand} · Концепт-проект WEBZO</span><span>Демо-пример, не реальный клиентский сайт</span></footer></div></body></html>"""
    return web.Response(text=html, content_type="text/html")

async def health(request):
    return web.Response(text="WEBZO bot is running")

async def telegram_webhook(request):
    try:
        update = Update.model_validate(await request.json(), context={"bot": bot})
        await dp.feed_update(bot, update)
        return web.Response(text="ok")
    except Exception as exc:
        # A blocked user or expired Telegram callback must not cause webhook HTTP 500.
        logging.exception("Webhook update failed: %s", str(exc))
        return web.Response(text="ok")

async def on_startup(app):
    # Render web service runs a single webhook receiver. Avoid getUpdates polling,
    # which can collide during deploy rollouts when old/new instances overlap.
    me = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = me.username
    webhook_url = f"{BASE_URL}{WEBHOOK_PATH}"
    await bot.set_webhook(
        url=webhook_url,
        allowed_updates=dp.resolve_used_update_types(),
        drop_pending_updates=False,
    )
    logging.info("BOT identity verified: id=%s username=@%s", me.id, me.username)
    logging.info("Telegram webhook registered: %s", webhook_url)
    try:
        ping = await bot.send_message(ADMIN_ID, "🟢 WEBZO Bot запущен. Отправь /start.")
        logging.info("Admin startup ping delivered: admin_id=%s message_id=%s", ADMIN_ID, ping.message_id)
    except Exception as exc:
        logging.exception("Admin startup ping FAILED: admin_id=%s error=%s", ADMIN_ID, str(exc))

async def on_cleanup(app):
    await bot.session.close()

app = web.Application()
app.router.add_get("/", health)
app.router.add_get("/portfolio", portfolio_page)
app.router.add_get("/shop", shop_page)
app.router.add_get("/cars", cars_page)
app.router.add_get("/agency", agency_page)
app.router.add_get("/dining", dining_page)
app.router.add_get("/demo/{slug}", demo_page)
app.router.add_post(WEBHOOK_PATH, telegram_webhook)
app.on_startup.append(on_startup)
app.on_cleanup.append(on_cleanup)

if __name__ == "__main__":
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан в Render Environment")
    if not ADMIN_ID:
        raise RuntimeError("ADMIN_ID не задан в Render Environment")
    web.run_app(app, host="0.0.0.0", port=PORT)
