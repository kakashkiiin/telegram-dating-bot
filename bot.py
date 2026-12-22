import asyncio
import logging
import os
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

from config import BOT_TOKEN
from tg_request import TelegramIPRequest
from db import (
    init_db,
    upsert_user,
    update_user,
    get_user,
    is_profile_complete,
    get_next_candidate,
    mark_seen,
    add_like,
    reset_seen,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

# Conversation states
(
    ASK_LOOKING_FOR,
    ASK_AGE,
    ASK_NAME,
    ASK_PHOTO,
    ASK_PHONE,
) = range(5)


# ---- Helpers ----

LOOKING_FOR_OPTIONS = {
    "Она ищет его": ("female", "male"),
    "Он ищет её": ("male", "female"),
    "Он ищет его": ("male", "male"),
    "Она ищет её": ("female", "female"),
}

LOOKING_FOR_LABELS = {v: k for k, v in LOOKING_FOR_OPTIONS.items()}


def profile_text(user: dict) -> str:
    gender_label = "Женщина" if user.get("gender") == "female" else "Мужчина"
    looking = LOOKING_FOR_LABELS.get(
        (user.get("gender"), user.get("looking_for")), "—"
    )
    username = f"@{user['username']}" if user.get("username") else "—"
    return (
        f"👤 <b>{user.get('name', '—')}</b>, {user.get('age', '—')}\n"
        f"Пол: {gender_label}\n"
        f"Ищу: {looking}\n"
        f"Телефон: {user.get('phone', '—')}\n"
        f"Telegram: {username}"
    )


def candidate_caption(user: dict) -> str:
    gender_label = "Женщина" if user.get("gender") == "female" else "Мужчина"
    return f"<b>{user.get('name', '—')}</b>, {user.get('age', '—')}\n{gender_label}"


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [["🔍 Смотреть анкеты", "👤 Моя анкета"], ["✏️ Заполнить анкету заново"]],
        resize_keyboard=True,
    )


def browse_keyboard(target_user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("❤️ Нравится", callback_data=f"like:{target_user_id}"),
                InlineKeyboardButton("👎 Пропустить", callback_data=f"skip:{target_user_id}"),
            ]
        ]
    )


# ---- Registration flow ----

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    upsert_user(user.id, user.username)

    existing = get_user(user.id)
    if existing and is_profile_complete(user.id):
        await update.message.reply_text(
            "С возвращением! Вы можете смотреть анкеты или отредактировать свою.",
            reply_markup=main_menu_keyboard(),
        )
        return ConversationHandler.END

    await update.message.reply_text(
        "Привет! Я помогу познакомиться.\n\n"
        "Давайте создадим вашу анкету. Для начала выберите, кто вы и кого ищете:",
        reply_markup=ReplyKeyboardMarkup(
            [
                ["Она ищет его", "Он ищет её"],
                ["Он ищет его", "Она ищет её"],
            ],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return ASK_LOOKING_FOR


async def restart_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Allow user to refill profile from menu."""
    user = update.effective_user
    upsert_user(user.id, user.username)
    update_user(user.id, is_active=0)
    await update.message.reply_text(
        "Заполним анкету заново. Выберите, кто вы и кого ищете:",
        reply_markup=ReplyKeyboardMarkup(
            [
                ["Она ищет его", "Он ищет её"],
                ["Он ищет его", "Она ищет её"],
            ],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return ASK_LOOKING_FOR


async def ask_looking_for(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    choice = (update.message.text or "").strip()
    if choice not in LOOKING_FOR_OPTIONS:
        await update.message.reply_text(
            "Пожалуйста, выберите один из вариантов на клавиатуре.",
            reply_markup=ReplyKeyboardMarkup(
                [
                    ["Она ищет его", "Он ищет её"],
                    ["Он ищет его", "Она ищет её"],
                ],
                resize_keyboard=True,
                one_time_keyboard=True,
            ),
        )
        return ASK_LOOKING_FOR

    gender, looking_for = LOOKING_FOR_OPTIONS[choice]
    context.user_data["gender"] = gender
    context.user_data["looking_for"] = looking_for

    await update.message.reply_text(
        "Сколько вам лет? (напишите число, например: 25)",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ASK_AGE


async def ask_age(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    if not text.isdigit():
        await update.message.reply_text("Пожалуйста, введите возраст числом, например: 25")
        return ASK_AGE
    age = int(text)
    if age < 18 or age > 100:
        await update.message.reply_text("Возраст должен быть от 18 до 100 лет. Попробуйте ещё раз.")
        return ASK_AGE

    context.user_data["age"] = age
    await update.message.reply_text("Как вас зовут? (это имя увидят другие)")
    return ASK_NAME


async def ask_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = (update.message.text or "").strip()
    if len(name) < 2 or len(name) > 50:
        await update.message.reply_text("Имя должно быть от 2 до 50 символов. Попробуйте ещё раз.")
        return ASK_NAME

    context.user_data["name"] = name
    await update.message.reply_text(
        "Теперь отправьте своё фото для анкеты (одним фото, не файлом)."
    )
    return ASK_PHOTO


async def ask_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not update.message.photo:
        await update.message.reply_text("Пожалуйста, отправьте именно фото (картинкой).")
        return ASK_PHOTO

    # Take the highest resolution photo
    photo = update.message.photo[-1]
    context.user_data["photo_file_id"] = photo.file_id

    contact_button = KeyboardButton("📱 Отправить мой номер", request_contact=True)
    await update.message.reply_text(
        "Последний шаг — поделитесь номером телефона. "
        "Он будет показан только при взаимной симпатии.\n\n"
        "Нажмите кнопку ниже (или введите номер вручную):",
        reply_markup=ReplyKeyboardMarkup(
            [[contact_button]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return ASK_PHONE


async def ask_phone_contact(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    contact = update.message.contact
    if not contact or not contact.phone_number:
        await update.message.reply_text(
            "Пожалуйста, нажмите кнопку «📱 Отправить мой номер» ниже."
        )
        return ASK_PHONE

    # Make sure it's their own contact
    if contact.user_id and contact.user_id != update.effective_user.id:
        await update.message.reply_text(
            "Пожалуйста, отправьте именно свой номер, используя кнопку ниже."
        )
        return ASK_PHONE

    return await _finish_registration(update, context, contact.phone_number)


async def ask_phone_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # Allow manual input as fallback
    phone = (update.message.text or "").strip()
    # Ignore menu commands that may leak into conversation
    if phone in {"🔍 Смотреть анкеты", "👤 Моя анкета", "✏️ Заполнить анкету заново"}:
        await update.message.reply_text(
            "Сначала завершите регистрацию — отправьте номер телефона или нажмите кнопку."
        )
        return ASK_PHONE
    digits = "".join(ch for ch in phone if ch.isdigit() or ch == "+")
    if len(digits) < 7:
        await update.message.reply_text(
            "Пожалуйста, отправьте корректный номер телефона или нажмите кнопку «📱 Отправить мой номер».",
        )
        return ASK_PHONE
    return await _finish_registration(update, context, phone)


async def _finish_registration(
    update: Update, context: ContextTypes.DEFAULT_TYPE, phone: str
) -> int:
    user = update.effective_user
    upsert_user(user.id, user.username)
    update_user(
        user.id,
        name=context.user_data.get("name"),
        age=context.user_data.get("age"),
        gender=context.user_data.get("gender"),
        looking_for=context.user_data.get("looking_for"),
        phone=phone,
        photo_file_id=context.user_data.get("photo_file_id"),
        is_active=1,
    )

    saved = get_user(user.id)
    await update.message.reply_text(
        "✅ Анкета создана! Вот как она выглядит:",
        reply_markup=main_menu_keyboard(),
    )
    if saved and saved.get("photo_file_id"):
        await update.message.reply_photo(
            photo=saved["photo_file_id"],
            caption=profile_text(saved),
            parse_mode="HTML",
        )
    else:
        await update.message.reply_text(profile_text(saved), parse_mode="HTML")

    await update.message.reply_text(
        "Нажмите «🔍 Смотреть анкеты», чтобы начать знакомства.",
        reply_markup=main_menu_keyboard(),
    )
    context.user_data.clear()
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        "Регистрация отменена. Чтобы начать заново — отправьте /start.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ConversationHandler.END


# ---- Browsing / Matching ----

async def show_next_candidate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send next candidate profile to the user."""
    user_id = update.effective_user.id
    # Determine where to reply
    message = update.message or (update.callback_query.message if update.callback_query else None)
    if not message:
        return

    me = get_user(user_id)
    if not me or not is_profile_complete(user_id):
        await message.reply_text(
            "Сначала заполните анкету. Нажмите /start.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    candidate = get_next_candidate(user_id)
    if not candidate:
        # Reset seen and try once more
        reset_seen(user_id)
        candidate = get_next_candidate(user_id)

    if not candidate:
        await message.reply_text(
            "Пока подходящих анкет нет. Попробуйте позже!",
            reply_markup=main_menu_keyboard(),
        )
        return

    await message.reply_photo(
        photo=candidate["photo_file_id"],
        caption=candidate_caption(candidate),
        parse_mode="HTML",
        reply_markup=browse_keyboard(candidate["user_id"]),
    )


async def browse_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_next_candidate(update, context)


async def my_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    me = get_user(user_id)
    if not me or not is_profile_complete(user_id):
        await update.message.reply_text(
            "У вас ещё нет анкеты. Нажмите /start, чтобы создать."
        )
        return
    await update.message.reply_photo(
        photo=me["photo_file_id"],
        caption=profile_text(me),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(),
    )


async def handle_like_or_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user_id = update.effective_user.id

    try:
        action, target_str = data.split(":", 1)
        target_id = int(target_str)
    except Exception:
        return

    # Remove buttons from the old message to prevent double taps
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass

    mark_seen(user_id, target_id)

    if action == "like":
        mutual = add_like(user_id, target_id)
        if mutual:
            # Notify both users
            me = get_user(user_id)
            target = get_user(target_id)

            if target:
                # Notify the liker
                await context.bot.send_message(
                    chat_id=user_id,
                    text=(
                        f"💞 Взаимная симпатия!\n\n"
                        f"{profile_text(target)}"
                    ),
                    parse_mode="HTML",
                )
                if target.get("photo_file_id"):
                    await context.bot.send_photo(
                        chat_id=user_id,
                        photo=target["photo_file_id"],
                        caption=f"Вот анкета {target.get('name', '')}",
                    )

            if me:
                # Notify the other person
                try:
                    await context.bot.send_message(
                        chat_id=target_id,
                        text=(
                            f"💞 Взаимная симпатия! Вы понравились друг другу.\n\n"
                            f"{profile_text(me)}"
                        ),
                        parse_mode="HTML",
                    )
                    if me.get("photo_file_id"):
                        await context.bot.send_photo(
                            chat_id=target_id,
                            photo=me["photo_file_id"],
                            caption=f"Вот анкета {me.get('name', '')}",
                        )
                except Exception as e:
                    logger.warning("Could not notify user %s: %s", target_id, e)

    # Show next candidate
    # We need to send from the chat the callback came from
    me = get_user(user_id)
    if not me or not is_profile_complete(user_id):
        await context.bot.send_message(
            chat_id=user_id,
            text="Сначала заполните анкету. Нажмите /start.",
        )
        return

    candidate = get_next_candidate(user_id)
    if not candidate:
        reset_seen(user_id)
        candidate = get_next_candidate(user_id)

    if not candidate:
        await context.bot.send_message(
            chat_id=user_id,
            text="Пока подходящих анкет нет. Попробуйте позже!",
            reply_markup=main_menu_keyboard(),
        )
        return

    await context.bot.send_photo(
        chat_id=user_id,
        photo=candidate["photo_file_id"],
        caption=candidate_caption(candidate),
        parse_mode="HTML",
        reply_markup=browse_keyboard(candidate["user_id"]),
    )


# ---- Menu text handler ----

async def menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.message.text or "").strip()
    if text == "🔍 Смотреть анкеты":
        await show_next_candidate(update, context)
    elif text == "👤 Моя анкета":
        await my_profile(update, context)
    elif text == "✏️ Заполнить анкету заново":
        # This is handled by the ConversationHandler entry point too, but as fallback:
        await update.message.reply_text("Чтобы заполнить анкету заново, отправьте /start")
    else:
        await update.message.reply_text(
            "Используйте кнопки меню или команду /start.",
            reply_markup=main_menu_keyboard(),
        )


# ---- Main ----

def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        raise SystemExit(
            "Ошибка: не задан BOT_TOKEN.\n"
            "Задайте переменную окружения BOT_TOKEN (токен от @BotFather).\n"
            "Пример (PowerShell): $env:BOT_TOKEN='ВАШ_ТОКЕН'; python bot.py"
        )

    init_db()

    # Python 3.14+ may not have a default event loop in the main thread.
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

    request = TelegramIPRequest()
    get_updates_request = TelegramIPRequest()
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(request)
        .get_updates_request(get_updates_request)
        .build()
    )

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            MessageHandler(filters.Regex(r"^✏️ Заполнить анкету заново$"), restart_profile),
        ],
        states={
            ASK_LOOKING_FOR: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, ask_looking_for)
            ],
            ASK_AGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_age)],
            ASK_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_name)],
            ASK_PHOTO: [MessageHandler(filters.PHOTO, ask_photo)],
            ASK_PHONE: [
                MessageHandler(filters.CONTACT, ask_phone_contact),
                MessageHandler(filters.TEXT & ~filters.COMMAND, ask_phone_text),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel), CommandHandler("start", start)],
        allow_reentry=True,
    )

    application.add_handler(conv_handler)
    application.add_handler(CallbackQueryHandler(handle_like_or_skip, pattern=r"^(like|skip):"))
    application.add_handler(CommandHandler("browse", browse_command))
    application.add_handler(CommandHandler("me", my_profile))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, menu_handler))

    logger.info("Bot started")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
