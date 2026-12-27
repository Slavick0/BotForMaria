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

import os

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = 5670187843

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "bot.db")


# =========================================================
#  БАЗА ДАННЫХ
# =========================================================
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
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
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    print(f"Инициализация БД: {DB_PATH}")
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
                photo_file_id TEXT,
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

            CREATE INDEX IF NOT EXISTS idx_reg_event ON registrations(event_id);
            CREATE INDEX IF NOT EXISTS idx_reg_user  ON registrations(user_id);
            CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
            """
        )
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
        if "photo_file_id" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN photo_file_id TEXT")
        conn.execute(
            "INSERT INTO users(user_id, username, full_name, is_admin) "
            "VALUES (?,?,?,1) ON CONFLICT(user_id) DO UPDATE SET is_admin=1",
            (ADMIN_ID, None, "admin"),
        )
        conn.commit()
    print(f"БД готова: {DB_PATH} ({os.path.getsize(DB_PATH)} байт)")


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


def get_events_with_counts():
    return db_query(
        "SELECT e.*, COUNT(r.id) AS reg_count "
        "FROM events e LEFT JOIN registrations r ON r.event_id = e.id "
        "GROUP BY e.id ORDER BY e.id DESC"
    )


def get_event(event_id: int):
    rows = db_query("SELECT * FROM events WHERE id=?", (event_id,))
    return rows[0] if rows else None


def get_registrations(event_id: int):
    return db_query(
        "SELECT * FROM registrations WHERE event_id=? ORDER BY id", (event_id,)
    )


def get_user_registrations(user_id: int):
    return db_query(
        "SELECT e.* FROM events e "
        "JOIN registrations r ON r.event_id = e.id "
        "WHERE r.user_id=? ORDER BY e.id DESC",
        (user_id,),
    )


def already_registered(event_id: int, user_id: int) -> bool:
    row = db_query(
        "SELECT 1 FROM registrations WHERE event_id=? AND user_id=?",
        (event_id, user_id),
    )
    return bool(row)


def delete_registration(event_id: int, user_id: int) -> bool:
    with closing(get_conn()) as conn:
        cur = conn.execute(
            "DELETE FROM registrations WHERE event_id=? AND user_id=?",
            (event_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_event(event_id: int) -> None:
    with closing(get_conn()) as conn:
        conn.execute("DELETE FROM registrations WHERE event_id=?", (event_id,))
        conn.execute("DELETE FROM events WHERE id=?", (event_id,))
        conn.commit()


# ---------- КНОПКИ (без эмодзи) ----------
BTN_EVENTS = "Мероприятия"
BTN_SIGNUP = "Записаться"
BTN_LEAVE = "Выйти из мероприятия"
BTN_NEW_EVENT = "Создать мероприятие"
BTN_EDIT_EVENT = "Изменить мероприятие"
BTN_DELETE_EVENT = "Удалить мероприятие"
BTN_REGS = "Записавшиеся"
BTN_MAKE_ADMIN = "Назначить админа"
BTN_ADMINS = "Админы"
BTN_HELP = "Помощь"
BTN_CANCEL = "Отмена"
BTN_SKIP = "Пропустить"
BTN_SHARE_CONTACT = "Поделиться контактом"


def main_kb(user_id: int) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_EVENTS), KeyboardButton(text=BTN_SIGNUP)],
        [KeyboardButton(text=BTN_LEAVE)],
    ]
    if is_admin(user_id):
        rows.append([KeyboardButton(text=BTN_NEW_EVENT), KeyboardButton(text=BTN_EDIT_EVENT)])
        rows.append([KeyboardButton(text=BTN_DELETE_EVENT), KeyboardButton(text=BTN_REGS)])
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


def events_picker_kb(prefix: str) -> InlineKeyboardMarkup:
    rows = get_events()
    kb = [
        [
            InlineKeyboardButton(
                text=f"#{r['id']} {r['title']}",
                callback_data=f"{prefix}:{r['id']}",
            )
        ]
        for r in rows
    ]
    kb.append([InlineKeyboardButton(text="Закрыть", callback_data="cancel_inline")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


# ---------- СОСТОЯНИЯ ----------
class NewEvent(StatesGroup):
    title = State()
    description = State()
    photo = State()


class EditEvent(StatesGroup):
    title = State()
    description = State()
    photo = State()


class Signup(StatesGroup):
    full_name = State()
    contact = State()


class MakeAdmin(StatesGroup):
    target = State()


router = Router()


def event_card_text(event) -> str:
    try:
        cnt = event["reg_count"]
    except (KeyError, IndexError):
        cnt = len(get_registrations(event["id"]))

    lines = [f"#{event['id']} — {event['title']}"]
    if event["description"]:
        lines.append(event["description"])
    lines.append(f"Записалось: {cnt}")
    text = "\n".join(lines)
    if len(text) > 1020:
        text = text[:1017] + "…"
    return text


def build_regs_view(event_id: int):
    event = get_event(event_id)
    if not event:
        return None, None, None
    regs = get_registrations(event_id)
    if not regs:
        text = f"На «{event['title']}» пока никто не записался."
        return event, text, None
    lines = [f"Записавшиеся на «{event['title']}» ({len(regs)}):"]
    for i, r in enumerate(regs, 1):
        uname = f"@{r['username']}" if r["username"] else "—"
        lines.append(f"{i}. {r['full_name']} | {r['phone']} | {uname}")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"Убрать: {r['full_name']}",
                    callback_data=f"unreg:{event_id}:{r['user_id']}",
                )
            ]
            for r in regs
        ]
    )
    return event, "\n".join(lines), kb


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
        "Привет! Выберите действие кнопками в меню ниже:",
        reply_markup=main_kb(message.from_user.id),
    )


@router.message(Command("cancel"))
@router.message(F.text == BTN_CANCEL)
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Действие отменено.",
        reply_markup=main_kb(message.from_user.id),
    )


@router.callback_query(F.data == "cancel_inline")
async def cb_cancel_inline(callback: CallbackQuery):
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.answer("Отменено")


# =========================================================
#  КНОПКИ МЕНЮ (регистрируются до FSM-хендлеров)
# =========================================================
@router.message(F.text == BTN_HELP)
async def btn_help(message: Message, state: FSMContext):
    await state.clear()
    text = (
        "Пользуйтесь кнопками внизу экрана.\n\n"
        "• Мероприятия — список всех мероприятий\n"
        "• Записаться — записаться на мероприятие\n"
        "• Выйти из мероприятия — отменить свою запись\n"
        "• Помощь — эта справка\n"
    )
    if is_admin(message.from_user.id):
        text += (
            "\nДля администраторов:\n"
            "• Создать мероприятие (можно добавить фото)\n"
            "• Изменить мероприятие — название, описание, фото\n"
            "• Удалить мероприятие — вместе со всеми записями\n"
            "• Записавшиеся — список записавшихся и удаление\n"
            "• Назначить админа\n"
            "• Админы — список администраторов"
        )
    await message.answer(text, reply_markup=main_kb(message.from_user.id))


@router.message(F.text == BTN_EVENTS)
async def btn_events(message: Message, state: FSMContext):
    await state.clear()
    rows = get_events_with_counts()
    if not rows:
        await message.answer(
            "Мероприятий пока нет.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    for r in rows:
        caption = event_card_text(r)
        if r["photo_file_id"]:
            try:
                await message.answer_photo(
                    photo=r["photo_file_id"],
                    caption=caption,
                    reply_markup=main_kb(message.from_user.id),
                )
            except Exception:
                await message.answer(caption, reply_markup=main_kb(message.from_user.id))
        else:
            await message.answer(caption, reply_markup=main_kb(message.from_user.id))


@router.message(F.text == BTN_ADMINS)
async def btn_admins(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может просматривать список админов.",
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
    lines = ["Администраторы:"]
    for r in rows:
        uname = f"@{r['username']}" if r["username"] else "—"
        lines.append(f"• {r['full_name']} ({uname}, id={r['user_id']})")
    await message.answer("\n".join(lines), reply_markup=main_kb(message.from_user.id))


# -------- Создание мероприятия (с фото) --------
@router.message(F.text == BTN_NEW_EVENT)
async def btn_new_event(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может создавать мероприятия.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    await state.set_state(NewEvent.title)
    await message.answer("Введите название мероприятия:", reply_markup=cancel_kb())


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
        "Введите описание (или нажмите «Пропустить»):",
        reply_markup=skip_cancel_kb(),
    )


@router.message(NewEvent.description)
async def new_event_desc(message: Message, state: FSMContext):
    desc = "" if message.text == BTN_SKIP else (message.text or "").strip()
    await state.update_data(description=desc)
    await state.set_state(NewEvent.photo)
    await message.answer(
        "Отправьте фото мероприятия (или нажмите «Пропустить»):",
        reply_markup=skip_cancel_kb(),
    )


@router.message(NewEvent.photo)
async def new_event_photo(message: Message, state: FSMContext):
    photo_file_id = None
    if message.photo:
        photo_file_id = message.photo[-1].file_id
    elif message.text == BTN_SKIP:
        photo_file_id = None
    else:
        await message.answer(
            "Отправьте фото или нажмите «Пропустить».",
            reply_markup=skip_cancel_kb(),
        )
        return

    data = await state.get_data()
    db_exec(
        "INSERT INTO events(title, description, photo_file_id, created_by, created_at) "
        "VALUES (?,?,?,?,?)",
        (
            data["title"],
            data.get("description", ""),
            photo_file_id,
            message.from_user.id,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    await state.clear()
    await message.answer(
        f"Мероприятие «{data['title']}» создано!\n\n"
        f"Посмотреть список — кнопка «{BTN_EVENTS}».",
        reply_markup=main_kb(message.from_user.id),
    )


# -------- Редактирование мероприятия (админ) --------
@router.message(F.text == BTN_EDIT_EVENT)
async def btn_edit_event(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может изменять мероприятия.",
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
    await message.answer(
        "Выберите мероприятие для изменения:",
        reply_markup=events_picker_kb("edit_event"),
    )


@router.callback_query(F.data.startswith("edit_event:"))
async def cb_edit_event(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    desc_preview = (event["description"] or "—")
    if len(desc_preview) > 200:
        desc_preview = desc_preview[:200] + "…"
    photo_status = "есть" if event["photo_file_id"] else "нет"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Изменить название", callback_data=f"edit_title:{event_id}")],
            [InlineKeyboardButton(text="Изменить описание", callback_data=f"edit_desc:{event_id}")],
            [InlineKeyboardButton(text="Изменить фото", callback_data=f"edit_photo:{event_id}")],
            [InlineKeyboardButton(text="Закрыть", callback_data="cancel_inline")],
        ]
    )
    await callback.message.answer(
        f"Редактирование «{event['title']}»\n\n"
        f"Описание: {desc_preview}\n"
        f"Фото: {photo_status}",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("edit_title:"))
async def cb_edit_title(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    await state.update_data(event_id=event_id)
    await state.set_state(EditEvent.title)
    await callback.message.answer(
        f"Введите новое название (текущее: «{event['title']}»):",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(EditEvent.title)
async def edit_title_save(message: Message, state: FSMContext):
    title = (message.text or "").strip()
    if len(title) < 2:
        await message.answer(
            "Название слишком короткое. Введите ещё раз:",
            reply_markup=cancel_kb(),
        )
        return
    data = await state.get_data()
    db_exec("UPDATE events SET title=? WHERE id=?", (title, data["event_id"]))
    await state.clear()
    await message.answer(
        f"Название изменено на «{title}».",
        reply_markup=main_kb(message.from_user.id),
    )


@router.callback_query(F.data.startswith("edit_desc:"))
async def cb_edit_desc(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    await state.update_data(event_id=event_id)
    await state.set_state(EditEvent.description)
    current = event["description"] or "(пусто)"
    if len(current) > 200:
        current = current[:200] + "…"
    await callback.message.answer(
        f"Введите новое описание (текущее: {current}).\n"
        f"Или «Пропустить», чтобы очистить описание.",
        reply_markup=skip_cancel_kb(),
    )
    await callback.answer()


@router.message(EditEvent.description)
async def edit_desc_save(message: Message, state: FSMContext):
    data = await state.get_data()
    desc = "" if message.text == BTN_SKIP else (message.text or "").strip()
    db_exec("UPDATE events SET description=? WHERE id=?", (desc, data["event_id"]))
    await state.clear()
    msg = "Описание обновлено." if desc else "Описание очищено."
    await message.answer(msg, reply_markup=main_kb(message.from_user.id))


@router.callback_query(F.data.startswith("edit_photo:"))
async def cb_edit_photo(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    await state.update_data(event_id=event_id)
    await state.set_state(EditEvent.photo)
    await callback.message.answer(
        "Отправьте новое фото.\n"
        "Или «Пропустить», чтобы удалить текущее фото.",
        reply_markup=skip_cancel_kb(),
    )
    await callback.answer()


@router.message(EditEvent.photo)
async def edit_photo_save(message: Message, state: FSMContext):
    data = await state.get_data()
    if message.photo:
        photo_file_id = message.photo[-1].file_id
    elif message.text == BTN_SKIP:
        photo_file_id = None
    else:
        await message.answer(
            "Отправьте фото или нажмите «Пропустить».",
            reply_markup=skip_cancel_kb(),
        )
        return
    db_exec(
        "UPDATE events SET photo_file_id=? WHERE id=?",
        (photo_file_id, data["event_id"]),
    )
    await state.clear()
    msg = "Фото обновлено." if photo_file_id else "Фото удалено."
    await message.answer(msg, reply_markup=main_kb(message.from_user.id))


# -------- Удаление мероприятия (админ) --------
@router.message(F.text == BTN_DELETE_EVENT)
async def btn_delete_event(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может удалять мероприятия.",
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
    await message.answer(
        "Выберите мероприятие для удаления:",
        reply_markup=events_picker_kb("del_event"),
    )


@router.callback_query(F.data.startswith("del_event:"))
async def cb_del_event(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    cnt = len(get_registrations(event_id))
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, удалить",
                    callback_data=f"del_confirm:{event_id}",
                ),
                InlineKeyboardButton(text="Отмена", callback_data="cancel_inline"),
            ]
        ]
    )
    await callback.message.answer(
        f"Удалить мероприятие «{event['title']}»?\n"
        f"Записей на нём: {cnt}.\n\n"
        f"Это действие необратимо — все записи также будут удалены.",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("del_confirm:"))
async def cb_del_confirm(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено (возможно, уже удалено).", show_alert=True)
        return
    title = event["title"]
    delete_event(event_id)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        f"Мероприятие «{title}» удалено вместе со всеми записями.",
        reply_markup=main_kb(callback.from_user.id),
    )
    await callback.answer("Удалено")


# -------- Просмотр записавшихся (админ) + удаление --------
@router.message(F.text == BTN_REGS)
async def btn_regs(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может просматривать записавшихся.",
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
        await callback.answer("Только администратор.", show_alert=True)
        return
    event_id = int(callback.data.split(":")[1])
    event, text, kb = build_regs_view(event_id)
    if event is None:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("unreg:"))
async def cb_unreg(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Только администратор.", show_alert=True)
        return
    parts = callback.data.split(":")
    event_id = int(parts[1])
    target_id = int(parts[2])

    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return

    row = db_query(
        "SELECT full_name FROM registrations WHERE event_id=? AND user_id=?",
        (event_id, target_id),
    )
    if not row:
        await callback.answer("Запись не найдена (возможно, уже удалена).", show_alert=True)
        return

    full_name = row[0]["full_name"]
    delete_registration(event_id, target_id)

    _, new_text, new_kb = build_regs_view(event_id)
    try:
        await callback.message.edit_text(new_text, reply_markup=new_kb)
    except Exception:
        try:
            await callback.message.answer(new_text, reply_markup=new_kb)
        except Exception:
            pass

    try:
        await callback.bot.send_message(
            target_id,
            f"Вы были удалены с мероприятия «{event['title']}» администратором.",
        )
    except Exception:
        pass
    await callback.answer(f"Удалено: {full_name}")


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
        mark = "[записан] " if already_registered(r["id"], message.from_user.id) else ""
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
        f"Вы записаны на «{data['event_title']}»!\n\n"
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


# -------- Выход с мероприятия (сам пользователь) --------
@router.message(F.text == BTN_LEAVE)
async def btn_leave(message: Message, state: FSMContext):
    await state.clear()
    rows = get_user_registrations(message.from_user.id)
    if not rows:
        await message.answer(
            "Вы не записаны ни на одно мероприятие.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"#{r['id']} {r['title']}",
                    callback_data=f"leave:{r['id']}",
                )
            ]
            for r in rows
        ]
    )
    await message.answer(
        "Выберите мероприятие, с которого хотите выйти:",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("leave:"))
async def cb_leave(callback: CallbackQuery):
    event_id = int(callback.data.split(":")[1])
    event = get_event(event_id)
    if not event:
        await callback.answer("Мероприятие не найдено.", show_alert=True)
        return
    if not already_registered(event_id, callback.from_user.id):
        await callback.answer("Вы не записаны на это мероприятие.", show_alert=True)
        return
    delete_registration(event_id, callback.from_user.id)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        f"Вы вышли с мероприятия «{event['title']}».",
        reply_markup=main_kb(callback.from_user.id),
    )
    await callback.answer("Запись отменена")


# -------- Назначение администратора --------
@router.message(F.text == BTN_MAKE_ADMIN)
async def btn_make_admin(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer(
            "Только администратор может назначать администраторов.",
            reply_markup=main_kb(message.from_user.id),
        )
        return
    await state.set_state(MakeAdmin.target)
    await message.answer(
        "Отправьте user_id нового администратора (число), "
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
            "Не понял. Отправьте числовой user_id или ответьте "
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
        f"Пользователь {target_id} теперь администратор.",
        reply_markup=main_kb(message.from_user.id),
    )


# =========================================================
#  СТАТУС БОТА В ОПИСАНИИ (работает / не работает)
# =========================================================
async def set_bot_status(bot: Bot, working: bool) -> None:
    if working:
        desc = "Бот работает"
        short = "Работает"
    else:
        desc = "Бот не работает (перезапуск)"
        short = "Не работает"
    try:
        await bot.set_my_description(description=desc)
        await bot.set_my_short_description(short_description=short)
    except Exception as e:
        print(f"Не удалось обновить описание: {e}")


# ---------- ЗАПУСК ----------
async def main():
    init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)

    await set_bot_status(bot, working=True)
    print("Бот запущен...")

    try:
        await dp.start_polling(bot)
    finally:
        await set_bot_status(bot, working=False)
        await bot.session.close()
        # Сбрасываем WAL в основной файл bot.db, чтобы данные не потерялись
        try:
            with closing(get_conn()) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.commit()
            print("WAL checkpoint выполнен.")
        except Exception as e:
            print(f"wal_checkpoint failed: {e}")
        print("Бот остановлен.")


if __name__ == "__main__":
    asyncio.run(main())
