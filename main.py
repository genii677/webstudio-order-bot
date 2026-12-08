import asyncio
import os
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

if not TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в файле .env")

bot = Bot(TOKEN)
dp = Dispatcher()

class OrderForm(StatesGroup):
    site_type = State()
    budget = State()
    description = State()
    contact = State()

def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌐 Заказать сайт", callback_data="order")],
        [InlineKeyboardButton(text="💰 Цены", callback_data="prices"),
         InlineKeyboardButton(text="📁 Портфолио", callback_data="portfolio")],
        [InlineKeyboardButton(text="👨‍💻 Связаться", callback_data="contact")]
    ])

def types_menu():
    options = ["Лендинг", "Сайт-визитка", "Интернет-магазин", "Telegram Mini App", "Другое"]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"type:{x}")] for x in options
    ])

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Привет! Это WEB STUDIO\\n\\n"
        "Помогаю оформить заказ на создание сайта.\\n"
        "Выбери действие:",
        reply_markup=main_menu()
    )

@dp.callback_query(F.data == "order")
async def order_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(OrderForm.site_type)
    await call.message.answer("Какой сайт тебе нужен?", reply_markup=types_menu())
    await call.answer()

@dp.callback_query(OrderForm.site_type, F.data.startswith("type:"))
async def choose_type(call: CallbackQuery, state: FSMContext):
    site_type = call.data.split(":", 1)[1]
    await state.update_data(site_type=site_type)
    await state.set_state(OrderForm.budget)
    await call.message.answer(
        f"Выбран тип: {site_type} Какой у тебя примерный бюджет? (например, 5 000 ₽ или «не знаю»)",
        reply_markup=ReplyKeyboardRemove()
    )
    await call.answer()

@dp.message(OrderForm.budget)
async def choose_budget(message: Message, state: FSMContext):
    await state.update_data(budget=message.text.strip())
    await state.set_state(OrderForm.description)
    await message.answer("Опиши, какой сайт хочешь. Какие функции и стиль нужны?")

@dp.message(OrderForm.description)
async def choose_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text.strip())
    await state.set_state(OrderForm.contact)
    keyboard = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить номер телефона", request_contact=True)]],
        resize_keyboard=True, one_time_keyboard=True
    )
    await message.answer(
        "Оставь контакт для связи: отправь номер кнопкой или напиши @username / номер телефона.",
        reply_markup=keyboard
    )

@dp.message(OrderForm.contact, F.contact)
async def receive_contact(message: Message, state: FSMContext):
    contact = message.contact.phone_number
    await finalize_order(message, state, contact)

@dp.message(OrderForm.contact)
async def receive_contact_text(message: Message, state: FSMContext):
    await finalize_order(message, state, message.text.strip())

async def finalize_order(message: Message, state: FSMContext, contact: str):
    data = await state.get_data()
    username = f"@{message.from_user.username}" if message.from_user.username else "не указан"
    order_text = (
        "🆕 НОВАЯ ЗАЯВКА НА САЙТ\\n\\n"
        f"👤 Клиент: {message.from_user.full_name}\\n"
        f"🔗 Telegram: {username}\\n"
        f"🆔 ID: {message.from_user.id}\\n"
        f"🌐 Тип сайта: {data.get('site_type')}\\n"
        f"💰 Бюджет: {data.get('budget')}\\n"
        f"📝 Описание: {data.get('description')}\\n"
        f"📞 Контакт: {contact}"
    )
    if ADMIN_ID:
        try:
            await bot.send_message(ADMIN_ID, order_text)
        except Exception as e:
            await message.answer("Не получилось передать заявку администратору. Попробуй позже.")
            print("Admin notification error:", e)
            await state.clear()
            return
    await state.clear()
    await message.answer(
        "✅ Заявка отправлена! Спасибо. Администратор свяжется с тобой.",
        reply_markup=ReplyKeyboardRemove()
    )
    await message.answer("Главное меню:", reply_markup=main_menu())

@dp.callback_query(F.data == "prices")
async def prices(call: CallbackQuery):
    await call.message.answer(
        "💰 Стоимость рассчитывается индивидуально.\\n"
        "Оставь заявку — обсудим бюджет и задачи."
    )
    await call.answer()

@dp.callback_query(F.data == "portfolio")
async def portfolio(call: CallbackQuery):
    await call.message.answer("📁 Портфолио скоро появится. Здесь можно добавить ссылки на твои проекты.")
    await call.answer()

@dp.callback_query(F.data == "contact")
async def contact(call: CallbackQuery):
    await call.message.answer("👨‍💻 Для связи пишите сюда @relo_business")
    await call.answer()

@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Заказ отменён.", reply_markup=ReplyKeyboardRemove())
    await message.answer("Главное меню:", reply_markup=main_menu())

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
