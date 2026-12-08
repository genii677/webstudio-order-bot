import os
import asyncio

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)
from aiogram.filters import CommandStart
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage


BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())


class OrderState(StatesGroup):
    name = State()
    description = State()
    budget = State()


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! 👋\n"
        "Добро пожаловать в WebStudio.\n\n"
        "Чтобы заказать сайт, напиши своё имя:"
    )
    await state.set_state(OrderState.name)


@dp.message(OrderState.name)
async def get_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text)
    await message.answer("Опиши, какой сайт тебе нужен:")
    await state.set_state(OrderState.description)


@dp.message(OrderState.description)
async def get_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await message.answer("Какой у тебя бюджет?")
    await state.set_state(OrderState.budget)


@dp.message(OrderState.budget)
async def get_budget(message: Message, state: FSMContext):
    data = await state.get_data()

    order_text = (
        "🆕 НОВАЯ ЗАЯВКА\n\n"
        f"👤 Имя: {data['name']}\n"
        f"📝 Описание: {data['description']}\n"
        f"💰 Бюджет: {message.text}\n"
        f"🆔 Telegram ID: {message.from_user.id}\n"
        f"📨 Username: @{message.from_user.username or 'не указан'}"
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Принять",
                    callback_data="order_accept"
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data="order_reject"
                )
            ]
        ]
    )

    if ADMIN_ID:
        await bot.send_message(
            ADMIN_ID,
            order_text,
            reply_markup=keyboard
        )

    await message.answer(
        "✅ Твоя заявка отправлена!\n"
        "Мы свяжемся с тобой."
    )

    await state.clear()


@dp.callback_query(F.data == "order_accept")
async def order_accept(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!", show_alert=True)
        return

    if callback.message:
        await callback.message.edit_text(
            callback.message.text + "\n\n✅ ЗАЯВКА ПРИНЯТА"
        )

    await callback.answer("Заявка принята!")


@dp.callback_query(F.data == "order_reject")
async def order_reject(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!", show_alert=True)
        return

    if callback.message:
        await callback.message.edit_text(
            callback.message.text + "\n\n❌ ЗАЯВКА ОТКЛОНЕНА"
        )

    await callback.answer("Заявка отклонена!")


async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN не задан")

    if not ADMIN_ID:
        raise ValueError("ADMIN_ID не задан")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
