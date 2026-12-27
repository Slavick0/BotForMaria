import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)

BOT_TOKEN = "9169800951:AAGZDLgj8XtXvFfWCRBnuFsoCtrQH_pWbpo"
ADMIN_ID = 5670187843
DB_PATH = "bot.db"



def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def db_exec(sql: str, params: tuple = ()) -> int:
    with closing(get_conn()) as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid


def db_query(sql: str, params: tuple = ()):
    with closing(get_conn()) as conn:
        return conn.execute(sql, params).fetchall()


def init_db() -> None:
    with closing(get_conn()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                is_admin INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT,
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS registrations(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                username TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(event_id, user_id)
            );
            """
        )
        # Стартовый администратор
        conn.execute(
            "INSERT INTO users(user_id, username, full_name, is_admin) "
            "VALUES (?,?,?,1) ON CONFLICT(user_id) DO UPDATE SET is_admin=1",
            (ADMIN_ID, None, "admin"),
        )
        conn.commit()


def ensure_user(user_id: int, username, full_name: str) -> None:
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT 1 FROM users WHERE user_id=?", (user_id,)
        ).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users(user_id, username, full_name, is_admin) "
                "VALUES (?,?,?,0)",
                (user_id, username, full_name),
            )
            conn.commit()


def is_admin(user_id: int) -> bool:
    row = db_query("SELECT is_admin FROM users WHERE user_id=?", (user_id,))
    return bool(row and row[0]["is_admin"])


def get_events():
    return db_query("SELECT * FROM events ORDER BY id DESC")


def get_event(event_id: int):
    rows = db_query("SELECT * FROM events WHERE id=?", (event_id,))
    return rows[0] if rows else None


def get_registrations(event_id: int):
    return db_query(
        "SELECT * FROM registrations WHERE event_id=? ORDER BY id", (event_id,)
    )


def already_registered(event_id: int, user_id: int) -> bool:
    row = db_query(
        "SELECT 1 FROM registrations WHERE event_id=? AND user_id=?",
        (event_id, user_id),
    )
    return bool(row)


# ---------- КНОПКИ ----------
BTN_EVENTS = "📅 Мероприятия"
BTN_SIGNUP = "✍️ Записаться"
BTN_NEW_EVENT = "➕ Создать мероприятие"
BTN_REGS = "📋 Записавшиеся"
BTN_MAKE_ADMIN = "👑 Назначить админа"
BTN_ADMINS = "👥 Админы"
BTN_HELP = "❓ Помощь"
BTN_CANCEL = "❌ Отмена"
BTN_SKIP = "⏭ Пропустить"
BTN_SHARE_CONTACT = "📱 Поделиться контактом"


def main_kb(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_EVENTS), KeyboardButton(text=BTN_SIGNUP)],
    ]
    if is_admin(user_id):
        rows.append([KeyboardButton(text=BTN_NEW_EVENT), KeyboardButton(text=BTN_REGS)])
        rows.append([KeyboardButton(text=BTN_MAKE_ADMIN), KeyboardButton(text=BTN_ADMINS)])
    rows.append([KeyboardButton(text=BTN_HELP)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_CANCEL)]],
        resize_keyboard=True,
    )


def skip_cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_SKIP), KeyboardButton(text=BTN_CANCEL)]],
        resize_keyboard=True,
    )


def contact_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_SHARE_CONTACT, request_contact=True)],
            [KeyboardButton(text=BTN_CANCEL)],
        ],
        resize_keyboard=True,
    )


# ---------- СОСТОЯНИЯ ----------
class NewEvent(StatesGroup):
    title = State()
    description = State()


class Signup(StatesGroup):
    full_name = State()
    contact = State()


class MakeAdmin(StatesGroup):
    target = State()


router = Router()


# =========================================================
#  БАЗОВЫЕ КОМАНДЫ И ОТМЕНА
# =========================================================
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
    )
    await message.answer(
        "👋 Привет! Выберите действие кнопками в меню ниже:",
        reply_markup=main_kb(message.from_user.id),
    )


@router.message(Command("cancel"))
@router.message(F.text == BTN_CANCEL)
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_kb(message.from_user.id),
    )


# =========================================================
#  КНОПКИ МЕНЮ (регистрируются до FSM-хендлеров!)
# =========================================================
@router.message(F.text == BTN_HELP)
async def btn_help(message: Message, state: FSMContext):
    await state.clear()
    text = (
        "Пользуйтесь кнопками внизу экрана.\n\n"
        "• 📅 Мероприятия — список всех мероприятий\n"
        "• ✍️ Записаться — записаться на мероприятие\n"
        "• ❓ Помощь — эта справка\n"
    )
    if is_admin(message.from_user.id):
        text += (
            "\nДля администраторов:\n"
            "• ➕ Создать мероприятие\n"
            "• 📋 Записавшиеся — список записавшихся\n"
            "• 👑 Назначить админа\n"
            "• 👥 Админы — список администраторов"
        )
    await message.answer(text, reply_markup=main_kb(message.from_user.id))


@router.message(F.text == BTN_EVENTS)
async def btn_events(message: Message, state: FSMContext):
    await state.clear()
    rows = get_events()
    if not rows:
        await message.answer(
            "Мероприятий пока нет.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    lines = ["📅 Мероприятия:"]
    for r in rows:
        cnt = len(get_registrations(r["id"]))
        lines.append(f"\n#{r['id']} — {r['title']}")
        if r["description"]:
            lines.append(f"   {r['description']}")
        lines.append(f"   Записалось: {cnt}")
    await message.answer("\n".join(lines), reply_markup=main_kb(message.from_user.id))


@router.message(F.text == BTN_ADMINS)
async def btn_admins(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ Только администратор может просматривать список админов.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    rows = db_query(
        "SELECT user_id, username, full_name FROM users WHERE is_admin=1"
    )
    if not rows:
        await message.answer(
            "Администраторов пока нет.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    lines = ["👑 Администраторы:"]
    for r in rows:
        uname = f"@{r['username']}" if r["username"] else "—"
        lines.append(f"• {r['full_name']} ({uname}, id={r['user_id']})")
    await message.answer("\n".join(lines), reply_markup=main_kb(message.from_user.id))


# -------- Создание мероприятия --------
@router.message(F.text == BTN_NEW_EVENT)
async def btn_new_event(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ Только администратор может создавать мероприятия.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    await state.set_state(NewEvent.title)
    await message.answer("📝 Введите название мероприятия:", reply_markup=cancel_kb())


@router.message(NewEvent.title)
async def new_event_title(message: Message, state: FSMContext):
    title = (message.text or "").strip()
    if len(title) < 2:
        await message.answer(
            "Название слишком короткое. Введите ещё раз:",
            reply_markup=cancel_kb(),
        )
        return
    await state.update_data(title=title)
    await state.set_state(NewEvent.description)
    await message.answer(
        "📄 Введите описание (или нажмите «⏭ Пропустить»):",
        reply_markup=skip_cancel_kb(),
    )


@router.message(NewEvent.description)
async def new_event_desc(message: Message, state: FSMContext):
    data = await state.get_data()
    desc = "" if message.text == BTN_SKIP else (message.text or "").strip()
    db_exec(
        "INSERT INTO events(title, description, created_by, created_at) "
        "VALUES (?,?,?,?)",
        (
            data["title"],
            desc,
            message.from_user.id,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    await state.clear()
    await message.answer(
        f"✅ Мероприятие «{data['title']}» создано!\n\n"
        f"Посмотреть список — кнопка «{BTN_EVENTS}».",
        reply_markup=main_kb(message.from_user.id),
    )


# -------- Просмотр записавшихся (админ) --------
@router.message(F.text == BTN_REGS)
async def btn_regs(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ Только администратор может просматривать записавшихся.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    rows = get_events()
    if not rows:
        await message.answer(
            "Мероприятий пока нет.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"#{r['id']} {r['title']}",
                    callback_data=f"regs:{r['id']}",
                )
            ]
            for r in rows
        ]
    )
    await message.answer("Выберите мероприятие:", reply_markup=kb)


@router.callback_query(F.data.startswith("regs:"))
async def cb_regs(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    regs = get_registrations(event_id)
    if not regs:
        await callback.message.answer(
            f"На «{event['title']}» пока никто не записался."
        )
        await callback.answer()
        return
    lines = [f"📋 Записавшиеся на «{event['title']}» ({len(regs)}):"]
    for i, r in enumerate(regs, 1):
        uname = f"@{r['username']}" if r["username"] else "—"
        lines.append(f"{i}. {r['full_name']} | {r['phone']} | {uname}")
    await callback.message.answer("\n".join(lines))
    await callback.answer()


# -------- Запись (пользователь) --------
@router.message(F.text == BTN_SIGNUP)
async def btn_signup(message: Message, state: FSMContext):
    await state.clear()
    rows = get_events()
    if not rows:
        await message.answer(
            "Мероприятий пока нет.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    kb_buttons = []
    for r in rows:
        mark = "✅ " if already_registered(r["id"], message.from_user.id) else ""
        kb_buttons.append(
            [
                InlineKeyboardButton(
                    text=f"{mark}#{r['id']} {r['title']}",
                    callback_data=f"signup:{r['id']}",
                )
            ]
        )
    kb = InlineKeyboardMarkup(inline_keyboard=kb_buttons)
    await message.answer("Выберите мероприятие:", reply_markup=kb)


@router.callback_query(F.data.startswith("signup:"))
async def cb_signup(callback: CallbackQuery, state: FSMContext):
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    if already_registered(event_id, callback.from_user.id):
        await callback.answer("Вы уже записаны на это мероприятие!", show_alert=True)
        return
    await state.update_data(event_id=event_id, event_title=event["title"])
    await state.set_state(Signup.full_name)
    await callback.message.answer(
        f"Вы записываетесь на «{event['title']}».\n\nВведите ваше ФИО:",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(Signup.full_name)
async def signup_name(message: Message, state: FSMContext):
    full_name = (message.text or "").strip()
    if len(full_name) < 2:
        await message.answer(
            "Пожалуйста, введите корректное ФИО.",
            reply_markup=cancel_kb(),
        )
        return
    await state.update_data(full_name=full_name)
    await state.set_state(Signup.contact)
    await message.answer(
        "Теперь поделитесь контактом, нажав кнопку ниже:",
        reply_markup=contact_kb(),
    )


@router.message(Signup.contact, F.contact)
async def signup_contact(message: Message, state: FSMContext):
    data = await state.get_data()
    db_exec(
        "INSERT INTO registrations(event_id, user_id, full_name, phone, "
        "username, created_at) VALUES (?,?,?,?,?,?)",
        (
            data["event_id"],
            message.from_user.id,
            data["full_name"],
            message.contact.phone_number,
            message.from_user.username,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    await state.clear()
    await message.answer(
        f"✅ Вы записаны на «{data['event_title']}»!\n\n"
        f"ФИО: {data['full_name']}\n"
        f"Телефон: {message.contact.phone_number}",
        reply_markup=main_kb(message.from_user.id),
    )


@router.message(Signup.contact)
async def signup_contact_wrong(message: Message, state: FSMContext):
    await message.answer(
        f"Пожалуйста, нажмите кнопку «{BTN_SHARE_CONTACT}».",
        reply_markup=contact_kb(),
    )


# -------- Назначение администратора --------
@router.message(F.text == BTN_MAKE_ADMIN)
async def btn_make_admin(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ Только администратор может назначать администраторов.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    await state.set_state(MakeAdmin.target)
    await message.answer(
        "👑 Отправьте user_id нового администратора (число), "
        "либо ответьте на сообщение пользователя.",
        reply_markup=cancel_kb(),
    )


@router.message(MakeAdmin.target)
async def make_admin_target(message: Message, state: FSMContext):
    target_id = None
    target_username = None
    target_name = None

    if (
        message.reply_to_message
        and message.reply_to_message.from_user
        and not message.reply_to_message.from_user.is_bot
    ):
        u = message.reply_to_message.from_user
        target_id, target_username, target_name = u.id, u.username, u.full_name
    elif message.text and message.text.strip().lstrip("-").isdigit():
        target_id = int(message.text.strip())
    else:
        await message.answer(
            "❌ Не понял. Отправьте числовой user_id или ответьте "
            "на сообщение пользователя.",
            reply_markup=cancel_kb(),
        )
        return

    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT is_admin FROM users WHERE user_id=?", (target_id,)
        ).fetchone()
        if row and row["is_admin"]:
            await state.clear()
            await message.answer(
                "Этот пользователь уже администратор.",
                reply_markup=main_kb(message.from_user.id),
            )
            return
        if row:
            conn.execute(
                "UPDATE users SET is_admin=1 WHERE user_id=?", (target_id,)
            )
        else:
            conn.execute(
                "INSERT INTO users(user_id, username, full_name, is_admin) "
                "VALUES (?,?,?,1)",
                (target_id, target_username, target_name or f"user_{target_id}"),
            )
        conn.commit()
    await state.clear()
    await message.answer(
        f"✅ Пользователь {target_id} теперь администратор.",
        reply_markup=main_kb(message.from_user.id),
    )


# ---------- ЗАПУСК ----------
async def main():
    init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())