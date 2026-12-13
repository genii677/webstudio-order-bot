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
WEBHOOK_PATH = "/telegram/webhook"

bot = Bot(token=BOT_TOKEN)

# SQLite FSM storage keeps an in-progress order through a process restart.
# Set DATA_DIR=/var/data in Render only if a persistent disk is mounted there.
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
FSM_DB = DATA_DIR / "webstudio_fsm.sqlite3"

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
    text = ("👋 Привет! Добро пожаловать в WebStudio!\n\n"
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
    await message.answer("💰 Какой у тебя бюджет? (можно написать «пока не знаю»)")
    await state.set_state(OrderState.budget)

@dp.message(OrderState.budget)
async def get_budget(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши бюджет текстом.")
        return
    data = await state.get_data()
    username = f"@{message.from_user.username}" if message.from_user.username else "не указан"
    text = ("🆕 НОВАЯ ЗАЯВКА WebStudio\n\n"
            f"🧩 Услуга: {data.get('service', 'не указана')}\n"
            f"👤 Имя: {data.get('name', 'не указано')}\n"
            f"📝 Описание: {data.get('description', 'не указано')}\n"
            f"💰 Бюджет: {message.text.strip()[:300]}\n"
            f"🆔 Telegram ID: {message.from_user.id}\n📨 Username: {username}")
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
        "🎉 Отличные новости! Твоя заявка в WebStudio принята. Мы скоро свяжемся с тобой."
        if accepted else
        "❌ К сожалению, твоя заявка в WebStudio отклонена. Спасибо за обращение."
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

async def health(request):
    return web.Response(text="WebStudio bot is running")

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
    webhook_url = f"{BASE_URL}{WEBHOOK_PATH}"
    await bot.set_webhook(
        url=webhook_url,
        allowed_updates=dp.resolve_used_update_types(),
        drop_pending_updates=False,
    )
    logging.info("BOT identity verified: id=%s username=@%s", me.id, me.username)
    logging.info("Telegram webhook registered: %s", webhook_url)
    try:
        ping = await bot.send_message(ADMIN_ID, "🟢 WebStudio Bot запущен. Отправь /start.")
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
app.router.add_post(WEBHOOK_PATH, telegram_webhook)
app.on_startup.append(on_startup)
app.on_cleanup.append(on_cleanup)

if __name__ == "__main__":
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан в Render Environment")
    if not ADMIN_ID:
        raise RuntimeError("ADMIN_ID не задан в Render Environment")
    web.run_app(app, host="0.0.0.0", port=PORT)
