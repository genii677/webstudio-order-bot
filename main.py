import os
import asyncio

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
)
from aiogram.filters import CommandStart
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

SERVICES = {
    "site": "🌐 Заказать сайт",
    "design": "🎨 Дизайн",
    "other": "⚙️ Другое",
}

def services_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=SERVICES["site"], callback_data="service_site"),
            InlineKeyboardButton(text=SERVICES["design"], callback_data="service_design"),
        ],
        [InlineKeyboardButton(text=SERVICES["other"], callback_data="service_other")],
    ])

class OrderState(StatesGroup):
    name = State()
    description = State()
    budget = State()

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Привет! Добро пожаловать в WebStudio!\n\n"
        "Здесь можно заказать сайт, дизайн или другую услугу.\n"
        "👇 Выбери, что тебе нужно:",
        reply_markup=services_keyboard(),
    )

@dp.callback_query(F.data.startswith("service_"))
async def choose_service(callback: CallbackQuery, state: FSMContext):
    service_key = callback.data.removeprefix("service_")
    service = SERVICES.get(service_key)
    if not service:
        await callback.answer("Неизвестная услуга", show_alert=True)
        return
    await state.clear()
    await state.update_data(service=service)
    await callback.message.answer(f"Выбрано: {service}\n\n👤 Как тебя зовут?")
    await state.set_state(OrderState.name)
    await callback.answer()

@dp.message(OrderState.name)
async def get_name(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши имя текстом.")
        return
    await state.update_data(name=message.text)
    await message.answer("📝 Опиши, что именно тебе нужно:")
    await state.set_state(OrderState.description)

@dp.message(OrderState.description)
async def get_description(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши описание текстом.")
        return
    await state.update_data(description=message.text)
    await message.answer("💰 Какой у тебя бюджет? (можно написать «пока не знаю»)")
    await state.set_state(OrderState.budget)

@dp.message(OrderState.budget)
async def get_budget(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Напиши бюджет текстом.")
        return

    data = await state.get_data()
    order_text = (
        "🆕 НОВАЯ ЗАЯВКА WebStudio\n\n"
        f"🧩 Услуга: {data.get('service', 'не указана')}\n"
        f"👤 Имя: {data['name']}\n"
        f"📝 Описание: {data['description']}\n"
        f"💰 Бюджет: {message.text}\n"
        f"🆔 Telegram ID: {message.from_user.id}\n"
        f"📨 Username: @{message.from_user.username or 'не указан'}"
    )
    admin_keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data="order_accept"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data="order_reject"),
    ]])
    await bot.send_message(ADMIN_ID, order_text, reply_markup=admin_keyboard)
    await message.answer(
        "✅ Заявка отправлена!\n\nМы свяжемся с тобой в ближайшее время.\n"
        "Для новой заявки нажми /start."
    )
    await state.clear()

@dp.callback_query(F.data == "order_accept")
async def order_accept(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!", show_alert=True)
        return
    if callback.message:
        await callback.message.edit_text(callback.message.text + "\n\n✅ ЗАЯВКА ПРИНЯТА")
    await callback.answer("Заявка принята!")

@dp.callback_query(F.data == "order_reject")
async def order_reject(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!", show_alert=True)
        return
    if callback.message:
        await callback.message.edit_text(callback.message.text + "\n\n❌ ЗАЯВКА ОТКЛОНЕНА")
    await callback.answer("Заявка отклонена!")

async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN не задан")
    if not ADMIN_ID:
        raise ValueError("ADMIN_ID не задан")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
